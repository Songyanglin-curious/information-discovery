"""阶段 A 接入边界验收：上层只经 platform-data 公开 API 使用能力层。"""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from upper.handle import open_handle


SOURCE = "fixture-recruitment-board"
STUB = Path(__file__).with_name("upper_boss_stub.py")
UPPER = Path(__file__).resolve().parents[1] / "upper"


def request(identifier="upper-1"):
    """构造一条最小获取请求。"""
    return {"version": "0.1", "request_id": identifier, "source": SOURCE,
            "capability": "jobs.list", "parameters": {}}


class UpperContractTests(unittest.TestCase):
    """验证 A-01 至 A-12：接入、追溯、隔离与暂停门禁。"""

    def setUp(self):
        """在仓库外的隔离目录准备状态目录与夹具。"""
        self.outside = Path(self.enterContext(TemporaryDirectory()))
        self.state = self.outside / "state"
        self.fixture = self.outside / "fixture.json"
        self.fixture.write_text(json.dumps({"jobs": [
            {"id": "j1", "title": "Java 开发"},
            {"title": "缺少标识的记录"},
        ]}, ensure_ascii=False), encoding="utf-8")
        self.log = self.outside / "boss-calls.log"
        self.log.write_text("", encoding="utf-8")
        self.enterContext(self._env())

    def _env(self):
        """给受控 CLI 替身注入调用日志路径。"""
        class _Env:
            """临时环境变量上下文。"""

            def __enter__(inner):
                """记录并设置环境变量。"""
                inner.saved = os.environ.get("UPPER_BOSS_STUB_LOG")
                os.environ["UPPER_BOSS_STUB_LOG"] = str(self.log)

            def __exit__(inner, *_args):
                """还原环境变量。"""
                if inner.saved is None:
                    os.environ.pop("UPPER_BOSS_STUB_LOG", None)
                else:
                    os.environ["UPPER_BOSS_STUB_LOG"] = inner.saved
                return False

        return _Env()

    def handle(self):
        """打开夹具来源的执行会话。"""
        return open_handle(self.state, "fixture", path=self.fixture)

    def test_a01_a02_capability_discovery(self):
        """A-01/A-02：经公开工厂构造，能读到来源与能力声明。"""
        with self.handle() as handle:
            described = handle.describe("jobs.list")
            self.assertEqual(handle.source, "fixture")
            self.assertEqual(described["source"], SOURCE)
            self.assertEqual(described["capability"], "jobs.list")
            self.assertFalse(described["catalog_required"])
            self.assertEqual(described["contract_version"], "0.1")
            self.assertEqual(handle.session()["state"], "NOT_REQUIRED")
            self.assertFalse(handle.access()["configured_paused"])

    def test_a03_a04_fixture_execution_has_stable_id(self):
        """A-03/A-04：受控获取成功并返回可复用的执行标识。"""
        with self.handle() as handle:
            result = handle.execute(request())
            self.assertEqual(result["status"], "completed")
            self.assertEqual(result["counts"], {"observed": 2, "accepted": 1, "rejected": 1})
            self.assertEqual(result["disposition"], "partially_accepted")
            self.assertEqual(result["execution_id"], handle.inspect(result["execution_id"])["execution_id"])

    def test_a05_cross_process_inspect(self):
        """A-05：原调用进程结束后，新进程仍能按执行标识复核。"""
        with self.handle() as handle:
            execution_id = handle.execute(request())["execution_id"]
        script = """
import json, sys
from upper.handle import open_handle

with open_handle(sys.argv[1], "fixture", path=sys.argv[2]) as handle:
    execution = handle.inspect(sys.argv[3])
print(json.dumps({"status": execution["status"], "execution_id": execution["execution_id"],
                  "rows": len(execution["observations"])}, ensure_ascii=False))
"""
        completed = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", "-c", script,
             str(self.state), str(self.fixture), execution_id],
            cwd=str(Path(__file__).resolve().parents[1]), capture_output=True,
            encoding="utf-8", timeout=60, check=False,
            env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])},
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        reopened = json.loads(completed.stdout)
        self.assertEqual(reopened["status"], "completed")
        self.assertEqual(reopened["execution_id"], execution_id)
        self.assertEqual(reopened["rows"], 2)

    def test_a06_evidence_references_are_traceable(self):
        """A-06：证据引用可解析，且上层不解释内部路径。"""
        with self.handle() as handle:
            execution = handle.inspect(handle.execute(request())["execution_id"])
            kinds = [reference["kind"] for reference in execution["evidence"]]
            self.assertEqual(kinds, ["provider_raw", "normalized"])
            identifiers = {reference["evidence_id"] for reference in execution["evidence"]}
            self.assertEqual(len(identifiers), 1)
            normalized = next(item for item in execution["evidence"] if item["kind"] == "normalized")
            self.assertEqual(normalized["derived_from"], [next(
                item["evidence_id"] for item in execution["evidence"] if item["kind"] == "provider_raw")])
            for observation in execution["observations"]:
                self.assertIn(observation["evidence"]["evidence_id"], identifiers)
                self.assertIsInstance(observation["disposition"], str)
                self.assertIn(observation["validation"]["status"], {"passed", "invalid", "mismatch", "unverified"})

    def test_a07_upper_never_reads_platform_storage(self):
        """A-07：上层代码不引用 platform-data 的数据库、状态目录或内部路径。"""
        import ast

        for path in UPPER.rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            modules = {alias.name for node in ast.walk(tree)
                       if isinstance(node, (ast.Import, ast.ImportFrom))
                       for alias in node.names}
            names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
            attributes = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
            for forbidden in ("artifact_path", "response_body"):
                self.assertNotIn(forbidden, names | attributes, f"{path.name} 引用了 {forbidden}")
            # 只有业务持久化模块可以直连 SQLite；它写的是自己的业务库。
            if path.name != "business.py":
                self.assertNotIn("sqlite3", modules, path.name)
        self.assertNotIn(".platform-data", (UPPER / "business.py").read_text(encoding="utf-8"),
                         "业务库不得指向 platform-data 状态目录")

    def test_a08_a10_a12_isolation_from_providers_and_business(self):
        """A-08/A-10：不导入 Provider、不复制治理；A-12：阶段 A 模块不含业务模型。"""
        governance = ("boss_cli_execution", "flexport_execution", "fixture_execution",
                      "platform_data.acquire", "platform_data.governance", "platform_data.storage",
                      "reserve(", "access_status", "minimum_interval")
        for path in UPPER.rglob("*.py"):
            source = path.read_text(encoding="utf-8")
            for name in governance:
                self.assertNotIn(name, source, f"{path.name} 出现 {name}")
        # 阶段 A 的两个模块只做接入与读取；业务字段从 B2 起由来源映射模块提供。
        for path in (UPPER / "handle.py", UPPER / "execution_read.py"):
            source = path.read_text(encoding="utf-8")
            for name in ("job_record", "job_observation", "company", "finding"):
                self.assertNotIn(name, source, f"{path.name} 出现 {name}")
        with self.handle() as handle:
            # 只经公开 API 使用能力层；没有自建限频或冲突检测。
            self.assertTrue(hasattr(handle, "execute") and hasattr(handle, "inspect"))

    def test_a09_a11_pause_gate_blocks_without_business_call(self):
        """A-09/A-11：会话就绪且来源暂停时，原样返回 paused_static。"""
        with open_handle(self.state, "boss", executable=(sys.executable, "-B", str(STUB)),
                         data_dir=self.outside / "boss-data") as handle:
            self.assertEqual(handle.session()["state"], "READY")
            result = handle.execute({"version": "0.1", "request_id": "gate", "source": "boss",
                                     "capability": "jobs.search", "parameters": {"query": "Java"}})
        self.assertEqual(result["status"], "not_executed")
        self.assertEqual(result["reason"]["code"], "paused_static")
        self.assertIn("暂停", result["reason"]["message"])
        calls = [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines() if line]
        self.assertTrue(calls, "会话探测应当运行本地诊断")
        self.assertTrue(all(call[-1:] == ["doctor"] for call in calls), calls)
        self.assertFalse(any("search" in call for call in calls), calls)
