import asyncio
import json
import re
from contextlib import asynccontextmanager
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request

from .employer_http import read_body


HOST = "talent.baidu.com"
DETAIL_PATH = r"/jobs/detail/SOCIAL/[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"
INITIAL_DATA = re.compile(r"window\.__INITIAL_DATA__\s*=\s*(.*?)\s*;\s*window\.prefix\b", re.DOTALL)
JSON_STRING_OR_UNDEFINED = re.compile(r'"(?:[^"\\]|\\.)*"|\bundefined\b(?=\s*[,}])')
REGISTRY = {
    "server": "baidu-careers", "version": "1", "searchTool": "baidu_list",
    "sources": [{"id": "baidu", "name": "百度社招", "role": "supplementary",
                 "hosts": [HOST], "cityField": "workPlace"}],
}


@asynccontextmanager
async def connect(_registry):
    yield BaiduList()


class BaiduList:
    def validate(self, _tool, _args):
        pass

    async def call(self, _tool, args):
        return await asyncio.to_thread(fetch, args["keyword"])


def fetch(keyword):
    url = f"https://{HOST}/jobs/social-list?{urlencode({'search': keyword})}"
    request = Request(url, headers={"User-Agent": "information-discovery", "Accept": "text/html"})
    try:
        html = read_body(request).decode("utf-8")
    except HTTPError as error:
        status = str(error.code) if error.code in (403, 429) else "unavailable"
        return outcome(status, [], note=f"百度社招列表 HTTP {error.code}")
    except UnicodeError:
        return outcome("unrecognized_page", [], note="百度社招列表未返回 UTF-8 页面")
    return convert(html, keyword, url)


def convert(html, keyword, url):
    data = INITIAL_DATA.search(html)
    if not data:
        return outcome("unrecognized_page", [], note="百度社招页面缺少结构化列表")
    # 兼容页面脚本中的 undefined，保留 JD 字符串中的原文，从不执行脚本。
    literal = JSON_STRING_OR_UNDEFINED.sub(lambda match: "null" if match[0] == "undefined" else match[0], data[1])
    try:
        root = json.loads(literal)
    except ValueError:
        return outcome("unrecognized_page", [], note="百度社招列表无法解析")
    listing = root.get("listData") if isinstance(root, dict) else None
    rows = listing.get("listDetailData") if isinstance(listing, dict) else None
    total = listing.get("total") if isinstance(listing, dict) else None
    if (not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows)
            or listing.get("recruitType") != "SOCIAL" or listing.get("keyWord") != keyword
            or listing.get("pageNum") != 1 or type(total) is not int or total < len(rows)
            or (total and not rows)):
        return outcome("unrecognized_page", [], note="百度社招响应无法核对关键词、页码或数量")
    jobs = []
    for row in rows:
        # 官网列表点击时用 postId，旧版开源代码的 jobId 链接会进入 404。
        path = f"/jobs/detail/SOCIAL/{row.get('postId')}"
        detail_url = f"https://{HOST}{path}" if re.fullmatch(DETAIL_PATH, path) else ""
        jobs.append({**row, "source": "baidu", "company": "百度", "title": row.get("name"),
                     "jobDetail": detail_url})
    response = {"searchUrl": url, "pageNum": 1, "pageSize": listing.get("pageSize"),
                "reportedTotal": total, "listDetailData": rows}
    return outcome("ok" if jobs else "empty", jobs, response, note="百度官网关键词首屏，城市按岗位原文核验")


def outcome(status, rows, response=None, *, note):
    summary = {"source": "baidu", "status": status, "coverage": "employer_search_page",
               "count": len(rows), "note": note}
    payload = {"jobs": rows, "metadata": {"sources": [summary]}}
    return payload, {"structuredContent": payload, "response": response, "isError": response is None}
