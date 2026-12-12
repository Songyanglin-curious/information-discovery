"""批次执行的专项测试：使用假执行服务，不访问任何平台。"""

import json
import os
import subprocess
import sys
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread

from platform_data.batch_execution import BatchRunner
from platform_data.contracts import ContractError
from platform_data.governance import Budget, GovernanceError
from platform_data.storage import Store


SOURCE = "demo"


def request(identifier):
    """构造最小请求；批次只依赖来源与能力字段。"""
    return {"version": "0.1", "request_id": identifier, "source": SOURCE, "capability": "items.list"}


class FakeService:
    """记录调用并按脚本返回结果，可选在预算耗尽时返回未执行。"""

    def __init__(self, outcomes=None):
        """outcomes 逐项消费；元素可以是结果字典或要抛出的异常。"""
        self.calls = []
        self.outcomes = list(outcomes or [])
        self.gate = None

    def execute(self, req, *, budget=None, account=None):
        """模拟统一执行服务的返回形态。"""
        self.calls.append(req)
        if self.gate is not None:
            self.gate.wait(10)
        if budget is not None:
            try:
                budget.check()
            except GovernanceError as error:
                return {"execution_id": None, "status": "not_executed",
                        "reason": {"code": error.reason_code, "message": str(error)}}
            budget.spend(requests=1)
        outcome = self.outcomes.pop(0) if self.outcomes else {"status": "completed"}
        if isinstance(outcome, BaseException):
            raise outcome
        return {"execution_id": f"exec-{len(self.calls)}", **outcome}


