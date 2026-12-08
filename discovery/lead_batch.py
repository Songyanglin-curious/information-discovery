import asyncio
import re
import time
from collections import Counter

from . import rate_guard
from .batch import run_batch
from .lead_verification import verify_lead
from .search_saved import matching_term
from .source_leads import from_jobradar


BEISEN_TITLE_CODE = re.compile(r"\s*[（(]J[0-9]+[）)]\s*$", re.IGNORECASE)


def verify_candidates(db, db_path, snapshot, city, *, limit, terms=(), search_limit=0):
    if limit < 0 or search_limit < 0:
        raise ValueError("官网核验数量需要非负整数")
    terms = tuple(dict.fromkeys(" ".join(term.split()) for term in terms))
    if any(not term for term in terms):
        raise ValueError("正文核对短语需要非空")
    leads = from_jobradar(db, snapshot, city)
    outcomes = []
    counts = Counter()
    detail_calls = 0
    searches = {}
    for group in leads["sources"]:
        for item in group["leads"]:
            outcome = {"upstreamId": item["upstreamId"], "upstreamSourceId": group["sourceId"],
                       "title": item["title"], "url": item["url"]}
            route = item["verificationRoute"]
            if not route:
                outcome["status"] = "unsupported_source"
            elif route["mode"] == "employer_search":
                outcome.update(verify_with_search(db, db_path, item, route, leads["city"], terms, searches, search_limit))
            elif detail_calls >= limit:
                outcome["status"] = "outside_limit"
            else:
                outcome.update(verify_candidate(db, db_path, item, leads["city"], route["source"], terms))
                detail_calls += outcome.get("detailCalls", 0)
            counts[outcome["status"]] += 1
            outcomes.append(outcome)
    return {"dataAsOf": leads["dataAsOf"], "snapshotStale": leads["snapshotStale"], "city": leads["city"],
            "leadCount": leads["leadCount"], "excluded": leads["excluded"], "detailCalls": detail_calls,
            "searchCalls": sum(batch["searchCalls"] for batch in searches.values()),
            "counts": dict(counts), "outcomes": outcomes}


def verify_with_search(db, db_path, item, route, city, terms, searches, search_limit):
    source_id = route["source"]
    outcome = {"status": "employer_search_available", "searchSource": source_id}
    if not search_limit:
        return outcome
    keyword = BEISEN_TITLE_CODE.sub("", item["title"]).strip()
    scope = source_id, keyword
    if scope not in searches:
        if len(searches) >= search_limit:
            return {**outcome, "status": "outside_search_limit"}
        stopped = rate_guard.blocked_sources(db).get(source_id)
        if stopped:
            return {**outcome, "status": "paused_source", "reason": stopped}
        task = {"schemaVersion": 1, "taskId": "verify-lead-employer-search", "domain": "jobs",
                "goal": "用雇主官网搜索核对指定职位", "request": {"city": city, "keyword": keyword, "detailLimit": 0}}
        searches[scope] = asyncio.run(run_batch(db, db_path, task, [scope]))
    batch = searches[scope]
    route_run = batch["runs"][0]
    outcome.update({"searchKeyword": keyword, "runId": route_run["runId"], "evidenceRunId": route_run["evidenceRunId"],
                    "searchMode": route_run["mode"], "status": "not_observed_in_search"})
    if route_run["status"] in {"failed", "unknown"}:
        return {**outcome, "status": "verification_failed", "searchResult": route_run["sources"]}
    for record in batch["records"]:
        if (record["url"] == route["url"] and " ".join(record["title"].split()) == " ".join(item["title"].split())
                and record.get("jd") and record.get("requirements")):
            return {**outcome, "status": "verified", "officialUrl": record["url"], "evidence": body_evidence(record, terms)}
    return outcome


def body_evidence(record, terms):
    return {term: [field for field in ("jd", "requirements")
                   if matching_term(term, " ".join(record.get(field, "").split()))] for term in terms}


def verify_candidate(db, db_path, item, city, source_id, terms):
    stopped = rate_guard.blocked_sources(db).get(source_id)
    if stopped:
        return {"status": "paused_source", "reason": stopped}
    interval, hourly = rate_guard.LIMITS["detail"]
    now = time.time()
    count, last = db.execute("SELECT COUNT(*), MAX(started_at) FROM tool_call WHERE kind = 'detail' AND started_at > ?",
                             (now - 3600,)).fetchone()
    if hourly is not None and count >= hourly:
        return {"status": "detail_budget_exhausted"}
    if last is not None and (remaining := interval - (now - last)) > 0:
        time.sleep(remaining + 0.02)
    result = verify_lead(db, db_path, item["url"], city, item["title"])
    calls = db.execute("SELECT COUNT(*) FROM tool_call WHERE run_id = ? AND kind = 'detail'", (result["runId"],)).fetchone()[0]
    outcome = {"status": {"success": "verified", "no_match": "unavailable", "failed": "verification_failed"}[result["status"]],
               "runId": result["runId"], "detailCalls": calls}
    if result["details"] and result["details"][0].get("reason"):
        outcome["reason"] = result["details"][0]["reason"]
    if result["records"]:
        record = result["records"][0]
        outcome["officialUrl"] = record["url"]
        outcome["evidence"] = body_evidence(record, terms)
    return outcome
