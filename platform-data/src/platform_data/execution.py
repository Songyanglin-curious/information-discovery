"""应用层执行和查询；采集范围、字段映射与规则由绑定解释。"""

from copy import deepcopy
from datetime import datetime, timezone

from .contracts import AccessError, AcquisitionError, ContractError
from .governance import Budget, GovernanceError, preflight, reserved
from .redaction import response_for_storage


CONTRACT_VERSION = "0.1"
REQUEST_FIELDS = {"version", "request_id", "source", "capability", "parameters", "allow_scope_widening"}


def _timestamp():
    """记录执行时钟，不把它当作来源内容的发布时间。"""
    return datetime.now(timezone.utc).isoformat()


def _snapshot(request, capability):
    """核对公共信封，并冻结原始意图；参数语义由绑定校验。"""
    if not isinstance(request, dict) or request.keys() - REQUEST_FIELDS:
        raise ContractError("请求必须使用已声明的字段")
    if request.get("version") != CONTRACT_VERSION:
        raise ContractError("不支持的执行契约版本")
    request_id = request.get("request_id")
    if not isinstance(request_id, str) or not request_id.strip():
        raise ContractError("请求缺少 request_id")
    if any(request.get(key) != capability[key] for key in ("source", "capability")):
        raise ContractError("此绑定不支持所请求的来源或能力")
    if not isinstance(request.get("parameters", {}), dict):
        raise ContractError("parameters 必须是对象")
    if type(request.get("allow_scope_widening", False)) is not bool:
        raise ContractError("allow_scope_widening 必须是布尔值")
    return deepcopy(request)


def _sample_result(observations):
    """只统计已解码的窗口，区分空样本和全拒收。"""
    total = len(observations)
    accepted = sum(row["disposition"] == "accepted" for row in observations)
    if not total:
        disposition = "empty"
    elif not accepted:
        disposition = "all_rejected"
    elif accepted == total:
        disposition = "all_accepted"
    else:
        disposition = "partially_accepted"
    return {"observed": total, "accepted": accepted, "rejected": total - accepted}, disposition


def _reason(code, message):
    """构造可由调用方识别的执行原因。"""
    return {"code": code, "message": message}


