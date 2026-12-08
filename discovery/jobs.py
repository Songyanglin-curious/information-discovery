import re
from collections import Counter
from urllib.parse import urlsplit, urlunsplit

from . import baidu, feishu_browser, greenhouse, hotjob, moka
from .beisen import ID_PATTERN as BEISEN_ID
from .filters import rejection as filter_rejection
from .model import city_name
from .store import record_observation

FIELD_NAMES = {
    "zhipin": {"company": "company", "experience": "jobExperience", "education": "jobDegree"},
    "liepin": {"company": "company", "experience": "requireWorkYears", "education": "requireEduLevel"},
    "zhaopin": {"company": "company", "experience": "workingExp", "education": "education"},
    "tencent": {"company": "company", "jd": "Responsibility"},
    "baidu": {"company": "company", "jd": "workContent", "requirements": "serviceCondition",
              "experience": "workYears", "education": "education"},
    "beisen": {"company": "company", "jd": "Duty", "requirements": "Require", "salary": "Salary"},
    "greenhouse": {"company": "company", "jd": "content"},
    "moka": {"company": "company", "jd": "description"},
    "hotjob": {"company": "company", "jd": "workContent", "requirements": "serviceCondition"},
    "feishu-sensetime": {"company": "company", "descriptionPreview": "description"},
}
STOP_STATES = {"403", "429", "access_restricted", "rate_limited", "login_required",
               "session_expired", "security_verification", "captcha", "forbidden"}
FAILURE_STATES = STOP_STATES | {"timeout", "unavailable", "error", "browser_required",
                               "unsupported_filters", "transport_error", "unrecognized_page", "not_found"}
COMPANY_NAME = re.compile(r"^([\w（）()·\-]{2,80}?(?:有限责任公司|股份有限公司|有限公司))")
REJECTION_LABELS = {
    "invalid_record": "无效职位", "missing_city": "缺实际城市", "other_city": "外地",
    "unverified_city": "区县级地点缺少城市证据",
    "filter_mismatch": "不符合招聘条件", "filter_unverified": "招聘条件缺少可核验证据",
}


def text(raw, field):
    value = raw.get(field)
    return value.strip() if isinstance(value, str) else ""


def stop_reason(value):
    if isinstance(value, int):
        value = str(value)
    if not isinstance(value, str):
        return None
    lowered = value.casefold()
    if lowered in STOP_STATES:
        return lowered
    if not lowered:
        return None
    if re.search(r"\b(?:403|429)\b|security verification|captcha|安全验证|登录失效", lowered):
        return lowered
    return None


def adapter_name(source):
    return "beisen" if source["id"].startswith("beisen-") else source.get("adapter", source["id"])


def canonical_url(raw, source):
    try:
        parts = urlsplit(raw)
        if (parts.scheme != "https" or parts.netloc not in source["hosts"]
                or not parts.path.strip("/")):
            return None
        path = parts.path.rstrip("/")
        if source.get("adapter") == "hotjob":
            match = hotjob.resolve_url(raw)
            if match and match[0] == source["id"]:
                return match[1]
            return None
        if source.get("adapter") == "greenhouse":
            if re.fullmatch(rf"/{re.escape(source['board'])}/jobs/[0-9]+", path):
                return urlunsplit(("https", "job-boards.greenhouse.io", path, "", ""))
            return None
        if source.get("adapter") == "moka":
            if path == moka.BOARDS[source["board"]]["path"] and re.fullmatch(rf"/job/{moka.ID_PATTERN}", parts.fragment):
                return urlunsplit(("https", moka.HOST, path, "", parts.fragment))
            return None
        if source["id"] == "tencent":
            if parts.netloc == "careers.tencent.com" and path == "/jobdesc.html" and re.fullmatch(r"postId=[0-9]+", parts.query):
                return urlunsplit(("https", parts.netloc, path, parts.query, ""))
            if parts.netloc == "tencent.wd1.myworkdayjobs.com" and re.fullmatch(r"/Tencent_Careers/job/[^/]+/[^/]+", path):
                return urlunsplit(("https", parts.netloc, path, "", ""))
            return None
        if adapter_name(source) == "beisen":
            if path == "/social/detail" and re.fullmatch(f"jobAdId={BEISEN_ID}", parts.query):
                return urlunsplit(("https", parts.netloc, path, parts.query, ""))
            return None
        if source["id"] == "feishu-sensetime":
            if re.fullmatch(feishu_browser.LINK_PATTERN, path):
                return urlunsplit(("https", parts.netloc, path, "", ""))
            return None
        patterns = {
            "baidu": baidu.DETAIL_PATH,
            "zhipin": r"/job_detail/[\w-]+\.html",
            "liepin": r"/(?:job|a)/[\w-]+\.shtml",
            "zhaopin": r"/jobdetail/[\w-]+\.htm",
        }
        if not re.fullmatch(patterns[source["id"]], path):
            return None
        host = "www.zhipin.com" if source["id"] == "zhipin" else parts.netloc
        return urlunsplit(("https", host, path, "", ""))
    except ValueError:
        return None


