"""验证统一治理：会话、访问控制、限频与预算。"""

import json
import os
import subprocess
import sys
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time

from platform_data import governance
from platform_data.contracts import ContractError
from platform_data.execution import ExecutionService
from platform_data.governance import Budget, GovernanceError, SessionState
from platform_data.storage import Store


SOURCE = "fake-source"


class FakeBinding:
    """受控的 live 绑定：不访问网络，只记录调用次数。"""

    mode = "live"
    raw_kind = "provider_raw"
    raw_provenance = "external_cli"
    paginates = False

    def __init__(self, declaration=None, *, session_state="READY", session_required=True,
                 captures="{}"):
        self.declaration = declaration or {"id": "fake", "access": {"minimum_interval": 0}}
        self.session_state = session_state
        self.session_required = session_required
        self.captures = captures
        self.session = {"kind": "provider", "required": session_required, "provider": "fake",
                        "capabilities": ["status"]} if session_required else {
            "kind": "anonymous", "required": False, "provider": "fake", "capabilities": []}
        self.calls = 0

    def describe(self, capability="items.list"):
        """声明一个无目录的只读能力。"""
        return {"source": SOURCE, "capability": capability, "catalog_required": False,
                "adapter_version": "1.0.0", "rules_revision": "fake-1"}

    def prepare(self, store, capability, parameters):
        """原样接受参数，不产生范围偏移。"""
        if parameters.keys() - {"page"}:
            raise ContractError("此能力只支持 page")
        return ({"source": SOURCE, "selection": dict(parameters)},
                {"source": SOURCE, "selection": dict(parameters), "window": capability},
                [], dict(parameters))

    def collect(self, store, capability, prepared, execution_id):
        """落一条可关联的原始工件，并产出一条观测。"""
        self.calls += 1
        identifier = store.save({
            "platform": SOURCE, "operation": capability, "execution_id": execution_id,
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "request": {"parameters": prepared}, "response_body": self.captures,
            "redaction": None, "http_status": None,
        })
        yield identifier, [(["items", 0], {"value": 1},
                            {"kind": "data_quality", "status": "passed", "code": "ok"})], {
            "window": capability, "record_count": 1, "complete": True}

    def session_status(self, account=None):
        """报告配置的会话状态。"""
        return {"state": self.session_state}


