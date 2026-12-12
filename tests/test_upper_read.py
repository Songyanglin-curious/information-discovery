"""B1 验收：经公开接口把执行结果读成上层记录。"""

import json
import sys
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from platform_data import api
from upper.execution_read import read_execution
from upper.handle import open_handle


SOURCE = "fixture-recruitment-board"
FLEXPORT_EXECUTION = "9787518f78754e51b3df9ffce43c9143"
REAL_STATE = Path.home() / ".platform-data"
STUB = Path(__file__).with_name("upper_boss_stub.py")


def request(identifier="read-1"):
    """构造一条最小获取请求。"""
    return {"version": "0.1", "request_id": identifier, "source": SOURCE,
            "capability": "jobs.list", "parameters": {}}


class ReadExecutionTests(unittest.TestCase):
    """用受控夹具验证读取契约，不依赖平台可用性。"""

    def setUp(self):
        """在仓库外的隔离目录准备状态目录与夹具。"""
        self.outside = Path(self.enterContext(TemporaryDirectory()))
        self.state = self.outside / "state"
        self.fixture = self.outside / "fixture.json"
        self.log = self.outside / "boss.log"
        self.log.write_text("", encoding="utf-8")
        self.enterContext(self._env())

    def _env(self):
        """受控 CLI 替身需要的日志路径。"""
        class _Env:
            """临时环境变量上下文。"""

            def __enter__(inner):
                """设置替身日志路径。"""
                inner.saved = __import__("os").environ.get("UPPER_BOSS_STUB_LOG")
                __import__("os").environ["UPPER_BOSS_STUB_LOG"] = str(self.log)

            def __exit__(inner, *_args):
                """还原环境。"""
                if inner.saved is None:
                    __import__("os").environ.pop("UPPER_BOSS_STUB_LOG", None)
                else:
                    __import__("os").environ["UPPER_BOSS_STUB_LOG"] = inner.saved
                return False

        return _Env()

    def write(self, jobs):
        """写入夹具。"""
        self.fixture.write_text(json.dumps({"jobs": jobs}, ensure_ascii=False), encoding="utf-8")

    def read_fixture(self):
        """执行一次夹具并在新连接中读取。"""
        with open_handle(self.state, "fixture", path=self.fixture) as handle:
            execution_id = handle.execute(request())["execution_id"]
        store = api.open_store(self.state)
        with closing(store.db):
            return read_execution(store, execution_id)

    def test_separates_accepted_and_rejected(self):
        """接受与拒收分开返回，拒收带原因码。"""
        self.write([{"id": "j1", "title": "Java 开发"}, {"title": "缺少标识"}])
        result = self.read_fixture()
        self.assertTrue(result["delivered"])
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["sample"], "partially_accepted")
        self.assertEqual(len(result["accepted"]), 1)
        self.assertEqual(len(result["rejected"]), 1)
        self.assertEqual(result["accepted"][0]["record"]["id"], "j1")
        self.assertEqual(result["rejected"][0]["validation"]["code"], "invalid_record_id")
        self.assertEqual(result["rejected"][0]["disposition"], "rejected")

    def test_confirmed_empty_is_not_failure(self):
        """确认空样本与执行失败不同。"""
        self.write([])
        result = self.read_fixture()
        self.assertTrue(result["delivered"])
        self.assertEqual(result["sample"], "empty")
        self.assertEqual(result["counts"], {"observed": 0, "accepted": 0, "rejected": 0})
        self.assertEqual((result["accepted"], result["rejected"]), ([], []))

    def test_all_rejected(self):
        """全部拒收仍是一次已交付执行。"""
        self.write([{"title": "无标识一"}, {"title": "无标识二"}])
        result = self.read_fixture()
        self.assertTrue(result["delivered"])
        self.assertEqual(result["sample"], "all_rejected")
        self.assertEqual(len(result["rejected"]), 2)

    def test_scope_counts_and_status_are_preserved(self):
        """范围、计数与执行状态原样保留。"""
        self.write([{"id": "j1", "title": "Java 开发"}])
        result = self.read_fixture()
        self.assertEqual(result["counts"], {"observed": 1, "accepted": 1, "rejected": 0})
        self.assertEqual(result["scope"]["observed"]["window"], "fixture")
        self.assertTrue(result["scope"]["observed"]["complete"])
        self.assertEqual(result["scope"]["requested"]["source"], SOURCE)
        self.assertEqual(result["mode"], "fixture")
        self.assertEqual(result["contract_version"], "0.1")
        self.assertIsNotNone(result["observed_at"]["started_at"])

    def test_evidence_reference_links_each_observation(self):
        """每条观测都能关联到顶层证据引用。"""
        self.write([{"id": "j1", "title": "Java 开发"}])
        result = self.read_fixture()
        identifiers = {reference["evidence_id"] for reference in result["evidence"]}
        self.assertTrue(identifiers)
        for row in result["accepted"] + result["rejected"]:
            self.assertIn(row["evidence_id"], identifiers)
        self.assertEqual({reference["kind"] for reference in result["evidence"]},
                         {"provider_raw", "normalized"})
        normalized = next(item for item in result["evidence"] if item["kind"] == "normalized")
        self.assertEqual(normalized["derived_from"], [
            item["evidence_id"] for item in result["evidence"] if item["kind"] == "provider_raw"])

    def test_blocked_execution_has_no_business_rows(self):
        """被治理阻断的执行不产出业务记录，并保留原因码。"""
        self.write([{"id": "j1", "title": "Java 开发"}])
        with open_handle(self.state, "boss", executable=(sys.executable, "-B", str(STUB)),
                         data_dir=self.outside / "boss-data") as handle:
            execution = handle.execute({"version": "0.1", "request_id": "gate", "source": "boss",
                                        "capability": "jobs.search", "parameters": {"query": "Java"}})
        self.assertEqual(execution["status"], "not_executed")
        store = api.open_store(self.state)
        with closing(store.db):
            result = read_execution(store, execution["execution_id"])
        self.assertFalse(result["delivered"])
        self.assertEqual(result["sample"], "unavailable")
        self.assertEqual((result["accepted"], result["rejected"]), ([], []))
        self.assertEqual(result["reason"]["code"], "paused_static")

    def test_upper_does_not_touch_internals(self):
        """读取模块的代码不引用内部路径、表名或存储实现。"""
        import ast

        tree = ast.parse(Path("upper/execution_read.py").read_text(encoding="utf-8"))
        names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
        attributes = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
        modules = {alias.name for node in ast.walk(tree)
                   if isinstance(node, (ast.Import, ast.ImportFrom))
                   for alias in node.names}
        for forbidden in ("artifact_path", "response_body"):
            self.assertNotIn(forbidden, names | attributes, forbidden)
        for forbidden in ("sqlite3", "platform_data.storage", "platform_data.execution"):
            self.assertNotIn(forbidden, modules, forbidden)


