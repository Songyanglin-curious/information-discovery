import json
from itertools import product
from time import monotonic, sleep, time
from uuid import uuid4

from . import acquire
from .contracts import AccessError, AcquisitionError, AuthRequired, ContractError, rate_scope
from .registry import select


def expand_item(item):
    parameters = item.get("parameters", {})
    dimensions = item.get("vary", {})
    if (not isinstance(dimensions, dict)
            or any(not isinstance(values, list) or not values for values in dimensions.values())
            or parameters.keys() & dimensions.keys()):
        raise ContractError("批次 vary 需要非空候选数组，且不能覆盖固定参数")
    for values in product(*dimensions.values()):
        yield (item["platform"], item["operation"],
               json.dumps({**parameters, **dict(zip(dimensions, values, strict=True))}, sort_keys=True))


def create(store, manifest):
    if not isinstance(manifest, dict) or not isinstance(manifest.get("items"), list):
        raise ContractError("批次清单需要 items 数组")
    identifier = uuid4().hex
    rows = []
    for item in manifest["items"]:
        if (not isinstance(item, dict)
                or not all(isinstance(item.get(key), str) and item[key]
                           for key in ("platform", "operation"))
                or not isinstance(item.get("parameters", {}), dict)):
            raise ContractError("批次任务需要 platform、operation 和参数对象")
        rows.extend(expand_item(item))
    if not rows:
        raise ContractError("批次至少需要一项请求")
    if len(set(rows)) != len(rows):
        raise ContractError("批次包含重复请求")
    with store.db:
        store.db.execute("INSERT INTO batch VALUES (?, ?)", (identifier, time()))
        store.db.executemany("INSERT INTO batch_item VALUES (?, ?, ?, ?, ?, 'pending', NULL, NULL)",
                             [(identifier, ordinal, *row) for ordinal, row in enumerate(rows, 1)])
    return show(store, identifier)


def show(store, identifier):
    if store.db.execute("SELECT 1 FROM batch WHERE id=?", (identifier,)).fetchone() is None:
        raise ContractError("批次不存在")
    rows = store.db.execute(
        "SELECT i.ordinal, i.platform, i.operation, i.parameters, CASE "
        "WHEN i.status='running' AND coalesce(c.until,0)<=? THEN 'interrupted' ELSE i.status END, "
        "i.evidence_id, i.reason FROM batch_item i LEFT JOIN batch_claim c "
        "ON i.batch_id=c.batch_id AND i.ordinal=c.ordinal WHERE i.batch_id=? ORDER BY i.ordinal",
        (time(), identifier),
    )
    items = [
            {"ordinal": ordinal, "platform": platform, "operation": operation,
             "parameters": json.loads(params), "status": status,
             "evidence_id": evidence, "reason": reason}
            for ordinal, platform, operation, params, status, evidence, reason in rows
    ]
    counts = {state: 0 for state in ("pending", "running", "interrupted", "ok", "failed", "skipped")}
    for item in items:
        counts[item["status"]] += 1
    return {"id": identifier, "summary": {"total": len(items), **counts}, "items": items}


def set_status(store, key, current, target, reason=None):
    with store.db:
        result = store.db.execute(
            "UPDATE batch_item SET status=?, reason=? WHERE batch_id=? AND ordinal=? AND status=?",
            (target, reason, *key, current),
        )
    return result.rowcount == 1


def claim(store, key):
    token = uuid4().hex
    with store.db:
        updated = store.db.execute(
            "UPDATE batch_item SET status='running',reason=NULL WHERE batch_id=? AND ordinal=? AND status='pending'",
            key,
        )
        if updated.rowcount != 1:
            return None
        store.db.execute("INSERT INTO batch_claim VALUES (?, ?, ?, ?)", (*key, token, time() + 180))
    return (*key, token)


def finish_claim(store, attempt, status, reason):
    with store.db:
        store.db.execute(
            "UPDATE batch_item SET status=?,reason=? WHERE batch_id=? AND ordinal=? AND EXISTS "
            "(SELECT 1 FROM batch_claim WHERE batch_id=? AND ordinal=? AND token=?)",
            (status, reason, *attempt[:2], *attempt),
        )
        store.db.execute("DELETE FROM batch_claim WHERE batch_id=? AND ordinal=? AND token=?", attempt)


