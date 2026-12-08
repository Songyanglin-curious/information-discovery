import json
from collections import Counter
from datetime import datetime, timezone
from urllib.parse import urlsplit

from .jobs import add_snapshot_metadata, upstream_sources
from .liepin_detail import aware_time, read_date_evidence
from .mcp_jobs import unpack_response
from .model import city_name
from .requisitions import code_key, earliest_observations
from .store import get_result

CONTENT_FIELDS = ("title", "company", "salary", "rawLocation", "experience", "education", "jd", "requirements")
DATE_FIELDS = ("publishedAt", "publishTime", "datePosted", "updatedAt", "updateTime", "refreshTime", "createTime",
               "LastUpdateTime", "PostDate", "ChangeDate", "first_published", "updated_at", "publishDate", "updateDate")


def compare_live(db, earlier_id, later_id, *, liepin_details=()):
    earlier, later = [load_observations(db, run_id) for run_id in (earlier_id, later_id)]
    common = {source for source, scope in earlier["scopes"].items()
              if scope == later["scopes"].get(source)}
    if not common or earlier["completed"] >= later["completed"]:
        raise ValueError("需要按时间顺序提供两次至少共享一个采样范围的实时执行")

    first = first_seen(db, earlier_id, later_id, later["completed"])
    results = {
        "earlierRunId": earlier_id,
        "laterRunId": later_id,
        "earlierSearchCalls": earlier["calls"],
        "laterSearchCalls": later["calls"],
        "sources": [],
    }
    for source, right in later["sources"].items():
        left = earlier["sources"].get(source, {})
        comparable = source in common and same_sample(left, right, later["scopes"][source]["publicPage"])
        old = earlier["observations"].get(source, {})
        new = later["observations"].get(source, {})
        observed = compare_observations(old, new, first) if comparable else []
        item = {
            "source": source, "comparable": comparable, "earlier": left, "later": right,
            **comparison_counts(observed), "observations": observed,
        }
        code_counts = compare_requisitions(db, source, observed, later["completed"])
        if code_counts:
            item["requisitionFirstSeenCounts"] = code_counts
        results["sources"].append(item)
    if liepin_details:
        attach_liepin_dates(db, results["sources"], later["completed"], liepin_details)
    return results


def compare_requisitions(db, source, observed, completed):
    postings = [(job, code_key(source, job["title"])) for job in observed if job["state"] == "first_seen"]
    history = earliest_observations(db, {key for _, key in postings if key}, completed)
    counts = Counter()
    for job, key in postings:
        if key not in history:
            continue
        first = history[key]
        state = "first_recorded_code" if first["id"] == job["later"]["observationId"] else "known_code"
        job["requisition"] = {"code": key[1], "state": state, "firstObservationId": first["id"],
                              "firstRunId": first["runId"], "firstUrl": first["url"]}
        counts[state] += 1
    return dict(counts)


def attach_liepin_dates(db, sources, completed, details):
    jobs = {
        job["url"]: job for source in sources if source["source"] == "liepin"
        for job in source["observations"]
    }
    for url, captured_at, path in details:
        job = jobs.get(url)
        if job is None:
            raise ValueError(f"详情职位需出现在本次可比快照：{url}")
        if "liepinDetailDateEvidence" in job:
            raise ValueError(f"每个职位只接受一份详情证据：{url}")
        proof = read_date_evidence(url, job["title"], captured_at, path)
        posted = aware_time(proof["fields"].get("JobPosting.datePosted"))
        proof["publicationStatus"] = "unverified"
        if posted is not None:
            prior = earliest_listing_before(db, job, completed, posted.timestamp())
            if prior is not None:
                proof["publicationStatus"] = "observed_before_page_date"
                proof["priorSearchObservation"] = {
                    "observationId": prior["id"], "runId": prior["run_id"],
                    "observedAt": iso_time(prior["observed_at"]), "disposition": prior["disposition"],
                }
        job["liepinDetailDateEvidence"] = proof


def earliest_listing_before(db, job, completed, posted_at):
    # 被拒收的列表行没有职位 ID，按来源、原链接和标题找回历史证据。
    return db.execute(
        """SELECT o.id, o.run_id, o.observed_at, o.disposition
           FROM job_observation o JOIN discovery_run r ON r.id = o.run_id
           WHERE o.source = 'liepin' AND o.kind = 'search' AND r.mode = 'live'
             AND r.completed_at <= ? AND o.observed_at < ?
             AND (o.job_id = ? OR (json_extract(o.raw_json, '$.jobDetail') = ?
                                 AND trim(json_extract(o.raw_json, '$.title')) = ?))
           ORDER BY o.observed_at, o.id LIMIT 1""",
        (completed, posted_at, job["id"], job["url"], job["title"]),
    ).fetchone()


def compare_observations(earlier, later, first):
    return [compare_job(earlier.get(job_id), later.get(job_id), first.get(job_id))
            for job_id in sorted(earlier.keys() | later.keys())]


def comparison_counts(observed):
    return {
        "counts": dict(Counter(item["state"] for item in observed)),
        "locationDetailOnlyCount": sum(item["locationDetailOnly"] for item in observed),
        "dateHintChangeCounts": dict(Counter(field for item in observed for field in item["changedDateHints"])),
    }


