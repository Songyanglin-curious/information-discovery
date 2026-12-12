"""统一批次执行：按顺序推进同一来源的一组请求。

批次只组织调用方已经定义好的请求，不做任务规划、消息队列或定时调度。
预算记账由 ExecutionService 完成，这里只负责在耗尽时停下并保留剩余项。
"""

from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone

from .contracts import ContractError
from .governance import Budget, GovernanceError
from .session.registry import SessionRegistry


#: 单项的终态；pending 与 running 还可以继续推进。
ITEM_TERMINAL = frozenset({"completed", "partial", "failed", "not_executed", "interrupted"})
#: 批次的终态；这些状态拒绝再次 pause/resume/run。
BATCH_TERMINAL = frozenset({"completed", "partial", "failed"})
#: 汇总始终报告的计数键。
SUMMARY_KEYS = ("pending", "running", "completed", "partial", "failed", "not_executed", "interrupted")


def _now():
    """批次时间是记录口径，不是来源内容时间。"""
    return datetime.now(timezone.utc).isoformat()


def _reason(code, message):
    """构造可由调用方识别的批次原因。"""
    return {"code": code, "message": message}


def _summary(items):
    """统计逐项状态；固定键先置零，再按实际状态累加。"""
    counts = {name: 0 for name in SUMMARY_KEYS}
    for item in items:
        counts[item["status"]] = counts.get(item["status"], 0) + 1
    return {"total": len(items), **counts}


def _restore_budget(snapshot):
    """按快照恢复已用计数；时间预算按本次运行重新计时。"""
    if not snapshot:
        return None
    return Budget(
        max_requests=snapshot.get("max_requests"),
        max_seconds=snapshot.get("max_seconds"),
        max_pages=snapshot.get("max_pages"),
        requests=snapshot.get("requests", 0),
        pages=snapshot.get("pages", 0),
    )


def _is_budget_block(reason):
    """预算阻断与执行失败的区别只在原因码前缀。"""
    return isinstance(reason, dict) and str(reason.get("code", "")).startswith("budget_")


