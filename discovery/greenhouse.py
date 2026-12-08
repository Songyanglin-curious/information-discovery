import asyncio
import re
from contextlib import asynccontextmanager
from html import unescape
from html.parser import HTMLParser
from urllib.error import HTTPError
from urllib.request import Request

from .employer_http import read_json


BOARDS = {"miqdigital": "MiQ Digital", "flexport": "Flexport"}
HOSTS = ["job-boards.greenhouse.io", "boards.greenhouse.io"]
CITY_ALIASES = {"shanghai": "上海", "beijing": "北京", "shenzhen": "深圳", "guangzhou": "广州",
                "hangzhou": "杭州", "suzhou": "苏州", "chengdu": "成都", "nanjing": "南京"}


def registry(board):
    source = {"id": f"greenhouse-{board}", "name": BOARDS[board], "role": "supplementary",
              "hosts": HOSTS, "cityField": "locationName", "board": board, "adapter": "greenhouse"}
    return {"server": "greenhouse-job-board", "version": "1", "searchTool": "greenhouse_list", "sources": [source]}


@asynccontextmanager
async def connect(registry):
    yield GreenhouseBoard(registry["sources"][0]["board"])


class GreenhouseBoard:
    def __init__(self, board):
        self.board = board

    def validate(self, _tool, _args):
        pass

    async def call(self, _tool, args):
        return await asyncio.to_thread(fetch, self.board, args["keyword"])


class DescriptionParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, value):
        if value.strip():
            self.parts.append(value.strip())


def description(value):
    parser = DescriptionParser()
    parser.feed(unescape(value))
    parser.close()
    return "\n".join(parser.parts)


def city_names(location):
    names = [part.split(",", 1)[0].strip() for part in re.split(r"[;；]", location)]
    return [CITY_ALIASES.get(name.casefold(), name) for name in names]


def fetch(board, keyword):
    # openroles 实测使用同一个官方入口。保留发布日期与更新时间的原始字段。
    url = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true"
    request = Request(url, headers={"User-Agent": "information-discovery", "Accept": "application/json"})
    try:
        raw = read_json(request)
    except HTTPError as error:
        return outcome(board, str(error.code), [], error_message=f"Greenhouse 列表 HTTP {error.code}")
    except (ValueError, UnicodeError):
        return outcome(board, "unrecognized_page", [], error_message="Greenhouse 列表未返回 JSON")
    return convert(board, keyword, raw)


def convert(board, keyword, raw):
    posts = raw.get("jobs") if isinstance(raw, dict) else None
    meta = raw.get("meta") if isinstance(raw, dict) else None
    if not isinstance(posts, list) or not isinstance(meta, dict) or meta.get("total") != len(posts):
        return outcome(board, "unrecognized_page", [], raw, error_message="Greenhouse 列表缺少可核对的岗位计数")
    rows = []
    for post in posts:
        if not isinstance(post, dict) or not isinstance(post.get("title"), str):
            return outcome(board, "unrecognized_page", [], raw, error_message="Greenhouse 列表含无法辨识的岗位")
        if keyword.casefold() not in post["title"].casefold():
            continue
        place = post.get("location")
        rows.append({**post, "source": f"greenhouse-{board}", "company": BOARDS[board],
                     "locationName": place.get("name") if isinstance(place, dict) else None,
                     "jobDetail": post.get("absolute_url")})
    return outcome(board, "ok" if rows else "empty", rows, raw)


def outcome(board, status, rows, raw=None, *, error_message=None):
    summary = {"source": f"greenhouse-{board}", "status": status, "coverage": "search_api", "count": len(rows)}
    if error_message:
        summary["note"] = error_message
    payload = {"jobs": rows, "metadata": {"sources": [summary]}}
    return payload, {"structuredContent": payload, "response": raw, "isError": bool(error_message)}