def same_sample(earlier, later, public_page):
    if not (earlier.get("snapshotUsable") and later.get("snapshotUsable")):
        return False
    if public_page:
        return all(source.get("coverage") == "public_page" and source.get("publicPageUrl") == public_page
                   for source in (earlier, later))
    return (earlier.get("coverage") == later.get("coverage")
            and earlier.get("publicPageUrl") == later.get("publicPageUrl"))


def load_observations(db, run_id):
    result = get_result(db, run_id)
    if result["mode"] != "live":
        raise ValueError("快照比较需要两次真实执行，复用和回放不计为新观测")
    run = db.execute("SELECT search_key, completed_at, search_json FROM discovery_run WHERE id = ?", (run_id,)).fetchone()
    if run["search_json"] and any("snapshotUsable" not in source for source in result["sources"]):
        raw = json.loads(run["search_json"])
        by_source = upstream_sources(unpack_response(raw)) if not raw.get("isError") else {}
        for summary in result["sources"]:
            if "snapshotUsable" not in summary:
                add_snapshot_metadata(summary, by_source.get(summary["source"], {}))
    rows = db.execute(
        """SELECT id, job_id, source, observed_at, raw_json, normalized_json
           FROM job_observation WHERE run_id = ? AND kind = 'search' AND disposition = 'accepted'""",
        (run_id,),
    )
    observations = {}
    for row in rows:
        observations.setdefault(row["source"], {})[row["job_id"]] = row
    calls = dict(db.execute("SELECT kind, COUNT(*) FROM tool_call WHERE run_id = ? GROUP BY kind", (run_id,)))
    return {
        "scopes": source_scopes(run["search_key"]), "completed": run["completed_at"],
        "calls": calls.get("search", 0), "detailCalls": calls.get("detail", 0),
        "sources": {source["source"]: source for source in result["sources"]},
        "observations": observations,
    }


def source_scopes(search_key):
    request = json.loads(search_key)
    aliases = {"m.liepin.com": "www.liepin.com"}
    pages = {}
    for page in request.pop("publicPages", []):
        host = urlsplit(page).netloc
        pages[aliases.get(host, host)] = page
    registry = request.pop("registry")
    sources = registry.pop("sources")
    return {source["id"]: {
        # 历史记录按执行时的来源登记解释，避免当前发送规则影响旧快照。
        **request, "publicPage": next((pages[host] for host in source["hosts"] if host in pages), None),
        "registry": {**registry, "source": source},
    } for source in sources}


def first_seen(db, earlier_id, later_id, completed):
    rows = db.execute(
        """SELECT o.job_id, o.id, o.observed_at
           FROM job_observation o
           WHERE o.id IN (
               SELECT MIN(history.id)
               FROM job_observation history JOIN discovery_run r ON r.id = history.run_id
               WHERE r.mode = 'live' AND r.completed_at <= ?
                 AND history.kind = 'search' AND history.disposition = 'accepted'
                 AND history.job_id IN (
                     SELECT job_id FROM job_observation
                     WHERE run_id IN (?, ?) AND kind = 'search' AND disposition = 'accepted'
                 )
               GROUP BY history.job_id
           )""",
        (completed, earlier_id, later_id),
    )
    return {row["job_id"]: row for row in rows}


def compare_job(earlier, later, first):
    observation = later if later is not None else earlier
    last_record = json.loads(observation["normalized_json"])
    changed = []
    location_detail_only = False
    if later is None:
        state = "not_observed"
    elif earlier is None:
        state = "first_seen" if first["id"] == later["id"] else "previously_seen"
    else:
        old = json.loads(earlier["normalized_json"])
        changed = [key for key in CONTENT_FIELDS if key in old and key in last_record and old[key] != last_record[key]]
        state = "changed" if changed else "still_observed"
        location_detail_only = changed == ["rawLocation"] and has_location_detail_change(old, last_record)
    earlier_evidence = evidence(earlier)
    later_evidence = evidence(later)
    changed_date_hints = []
    if earlier_evidence and later_evidence:
        before = earlier_evidence["sourceDateHints"]
        after = later_evidence["sourceDateHints"]
        changed_date_hints = [key for key in DATE_FIELDS if key in before and key in after and before[key] != after[key]]
    return {
        "id": observation["job_id"], "url": last_record["url"], "title": last_record["title"],
        "state": state, "changedFields": changed, "changedDateHints": changed_date_hints,
        "locationDetailOnly": location_detail_only,
        "firstSeenAt": iso_time(first["observed_at"]) if first is not None else None,
        "earlier": earlier_evidence, "later": later_evidence,
    }


def has_location_detail_change(earlier, later):
    city = earlier["city"]
    if city != later["city"]:
        return False
    earlier_city_only = city_name(earlier["rawLocation"]) == city
    later_city_only = city_name(later["rawLocation"]) == city
    return earlier_city_only != later_city_only


def iso_time(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


def evidence(row):
    if row is None:
        return None
    raw = json.loads(row["raw_json"])
    return {
        "observationId": row["id"], "observedAt": iso_time(row["observed_at"]),
        "publishedAt": None, "updatedAt": None,
        "sourceDateHints": {key: raw[key] for key in DATE_FIELDS if raw.get(key)},
    }
