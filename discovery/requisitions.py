import json
import re
from collections import defaultdict


def code_key(source, title):
    if not source.startswith("beisen-"):
        return None
    match = re.search(r"[（(](J[0-9]+)[）)]\s*$", title, re.IGNORECASE)
    return (source, match[1].upper()) if match else None


def summarize(records):
    groups = defaultdict(dict)
    for row in records:
        key = code_key(row["source"], row["title"])
        if key:
            groups[key][row["url"]] = row["title"]
    repeated = [{"source": source, "code": code,
                 "postings": [{"url": url, "title": title} for url, title in sorted(group.items())]}
                for (source, code), group in sorted(groups.items()) if len(group) > 1]
    return {"codedPostings": sum(map(len, groups.values())), "distinctCodes": len(groups), "repeatedCodes": repeated}


def earliest_observations(db, keys, completed):
    sources = sorted({source for source, _ in keys})
    if not sources:
        return {}
    rows = db.execute(
        """SELECT o.source, o.id, o.run_id, o.observed_at, o.normalized_json
           FROM job_observation o JOIN discovery_run r ON r.id = o.run_id
           WHERE r.mode = 'live' AND r.completed_at <= ? AND o.kind = 'search'
             AND o.disposition = 'accepted' AND o.source IN (SELECT value FROM json_each(?))
           ORDER BY o.observed_at, o.id""", (completed, json.dumps(sources)),
    )
    first = {}
    for row in rows:
        record = json.loads(row["normalized_json"])
        key = code_key(row["source"], record["title"])
        if key in keys and key not in first:
            first[key] = {"id": row["id"], "runId": row["run_id"], "url": record["url"]}
        if len(first) == len(keys):
            break
    return first
