import re
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request

from .employer_http import read_json


HOST = "wecruit.hotjob.cn"
PORTALS = {"hotjob-unisoc": ("SU650d409e6202cc7d7a295264", "紫光展锐招聘"),
           "hotjob-horizon": ("SU64819a4f2f9d2433ba8b043a", "地平线招聘"),
           "hotjob-htsc": ("SU6013d14e5d83dc11e4a8ae4d", "华泰证券招聘门户")}
PORTAL_IDS = {tenant.casefold(): source_id for source_id, (tenant, _) in PORTALS.items()}
# 仅归并已在两个入口核对过编号、主体、城市和正文的具体职位。
VERIFIED_ALIASES = {
    ("su62d915040dcad43c775ec12c", "6aaa3a0cb6fae46f6755523b"): "hotjob-horizon",
    ("su5d4bd89a9b0d7889b8422dbe", "6ab32bb8b6fae46f6764dbc6"): "hotjob-htsc",
}
DETAIL_PATH = re.compile(r"/(SU[0-9a-f]{24})/pb/posDetail\.html/?", re.IGNORECASE)
DETAIL_QUERY = re.compile(r"postId=([0-9a-fA-F]{24})&postType=(?:social|society)")


def registry(source_id):
    _, name = PORTALS[source_id]
    source = {"id": source_id, "name": name, "hosts": [HOST], "role": "supplementary",
              "adapter": "hotjob", "cityField": "workPlaceStr"}
    if source_id == "hotjob-htsc":
        # 此门户的详情 company 可以是部门，保留原值并用门户名作归属标识。
        source["companyFromPortal"] = name
    return {"server": source_id, "version": "1", "detailTool": "hotjob_detail", "sources": [source]}


def resolve_url(url):
    if not isinstance(url, str):
        return None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme != "https" or parts.netloc != HOST:
        return None
    path = DETAIL_PATH.fullmatch(parts.path)
    query = DETAIL_QUERY.fullmatch(parts.query)
    if not path or not query:
        return None
    tenant, post_id = path[1].casefold(), query[1].lower()
    source_id = PORTAL_IDS.get(tenant) or VERIFIED_ALIASES.get((tenant, post_id))
    if not source_id:
        return None
    canonical_tenant, _ = PORTALS[source_id]
    canonical = f"https://{HOST}/{canonical_tenant}/pb/posDetail.html?postId={post_id}&postType=social"
    return source_id, canonical, post_id


def fetch_detail(url, post_id):
    # 沿用 job_radar 已核对的公开详情请求，禁止跳转。
    query = urlencode({"iSaJAx": "isAjax", "request_locale": "zh_CN", "postId": post_id})
    tenant = urlsplit(url).path.split("/")[1]
    endpoint = f"https://{HOST}/wecruit/positionInfo/listPositionDetail/{tenant}?{query}"
    request = Request(endpoint, headers={"User-Agent": "information-discovery", "Accept": "application/json",
                                         "Referer": url})
    return read_json(request)


def response_error(error):
    if isinstance(error, HTTPError) and error.code in (403, 429):
        return str(error.code)
    return None