class ExecutionService:
    """将绑定的记录和判定提交为可跨进程查询的执行。"""

    def __init__(self, store, binding=None):
        """使用调用方管理的存储；只查询时不需要绑定。"""
        self.store = store
        self.binding = binding

    def describe(self, capability=None):
        """描述当前绑定的能力和契约版本。"""
        if self.binding is None:
            raise ContractError("未配置执行绑定")
        mode = getattr(self.binding, "mode", "fixture")
        description = self.binding.describe(capability) if mode == "live" and capability is not None else self.binding.describe()
        return {**description, "mode": mode, "contract_version": CONTRACT_VERSION}

    def execute(self, request, *, budget=None, account=None):
        """登记请求、验证范围，再提交绑定返回的观测和证据。"""
        capability = self.describe(request.get("capability") if isinstance(request, dict) else None)
        request = _snapshot(request, capability)
        parameters = request.get("parameters", {})
        live = capability["mode"] == "live"
        if budget is not None and not isinstance(budget, Budget):
            raise ContractError("budget 需要 governance.Budget")
        budget_state = budget.snapshot() if budget is not None else None
        checks = []
        if live:
            # 决策顺序：会话 → 访问控制 → 预算；限频预约仍由 Provider 复用调用槽。
            try:
                decided = preflight(self.store, self.binding.declaration, self.binding,
                                    budget=budget, account=account)
                checks = decided["checks"]
            except GovernanceError as error:
                return self._blocked(request, capability, error, budget_state)
        invalid = None
        if live:
            try:
                requested, effective, deviations, prepared = self.binding.prepare(
                    self.store, request["capability"], parameters,
                )
            except ContractError as error:
                code = getattr(error, "code", None) or getattr(error, "reason_code", None)
                invalid = _reason(code or "invalid_parameters", str(error))
                requested, effective, deviations = {"source": request["source"], "selection": parameters}, None, []
        else:
            requested, effective, deviations = self.binding.plan(parameters)
        execution = {
            "contract_version": CONTRACT_VERSION, "mode": capability["mode"], "request": request,
            "status": "incomplete",
            "reason": _reason("execution_not_committed", "执行摘要尚未提交"),
            "requested_scope": requested, "effective_scope": None, "observed_scope": None,
            "scope_deviations": deviations, "counts": None, "disposition": None,
            "observations": [], "evidence": [], "started_at": _timestamp(), "finished_at": None,
            "rules_revision": capability["rules_revision"],
        }
        if live:
            execution.update(adapter_version=capability["adapter_version"], attempts=[], checks=checks)
            if budget_state is not None:
                execution["budget"] = budget_state
        identifier = self.store.save({
            "platform": request["source"], "operation": "execution" if live else request["capability"],
            "execution": execution, "response_body": None, "redaction": None,
        })
        evidence = self.store.show(identifier)
        if invalid is not None:
            return self._complete(evidence, {**execution, "status": "not_executed", "reason": invalid})
        widened = [item for item in deviations if item.get("effect") == "widened"]
        if widened and not request.get("allow_scope_widening", False):
            return self._complete(evidence, {
                **execution, "status": "not_executed",
                "reason": _reason("scope_widening_not_allowed", "请求未允许扩大采样范围"),
            })

        if live:
            return self._execute_live(evidence, execution, effective, prepared, budget)
        return self._execute_fixture(evidence, execution, effective, parameters)

    def _blocked(self, request, capability, error, budget_state):
        """前置条件不满足时不启动 Provider，直接登记可追溯的未执行记录。"""
        mode = capability["mode"]
        identifier = self.store.save({
            "platform": request["source"],
            "operation": "execution" if mode == "live" else request["capability"],
            "execution": {
                "contract_version": CONTRACT_VERSION, "mode": mode, "request": request,
                "status": "not_executed",
                "reason": _reason(error.reason_code, str(error)), "checks": error.checks,
                "budget": budget_state,
                "requested_scope": {"source": request["source"],
                                    "selection": request.get("parameters", {})},
                "effective_scope": None, "observed_scope": None, "scope_deviations": [],
                "counts": None, "disposition": None, "observations": [], "evidence": [],
                "attempts": [] if mode == "live" else None,
                "adapter_version": capability.get("adapter_version"),
                "started_at": _timestamp(), "finished_at": _timestamp(),
                "rules_revision": capability["rules_revision"],
            },
            "response_body": None, "redaction": None,
        })
        return {"execution_id": identifier, **self.inspect(identifier)}

    def _execute_fixture(self, evidence, execution, effective, parameters):
        """回放模拟窗口，保持阶段一的执行和证据形态。"""
        identifier = evidence["id"]
        try:
            text = self.binding.read_fixture()
        except (OSError, UnicodeError):
            return self._complete(evidence, {
                **execution, "status": "failed",
                "reason": _reason("fixture_unavailable", "无法读取 UTF-8 夹具"),
            })

        body, redaction = response_for_storage(text)
        evidence.update(response_body=body, redaction=redaction, observed_at=_timestamp())
        raw = [] if body is None else [self._reference(identifier, "provider_raw")]
        execution = {**execution, "effective_scope": effective, "evidence": raw}
        evidence["execution"] = execution
        # 先发布可查询的原始工件；摘要计算或发布期间退出仍可检查执行。
        self.store.replace_pending_execution(evidence)

        try:
            if body is None:
                raise ContractError("夹具不是 JSON")
            observations = self._observations(self.binding.observe(body, parameters), evidence)
        except ContractError as error:
            return self._complete(evidence, {
                **execution, "status": "failed", "reason": _reason("parse_failed", str(error)),
            })
        counts, disposition = _sample_result(observations)
        return self._complete(evidence, {
            **execution, "status": "completed", "reason": None,
            "observed_scope": {"window": "fixture", "record_count": counts["observed"], "complete": True},
            "counts": counts, "disposition": disposition, "observations": observations,
            # 规范结果标明由哪份原始证据派生，夹具与真实来源口径一致。
            "evidence": [*raw, {**self._reference(identifier, "normalized"),
                                "derived_from": [ref["evidence_id"] for ref in raw]}],
        })

    def inspect(self, execution_id):
        """读取已登记执行；未提交摘要不会被解释为成功或空样本。"""
        artifact = self.store.show(execution_id)
        execution = artifact.get("execution")
        if not isinstance(execution, dict) or execution.get("contract_version") != CONTRACT_VERSION:
            raise ContractError("该证据不是受支持的执行工件")
        if execution["mode"] == "live":
            if execution["status"] == "incomplete":
                execution = self._recover_attempts(artifact, execution)
            elif execution["status"] in {"completed", "partial"}:
                for ref in execution["evidence"]:
                    if ref["kind"] in {"origin_raw", "provider_raw"} and not self.store._has_linked_body(
                        execution_id, ref["evidence_id"],
                    ):
                        raise ContractError("执行缺少已登记的来源证据")
        elif execution["status"] == "completed" and not isinstance(artifact.get("response_body"), str):
            raise ContractError("完整执行缺少原始夹具证据")
        return {"execution_id": artifact["id"], **execution}

    def _complete(self, evidence, execution):
        """以原子替换提交终态，摘要和引用的证据使用同一份工件。"""
        execution = {**execution, "finished_at": _timestamp()}
        self.store.replace_pending_execution({**evidence, "execution": execution})
        return {"execution_id": evidence["id"], **execution}

    @staticmethod
    def _reference(identifier, kind):
        """标明两层材料均来自模拟运行，不是源站记录。"""
        field = ["response_body"] if kind == "provider_raw" else ["execution", "observations"]
        return {"evidence_id": identifier, "kind": kind, "provenance": "synthetic", "artifact_path": field}

    @staticmethod
    def _observations(records, evidence, start=0):
        """封装绑定生成的通用记录、规则结论和证据定位。"""
        return [
            {"row_index": index, "record": record, "validation": validation,
             "disposition": "accepted" if validation["status"] == "passed" else "rejected",
             "observed_at": evidence["observed_at"], "evidence": {"evidence_id": evidence["id"], "path": path}}
            for index, (path, record, validation) in enumerate(records, start)
        ]

    def _attach_attempt(self, execution, artifact):
        """关联一次真实响应或失败记录；缺正文时只保留元数据。"""
        identifier = artifact["id"]
        fields = ("request", "observed_at", "http_status", "redaction", "failure_code",
                  "access_restriction", "process", "diagnostics")
        # 只报告实际存在的字段，避免给不同 Provider 留同形空壳。
        attempt = {key: artifact[key] for key in fields if artifact.get(key) is not None}
        has_body = isinstance(artifact.get("response_body"), str)
        execution["attempts"].append({"evidence_id": identifier, "response_body_saved": has_body, **attempt})
        if has_body:
            # 证据分级由绑定声明：HTTP 来源可给 origin_raw，外部工具只能给 provider_raw。
            execution["evidence"].append({
                "evidence_id": identifier, "kind": getattr(self.binding, "raw_kind", "origin_raw"),
                "provenance": getattr(self.binding, "raw_provenance", "source_http"),
                "artifact_path": ["response_body"],
            })

    def _recover_attempts(self, evidence, execution):
        """从已登记的子证据恢复中断信息，不假定摘要已经提交。"""
        request = execution["request"]
        for artifact in self.store.linked_evidence(request["source"], evidence["id"]):
            self._attach_attempt(execution, artifact)
        # 如果写入范围快照前退出，仍可从每次请求元数据核对实际参数。
        if not execution["attempts"]:
            execution["effective_scope"] = None
        return execution

    def _execute_live(self, evidence, execution, effective, prepared, budget=None):
        """收集绑定实际报告的窗口；后续步骤失败不抹掉已观测窗口。"""
        execution["effective_scope"] = effective
        pages_per_call = 1 if getattr(self.binding, "paginates", False) else 0
        reservation = reserved(self.store, self.binding.declaration,
                               lease_seconds=getattr(self.binding, "timeout", 180) + 30)
        evidence["execution"] = deepcopy(execution)
        self.store.replace_pending_execution(evidence)
        observations = []
        windows = []
        status, reason = "completed", None
        try:
            # 调用槽由执行服务统一预约，Provider 不再各自占用。
            reservation.__enter__()
        except AccessError as error:
            code = getattr(error, "reason_code", None) or "access_blocked"
            if budget is not None:
                execution["budget"] = budget.snapshot()
            return self._complete(evidence, {**execution, "status": "not_executed",
                                             "reason": _reason(code, str(error))})
        try:
            for identifier, records, window in self.binding.collect(
                self.store, execution["request"]["capability"], prepared, evidence["id"],
            ):
                artifact = self.store.show(identifier)
                observations.extend(self._observations(records, artifact, len(observations)))
                self._attach_attempt(execution, artifact)
                windows.append(window)
                if budget is not None:
                    budget.spend(requests=1, pages=pages_per_call)
        except AcquisitionError as error:
            if error.evidence_id is not None:
                self._attach_attempt(execution, self.store.show(error.evidence_id))
                if budget is not None:
                    # 已发出并被记录的请求计入消耗，即使结果失败。
                    budget.spend(requests=1)
            status, reason = ("partial" if windows else "failed"), _reason(error.code, str(error))
        except AccessError as error:
            code = getattr(error, "code", None) or getattr(error, "reason_code", None) or "access_blocked"
            status, reason = ("partial" if windows else "not_executed"), _reason(code, str(error))
        finally:
            reservation.__exit__(None, None, None)
        if budget is not None:
            execution["budget"] = budget.snapshot()
        if not execution["attempts"]:
            execution["effective_scope"] = None
        if not windows and status == "completed":
            status, reason = "failed", _reason("no_observed_window", "绑定未报告可核验的观测窗口")
        if windows:
            counts, disposition = _sample_result(observations)
            complete = status == "completed" and all(window["complete"] for window in windows)
            observed = windows[0] if len(windows) == 1 and status == "completed" else {
                "windows": windows, "record_count": counts["observed"], "complete": complete,
            }
            execution.update(observed_scope=observed, observations=observations, counts=counts,
                             disposition=None if not complete and disposition == "empty" else disposition)
            execution["evidence"].append({
                "evidence_id": evidence["id"], "kind": "normalized", "provenance": "derived",
                "artifact_path": ["execution", "observations"],
                "derived_from": [row["evidence_id"] for row in execution["evidence"][:len(windows)]],
            })
        return self._complete(evidence, {**execution, "status": status, "reason": reason})
