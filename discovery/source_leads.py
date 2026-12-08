import json
import re
from collections import Counter, defaultdict
from urllib.parse import urlsplit

from . import beisen, hotjob, jobs
from .model import city_name
from .snapshots import iso_time


FEISHU_DETAIL = re.compile(r"/(?:index|exp)/position/([0-9]+)/detail/?")


def opening_key(url):
    if not isinstance(url, str):
        return None
    try:
        parts = urlsplit(url)
        host = parts.hostname
        if parts.scheme != "https" or not host or parts.username or parts.password or not parts.path.strip("/"):
            return None
    except ValueError:
        return None
    if host.endswith(".jobs.feishu.cn") and (match := FEISHU_DETAIL.fullmatch(parts.path)):
        return host, match[1]
    if (match := hotjob.resolve_url(url)):
        return match[1]
    return url


def verification_route(url):
    if match := hotjob.resolve_url(url):
        return {"mode": "official_detail", "source": match[0], "url": match[1]}
    parts = urlsplit(url)
    if parts.netloc.endswith(".zhiye.com"):
        tenant = parts.netloc.removesuffix(".zhiye.com")
        if tenant in beisen.EMPLOYERS:
            source = beisen.registry(tenant)["sources"][0]
            if canonical := jobs.canonical_url(url, source):
                return {"mode": "employer_search", "source": source["id"], "url": canonical}
    return None


def from_jobradar(db, snapshot, city, *, events=()):
    requested_city = city_name(city)
    if (not requested_city or not isinstance(snapshot, dict) or not isinstance(snapshot.get("results"), list)
            or not isinstance(snapshot.get("data_as_of"), str)):
        raise ValueError("需要带 data_as_of 和 results 的 jobradar 搜索 JSON 及核对城市")
    known = defaultdict(list)
    for (url,) in db.execute("SELECT DISTINCT url FROM job_record"):
        if key := opening_key(url):
            known[key].append(url)
    counts = Counter()
    sources = {}
    seen = set()
    eligible = {}
    for row in snapshot["results"]:
        if not isinstance(row, dict) or row.get("source_kind") != "official" or row.get("record_kind") != "position":
            counts["notOfficialPositions"] += 1
            continue
        recent = row.get("availability") == "observed_recently"
        if not recent and not events:
            counts["outsideRecentObservation"] += 1
            continue
        cities = row.get("cities")
        if not isinstance(cities, list) or requested_city not in {city_name(item) for item in cities if isinstance(item, str)}:
            counts["outsideCity"] += 1
            continue
        key = opening_key(row.get("url"))
        if not key or not all(isinstance(row.get(field), str) and row[field].strip()
                              for field in ("id", "source_id", "company", "title")):
            counts["invalidRecord"] += 1
            continue
        candidate = {"upstreamId": row["id"], "company": row["company"], "title": row["title"],
                     "url": row["url"], "cities": cities, "sourceReportedPublishedAt": row.get("publish_at"),
                     "snapshotFirstSeenAt": row.get("first_seen"), "snapshotLastSeenAt": row.get("last_seen"),
                     "officialVerified": False, "verificationRoute": verification_route(row["url"])}
        if events:
            eligible[(row["source_id"], row["id"], key)] = candidate
        if not recent:
            counts["outsideRecentObservation"] += 1
            continue
        if key in known:
            counts["alreadyInLocalEvidence"] += 1
            continue
        if key in seen:
            counts["duplicateLinks"] += 1
            continue
        seen.add(key)
        source = sources.setdefault(row["source_id"], {"sourceId": row["source_id"], "leads": []})
        source["leads"].append(candidate)
    ranked = sorted(sources.values(), key=lambda group: (-len(group["leads"]), group["sourceId"]))
    result = {"input": "jobradar", "dataAsOf": snapshot["data_as_of"], "snapshotStale": snapshot.get("snapshot_stale"),
              "city": requested_city, "inputRows": len(snapshot["results"]), "leadCount": len(seen),
              "excluded": dict(counts), "sources": ranked}
    if events:
        inputs, pending = review_events(db, events, snapshot["data_as_of"], eligible, known, requested_city)
        result.update({"eventInputs": inputs, "eventsForReview": pending})
    return result


