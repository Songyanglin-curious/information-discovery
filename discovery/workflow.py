import asyncio
import time
from contextlib import asynccontextmanager
from uuid import uuid4

from . import baidu, beisen, feishu_browser, greenhouse, jobs, moka, rate_guard, store, tencent
from .filters import normalize_filters
from .mcp_jobs import connect, prepare_liepin_candidate
from .model import city_name, encode, job_sources, public_pages_by_source, search_request, validate
from .report import analyze


@asynccontextmanager
async def replay_connection(fixture, search_args, search_tool):
    if fixture.get("searchArguments") != search_args:
        raise ValueError("回放样本的搜索参数与任务不一致")
    yield ReplayTools(fixture, search_tool)


class ReplayTools:
    def __init__(self, fixture, search_tool):
        self.fixture = fixture
        self.search_tool = search_tool

    def validate(self, name, arguments):
        pass

    async def call(self, name, arguments):
        if name == self.search_tool:
            payload = self.fixture["search"]
        else:
            payload = self.fixture.get("details", {}).get(arguments["url"])
            if payload is None:
                payload = {"metadata": {"status": "fixture_missing"}}
        return payload, payload


def overall(sources, details):
    states = {item["status"] for item in sources}
    if states == {"no_match"}:
        return "no_match"
    if states <= {"success", "no_match"} and all(item["status"] == "success" for item in details):
        return "success"
    if states & {"success", "partial", "no_match"}:
        return "partial"
    return "failed" if "failed" in states else "unknown"


def unavailable(sources, reason):
    return [
        {"source": src["id"], "locationFilter": src["cityField"], "status": "failed",
         "received": 0, "accepted": 0, "rejected": 0, "duplicates": 0, "reason": reason}
        for src in sources
    ]


async def execute(db, db_path, task, fixture=None, connection=connect, *, refresh=False, liepin_candidate=None,
                  tencent_careers=False, dreame_careers=False, greenhouse_board=None, source_page=None,
                  beisen_tenant=None, wait_for_search=False, feishu_capture=None, baidu_careers=False,
                  moka_board=None):
    validate("task", task)
    request = search_request(task, liepin_candidate=liepin_candidate is not None)
    if dreame_careers and beisen_tenant is not None:
        raise ValueError("一次只选择一个北森雇主")
    tenant = "dreame" if dreame_careers else beisen_tenant
    if source_page is not None:
        if (tenant is None and moka_board is None) or type(source_page) is not int or source_page < 1:
            raise ValueError("北森和 Moka 招聘入口接受正整数 --source-page")
        request["page"] = source_page
    registry = job_sources()
    city = city_name(task["request"]["city"])
    employer_count = sum((tencent_careers, tenant is not None, greenhouse_board is not None, baidu_careers,
                          moka_board is not None))
    if feishu_capture is not None:
        if employer_count or liepin_candidate or fixture is not None or refresh or "publicPages" in request:
            raise ValueError("商汤浏览器采样需要独立的关键词任务")
        registry = feishu_browser.REGISTRY
        fixture = feishu_browser.to_fixture(feishu_capture, request)
    elif employer_count:
        if liepin_candidate is not None or "publicPages" in request or employer_count > 1:
            raise ValueError("企业官网入口每次使用一个来源和关键词任务")
        if greenhouse_board is not None:
            registry, connection = greenhouse.registry(greenhouse_board), greenhouse.connect
        elif baidu_careers:
            registry, connection = baidu.REGISTRY, baidu.connect
        elif moka_board is not None:
            registry, connection = moka.registry(moka_board), moka.connect
        elif tenant is not None:
            registry, connection = beisen.registry(tenant), beisen.connect
            area = beisen.EMPLOYERS[tenant]["areas"].get(city)
            if area:
                request["areaCode"] = area
        else:
            registry, connection = tencent.REGISTRY, tencent.connect
    elif liepin_candidate is not None:
        if fixture is not None:
            raise ValueError("猎聘候选仅用于实时执行")
        registry, connection = prepare_liepin_candidate(registry, liepin_candidate, db_path)
        registry["sources"] = [source for source in registry["sources"] if source["id"] == "liepin"]
    elif "publicPages" in request:
        pages = public_pages_by_source(request["publicPages"])
        registry["sources"] = [source for source in registry["sources"] if source["id"] in pages]
    run_id = str(uuid4())
    filters = normalize_filters(task["request"].get("filters", {}))
    scope = {**request, "city": city, "keyword": request["keyword"].casefold(), "registry": registry}
    if filters:
        scope["filters"] = filters
    key = encode(scope)
    if fixture is not None:
        store.begin_run(db, run_id, task, key, "replay")
        replay = replay_connection(fixture, request, registry["searchTool"])
        return await collect(db, task, run_id, registry, request, replay, False, filters)

    try:
        with rate_guard.live_lock(db_path):
            prior = None if refresh else store.reusable_run(db, key, time.time())
            if prior:
                result = {**prior, "taskId": task["taskId"], "runId": run_id, "mode": "reuse",
                          "reusedFrom": prior["runId"]}
                store.begin_run(db, run_id, task, key, "reuse")
                return complete(db, result)
            store.begin_run(db, run_id, task, key, "live")
            blocked = rate_guard.blocked_sources(db)
            blocked_in_scope = blocked.keys() & {source["id"] for source in registry["sources"]}
            if blocked_in_scope:
                raise rate_guard.GuardDenied("当前范围内存在暂停来源：" + "、".join(sorted(blocked_in_scope)))
            if wait_for_search:
                await wait_for_search_turn(db)
            return await collect(db, task, run_id, registry, request, connection(registry), True, filters)
    except rate_guard.GuardDenied as error:
        if not db.execute("SELECT id FROM discovery_run WHERE id = ?", (run_id,)).fetchone():
            store.begin_run(db, run_id, task, key, "live")
        return save_failure(db, task, run_id, registry, "live", str(error))