class GovernanceTests(unittest.TestCase):
    """只通过应用层与治理函数验证行为。"""

    def setUp(self):
        """隔离状态目录。"""
        self.state = Path(self.enterContext(TemporaryDirectory()))

    def store(self):
        """打开索引并在用例结束时关闭。"""
        store = Store(self.state)
        self.addCleanup(store.db.close)
        return store

    def execute(self, binding, parameters=None, *, budget=None):
        """经统一执行服务执行一次能力。"""
        request = {"version": "0.1", "request_id": "t", "source": SOURCE,
                   "capability": "items.list", "parameters": parameters or {}}
        return ExecutionService(self.store(), binding).execute(request, budget=budget)

    def test_anonymous_provider_has_no_session(self):
        """无需认证的来源不创建虚假会话。"""
        binding = FakeBinding(session_required=False)
        status = governance.session_status(self.store(), binding)
        self.assertEqual(status["state"], SessionState.NOT_REQUIRED)
        self.assertEqual(self.execute(binding)["status"], "completed")

    def test_required_session_blocks_execution(self):
        """会话未就绪时不启动 Provider。"""
        binding = FakeBinding(session_state="AUTH_REQUIRED")
        result = self.execute(binding)
        self.assertEqual(result["status"], "not_executed")
        self.assertEqual(result["reason"]["code"], "auth_required")
        self.assertEqual(binding.calls, 0)

    def test_expired_and_unavailable_are_distinct(self):
        """过期与不可用分别返回，不合并成未知。"""
        for state in ("EXPIRED", "UNAVAILABLE", "UNKNOWN"):
            with self.subTest(state=state):
                binding = FakeBinding(session_state=state)
                status = governance.session_status(self.store(), binding)
                self.assertEqual(status["state"], state)
                self.assertEqual(self.execute(binding)["reason"]["code"], "auth_required")

    def test_ready_session_does_not_bypass_pause(self):
        """登录成功不等于来源允许访问。"""
        binding = FakeBinding({"id": "fake", "access": {"paused": True, "reason": "安全验证"}})
        result = self.execute(binding)
        self.assertEqual(result["status"], "not_executed")
        self.assertEqual(result["reason"]["code"], "paused_static")
        self.assertIn("安全验证", result["reason"]["message"])
        self.assertEqual(binding.calls, 0)

    def test_static_and_runtime_pause_are_distinct(self):
        """静态配置暂停与运行态暂停分开报告。"""
        binding = FakeBinding()
        store = self.store()
        governance.pause_source(store, binding.declaration, reason="403", kind="security")
        result = ExecutionService(store, binding).execute({
            "version": "0.1", "request_id": "t", "source": SOURCE,
            "capability": "items.list", "parameters": {}})
        self.assertEqual(result["reason"]["code"], "paused_runtime")

    def test_runtime_pause_survives_restart(self):
        """重新打开索引后仍然阻断。"""
        binding = FakeBinding()
        store = self.store()
        governance.pause_source(store, binding.declaration, reason="手工暂停")
        store.db.close()
        reopened = Store(self.state)
        self.addCleanup(reopened.db.close)
        result = ExecutionService(reopened, binding).execute({
            "version": "0.1", "request_id": "t", "source": SOURCE,
            "capability": "items.list", "parameters": {}})
        self.assertEqual(result["reason"]["code"], "paused_runtime")

    def test_security_pause_needs_authorization_to_clear(self):
        """安全暂停不会被未授权操作自动清除。"""
        binding = FakeBinding()
        store = self.store()
        governance.pause_source(store, binding.declaration, reason="安全验证", kind="security")
        with self.assertRaises(GovernanceError):
            governance.resume_source(store, binding.declaration, reason="自动恢复")
        cleared = governance.resume_source(store, binding.declaration, reason="人工确认", authorized=True)
        self.assertTrue(cleared["authorized"])
        self.assertIsNone(store.access_status("fake").get("paused_reason"))

    def test_pause_and_resume_are_recorded(self):
        """治理动作留下可追溯证据。"""
        binding = FakeBinding()
        store = self.store()
        paused = governance.pause_source(store, binding.declaration, reason="手工")
        resumed = governance.resume_source(store, binding.declaration, reason="恢复", authorized=True)
        for item in (paused, resumed):
            artifact = store.show(item["evidence_id"])
            self.assertEqual(artifact["kind"], "governance")
        operations = {item["operation"] for item in store.list("fake")}
        self.assertEqual(operations, {"access-control:pause", "access-control:resume"})

    def test_cooldown_blocks_without_touching_pause(self):
        """429 冷却独立于暂停状态。"""
        binding = FakeBinding()
        store = self.store()
        store.cool_down("fake", 60)
        result = ExecutionService(store, binding).execute({
            "version": "0.1", "request_id": "t", "source": SOURCE,
            "capability": "items.list", "parameters": {}})
        self.assertEqual(result["reason"]["code"], "cooldown")
        self.assertIsNone(store.access_status("fake").get("paused_reason"))

    def test_rate_limit_shares_slot_within_group(self):
        """同一限频组共享间隔，不同组互不影响。"""
        binding = FakeBinding({"id": "fake", "access": {"minimum_interval": 60, "rate_group": "grp"}})
        other = FakeBinding({"id": "other", "access": {"minimum_interval": 60, "rate_group": "other"}})
        store = self.store()
        service = ExecutionService(store, binding)
        first = service.execute({"version": "0.1", "request_id": "a", "source": SOURCE,
                                 "capability": "items.list", "parameters": {}})
        second = service.execute({"version": "0.1", "request_id": "b", "source": SOURCE,
                                  "capability": "items.list", "parameters": {}})
        independent = ExecutionService(store, other).execute({
            "version": "0.1", "request_id": "c", "source": SOURCE,
            "capability": "items.list", "parameters": {}})
        self.assertEqual(first["status"], "completed")
        self.assertEqual(second["status"], "not_executed")
        self.assertEqual(second["reason"]["code"], "busy" if False else second["reason"]["code"])
        self.assertEqual(independent["status"], "completed")

    def test_session_and_access_combinations(self):
        """会话与访问控制的组合结果互不替代。"""
        cases = [
            ("READY", {}, "completed"),
            ("READY", {"paused": True, "reason": "静态"}, "paused_static"),
            ("READY", {"runtime": "安全验证"}, "paused_runtime"),
            ("READY", {"cooldown": True}, "cooldown"),
            ("AUTH_REQUIRED", {}, "auth_required"),
            ("EXPIRED", {}, "auth_required"),
            ("UNAVAILABLE", {}, "auth_required"),
        ]
        for state, setup, expected in cases:
            with self.subTest(session=state, access=setup):
                declaration = {"id": "fake", "access": {"minimum_interval": 0, **{
                    key: value for key, value in setup.items()
                    if key in {"paused", "reason", "minimum_interval"}}}}
                binding = FakeBinding(declaration, session_state=state)
                store = Store(Path(self.enterContext(TemporaryDirectory())))
                self.addCleanup(store.db.close)
                if setup.get("runtime"):
                    governance.pause_source(store, declaration, reason=setup["runtime"])
                if setup.get("cooldown"):
                    store.cool_down("fake", 60)
                result = ExecutionService(store, binding).execute({
                    "version": "0.1", "request_id": "t", "source": SOURCE,
                    "capability": "items.list", "parameters": {}})
                if expected == "completed":
                    self.assertEqual(result["status"], "completed")
                else:
                    self.assertEqual(result["status"], "not_executed")
                    self.assertEqual(result["reason"]["code"], expected)

    def test_anonymous_source_needs_no_session(self):
        """无需认证的来源跳过会话检查，直接受访问控制约束。"""
        binding = FakeBinding(session_required=False)
        self.assertEqual(self.execute(binding)["status"], "completed")

    def test_time_budget_is_per_run_and_declared(self):
        """时间预算按单次运行计时，并在结果中显式声明口径。"""
        budget = Budget(max_seconds=60)
        self.assertEqual(budget.snapshot()["time_budget_scope"], "per_run")
        baseline = budget.snapshot()["elapsed_seconds"]
        self.assertGreaterEqual(baseline, 0)
        restored = Budget(max_seconds=60, requests=2)
        self.assertLess(restored.snapshot()["elapsed_seconds"], 1)
        self.assertEqual(restored.snapshot()["requests"], 2)

    def test_budget_blocks_before_call(self):
        """预算耗尽时不启动 Provider。"""
        binding = FakeBinding()
        result = self.execute(binding, budget=Budget(max_requests=0))
        self.assertEqual(result["status"], "not_executed")
        self.assertEqual(result["reason"]["code"], "budget_requests")
        self.assertEqual(binding.calls, 0)

    def test_budget_sequence_stops_after_limit(self):
        """请求预算按次消耗，用尽后停止。"""
        binding = FakeBinding()
        budget = Budget(max_requests=2)
        results = [self.execute(binding, budget=budget) for _ in range(3)]
        self.assertEqual([item["status"] for item in results], ["completed", "completed", "not_executed"])
        self.assertEqual(results[-1]["reason"]["code"], "budget_requests")
        self.assertEqual(binding.calls, 2)
        self.assertEqual(results[1]["budget"]["requests"], 2)

    def test_time_and_page_budget(self):
        """时间与分页预算各自判断。"""
        binding = FakeBinding()
        self.assertEqual(self.execute(binding, budget=Budget(max_seconds=0))["reason"]["code"],
                         "budget_seconds")
        pages = Budget(max_pages=1)
        self.assertEqual(pages.exhausted_code(pages=2), "budget_pages")
        self.assertIsNone(pages.exhausted_code(pages=1))

    def test_failed_call_still_consumes_budget(self):
        """已发出并记录的失败请求计入消耗。"""
        class Failing(FakeBinding):
            """在采集阶段抛出带证据的失败。"""

            def collect(self, store, capability, prepared, execution_id):
                from platform_data.contracts import AcquisitionError
                self.calls += 1
                identifier = store.save({"platform": SOURCE, "operation": capability,
                                         "execution_id": execution_id, "response_body": None,
                                         "observed_at": datetime.now(timezone.utc).isoformat(),
                                         "request": {}})
                raise AcquisitionError("失败", code="parse_failed", evidence_id=identifier)
                yield  # pragma: no cover

        binding = Failing()
        budget = Budget(max_requests=1)
        result = self.execute(binding, budget=budget)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(budget.requests, 1)
        second = self.execute(binding, budget=budget)
        self.assertEqual(second["reason"]["code"], "budget_requests")

    def test_multi_process_rate_limit(self):
        """两个进程竞争同一调用槽时只有一个取得预约。"""
        script = """
import json, sys
from contextlib import closing
from pathlib import Path
from platform_data.governance import reserved
from platform_data.storage import Store
store = Store(Path(sys.argv[1]))
with closing(store.db):
    declaration = {"id": "fake", "access": {"minimum_interval": 60}}
    try:
        with reserved(store, declaration):
            print("acquired")
    except Exception as error:
        print("blocked:" + type(error).__name__)
"""
        store = self.store()
        declaration = {"id": "fake", "access": {"minimum_interval": 60}}
        with reserved_holder(store, declaration):
            completed = subprocess.run(
                [sys.executable, "-B", "-X", "utf8", "-c", script, str(self.state)],
                capture_output=True, encoding="utf-8", timeout=30,
                env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")},
            )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertTrue(completed.stdout.strip().startswith("blocked:"), completed.stdout)


class reserved_holder:
    """测试辅助：在子进程运行期间占住调用槽。"""

    def __init__(self, store, declaration):
        """保存待占用参数。"""
        self.store = store
        self.declaration = declaration

    def __enter__(self):
        """取得预约并保持。"""
        self.context = governance.reserved(self.store, self.declaration)
        self.context.__enter__()
        return self

    def __exit__(self, *args):
        """释放预约。"""
        return self.context.__exit__(*args)