class BatchRunner:
    """把一个批次的请求按顺序交给统一执行服务，并持久化逐项进度。"""

    def __init__(self, store, service):
        """批次状态与执行结果共用同一证据存储；锁放在存储目录下。"""
        self.store = store
        self.service = service
        self._locks = SessionRegistry(store.root / "batch-locks")

    def create(self, requests, *, budget=None):
        """登记批次；请求必须来自同一来源，批次标识就是证据标识。"""
        if not isinstance(requests, list) or not requests:
            raise ContractError("批次需要非空的请求列表")
        sources = set()
        for request in requests:
            if not isinstance(request, dict):
                raise ContractError("批次请求必须是对象")
            source = request.get("source")
            if not isinstance(source, str) or not source.strip():
                raise ContractError("批次请求缺少来源标识")
            sources.add(source)
        if len(sources) != 1:
            raise ContractError("批次内的请求必须来自同一来源")
        if budget is not None and not isinstance(budget, Budget):
            raise ContractError("budget 需要 governance.Budget")
        source, = sources
        artifact = {
            "platform": source,
            "operation": "batch",
            "kind": "batch",
            "status": "pending",
            "reason": None,
            "created_at": _now(),
            "updated_at": _now(),
            "requests": deepcopy(requests),
            "items": [
                {"ordinal": ordinal, "request": deepcopy(request), "status": "pending",
                 "execution_id": None, "reason": None}
                for ordinal, request in enumerate(requests)
            ],
            "budget": budget.snapshot() if budget is not None else None,
            "response_body": None,
            "redaction": None,
        }
        return self.show(self.store.save(artifact))

    def show(self, batch_id):
        """读取批次并附带逐项状态汇总。"""
        artifact = self._load(batch_id)
        return {**artifact, "summary": _summary(artifact["items"])}

    def run(self, batch_id):
        """按顺序推进 pending 项；每完成一项就持久化，中断后不重跑已完成项。"""
        with self._lock(batch_id):
            artifact = self._load(batch_id)
            if artifact["status"] in BATCH_TERMINAL:
                raise ContractError("批次已结束，不能继续推进")
            items = artifact["items"]
            # 上次中断的项只标记不重跑；批次继续推进其余 pending 项。
            self._mark_interrupted(items)
            stopped = None
            budget = _restore_budget(artifact.get("budget"))
            artifact["status"] = "pending"
            artifact["reason"] = None
            self._persist(artifact, budget)

            for item in items:
                if item["status"] != "pending":
                    continue
                item["status"] = "running"
                self._persist(artifact, budget)
                stop = self._advance(item, budget)
                if stop is not None:
                    item["status"] = "pending"
                    item["reason"] = stop
                    stopped = stop
                    break
                self._persist(artifact, budget)

            artifact["status"], artifact["reason"] = self._final_status(items, stopped)
            self._persist(artifact, budget)
            return self.show(batch_id)

    def pause(self, batch_id):
        """把批次标记为暂停；已结束的批次拒绝该操作。"""
        return self._set_status(batch_id, "paused")

    def resume(self, batch_id):
        """恢复暂停批次；上次中断的项回到 pending，由操作者显式决定重试。"""
        return self._set_status(batch_id, "pending", retry_interrupted=True)

    def _advance(self, item, budget):
        """执行一项并写回结果；返回预算阻断原因或 None。"""
        try:
            result = self.service.execute(item["request"], budget=budget)
        except GovernanceError as error:
            code = getattr(error, "reason_code", "governance_blocked")
            if code.startswith("budget_"):
                return _reason(code, str(error))
            item["status"] = "failed"
            item["reason"] = _reason(code, str(error))
            return None
        status = result.get("status") if isinstance(result, dict) else None
        reason = result.get("reason") if isinstance(result, dict) else None
        if status == "not_executed" and _is_budget_block(reason):
            # 执行服务在调用前被预算阻断：项保持 pending，整批停下等预算恢复。
            return reason
        item["execution_id"] = result.get("execution_id")
        item["reason"] = reason
        item["status"] = {
            "completed": "completed", "partial": "partial", "failed": "failed",
            "not_executed": "not_executed", "incomplete": "interrupted",
        }.get(status, "failed")
        return None

    def _mark_interrupted(self, items):
        """上次进程退出时仍在运行的项转为中断，不自动重试。"""
        for item in items:
            if item["status"] == "running":
                item["status"] = "interrupted"
                item["reason"] = _reason("interrupted", "上次执行未提交结果")

    @staticmethod
    def _final_status(items, stopped):
        """预算阻断优先于逐项结果；全部终态后再区分完成、部分完成与失败。"""
        if stopped is not None:
            return "paused", stopped
        if any(item["status"] not in ITEM_TERMINAL for item in items):
            return "pending", None
        failures = [item for item in items if item["status"] != "completed"]
        if not failures:
            return "completed", None
        accepted = any(item["status"] in {"completed", "partial"} for item in items)
        return ("partial" if accepted else "failed"), None

    def _set_status(self, batch_id, status, *, retry_interrupted=False):
        """在锁内变更批次状态，拒绝已结束的批次。"""
        with self._lock(batch_id):
            artifact = self._load(batch_id)
            if artifact["status"] in BATCH_TERMINAL:
                raise ContractError("批次已结束，不能变更状态")
            if any(item["status"] == "running" for item in artifact["items"]):
                raise ContractError("批次正在推进，不能变更状态")
            if retry_interrupted:
                for item in artifact["items"]:
                    if item["status"] == "interrupted":
                        item["status"] = "pending"
                        item["reason"] = None
            artifact["status"] = status
            artifact["reason"] = None
            self._persist(artifact, _restore_budget(artifact.get("budget")))
            return self.show(batch_id)

    def _load(self, batch_id):
        """读取并校验批次工件，避免把执行工件当作批次推进。"""
        if not isinstance(batch_id, str) or not batch_id.strip():
            raise ContractError("需要批次标识")
        try:
            artifact = self.store.show(batch_id)
        except ValueError as error:
            raise ContractError(f"批次不存在：{batch_id}") from error
        if artifact.get("kind") != "batch":
            raise ContractError("该证据不是批次工件")
        return artifact

    def _persist(self, artifact, budget):
        """整份替换工件：状态、逐项结果与预算快照一并落盘。"""
        artifact["updated_at"] = _now()
        if budget is not None:
            artifact["budget"] = budget.snapshot()
        self.store.replace_artifact(artifact["id"], artifact)

    @contextmanager
    def _lock(self, batch_id):
        """同一批次只允许一个进程推进；锁冲突转成明确的批次错误。"""
        guard = self._locks.lock(batch_id, "run")
        try:
            guard.__enter__()
        except ContractError as error:
            raise ContractError(f"批次正由另一个进程推进：{batch_id}") from error
        try:
            yield
        finally:
            guard.__exit__(None, None, None)