def normalize_job(raw, source, city, location_field):
    url = canonical_url(text(raw, "jobDetail"), source)
    title = text(raw, "title")
    if not (url and title):
        return "invalid_record", None, {}
    location = text(raw, location_field)
    if not location:
        return "missing_city", None, {}
    observed_city = location
    adapter = adapter_name(source)
    if adapter == "greenhouse":
        cities = greenhouse.city_names(location)
    elif adapter == "beisen":
        cities = re.split(r"[·、,，/;；]", location)
    elif adapter == "hotjob":
        cities = [place.split("-", 1)[0] for place in re.split(r"[、,，/;；]", location)]
    elif location_field == "address":
        observed_city = re.split(r"[-－—·｜|]", location, maxsplit=1)[0].strip()
        cities = [observed_city]
    else:
        cities = re.split(r"[、,，/;；]", observed_city) if adapter in {"baidu", "tencent", "feishu-sensetime", "moka"} else [observed_city]
    if city not in {city_name(name) for name in cities}:
        if observed_city.endswith(("区", "县", "旗")):
            return "unverified_city", None, {}
        return "other_city", None, {}
    fields = {"title": "title", "url": "jobDetail", "city": location_field, "rawLocation": location_field}
    record = {"source": source["id"], "url": url, "title": title, "city": city, "rawLocation": location}
    for name, origin in {"salary": "salary", **FIELD_NAMES[adapter]}.items():
        if adapter == "moka" and name == "jd" and not text(raw, origin):
            origin = "jobDescription"
        value = text(raw, origin)
        if value and (adapter in {"greenhouse", "moka"} and name == "jd"
                      or adapter == "hotjob" and name in {"jd", "requirements"}):
            value = greenhouse.description(value)
        if value:
            record[name] = value
            fields[name] = origin
    return "accepted", record, fields


def upstream_sources(payload):
    metadata = payload.get("metadata")
    stats = metadata.get("sources") if isinstance(metadata, dict) else None
    if not isinstance(stats, list):
        return {}
    return {item["source"]: item for item in stats if isinstance(item, dict)
            and isinstance(item.get("source"), str)}


def add_snapshot_metadata(summary, upstream):
    for key in ("coverage", "publicPageUrl"):
        if text(upstream, key):
            summary[key] = text(upstream, key)
    scanned = upstream.get("scanned")
    if type(scanned) is int and scanned >= 0:
        summary["scanned"] = scanned
    for key in ("cached", "stale"):
        if isinstance(upstream.get(key), bool):
            summary[key] = upstream[key]
    status = upstream.get("status")
    received = summary["received"]
    all_mismatched = received > 0 and received == summary.get("filterMismatch")
    has_sample = (summary["accepted"] > 0 or all_mismatched) and not summary.get("filterUnverified")
    usable_status = (status == "empty" and summary["status"] == "no_match"
                     or status == "ok" and summary["status"] in {"success", "partial"} and has_sample
                     and upstream.get("count") == received)
    has_interruption = any(upstream.get(key) for key in ("cached", "stale", "partial", "interruption"))
    has_stop = any(stop_reason(upstream.get(key)) for key in ("action", "note"))
    summary["snapshotUsable"] = usable_status and not has_interruption and not has_stop


