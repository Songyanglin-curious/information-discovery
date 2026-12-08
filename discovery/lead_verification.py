from uuid import uuid4

from . import hotjob, jobs, rate_guard, store
from .model import city_name, encode, validate
from .workflow import build_result, complete


def verify_lead(db, db_path, candidate_url, city, candidate_title):
    matched = hotjob.resolve_url(candidate_url)
    if not matched:
        raise ValueError("请指定已登记的 Hotjob 社招详情链接")
    source_id, url, post_id = matched
    registry = hotjob.registry(source_id)
    source = registry["sources"][0]
    city = city_name(city)
    title = " ".join(candidate_title.split())
    task = {"schemaVersion": 1, "taskId": "verify-hotjob-lead", "domain": "jobs",
            "goal": "核对官网职位线索", "request": {"city": city, "keyword": title}}
    validate("task", task)
    scope = encode({"city": city, "detailUrl": url, "registry": registry})
    run_id = str(uuid4())
    with rate_guard.live_lock(db_path):
        store.begin_run(db, run_id, task, scope, "live")
        try:
            blocked = rate_guard.blocked_sources(db)
            if source_id in blocked:
                raise rate_guard.GuardDenied(blocked[source_id])
            call_id = rate_guard.reserve(db, run_id, "detail", source_id)
        except rate_guard.GuardDenied as error:
            return deliver(db, task, run_id, source, url, "failed", reason=str(error))
        try:
            raw = hotjob.fetch_detail(url, post_id)
        except (OSError, ValueError) as error:
            rate_guard.finish_call(db, call_id, "failed")
            stop = hotjob.response_error(error)
            if stop:
                rate_guard.set_source_state(db, source_id, True, stop, run_id)
            return deliver(db, task, run_id, source, url, "failed", reason=str(error))
        rate_guard.finish_call(db, call_id, "returned")
        stop = jobs.detail_stop(raw) if isinstance(raw, dict) else None
        if stop:
            rate_guard.set_source_state(db, source_id, True, stop, run_id)
            return deliver(db, task, run_id, source, url, "failed", raw=raw, reason=stop)
        return verify_response(db, task, run_id, source, raw, url, post_id, city, title)


def verify_response(db, task, run_id, source, raw, url, post_id, city, expected_title):
    official = raw.get("data") if isinstance(raw, dict) else None
    if not isinstance(official, dict) or jobs.text(official, "postId").casefold() != post_id:
        return deliver(db, task, run_id, source, url, "failed", raw=raw, reason="官网未返回对应职位标识")
    if " ".join(jobs.text(official, "postName").split()) != expected_title:
        return deliver(db, task, run_id, source, url, "failed", raw=raw, reason="官网职位标题与线索不一致")
    payload = {**official, "jobDetail": url, "title": expected_title}
    if source.get("companyFromPortal"):
        payload["company"] = source["companyFromPortal"]
    _, record, fields = jobs.normalize_job(payload, source, city, source["cityField"])
    if record is None:
        return deliver(db, task, run_id, source, url, "failed", raw=raw, reason="官网职位地点未证实请求城市")
    if official.get("canDelivery") is False:
        return deliver(db, task, run_id, source, url, "no_match", raw=raw, reason="官网标记不可投递")
    if official.get("canDelivery") is not True or not (record.get("jd") and record.get("requirements")):
        return deliver(db, task, run_id, source, url, "failed", raw=raw, reason="官网缺少投递状态或完整正文")
    fields.update(title="postName", url="postId")
    provenance = {key: f"data.{origin}" for key, origin in fields.items()}
    if source.get("companyFromPortal"):
        raw = {**raw, "registeredPortal": {"name": source["companyFromPortal"]}}
        provenance["company"] = "registeredPortal.name"
    job_id, observation = store.record_observation(db, run_id, source["id"], "detail", raw,
                                                   "accepted", record)
    record["id"] = job_id
    record["fieldSources"] = {key: {"kind": "detail", "field": origin, "observationId": observation}
                              for key, origin in provenance.items()}
    return deliver(db, task, run_id, source, url, "success", record=record)


def deliver(db, task, run_id, source, url, status, *, raw=None, record=None, reason=None):
    if raw is not None:
        store.record_observation(db, run_id, source["id"], "detail", raw, status)
    detail = {"url": url, "status": "success" if record else "failed"}
    summary = {"source": source["id"], "locationFilter": source["cityField"],
               "coverage": "official_detail", "snapshotUsable": False, "status": status,
               "received": int(record is not None or raw is not None), "accepted": int(record is not None),
               "duplicates": 0, "rejected": int(record is None and raw is not None)}
    if reason:
        detail["reason"] = reason
        summary["reason"] = reason
    return complete(db, build_result(task, run_id, "live", [summary], [record] if record else [], [detail]))
