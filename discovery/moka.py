import asyncio
import re
from contextlib import asynccontextmanager
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request

from .employer_http import read_json


HOST = "app.mokahr.com"
ID_PATTERN = r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"
PAGE_SIZE = 20
MUNICIPALITIES = {"北京市", "上海市", "天津市", "重庆市"}
BOARDS = {
    "moonshot": {"company": "月之暗面", "path": "/apply/moonshot/148506"},
    "zphz": {"company": "智谱", "path": "/social-recruitment/zphz/148983"},
}


def registry(board):
    source = {"id": f"moka-{board}", "name": BOARDS[board]["company"], "role": "supplementary",
              "hosts": [HOST], "cityField": "locationName", "board": board, "adapter": "moka"}
    return {"server": "moka-job-board", "version": "1", "searchTool": "moka_list", "sources": [source]}


@asynccontextmanager
async def connect(config):
    yield MokaBoard(config["sources"][0]["board"])


class MokaBoard:
    def __init__(self, board):
        self.board = board

    def validate(self, _tool, _args):
        pass

    async def call(self, _tool, args):
        return await asyncio.to_thread(fetch, self.board, args["keyword"], args["page"])


def fetch(board, keyword, page):
    # 使用 AILabsWatch 验证的公开列表，一次只请求一页。
    params = {"mode": "social", "limit": PAGE_SIZE, "offset": (page - 1) * PAGE_SIZE}
    url = f"https://api.mokahr.com/api-platform/v1/jobs/{board}?{urlencode(params)}"
    request = Request(url, headers={"User-Agent": "information-discovery", "Accept": "application/json"})
    try:
        raw = read_json(request)
    except HTTPError as error:
        status = str(error.code) if error.code in (403, 429) else "unavailable"
        return outcome(board, status, [], note=f"Moka 列表 HTTP {error.code}")
    except (ValueError, UnicodeError):
        return outcome(board, "unrecognized_page", [], note="Moka 列表未返回 JSON")
    return convert(board, keyword, page, raw)


def location_names(raw):
    if not isinstance(raw, list):
        return ""
    cities = []
    for place in raw:
        if not isinstance(place, dict):
            continue
        city = place.get("city")
        province = place.get("province")
        if isinstance(city, str) and city.strip():
            cities.append(city.strip())
        elif isinstance(province, str) and province in MUNICIPALITIES:
            cities.append(province)
    return "、".join(dict.fromkeys(cities))


def convert(board, keyword, page, raw):
    posts = raw.get("jobs") if isinstance(raw, dict) else None
    total = raw.get("total") if isinstance(raw, dict) else None
    if not isinstance(posts, list) or type(total) is not int or raw.get("code") != 0:
        return outcome(board, "unrecognized_page", [], note="Moka 列表缺少有效状态或总量")
    expected = min(PAGE_SIZE, max(0, total - (page - 1) * PAGE_SIZE))
    if total < 0 or len(posts) != expected:
        return outcome(board, "unrecognized_page", [], note="Moka 返回条数与请求页不一致")
    source = BOARDS[board]
    rows = []
    for post in posts:
        if not isinstance(post, dict) or not isinstance(post.get("title"), str):
            return outcome(board, "unrecognized_page", [], note="Moka 列表包含无法辨识的职位")
        if post.get("status") != "open" or keyword.casefold() not in post["title"].casefold():
            continue
        identifier = post.get("id")
        base = f"https://{HOST}{source['path']}"
        url = f"{base}#/job/{identifier}" if isinstance(identifier, str) and re.fullmatch(ID_PATTERN, identifier) else ""
        rows.append({**post, "source": f"moka-{board}", "company": source["company"], "jobDetail": url,
                     "locationName": location_names(post.get("locations"))})
    return outcome(board, "ok" if rows else "empty", rows, raw, scanned=len(posts))


def outcome(board, status, rows, response=None, *, scanned=None, note=None):
    summary = {"source": f"moka-{board}", "status": status, "coverage": "search_api", "count": len(rows)}
    if scanned is not None:
        summary["scanned"] = scanned
    if note:
        summary["note"] = note
    payload = {"jobs": rows, "metadata": {"sources": [summary]}}
    return payload, {"structuredContent": payload, "response": response, "isError": response is None}
