import json
from collections import Counter, defaultdict

from .model import encode
from .requisitions import summarize as summarize_requisitions
from .snapshots import iso_time, load_observations, same_sample


def summarize_coverage(db, run_ids=()):
    if not run_ids:
        run_ids = [row[0] for row in db.execute(
            """SELECT id FROM discovery_run WHERE mode = 'live' AND result_json IS NOT NULL
               ORDER BY completed_at, id""",
        )]
    runs = [(run_id, load_observations(db, run_id)) for run_id in dict.fromkeys(run_ids)]
    groups = defaultdict(list)
    for run_id, run in runs:
        for source, result in run["sources"].items():
            scope = run["scopes"][source]
            key = encode({"source": source, "scope": scope, "coverage": result.get("coverage"),
                          "returnedPage": result.get("publicPageUrl")})
            groups[key].append((run_id, run, source))

    scopes = []
    job_scopes = Counter()
    for batches in groups.values():
        summary, job_ids = summarize_scope(batches)
        scopes.append(summary)
        job_scopes.update(job_ids)
    result = {
        "runCount": len(runs),
        "searchCalls": sum(run["calls"] for _, run in runs),
        "detailCalls": sum(run["detailCalls"] for _, run in runs),
        "usableScopeCount": sum(item["usableRuns"] > 0 for item in scopes),
        "uniqueJobs": len(job_scopes),
        "jobsInMultipleScopes": sum(count > 1 for count in job_scopes.values()),
        "repeatObservations": sum(item["acceptedObservations"] for item in scopes) - len(job_scopes),
        "scopes": scopes,
    }
    coded = {}
    for _, run in sorted(runs, key=lambda entry: entry[1]["completed"]):
        for source, rows in run["observations"].items():
            if source.startswith("beisen-"):
                state = run["sources"][source]
                if same_sample(state, state, run["scopes"][source]["publicPage"]):
                    coded.update((job_id, json.loads(row["normalized_json"])) for job_id, row in rows.items())
    requisitions = summarize_requisitions(coded.values())
    if requisitions["codedPostings"]:
        result["requisitions"] = requisitions
    return result


def summarize_scope(batches):
    _, first, source = batches[0]
    first_result = first["sources"][source]
    scope = first["scopes"][source]
    observed_ids = set()
    metrics = Counter()
    rounds = []
    for run_id, run, _ in batches:
        result = run["sources"][source]
        usable = same_sample(result, result, scope["publicPage"])
        rounds.append({
            "runId": run_id, "completedAt": iso_time(run["completed"]), "usable": usable,
            "sourceResult": result,
        })
        if not usable:
            continue
        observations = run["observations"].get(source, {})
        observed_ids.update(observations)
        metrics["usableRuns"] += 1
        metrics["acceptedObservations"] += len(observations)
        for name in ("received", "rejected", "duplicates"):
            metrics[name] += result[name]
        if "scanned" in result and result["scanned"] >= result["received"]:
            metrics["scanCountRuns"] += 1
            metrics["scannedLinks"] += result["scanned"]
            metrics["linksNotReturned"] += result["scanned"] - result["received"]
    return {
        "source": source, "scope": scope,
        "coverage": first_result.get("coverage"), "returnedPage": first_result.get("publicPageUrl"),
        "runCount": len(batches), "usableRuns": metrics["usableRuns"],
        "received": metrics["received"], "rejected": metrics["rejected"], "duplicates": metrics["duplicates"],
        "acceptedObservations": metrics["acceptedObservations"], "uniqueJobs": len(observed_ids),
        "scanCountRuns": metrics["scanCountRuns"],
        "scannedLinks": metrics["scannedLinks"] if metrics["scanCountRuns"] else None,
        "linksNotReturned": metrics["linksNotReturned"] if metrics["scanCountRuns"] else None,
        "rounds": rounds,
    }, observed_ids