class BatchExecutionTests(unittest.TestCase):
    """验证批次状态机、预算停止、中断恢复与并发互斥。"""

    def setUp(self):
        """每个用例使用独立状态目录。"""
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.store = Store(self.root)
        self.enterContext(closing(self.store.db))
        self.service = FakeService()
        self.runner = BatchRunner(self.store, self.service)

    def create(self, count, **kwargs):
        """登记一个含 count 个请求的批次。"""
        return self.runner.create([request(f"r{index}") for index in range(count)], **kwargs)

    def artifact(self, batch_id):
        """直接读取工件，用于模拟进程中断后的磁盘状态。"""
        return self.store.show(batch_id)

    def test_two_processes_do_not_duplicate_items(self):
        """两个进程同时推进同一批次时，每项只执行一次。"""
        batch = self.create(3)
        self.store.db.close()
        log = self.root / "calls.log"
        script = """
import json, sys, time
from contextlib import closing
from pathlib import Path
from platform_data.batch_execution import BatchRunner
from platform_data.storage import Store

class Recorder:
    def execute(self, req, *, budget=None, account=None):
        with Path(sys.argv[3]).open("a", encoding="utf-8") as stream:
            stream.write(req["request_id"] + chr(10))
        time.sleep(0.2)
        return {"execution_id": "exec-" + req["request_id"], "status": "completed", "reason": None}

store = Store(Path(sys.argv[1]))
with closing(store.db):
    try:
        BatchRunner(store, Recorder()).run(sys.argv[2])
        print("ran")
    except Exception as error:
        print("blocked:" + type(error).__name__)
"""
        children = [
            subprocess.Popen(
                [sys.executable, "-B", "-X", "utf8", "-c", script,
                 str(self.root), batch["id"], str(log)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8",
                env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")},
            )
            for _ in range(2)
        ]
        outputs = [child.communicate(timeout=60) for child in children]
        for child, (stdout, stderr) in zip(children, outputs, strict=True):
            self.assertEqual(child.returncode, 0, stderr)
            self.assertIn(stdout.strip(), {"ran", "blocked:ContractError"})
        executed = [line for line in log.read_text(encoding="utf-8").splitlines() if line]
        self.assertEqual(sorted(executed), ["r0", "r1", "r2"])
        self.reopen()
        final = BatchRunner(self.store, FakeService()).show(batch["id"])
        self.assertEqual(final["status"], "completed")
        self.assertEqual([item["status"] for item in final["items"]], ["completed"] * 3)

    def reopen(self):
        """重新打开索引，模拟另一个进程读取磁盘状态。"""
        self.store = Store(self.root)
        self.addCleanup(self.store.db.close)

    def test_budget_is_not_exceeded_across_processes(self):
        """恢复执行时按快照续计预算，不会超额消耗。"""
        batch = self.create(3, budget=Budget(max_requests=2))
        self.store.db.close()
        script = """
import sys
from contextlib import closing
from pathlib import Path
from platform_data.batch_execution import BatchRunner
from platform_data.storage import Store

class Fake:
    def execute(self, req, *, budget=None, account=None):
        from platform_data.governance import GovernanceError
        if budget is not None:
            try:
                budget.check()
            except GovernanceError as error:
                return {"execution_id": None, "status": "not_executed",
                        "reason": {"code": error.reason_code, "message": str(error)}}
            budget.spend(requests=1)
        return {"execution_id": "exec-" + req["request_id"], "status": "completed", "reason": None}

store = Store(Path(sys.argv[1]))
with closing(store.db):
    print(BatchRunner(store, Fake()).run(sys.argv[2])["status"])
"""
        for _ in range(2):
            completed = subprocess.run(
                [sys.executable, "-B", "-X", "utf8", "-c", script, str(self.root), batch["id"]],
                capture_output=True, encoding="utf-8", timeout=60,
                env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")},
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
        self.reopen()
        final = BatchRunner(self.store, FakeService()).show(batch["id"])
        self.assertEqual(final["status"], "paused")
        self.assertEqual(final["budget"]["requests"], 2)
        self.assertEqual(final["summary"]["pending"], 1)
        self.assertEqual(final["reason"]["code"], "budget_requests")

    def test_create_registers_batch_artifact(self):
        """批次以证据工件登记，初始全部项为 pending。"""
        created = self.create(3)
        self.assertEqual(created["kind"], "batch")
        self.assertEqual(created["platform"], SOURCE)
        self.assertEqual(created["operation"], "batch")
        self.assertEqual(created["status"], "pending")
        self.assertEqual([item["status"] for item in created["items"]], ["pending"] * 3)
        self.assertEqual([item["ordinal"] for item in created["items"]], [0, 1, 2])
        self.assertEqual(created["summary"]["total"], 3)
        self.assertEqual(created["summary"]["pending"], 3)
        self.assertIsNone(created["budget"])
        self.assertEqual(self.artifact(created["id"])["requests"], created["requests"])
        self.assertEqual(self.service.calls, [])

    def test_requests_from_different_sources_are_rejected(self):
        """不同来源的请求不能混进同一批次。"""
        mixed = [request("a"), {**request("b"), "source": "other"}]
        with self.assertRaises(ContractError):
            self.runner.create(mixed)
        with self.assertRaises(ContractError):
            self.runner.create([])
        with self.assertRaises(ContractError):
            self.runner.create([{"request_id": "no-source"}])

    def test_run_all_success(self):
        """全部成功时批次完成，每项保留执行标识。"""
        created = self.create(3)
        result = self.runner.run(created["id"])
        self.assertEqual(result["status"], "completed")
        self.assertIsNone(result["reason"])
        self.assertEqual([item["status"] for item in result["items"]], ["completed"] * 3)
        self.assertEqual([item["execution_id"] for item in result["items"]],
                         ["exec-1", "exec-2", "exec-3"])
        self.assertEqual(result["summary"]["completed"], 3)
        self.assertEqual([call["request_id"] for call in self.service.calls], ["r0", "r1", "r2"])

    def test_run_partial_when_some_fail(self):
        """有失败且其余完成时批次为部分完成。"""
        self.service.outcomes = [{"status": "completed"},
                                 {"status": "failed", "reason": {"code": "http_failed", "message": "x"}},
                                 {"status": "completed"}]
        result = self.runner.run(self.create(3)["id"])
        self.assertEqual(result["status"], "partial")
        self.assertEqual([item["status"] for item in result["items"]],
                         ["completed", "failed", "completed"])
        self.assertEqual(result["items"][1]["reason"]["code"], "http_failed")
        self.assertEqual(result["summary"]["failed"], 1)

    def test_run_failed_when_all_fail(self):
        """全部失败时批次为失败，而不是部分完成。"""
        self.service.outcomes = [{"status": "failed", "reason": {"code": "x", "message": "x"}}] * 2
        result = self.runner.run(self.create(2)["id"])
        self.assertEqual(result["status"], "failed")

    def test_budget_exhaustion_pauses_and_keeps_pending(self):
        """预算耗尽时停止推进，剩余项保持 pending。"""
        created = self.create(3, budget=Budget(max_requests=2))
        result = self.runner.run(created["id"])
        self.assertEqual(result["status"], "paused")
        self.assertTrue(result["reason"]["code"].startswith("budget_"))
        self.assertEqual([item["status"] for item in result["items"]],
                         ["completed", "completed", "pending"])
        self.assertEqual(result["summary"]["pending"], 1)
        # 第三项仍会进入执行服务并被前置预算检查挡住，不产生执行标识。
        self.assertEqual(len(self.service.calls), 3)
        self.assertIsNone(result["items"][2]["execution_id"])
        self.assertEqual(result["budget"]["requests"], 2)

    def test_governance_error_with_budget_code_stops_batch(self):
        """执行服务直接抛出预算错误时同样停止，并把该项留在 pending。"""
        self.service.outcomes = [GovernanceError("budget_seconds", "时间预算耗尽")]
        result = self.runner.run(self.create(2)["id"])
        self.assertEqual(result["status"], "paused")
        self.assertEqual(result["reason"]["code"], "budget_seconds")
        self.assertEqual([item["status"] for item in result["items"]], ["pending", "pending"])

    def test_non_budget_governance_error_fails_only_that_item(self):
        """非预算的治理错误只影响该项，其余继续执行。"""
        self.service.outcomes = [GovernanceError("auth_required", "会话未就绪"),
                                 {"status": "completed"}]
        result = self.runner.run(self.create(2)["id"])
        self.assertEqual(result["status"], "partial")
        self.assertEqual([item["status"] for item in result["items"]], ["failed", "completed"])
        self.assertEqual(result["items"][0]["reason"]["code"], "auth_required")

    def test_pause_then_resume_continues_without_repeating_completed(self):
        """暂停后恢复只推进剩余项，已完成项不重跑。"""
        created = self.create(3)
        artifact = self.artifact(created["id"])
        artifact["items"][0].update(status="completed", execution_id="exec-done")
        self.store.replace_artifact(created["id"], artifact)

        paused = self.runner.pause(created["id"])
        self.assertEqual(paused["status"], "paused")
        resumed = self.runner.resume(created["id"])
        self.assertEqual(resumed["status"], "pending")

        result = self.runner.run(created["id"])
        self.assertEqual(result["status"], "completed")
        self.assertEqual([call["request_id"] for call in self.service.calls], ["r1", "r2"])
        self.assertEqual(result["items"][0]["execution_id"], "exec-done")

    def test_run_after_process_interruption_skips_completed_items(self):
        """进程中断留下的运行中项转为 interrupted，已完成项不重跑。"""
        created = self.create(3)
        artifact = self.artifact(created["id"])
        artifact["items"][0].update(status="completed", execution_id="exec-first")
        artifact["items"][1].update(status="running")
        self.store.replace_artifact(created["id"], artifact)

        result = self.runner.run(created["id"])
        self.assertEqual([item["status"] for item in result["items"]],
                         ["completed", "interrupted", "completed"])
        self.assertEqual(result["status"], "partial")
        self.assertEqual([call["request_id"] for call in self.service.calls], ["r2"])

    def test_resume_retries_interrupted_items(self):
        """恢复动作显式把中断项放回待执行。"""
        created = self.create(2)
        artifact = self.artifact(created["id"])
        artifact["items"][0].update(status="interrupted",
                                    reason={"code": "interrupted", "message": "x"})
        self.store.replace_artifact(created["id"], artifact)

        resumed = self.runner.resume(created["id"])
        self.assertEqual([item["status"] for item in resumed["items"]], ["pending", "pending"])

    def test_terminal_batch_rejects_status_changes(self):
        """已结束的批次拒绝继续推进、暂停与恢复。"""
        created = self.create(1)
        self.runner.run(created["id"])
        for action in (self.runner.run, self.runner.pause, self.runner.resume):
            with self.subTest(action=action.__name__):
                with self.assertRaises(ContractError):
                    action(created["id"])

    def test_concurrent_run_only_one_proceeds(self):
        """同一批次不会被两个执行流同时推进。"""
        created = self.create(2)
        self.service.gate = Event()
        errors = []

        def advance():
            """另一个执行流在自身线程内建立存储连接并推进同一批次。"""
            store = Store(self.root)
            try:
                BatchRunner(store, self.service).run(created["id"])
            except ContractError as error:
                errors.append(error)
            finally:
                store.db.close()

        worker = Thread(target=advance, daemon=True)
        worker.start()
        for _ in range(100):
            if self.service.calls:
                break
            worker.join(0.02)
        with self.assertRaises(ContractError):
            self.runner.run(created["id"])
        self.service.gate.set()
        worker.join(10)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(len(self.service.calls), 2)

    def test_show_rejects_non_batch_evidence(self):
        """非批次工件不能被当作批次读取。"""
        identifier = self.store.save({"platform": SOURCE, "operation": "items.list",
                                      "response_body": None, "redaction": None})
        with self.assertRaises(ContractError):
            self.runner.show(identifier)
        with self.assertRaises(ContractError):
            self.runner.show("missing")
