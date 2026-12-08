import json
from collections import Counter

from .report import analyze
from .snapshots import compare_observations, comparison_counts, first_seen, iso_time, load_observations, same_sample


def summarize_live(db, run_ids):
    if len(run_ids) < 2:
        raise ValueError("需要至少两次实时执行")
    runs = [load_observations(db, run_id) for run_id in run_ids]
    if any(old["completed"] >= new["completed"] for old, new in zip(runs, runs[1:])):
        raise ValueError("请按完成时间顺序提供互不重复的实时执行")
    scopes = runs[0]["scopes"]
    if any(run["scopes"] != scopes for run in runs[1:]):
        raise ValueError("多轮汇总要求每次执行的采样范围相同")
    rounds = list(zip(run_ids, runs))
    # 首次收录用全库实时历史判断，独有数另按本序列计算。
    history = {run_id: first_seen(db, run_id, run_id, run["completed"]) for run_id, run in rounds}
    return {
        "searchCalls": sum(run["calls"] for run in runs),
        "sources": [summarize_source(source, scope, rounds, history) for source, scope in scopes.items()],
    }


def summarize_source(source, scope, rounds, history):
    results = []
    latest = {}
    repeat = 0
    baseline = None
    previous_sample, previous, previous_first = None, {}, {}
    for run_id, run in rounds:
        result = run["sources"][source]
        sample = {
            "runId": run_id, "completedAt": iso_time(run["completed"]), "searchCalls": run["calls"],
            "sourceResult": result,
        }
        results.append(sample)
        if not same_sample(result, result, scope["publicPage"]):
            sample.update(usable=False, exclusion="unusable_snapshot")
            continue
        if baseline and not same_sample(baseline["sourceResult"], result, scope["publicPage"]):
            sample.update(usable=False, exclusion="coverage_changed")
            continue
        baseline = baseline or sample
        rows = run["observations"].get(source, {})
        new_ids = rows.keys() - latest.keys()
        first_recorded = {job_id: row for job_id, row in rows.items()
                          if history[run_id][job_id]["id"] == row["id"]}
        sample.update(usable=True, firstInSeries=len(new_ids), firstRecorded=len(first_recorded),
                      profile=sample_profile(rows.values()))
        if previous_sample is not None:
            previous_sample["firstRecordedFollowUp"] = first_recorded_follow_up(previous_first, run_id, rows)
            observed = compare_observations(previous, rows, history[run_id])
            sample["comparison"] = {
                "previousRunId": previous_sample["runId"], **comparison_counts(observed),
                "changedFieldCounts": dict(Counter(field for item in observed for field in item["changedFields"])),
            }
        repeat += len(rows) - len(new_ids)
        latest.update(rows)
        previous_sample, previous, previous_first = sample, rows, first_recorded
    if previous_sample is not None:
        previous_sample["firstRecordedFollowUp"] = first_recorded_follow_up(previous_first, None, {})
    return {
        "source": source,
        "scope": {key: value for key, value in scope.items() if key != "registry"},
        "usableRuns": sum(sample["usable"] for sample in results),
        "baselineRunId": baseline["runId"] if baseline is not None else None,
        "repeatObservations": repeat,
        "profile": sample_profile(latest.values()),
        "rounds": results,
    }


def first_recorded_follow_up(first_rows, next_run_id, next_rows):
    counts = {"reobserved": 0, "not_observed": 0, "pending": 0}
    jobs = []
    for job_id, row in sorted(first_rows.items()):
        latest = next_rows.get(job_id)
        state = "pending"
        if next_run_id is not None:
            state = "reobserved" if latest is not None else "not_observed"
        record = json.loads(row["normalized_json"])
        job = {
            "id": job_id, "title": record["title"], "url": record["url"], "state": state,
            "firstObservationId": row["id"], "firstSeenAt": iso_time(row["observed_at"]),
        }
        if latest is not None:
            job["nextObservationId"] = latest["id"]
            job["nextObservedAt"] = iso_time(latest["observed_at"])
        counts[state] += 1
        jobs.append(job)
    return {"nextUsableRunId": next_run_id, "counts": counts, "jobs": jobs}


def sample_profile(rows):
    records = []
    tagged_jobs = 0
    tag_counts = Counter()
    for row in rows:
        records.append(json.loads(row["normalized_json"]))
        names = skill_tags(row["source"], json.loads(row["raw_json"]))
        tagged_jobs += bool(names)
        tag_counts.update(sorted(names))
    profile = analyze(records)
    del profile["jdAvailable"]
    return {
        **profile,
        "skillTagJobCount": tagged_jobs,
        "skillTagCounts": dict(tag_counts),
    }


def skill_tags(source, raw):
    if source == "zhipin":
        tags = raw.get("skills")
        names = tags if isinstance(tags, list) else []
    elif source == "zhaopin":
        tags = raw.get("jobSkillTags")
        names = [tag.get("name") for tag in tags if isinstance(tag, dict)] if isinstance(tags, list) else []
    else:
        names = []
    return {name.strip() for name in names if isinstance(name, str) and name.strip()}