def resolve(store, identifier, ordinal, retry):
    with store.db:
        store.db.execute("BEGIN IMMEDIATE")
        changed = store.db.execute(
            "UPDATE batch_item SET status=?,reason=? WHERE batch_id=? AND ordinal=? AND status='running' "
            "AND NOT EXISTS (SELECT 1 FROM batch_claim WHERE batch_id=? AND ordinal=? AND until>?) "
            "AND NOT EXISTS (SELECT 1 FROM access WHERE platform=batch_item.platform AND lease_until>?)",
            ("pending" if retry else "skipped", "已确认重试" if retry else "已确认跳过",
             identifier, ordinal, identifier, ordinal, time(), time()),
        )
        if changed.rowcount != 1:
            raise ContractError("任务未中断或仍有活动调用，无法处置")
        store.db.execute("DELETE FROM batch_claim WHERE batch_id=? AND ordinal=?", (identifier, ordinal))
    return show(store, identifier)


def run_pass(store, identifier, adapters, budget, cdp_endpoint, deferred, deferred_auth, session_root, account):
    consumed = 0
    next_ready = []
    for item in show(store, identifier)["items"]:
        if consumed >= budget:
            break
        platform = item["platform"]
        adapter = adapters.get(platform)
        scope = platform if adapter is None else rate_scope(adapter)
        operation = (platform, item["operation"])
        if item["status"] != "pending" or scope in deferred or operation in deferred_auth:
            continue
        policy = {} if adapter is None else adapter.get("access", {})
        runtime = store.access_status(scope)
        if policy.get("paused") or runtime.get("paused_reason") or runtime.get("in_progress"):
            deferred.add(scope)
            reason = "平台已有采集请求运行" if runtime.get("in_progress") else "平台已暂停"
            set_status(store, (identifier, item["ordinal"]), "pending", "pending", reason)
            continue
        now = time()
        due = max(runtime.get("cooldown_until", now),
                  runtime.get("last_started", float("-inf")) + policy.get("minimum_interval", 60))
        if due > now:
            next_ready.append(due)
            set_status(store, (identifier, item["ordinal"]), "pending", "pending", "等待平台请求间隔或冷却")
            continue
        key = (identifier, item["ordinal"])
        attempt = claim(store, key)
        if attempt is None:
            continue
        try:
            adapter = select(adapters, platform, "平台")
            definition = select(adapter["operations"], item["operation"], "操作")
            acquire.execute(store, adapter, item["operation"], definition, item["parameters"],
                            cdp_endpoint=cdp_endpoint, batch_item=attempt,
                            session_root=session_root, account=account)
        except AuthRequired as error:
            finish_claim(store, attempt, "pending", str(error))
            deferred_auth.add(operation)
        except AccessError as error:
            finish_claim(store, attempt, "pending", str(error))
            deferred.add(scope)
        except AcquisitionError as error:
            consumed += 1
            if error.code == "auth_required":
                deferred_auth.add(operation)
            if error.code == "restricted" and not store.access_status(scope).get("cooldown_until"):
                deferred.add(scope)
        except ValueError as error:
            finish_claim(store, attempt, "failed", str(error))
        else:
            consumed += 1
    return consumed, min(next_ready, default=None)


def run(store, identifier, adapters, budget, cdp_endpoint=None, wait_seconds=0, *,
        session_root=None, account="default"):
    if budget < 1:
        raise ContractError("请求预算必须大于零")
    if wait_seconds < 0:
        raise ContractError("等待预算不能小于零")
    deadline = monotonic() + wait_seconds
    consumed = 0
    deferred = set()
    deferred_auth = set()
    while True:
        count, next_ready = run_pass(store, identifier, adapters, budget - consumed, cdp_endpoint,
                                     deferred, deferred_auth, session_root, account)
        consumed += count
        if consumed >= budget:
            break
        if next_ready is None:
            break
        delay = max(0, next_ready - time())
        if wait_seconds == 0 or delay > deadline - monotonic():
            break
        sleep(delay)
    return {**show(store, identifier), "attempts": consumed}
