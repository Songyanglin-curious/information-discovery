"""统一执行治理：会话、访问控制、限频预约与预算的共同入口。

治理只做决策与记账，不实现采集：限频预约复用 Store 的调用槽，
认证仍由各 Provider 自己持有。
"""

from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from time import monotonic

from .contracts import AccessError, ContractError, rate_scope


class SessionState(StrEnum):
    """统一会话状态；匿名来源使用 NOT_REQUIRED，不伪造会话。"""

    NOT_REQUIRED = "NOT_REQUIRED"
    READY = "READY"
    AUTH_REQUIRED = "AUTH_REQUIRED"
    EXPIRED = "EXPIRED"
    UNAVAILABLE = "UNAVAILABLE"
    UNKNOWN = "UNKNOWN"


#: 统一契约暴露的会话动作；Provider 未声明的动作明确返回不支持。
SESSION_ACTIONS = ("status", "login", "show", "hide", "close", "verify")

ACCESS_CODES = {
    "paused_static": "来源静态配置为暂停",
    "paused_runtime": "来源运行态暂停",
    "cooldown": "来源仍在限流冷却期",
    "busy": "来源已有采集请求运行",
    "auth_required": "会话未就绪",
    "budget_requests": "请求预算耗尽",
    "budget_seconds": "时间预算耗尽",
    "budget_pages": "分页预算耗尽",
}


class GovernanceError(AccessError):
    """执行前阻断；reason_code 供执行摘要直接使用。"""

    def __init__(self, code, message=None, checks=None):
        super().__init__(message or ACCESS_CODES.get(code, code))
        self.reason_code = code
        self.checks = checks or []


def session_descriptor(binding):
    """读取绑定声明的会话形态；未声明即匿名访问。"""
    descriptor = getattr(binding, "session", None)
    if not descriptor:
        return {"kind": "anonymous", "required": False, "provider": None,
                "account_scope": None, "capabilities": []}
    declared = dict(descriptor)
    declared.setdefault("kind", "provider")
    declared.setdefault("required", True)
    declared.setdefault("provider", getattr(binding, "name", type(binding).__name__))
    declared.setdefault("account_scope", None)
    declared.setdefault("capabilities", [])
    return declared


def session_status(store, binding, account=None):
    """归一化会话状态；不可用时给出原因而不是猜测可用。"""
    descriptor = session_descriptor(binding)
    base = {"provider": descriptor["provider"], "kind": descriptor["kind"],
            "required": descriptor["required"], "account": account,
            "checked_at": datetime.now(timezone.utc).isoformat()}
    if descriptor["kind"] == "anonymous":
        return {**base, "state": SessionState.NOT_REQUIRED, "reason": None,
                "capabilities": []}
    reader = getattr(binding, "session_status", None)
    if reader is None:
        return {**base, "state": SessionState.UNAVAILABLE,
                "reason": "Provider 未提供会话状态查询",
                "capabilities": list(descriptor["capabilities"])}
    try:
        reported = reader(account=account)
    except (AccessError, ContractError) as error:
        return {**base, "state": SessionState.UNAVAILABLE, "reason": str(error),
                "capabilities": list(descriptor["capabilities"])}
    state = reported.get("state")
    if state not in set(SessionState):
        return {**base, "state": SessionState.UNKNOWN, "reason": "Provider 返回未知状态",
                "capabilities": list(descriptor["capabilities"])}
    return {**base, **reported, "capabilities": list(descriptor["capabilities"])}


def session_action(binding, action, *, account=None):
    """执行受支持的会话动作；Provider 未声明时明确拒绝。"""
    if action not in SESSION_ACTIONS:
        raise ContractError(f"未声明的会话动作：{action}")
    descriptor = session_descriptor(binding)
    if descriptor["kind"] == "anonymous":
        raise ContractError("该来源不需要会话")
    if action not in descriptor["capabilities"]:
        raise ContractError(f"该来源不支持会话动作：{action}")
    handler = getattr(binding, f"session_{action}", None)
    if handler is None:
        raise ContractError(f"Provider 未实现会话动作：{action}")
    return handler(account=account)


def access_snapshot(store, declaration):
    """合并静态配置、运行态暂停与冷却，供决策和诊断共用。"""
    scope = rate_scope(declaration)
    configured = declaration.get("access", {})
    runtime = store.access_status(scope)
    return {
        "scope": scope,
        "configured_paused": bool(configured.get("paused")),
        "configured_reason": configured.get("reason"),
        "runtime_paused_reason": runtime.get("paused_reason"),
        "cooldown_until": runtime.get("cooldown_until"),
        "in_progress": bool(runtime.get("in_progress")),
        "last_started": runtime.get("last_started"),
        "minimum_interval": configured.get("minimum_interval", 60),
    }


def access_decision(snapshot):
    """优先级：静态暂停 → 运行态暂停 → 冷却 → 占用。"""
    if snapshot["configured_paused"]:
        return "paused_static"
    if snapshot["runtime_paused_reason"]:
        return "paused_runtime"
    if snapshot["cooldown_until"]:
        return "cooldown"
    if snapshot["in_progress"]:
        return "busy"
    return None


