from collections import Counter

from . import beisen, greenhouse, moka
from .model import city_name, job_sources, validate
from .report import analyze
from .snapshots import compare_live
from .store import get_result
from .workflow import execute


def source_options():
    return {
        "mcp-jobs": {},
        "tencent": {"tencent_careers": True},
        "baidu": {"baidu_careers": True},
        **{f"beisen-{tenant}": {"beisen_tenant": tenant} for tenant in beisen.EMPLOYERS},
        **{f"greenhouse-{board}": {"greenhouse_board": board} for board in greenhouse.BOARDS},
        **{f"moka-{board}": {"moka_board": board} for board in moka.BOARDS},
    }


async def run_batch(db, db_path, task, selections, *, refresh=False):
    validate("task", task)
    if "keyword" not in task["request"]:
        raise ValueError("多来源执行使用关键词任务")
    options = source_options()
    names = [name for name, _ in selections]
    if not names or len(set(names)) != len(names):
        raise ValueError("选择一个或多个互不重复的来源")
    prepared = []
    for name, keyword in selections:
        if name not in options:
            raise ValueError(f"未知来源 {name}，支持 {'、'.join(options)}")
        selected = {**task, "request": {**task["request"], "keyword": keyword}}
        validate("task", selected)
        prepared.append((name, selected))

    runs = []
    records = {}
    for name, selected in prepared:
        result = await execute(db, db_path, selected, refresh=refresh, wait_for_search=True, **options[name])
        run_id = result["runId"]
        evidence_id = result.get("reusedFrom", run_id)
        calls = dict(db.execute("SELECT kind, COUNT(*) FROM tool_call WHERE run_id = ? GROUP BY kind", (run_id,)))
        runs.append({"source": name, "keyword": selected["request"]["keyword"], "runId": run_id,
                     "evidenceRunId": evidence_id, "mode": result["mode"], "status": result["status"],
                     "searchCalls": calls.get("search", 0), "detailCalls": calls.get("detail", 0),
                     "sources": result["sources"]})
        for record in result["records"]:
            key = (record["source"], record["url"])
            records[key] = {**record, "runId": evidence_id}
    jobs = list(records.values())
    return {"city": city_name(task["request"]["city"]), "runs": runs, "records": jobs, "analysis": analyze(jobs),
            "searchCalls": sum(run["searchCalls"] for run in runs), "detailCalls": sum(run["detailCalls"] for run in runs)}


def compare_batches(db, before, after):
    left = batch_runs(db, before)
    right = batch_runs(db, after)
    if before["city"] != after["city"]:
        raise ValueError("多来源对比需要相同城市")
    sources = []
    totals = Counter()
    requisitions = Counter()
    for source in dict.fromkeys((*left, *right)):
        previous, current = left.get(source), right.get(source)
        comparison = compare_batch_source(db, previous, current)
        sources.append({"source": source, **comparison})
        totals.update(comparison.get("counts", {}))
        for compared in comparison.get("sources", []):
            requisitions.update(compared.get("requisitionFirstSeenCounts", {}))
    result = {"city": after["city"], "comparableRoutes": sum(row["state"] == "compared" for row in sources),
              "counts": dict(totals), "routes": sources}
    if requisitions:
        result["requisitionFirstSeenCounts"] = dict(requisitions)
    return result


def batch_runs(db, batch):
    if not isinstance(batch, dict) or not isinstance(batch.get("city"), str) or not isinstance(batch.get("runs"), list):
        raise ValueError("需要 run-batch 返回的 JSON")
    runs = {}
    for row in batch["runs"]:
        source, run_id = (row.get("source"), row.get("runId")) if isinstance(row, dict) else (None, None)
        if not isinstance(source, str) or source in runs or not isinstance(run_id, str):
            raise ValueError("批次来源或执行标识无效")
        result = get_result(db, run_id)
        if result["mode"] not in {"live", "reuse"}:
            raise ValueError(f"批次执行需有实时证据：{run_id}")
        stored_city, server = db.execute(
            "SELECT json_extract(search_key, '$.city'), json_extract(search_key, '$.registry.server') "
            "FROM discovery_run WHERE id = ?", (run_id,),
        ).fetchone()
        matches_source = (server == job_sources()["server"] if source == "mcp-jobs"
                          else [item["source"] for item in result["sources"]] == [source])
        if not matches_source:
            raise ValueError(f"批次来源与原执行不一致：{source}")
        if batch["city"] != stored_city:
            raise ValueError(f"批次城市与原执行不一致：{run_id}")
        runs[source] = result.get("reusedFrom", run_id)
    return runs


def compare_batch_source(db, previous, current):
    if previous is None:
        return {"state": "no_baseline", "laterRunId": current}
    if current is None:
        return {"state": "not_sampled", "earlierRunId": previous}
    ids = {"earlierRunId": previous, "laterRunId": current}
    if previous == current:
        return {**ids, "state": "same_observation"}
    try:
        comparison = compare_live(db, previous, current)
    except ValueError as error:
        return {**ids, "state": "not_comparable", "reason": str(error)}
    compared = [source for source in comparison["sources"] if source["comparable"]]
    counts = Counter()
    for source in compared:
        counts.update(source["counts"])
    return {**ids, "state": "compared" if compared else "not_comparable", "counts": dict(counts),
            "sources": comparison["sources"]}
