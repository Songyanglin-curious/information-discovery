import asyncio
import re
from contextlib import asynccontextmanager
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request

from .employer_http import read_json


HOST = "careers.tencent.com"
WORKDAY_HOST = "tencent.wd1.myworkdayjobs.com"
ENDPOINT = f"https://{HOST}/tencentcareer/api/post/Query"
REGISTRY = {
    "server": "tencent-careers", "version": "1", "searchTool": "tencent_list",
    "sources": [{"id": "tencent", "name": "腾讯招聘", "role": "supplementary",
                 "hosts": [HOST, WORKDAY_HOST], "cityField": "LocationName"}],
}


@asynccontextmanager
async def connect(_registry):
    yield TencentList()


class TencentList:
    def validate(self, _tool, _args):
        pass

    async def call(self, _tool, args):
        return await asyncio.to_thread(fetch, args["keyword"])


def fetch(keyword):
    # 沿用 Hiring-Radar 腾讯适配器实测的公开列表参数。保留项目需要的原始字段与错误状态。
    query = urlencode({"keyword": keyword, "pageIndex": 1, "pageSize": 20, "language": "zh-cn"})
    request = Request(f"{ENDPOINT}?{query}", headers={"User-Agent": "information-discovery", "Accept": "application/json"})
    try:
        data = read_json(request)
    except HTTPError as error:
        return failure(str(error.code), f"腾讯招聘列表 HTTP {error.code}")
    except (ValueError, UnicodeError):
        return failure("unrecognized_page", "腾讯招聘列表未返回 JSON")
    return convert(data)


def failure(status, message, response=None):
    payload = {"jobs": [], "metadata": {"sources": [{"source": "tencent", "status": status,
                                                       "note": message}]}}
    return payload, {"isError": True, "structuredContent": payload, "response": response}


def convert(data):
    body = data.get("Data") if isinstance(data, dict) else None
    posts = body.get("Posts") if isinstance(body, dict) else None
    if not isinstance(posts, list) or data.get("Code") != 200:
        code = data.get("Code") if isinstance(data, dict) else None
        status = str(code) if code in (403, 429, "403", "429") else "unrecognized_page"
        return failure(status, "腾讯招聘列表返回异常状态", data)
    rows = []
    for post in posts:
        original = post if isinstance(post, dict) else {}
        number = original.get("PostId") or original.get("RecruitPostId")
        link = official_link(number, original.get("PostURL"))
        rows.append({**original, "source": "tencent", "title": original.get("RecruitPostName"), "jobDetail": link,
                     "company": "腾讯"})
    confirmed_empty = not rows and body.get("Count") == 0
    status = "ok" if rows else "empty" if confirmed_empty else "unrecognized_page"
    payload = {"jobs": rows, "metadata": {"sources": [{"source": "tencent", "status": status,
                   "coverage": "search_api", "count": len(rows)}]}}
    return payload, {"structuredContent": payload, "response": data}


def official_link(number, source_url):
    if not re.fullmatch(r"[0-9]+", str(number)):
        return ""
    if isinstance(source_url, str) and source_url.startswith(f"https://{WORKDAY_HOST}/Tencent_Careers/job/"):
        return source_url
    return f"https://{HOST}/jobdesc.html?postId={number}"