@dataclass
class Budget:
    """一次执行或一个批次的资源上限；未设置的上限不参与判断。"""

    max_requests: int | None = None
    max_seconds: float | None = None
    max_pages: int | None = None
    requests: int = 0
    pages: int = 0
    started: float = field(default_factory=monotonic)

    def __post_init__(self):
        """拒绝非法上限，避免把负数当成无限制。"""
        for name in ("max_requests", "max_pages"):
            value = getattr(self, name)
            if value is not None and (type(value) is not int or value < 0):
                raise ContractError(f"{name} 需要非负整数")
        if self.max_seconds is not None and (
                type(self.max_seconds) not in {int, float} or self.max_seconds < 0):
            raise ContractError("max_seconds 需要非负数值")

    def elapsed(self):
        """已消耗的执行时间。"""
        return monotonic() - self.started

    def exhausted_code(self, *, pages=0):
        """返回耗尽原因；未耗尽返回 None。"""
        if self.max_requests is not None and self.requests >= self.max_requests:
            return "budget_requests"
        if self.max_seconds is not None and self.elapsed() >= self.max_seconds:
            return "budget_seconds"
        if (self.max_pages is not None and pages > 0
                and self.pages + pages > self.max_pages):
            return "budget_pages"
        return None

    def check(self, *, pages=0):
        """发出请求前检查；耗尽时抛出治理错误。"""
        code = self.exhausted_code(pages=pages)
        if code is not None:
            raise GovernanceError(code)

    def spend(self, *, requests=1, pages=0):
        """记账；失败请求按调用方决定是否计入。"""
        self.requests += requests
        self.pages += pages
        return self.snapshot()

    def snapshot(self):
        """对外报告计划、已用与剩余；时间预算按单次运行计时。"""
        return {
            "max_requests": self.max_requests, "max_seconds": self.max_seconds,
            "max_pages": self.max_pages, "requests": self.requests, "pages": self.pages,
            # 时间预算按本次运行计时，跨进程恢复会重新计时；请求数与页数按快照续计。
            "time_budget_scope": "per_run",
            "elapsed_seconds": round(self.elapsed(), 3),
            "remaining_requests": (None if self.max_requests is None
                                   else max(0, self.max_requests - self.requests)),
            "remaining_seconds": (None if self.max_seconds is None
                                  else max(0.0, round(self.max_seconds - self.elapsed(), 3))),
        }


def preflight(store, declaration, binding, *, budget=None, account=None, pages=0):
    """执行前决策：会话 → 访问控制 → 预算；限频预约由 Provider 复用调用槽。"""
    checks = []
    status = session_status(store, binding, account=account)
    checks.append({"check": "session", "state": status["state"]})
    if status["required"] and status["state"] != SessionState.READY:
        raise GovernanceError("auth_required", f"会话未就绪：{status['state']}", checks)
    snapshot = access_snapshot(store, declaration)
    code = access_decision(snapshot)
    checks.append({"check": "access", "decision": code or "allow", "scope": snapshot["scope"]})
    if code is not None:
        detail = snapshot["configured_reason"] if code == "paused_static" else snapshot["runtime_paused_reason"]
        message = f"{ACCESS_CODES[code]}：{detail}" if detail else ACCESS_CODES[code]
        raise GovernanceError(code, message, checks)
    if budget is not None:
        code = budget.exhausted_code(pages=pages)
        checks.append({"check": "budget", "decision": code or "allow"})
        if code is not None:
            raise GovernanceError(code, ACCESS_CODES[code], checks)
    return {"checks": checks, "access": snapshot}


@contextmanager
def reserved(store, declaration, *, lease_seconds=180):
    """统一的调用槽预约：同一限频组共享间隔与冷却。"""
    scope = rate_scope(declaration)
    interval = declaration.get("access", {}).get("minimum_interval", 60)
    with store.reserve(scope, interval, lease_seconds=lease_seconds) as mark_started:
        yield mark_started


def pause_source(store, declaration, *, reason, kind="manual", authorized=False):
    """暂停来源并留痕；security 类暂停只能由显式授权的操作解除。"""
    if kind not in {"manual", "security", "provider"}:
        raise ContractError("暂停类型无效")
    if not isinstance(reason, str) or not reason.strip():
        raise ContractError("暂停需要原因")
    scope = rate_scope(declaration)
    store.set_pause(scope, f"{kind}: {reason.strip()}")
    return _record(store, declaration, "pause", {
        "kind": kind, "reason": reason.strip(), "authorized": bool(authorized)})


def resume_source(store, declaration, *, reason, authorized=False):
    """解除运行态暂停；安全暂停缺少显式授权时拒绝。"""
    if not isinstance(reason, str) or not reason.strip():
        raise ContractError("解除暂停需要原因")
    scope = rate_scope(declaration)
    snapshot = access_snapshot(store, declaration)
    current = snapshot["runtime_paused_reason"]
    if current and current.startswith("security:") and not authorized:
        raise GovernanceError("paused_runtime", "安全暂停需要显式授权才能解除")
    store.clear_pause(scope)
    return _record(store, declaration, "resume", {
        "previous": current, "reason": reason.strip(), "authorized": bool(authorized)})


def _record(store, declaration, action, detail):
    """把治理动作写成可追溯证据，便于跨进程复核。"""
    scope = rate_scope(declaration)
    identifier = store.save({
        "platform": scope, "operation": f"access-control:{action}",
        "kind": "governance", "action": action, "detail": detail,
        "observed_at": datetime.now(timezone.utc).isoformat(),
        "access": access_snapshot(store, declaration),
        "response_body": None, "redaction": None,
    })
    return {"evidence_id": identifier, "action": action, **detail,
            "access": access_snapshot(store, declaration)}