class RealFlexportReadTests(unittest.TestCase):
    """用已保存的真实 Flexport 执行验证读取，不重新发起请求。"""

    def setUp(self):
        """状态目录或执行缺失时跳过，并说明原因。"""
        if not (REAL_STATE / "index.sqlite3").exists():
            self.skipTest("本机没有已保存的 platform-data 状态目录")
        store = api.open_store(REAL_STATE)
        try:
            api.inspect(store, FLEXPORT_EXECUTION)
        except (ValueError, KeyError) as error:
            self.skipTest(f"未找到真实执行样本：{error}")
        finally:
            store.db.close()

    def test_real_flexport_execution_reads_normalized_records(self):
        """真实执行产出 226 条 accepted 记录，字段形态与来源一致。"""
        store = api.open_store(REAL_STATE)
        with closing(store.db):
            result = read_execution(store, FLEXPORT_EXECUTION)
        self.assertTrue(result["delivered"])
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["mode"], "live")
        self.assertEqual(result["counts"], {"observed": 226, "accepted": 226, "rejected": 0})
        self.assertEqual(result["sample"], "all_accepted")
        self.assertEqual(result["scope"]["observed"]["declared_total"], 226)
        self.assertEqual(len(result["accepted"]), 226)

        record = result["accepted"][0]["record"]
        self.assertEqual(sorted(record), ["absolute_url", "company_name", "content", "id",
                                          "location", "title"])
        self.assertIs(type(record["id"]), int)
        self.assertIsInstance(record["location"], dict)
        self.assertIn("name", record["location"])
        self.assertIn("&lt;", record["content"])

        identifier = result["accepted"][0]["evidence_id"]
        self.assertTrue(identifier)
        self.assertIn(identifier, {item["evidence_id"] for item in result["evidence"]})
