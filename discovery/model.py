import json
import math
import re
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "contracts"
PUBLIC_LIST_PATTERNS = {
    "liepin": r"https://(?:www|m)\.liepin\.com/city-[a-z0-9]+/(?:zp[a-z0-9]+/)?",
    "zhipin": r"https://(?:www|m)\.zhipin\.com/zhaopin/[A-Za-z0-9_~-]+/",
    "zhaopin": r"https://www\.zhaopin\.com/zhaopin/[0-9a-f]+/",
}
LIEPIN_CANDIDATE_PAGE = r"https://(?:www|m)\.liepin\.com/city-[a-z0-9]+/(?:zp[a-z0-9]+/(?:pn[1-9][0-9]*/)?)?"


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def validate(name, value):
    schema = read_json(CONTRACTS / f"discovery-{name}.schema.json")
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(value)
    if name == "task":
        filters = value["request"].get("filters", {})
        salary = filters.get("monthlySalaryK", {})
        numbers = [*salary.values(), filters.get("experienceYears", 0)]
        if any(isinstance(number, float) and not math.isfinite(number) for number in numbers):
            raise ValueError("招聘筛选条件需要有限数值")
        if salary.get("min", 0) > salary.get("max", math.inf):
            raise ValueError("招聘筛选的最低月薪不能高于最高月薪")


def job_sources():
    return read_json(CONTRACTS / "job-sources.json")


def city_name(value):
    return value.strip().removesuffix("市")


def search_request(task, *, liepin_candidate=False):
    request = task["request"]
    if liepin_candidate:
        urls = request.get("publicPages", [])
        if len(urls) != 1 or not re.fullmatch(LIEPIN_CANDIDATE_PAGE, urls[0]):
            raise ValueError("猎聘候选仅接受一个官方城市或专题公开页")
        return {"keyword": "", "publicPages": urls, "page": 1, "maxPages": 1, "publicPageLimit": 50}
    if "publicPages" in request:
        public_pages = public_pages_by_source(request["publicPages"])
        # 公开页地址决定页面内容，本地按实际地点核验，避免上游静默丢弃缺地址的卡片。
        return {"keyword": "", "publicPages": sorted(public_pages.values()), "page": 1, "maxPages": 1}
    return {
        "keyword": " ".join(request["keyword"].split()),
        "city": city_name(request["city"]),
        "page": 1,
        "maxPages": 1,
    }


def public_pages_by_source(urls):
    pages = {}
    for url in urls:
        source = next((source for source, pattern in PUBLIC_LIST_PATTERNS.items()
                       if re.fullmatch(pattern, url)), None)
        if source is None:
            raise ValueError("只接受已支持平台的 HTTPS 公开列表地址，不接受查询参数或职位详情链接")
        if source in pages:
            raise ValueError("同一任务每个平台只取一个公开列表")
        pages[source] = url
    return pages


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True)