def review_events(db, batches, data_as_of, eligible, known, city):
    inputs = []
    review = []
    seen = set()
    local_evidence = {}
    latest_details = {}
    for batch in batches:
        if (not isinstance(batch, dict) or batch.get("data_as_of") != data_as_of
                or not isinstance(batch.get("since"), str) or not isinstance(batch.get("results"), list)):
            raise ValueError("jobradar 变化 JSON 需要与岗位查询来自同一快照，并包含 since 和 results")
        inputs.append({"since": batch["since"], "companyMatch": batch.get("company_match"),
                       "inputRows": len(batch["results"]), "reportedTotal": batch.get("total"),
                       "truncated": batch.get("truncated")})
        for event in batch["results"]:
            if not isinstance(event, dict) or not all(isinstance(event.get(field), str)
                                                     for field in ("source_id", "job_id", "type", "ts")):
                continue
            if event["type"] not in {"open", "reopen", "change", "close"}:
                continue
            key = opening_key(event.get("url"))
            identity = (event["source_id"], event["job_id"], key)
            record = eligible.get(identity)
            signature = (*identity, event["type"], event["ts"])
            if record is None or signature in seen:
                continue
            seen.add(signature)
            if key not in local_evidence:
                local_evidence[key] = first_local_live_observation(db, known.get(key, ()))
            route = record.get("verificationRoute")
            if route and route["mode"] == "official_detail" and key not in latest_details:
                latest_details[key] = latest_local_detail(db, route["url"], city)
            listing = {field: value for field, value in record.items() if field != "officialVerified"}
            review.append({**listing, "sourceId": event["source_id"], "snapshotEvent": event["type"],
                           "snapshotEventAt": event["ts"], "snapshotEventDiff": event.get("diff"),
                           "alreadyInLocalEvidence": key in known,
                           "firstLocalLiveObservation": local_evidence[key], "latestLocalDetail": latest_details.get(key)})
    return inputs, sorted(review, key=lambda item: item["snapshotEventAt"], reverse=True)


def latest_local_detail(db, url, city):
    row = db.execute(
        """SELECT id, completed_at, result_json FROM discovery_run
           WHERE mode = 'live' AND completed_at IS NOT NULL AND result_json IS NOT NULL
             AND json_extract(search_key, '$.detailUrl') = ? AND json_extract(search_key, '$.city') = ?
           ORDER BY completed_at DESC, rowid DESC LIMIT 1""", (url, city),
    ).fetchone()
    if row is None:
        return None
    result = json.loads(row["result_json"])
    reason = result["details"][0].get("reason") if result["details"] else None
    return {"runId": row["id"], "completedAt": iso_time(row["completed_at"]),
            "availability": {"success": "available_at_check", "no_match": "unavailable_at_check"}.get(result["status"], "unknown"),
            "reason": reason}


def first_local_live_observation(db, urls):
    if not urls:
        return None
    placeholders = ",".join("?" for _ in urls)
    row = db.execute(
        f"""SELECT o.id, o.run_id, o.observed_at, o.source, o.kind, o.raw_json
            FROM job_observation o JOIN job_record j ON j.id = o.job_id
            JOIN discovery_run r ON r.id = o.run_id
            WHERE j.url IN ({placeholders}) AND r.mode = 'live' AND r.completed_at IS NOT NULL
              AND o.kind IN ('search', 'detail') AND o.disposition = 'accepted'
            ORDER BY o.observed_at, o.id LIMIT 1""", urls,
    ).fetchone()
    if row is None:
        return None
    evidence = {"runId": row["run_id"], "observationId": row["id"], "observedAt": iso_time(row["observed_at"]),
                "kind": row["kind"]}
    if row["source"].startswith("beisen-"):
        raw = json.loads(row["raw_json"])
        evidence["sourceDates"] = {field: raw[field] for field in ("PostDate", "ChangeDate") if raw.get(field)}
    elif row["source"] in hotjob.PORTALS:
        raw = json.loads(row["raw_json"])["data"]
        evidence["sourceDates"] = {field: raw[field] for field in ("publishDate", "publishFirstDate", "endDate") if raw.get(field)}
    return evidence
