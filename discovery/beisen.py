import asyncio
import json
import re
from contextlib import asynccontextmanager
from urllib.error import HTTPError
from urllib.request import Request

from .employer_http import read_json


ID_PATTERN = r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"
EMPLOYERS = {
    "dreame": {"name": "追觅招聘", "company": "追觅科技", "areas": {"上海": "3100"}},
    "leapmotor": {"name": "零跑汽车招聘", "company": "零跑汽车", "areas": {"杭州": "3301", "上海": "3100"}},
    "transsion": {"name": "传音控股招聘", "company": "传音控股", "areas": {"上海": "3100"}},
    "gjzq": {"name": "国金证券招聘", "company": "国金证券", "areas": {"上海": "3100"}},
    "intsig": {"name": "合合信息招聘", "company": "合合信息", "areas": {"上海": "3100"}},
}


def registry(tenant):
    source_id = f"beisen-{tenant}"
    source = {"id": source_id, "name": EMPLOYERS[tenant]["name"], "role": "supplementary",
              "hosts": [f"{tenant}.zhiye.com"], "cityField": "address"}
    return {"server": source_id, "version": "1", "searchTool": "beisen_list", "sources": [source]}


@asynccontextmanager
async def connect(config):
    yield BeisenList(config["sources"][0]["id"].removeprefix("beisen-"))


class BeisenList:
    def __init__(self, tenant):
        self.tenant = tenant

    def validate(self, _tool, _args):
        pass

    async def call(self, _tool, args):
        return await asyncio.to_thread(fetch, args["keyword"], args.get("areaCode"), args["page"], tenant=self.tenant)


def fetch(keyword, area_code=None, page=1, *, tenant="dreame"):
    # 沿用 Hiring-Radar 北森适配器核实的社招列表参数。列表请求为只读查询。
    body = {"PageIndex": page - 1, "PageSize": 20, "LocId": [area_code] if area_code else [], "Category": ["1"], "KeyWords": keyword,
            "SpecialType": 0, "PortalId": "", "DisplayFields": ["Category", "Kind", "LocId", "PostDate", "Salary"]}
    origin = f"https://{tenant}.zhiye.com"
    request = Request(f"{origin}/api/Jobad/GetJobAdPageList", data=json.dumps(body).encode("utf-8"), method="POST",
                      headers={"User-Agent": "information-discovery", "Content-Type": "application/json",
                               "Origin": origin, "Referer": f"{origin}/social/jobs"})
    try:
        data = read_json(request)
    except HTTPError as error:
        return outcome(tenant, str(error.code), [], error_message=f"北森职位列表 HTTP {error.code}")
    except (ValueError, UnicodeError):
        return outcome(tenant, "unrecognized_page", [], error_message="北森职位列表未返回 JSON")
    return convert(data, page=page, tenant=tenant)


def convert(data, *, page=1, tenant="dreame"):
    posts = data.get("Data") if isinstance(data, dict) else None
    code = data.get("Code") if isinstance(data, dict) else None
    if not isinstance(posts, list) or code != 200:
        status = str(code) if code in (403, 429, "403", "429") else "unrecognized_page"
        return outcome(tenant, status, [], data, error_message="北森职位列表返回异常状态")
    rows = []
    for post in posts:
        raw = post if isinstance(post, dict) else {}
        identifier = raw.get("Id")
        job_url = ""
        if isinstance(identifier, str) and re.fullmatch(ID_PATTERN, identifier):
            job_url = f"https://{tenant}.zhiye.com/social/detail?jobAdId={identifier.lower()}"
        places = raw.get("LocNames")
        address = "、".join(place for place in places if isinstance(place, str)) if isinstance(places, list) else ""
        rows.append({**raw, "source": f"beisen-{tenant}", "title": raw.get("JobAdName"), "jobDetail": job_url,
                     "company": EMPLOYERS[tenant]["company"], "address": address})
    count = data.get("Count")
    exhausted = type(count) is int and 0 <= count <= (page - 1) * 20
    status = "ok" if rows else "empty" if exhausted else "unrecognized_page"
    return outcome(tenant, status, rows, data)


def outcome(tenant, status, rows, response=None, *, error_message=None):
    source = {"source": f"beisen-{tenant}", "status": status, "coverage": "search_api", "count": len(rows)}
    if error_message:
        source["note"] = error_message
    payload = {"jobs": rows, "metadata": {"sources": [source]}}
    return payload, {"structuredContent": payload, "response": response, "isError": bool(error_message)}
