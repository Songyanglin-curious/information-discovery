"""B1：把 platform-data 的执行结果读成上层可消费的最小记录。

只经公开接口读取：不解析 `artifact_path`，不打开 platform-data 的数据库，
也不假设不同 Provider 的 JSON 路径相同。
"""

from platform_data import api


#: 视为“已交付样本”的执行状态；其余状态不产出业务记录。
DELIVERED = frozenset({"completed", "partial"})


def _evidence_index(execution):
    """按证据标识索引顶层证据引用，供逐条观测关联。"""
    index = {}
    for reference in execution.get("evidence") or []:
        identifier = reference.get("evidence_id")
        if isinstance(identifier, str):
            index.setdefault(identifier, []).append(reference)
    return index


def _observation(item, evidence):
    """抽取单条观测的稳定字段；不解释内部路径。"""
    validation = item.get("validation") or {}
    identifier = (item.get("evidence") or {}).get("evidence_id")
    return {
        "row_index": item.get("row_index"),
        "record": item.get("record"),
        "validation": {"kind": validation.get("kind"), "status": validation.get("status"),
                       "code": validation.get("code")},
        "disposition": item.get("disposition"),
        "observed_at": item.get("observed_at"),
        "evidence_id": identifier,
        "evidence_kinds": [entry.get("kind") for entry in evidence.get(identifier, [])],
    }


def read_execution(store, execution_id):
    """读取一次执行，返回接受与拒收记录、范围、计数与证据引用。

    `store` 是 `platform_data.api.open_store` 返回的句柄；读取只经 `api.inspect`。
    """
    execution = api.inspect(store, execution_id)
    status = execution.get("status")
    evidence = _evidence_index(execution)
    rows = [_observation(item, evidence) for item in execution.get("observations") or []]
    return {
        "execution_id": execution.get("execution_id"),
        "contract_version": execution.get("contract_version"),
        "mode": execution.get("mode"),
        "status": status,
        "delivered": status in DELIVERED,
        "reason": execution.get("reason"),
        "observed_at": {"started_at": execution.get("started_at"),
                        "finished_at": execution.get("finished_at")},
        "scope": {"requested": execution.get("requested_scope"),
                  "effective": execution.get("effective_scope"),
                  "observed": execution.get("observed_scope")},
        "counts": execution.get("counts"),
        "disposition": execution.get("disposition"),
        "sample": _sample_state(status, execution.get("counts")),
        "accepted": [row for row in rows if row["disposition"] == "accepted"],
        "rejected": [row for row in rows if row["disposition"] != "accepted"],
        "evidence": [{"evidence_id": reference.get("evidence_id"),
                      "kind": reference.get("kind"),
                      "provenance": reference.get("provenance"),
                      "derived_from": reference.get("derived_from")}
                     for reference in execution.get("evidence") or []],
    }


def _sample_state(status, counts):
    """区分“确认空样本”“全部拒收”“部分接受”与“没有可判定样本”。"""
    if status not in DELIVERED or not isinstance(counts, dict):
        return "unavailable"
    observed = counts.get("observed") or 0
    accepted = counts.get("accepted") or 0
    if observed == 0:
        return "empty"
    if accepted == 0:
        return "all_rejected"
    if accepted < observed:
        return "partially_accepted"
    return "all_accepted"