async def wait_for_search_turn(db):
    last = db.execute("SELECT MAX(started_at) FROM tool_call WHERE kind = 'search'").fetchone()[0]
    if last is not None:
        remaining = last + rate_guard.LIMITS["search"][0] - time.time()
        if remaining > 0:
            await asyncio.sleep(remaining + 0.02)


def complete(db, result):
    validate("result", result)
    store.finish_run(db, result)
    return result


def build_result(task, run_id, mode, sources, records, details):
    return {
        "schemaVersion": 1, "taskId": task["taskId"], "runId": run_id, "domain": task["domain"],
        "mode": mode, "status": overall(sources, details), "sources": sources, "records": records,
        "details": details, "analysis": analyze(records),
    }


def save_failure(db, task, run_id, registry, mode, reason):
    return complete(db, build_result(task, run_id, mode, unavailable(registry["sources"], reason), [], []))


def exception_message(error):
    if isinstance(error, BaseExceptionGroup):
        return "；".join(exception_message(item) for item in error.exceptions)
    return f"{type(error).__name__}: {error}"


def latch_sources(db, run_id, sources, payload, raw, live):
    blocked = {}
    metadata = payload.get("metadata")
    summaries = metadata.get("sources") if isinstance(metadata, dict) else None
    summaries = summaries if isinstance(summaries, list) else []
    global_stop = jobs.detail_stop(payload) if not summaries else None
    if not summaries and raw.get("isError"):
        for item in raw.get("content", []):
            if isinstance(item, dict):
                global_stop = global_stop or jobs.stop_reason(item.get("text"))
    for entry in sources:
        source = entry["id"]
        reason = global_stop
        for summary in summaries:
            if isinstance(summary, dict) and summary.get("source") == source:
                for key in ("status", "interruption", "action", "note"):
                    reason = reason or jobs.stop_reason(summary.get(key))
        if reason:
            blocked[source] = reason
            if live:
                rate_guard.set_source_state(db, source, True, reason, run_id)
    return blocked


async def invoke(db, run_id, client, kind, tool, args, live, source=None):
    client.validate(tool, args)
    call_id = rate_guard.reserve(db, run_id, kind, source) if live else None
    try:
        payload, raw = await client.call(tool, args)
    except Exception as error:
        message = exception_message(error)
        payload, raw = {"metadata": {"error": message}}, {"transportError": message}
    if call_id is not None:
        rate_guard.finish_call(db, call_id, "failed" if raw.get("isError") or "transportError" in raw else "returned")
    return payload, raw


async def collect(db, task, run_id, registry, request, connection, live, filters):
    mode = "live" if live else "replay"
    sources = registry["sources"]
    details = []
    summaries = records = None
    try:
        async with connection as client:
            payload, raw = await invoke(db, run_id, client, "search", registry["searchTool"], request, live)
            store.save_search(db, run_id, raw)
            blocked = latch_sources(db, run_id, sources, payload, raw, live)
            summaries, records = jobs.process_search(
                db, run_id, payload, sources, city_name(task["request"]["city"]), filters,
            )
            if raw.get("isError") or raw.get("transportError"):
                metadata = payload.get("metadata")
                error = payload.get("error") or (metadata.get("error") if isinstance(metadata, dict) else None)
                for item in summaries:
                    item["snapshotUsable"] = False
                    if item["status"] == "unknown":
                        item["status"] = "failed"
                        item["reason"] = str(error or "MCP 报告工具错误")
            for item in summaries:
                if item["source"] in blocked:
                    item["status"] = "partial" if item["accepted"] else "failed"
                    item["reason"] = blocked[item["source"]]
                    item["snapshotUsable"] = False
            if "detailTool" in registry:
                details = await collect_details(db, task, run_id, registry, client, records, blocked, live)
    except Exception as error:
        message = exception_message(error)
        if summaries is None or records is None:
            return save_failure(db, task, run_id, registry, mode, message)
        if records:
            details.append({"url": records[0]["url"], "status": "failed", "reason": message})
    return complete(db, build_result(task, run_id, mode, summaries, records, details))


async def collect_details(db, task, run_id, registry, client, records, blocked, live):
    limit = task["request"].get("detailLimit", 1)
    candidates = sorted(
        records, key=lambda item: (item["source"] == "zhaopin", bool(item.get("company"))),
    )[:limit]
    outcomes = []
    for record in candidates:
        source = record["source"]
        args = {"url": record["url"]}
        if source in blocked:
            outcomes.append({**args, "status": "failed", "reason": "来源已暂停"})
            continue
        if live:
            previous = db.execute(
                "SELECT MAX(started_at) FROM tool_call WHERE run_id = ? AND kind = 'detail'", (run_id,),
            ).fetchone()[0]
            if previous is not None:
                remaining = rate_guard.LIMITS["detail"][0] - (time.time() - previous)
                if 0 < remaining <= rate_guard.LIMITS["detail"][0]:
                    await asyncio.sleep(remaining)
        try:
            payload, raw = await invoke(db, run_id, client, "detail", registry["detailTool"], args, live, source)
        except rate_guard.GuardDenied as error:
            outcomes.append({**args, "status": "failed", "reason": str(error)})
            continue
        reason = jobs.detail_stop(payload)
        if reason:
            blocked[source] = reason
            if live:
                rate_guard.set_source_state(db, source, True, reason, run_id)
        outcomes.append(jobs.apply_detail(db, run_id, record, payload, raw))
    return outcomes