def process_search(db, run_id, payload, sources, city, filters=None):
    rows = payload.get("jobs")
    has_list = isinstance(rows, list)
    stats = upstream_sources(payload)
    summaries = []
    records = []
    for source in sources:
        source_id = source["id"]
        upstream = stats.get(source_id, {})
        status = text(upstream, "status")
        coverage = text(upstream, "coverage")
        location_field = "address" if coverage == "public_page" else source["cityField"]
        summary = {
            "source": source_id, "received": 0, "accepted": 0, "rejected": 0, "duplicates": 0,
            "locationFilter": location_field, "status": "unknown",
        }
        if status:
            summary["upstreamStatus"] = status
        if not has_list:
            summary["reason"] = "缺少有效的职位列表"
        seen = set()
        rejection_reasons = Counter()
        missing_fields = Counter()
        for raw in (rows if has_list else []):
            if not isinstance(raw, dict) or raw.get("source") != source_id:
                continue
            summary["received"] += 1
            disposition, normalized, fields = normalize_job(raw, source, city, location_field)
            if normalized and filters:
                rejection = filter_rejection(normalized, filters)
                if rejection:
                    disposition, normalized = rejection, None
            if normalized and normalized["url"] in seen:
                disposition = "duplicate"
            job_id, observation_id = record_observation(
                db, run_id, source_id, "search", raw, disposition, normalized,
            )
            if disposition == "duplicate":
                summary["duplicates"] += 1
            elif normalized:
                seen.add(normalized["url"])
                normalized["id"] = job_id
                normalized["fieldSources"] = {
                    key: {"kind": "search", "field": field, "observationId": observation_id}
                    for key, field in fields.items()
                }
                records.append(normalized)
                summary["accepted"] += 1
                missing_fields.update(
                    key for key in FIELD_NAMES[adapter_name(source)] | {"salary": "salary"} if key not in normalized
                )
            else:
                summary["rejected"] += 1
                rejection_reasons[disposition] += 1
        reason = (text(upstream, "action") or text(upstream, "note") or text(upstream, "interruption"))
        evidence = [reason] if reason else []
        if filters:
            summary["filterMismatch"] = rejection_reasons["filter_mismatch"]
            summary["filterUnverified"] = rejection_reasons["filter_unverified"]
        if rejection_reasons:
            evidence.extend(f"{REJECTION_LABELS[key]} {count} 条" for key, count in rejection_reasons.items())
        if missing_fields:
            field_labels = {"company": "公司", "salary": "薪资", "experience": "经验", "education": "学历",
                            "jd": "岗位职责", "requirements": "任职要求", "descriptionPreview": "列表描述片段"}
            evidence.extend(f"搜索缺{field_labels[key]} {count} 条" for key, count in missing_fields.items())
        if upstream.get("stale"):
            evidence.append("上游返回过期缓存")
        if upstream.get("partial"):
            evidence.append("上游返回部分数据")
        if evidence:
            summary["reason"] = "，".join(evidence)
        if status in FAILURE_STATES:
            summary["status"] = "partial" if summary["accepted"] else "failed"
        elif status == "empty" and coverage != "public_page" and has_list and not upstream.get("partial") and not summary["received"] and upstream.get("count") in (None, 0):
            summary["status"] = "no_match"
        elif status == "ok" and has_list and summary["received"]:
            has_unverified_rows = summary["rejected"] > rejection_reasons["filter_mismatch"]
            incomplete = bool(has_unverified_rows or missing_fields or upstream.get("partial") or upstream.get("stale"))
            incomplete |= isinstance(upstream.get("count"), int) and upstream["count"] != summary["received"]
            summary["status"] = "partial" if incomplete or not summary["accepted"] else "success"
        add_snapshot_metadata(summary, upstream)
        summaries.append(summary)
    return summaries, records


def apply_detail(db, run_id, record, payload, raw):
    detail = payload.get("jobDetail")
    metadata = payload.get("metadata")
    metadata = metadata if isinstance(metadata, dict) else {}
    jd = text(detail, "jobDescription") if isinstance(detail, dict) else ""
    title = text(detail, "title") if isinstance(detail, dict) else ""
    terminal = detail_stop(payload)
    updates = {}
    if jd and not raw.get("isError") and not terminal and (not title or title == record["title"]):
        updates["jd"] = (jd, "jobDetail.jobDescription")
        if record["source"] == "liepin" and not record.get("company"):
            company = COMPANY_NAME.match(text(detail, "companyDescription"))
            if company:
                updates["company"] = (company.group(1), "jobDetail.companyDescription")
    status = "success" if updates else "failed"
    reason = terminal or text(metadata, "error") or text(metadata, "status")
    if jd and title and title != record["title"]:
        reason = "详情标题与列表不一致"
    if not updates and not reason:
        reason = "详情未返回可用 JD"
    _, observation = record_observation(
        db, run_id, record["source"], "detail", raw, status,
        normalized={key: value for key, (value, _) in updates.items()}, job_id=record["id"],
    )
    for key, (value, origin) in updates.items():
        record[key] = value
        record["fieldSources"][key] = {"kind": "detail", "field": origin, "observationId": observation}
    outcome = {"url": record["url"], "status": status}
    if reason and not updates:
        outcome["reason"] = reason
    return outcome


def detail_stop(payload):
    metadata = payload.get("metadata")
    for candidate in (payload, metadata):
        if isinstance(candidate, dict):
            for field in ("status", "error", "reason"):
                reason = stop_reason(candidate.get(field))
                if reason:
                    return reason
    return None
