import json
import os
import subprocess
import sys
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from platform_data.execution import ExecutionService
from platform_data.fixture_execution import RecruitmentFixture
from platform_data.storage import Store


SOURCE = "fixture-recruitment-board"
CAPABILITY = "jobs.list"
SOURCE_PATH = Path(__file__).resolve().parents[1] / "src"


@contextmanager
def closing_store(path):
    """关闭索引连接，避免临时目录中残留活动句柄。"""
    store = Store(path)
    with closing(store.db):
        yield store


class ExecutionServiceTests(unittest.TestCase):
    """通过独立应用接口验证离线执行，不依赖 CLI 或真实平台。"""

    def setUp(self):
        """为每个测试隔离状态目录和夹具路径。"""
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.state_dir = directory / "state"
        self.fixture_path = directory / "fixture.json"

    def request(self, **fields):
        """构造最小请求，可按场景增加显式选项。"""
        return {
            "version": "0.1",
            "request_id": "demo-1",
            "source": SOURCE,
            "capability": CAPABILITY,
            **fields,
        }

    def write_fixture(self, jobs):
        """写入合成的招聘板响应。"""
        self.fixture_path.write_text(json.dumps({"jobs": jobs}, ensure_ascii=False), encoding="utf-8")

    def execute(self, request):
        """使用真实本地索引与夹具适配，执行后关闭连接。"""
        with closing_store(self.state_dir) as store:
            return ExecutionService(store, RecruitmentFixture(self.fixture_path)).execute(request)

    def assert_reopened(self, result):
        """重新打开索引，不借助夹具绑定查询原执行。"""
        with closing_store(self.state_dir) as store:
            self.assertEqual(ExecutionService(store).inspect(result["execution_id"]), result)
            return store.show(result["execution_id"])

    def run_python(self, source, *arguments):
        """在同一 Python 解释器的新进程中验证磁盘上的状态。"""
        return subprocess.run(
            [sys.executable, "-B", "-X", "utf8", "-c", source, *map(str, arguments)],
            cwd=self.state_dir.parent,
            env={**os.environ, "PYTHONPATH": str(SOURCE_PATH)},
            capture_output=True,
            encoding="utf-8",
            timeout=15,
            check=False,
        )

    def test_describe_only_requires_binding(self):
        """夹具不存在时也可以发现来源与能力，不读取数据。"""
        with closing_store(self.state_dir) as store:
            description = ExecutionService(store, RecruitmentFixture(self.fixture_path)).describe()
            self.assertEqual(description["contract_version"], "0.1")
            self.assertEqual(description["source"], SOURCE)
            self.assertEqual(description["capability"], CAPABILITY)
            self.assertIs(description["catalog_required"], False)
            self.assertEqual(store.list(SOURCE), [])

    def test_widened_sample_preserves_validation_and_row_evidence(self):
        """宽采样不放宽硬条件，被拒的原始行和原因仍可追溯。"""
        jobs = [
            {"id": "j1", "title": "JAVA 开发"},
            {"id": "j2", "title": "Go 开发"},
            {"id": "j3"},
            "不是记录",
            {"id": "", "title": "Java"},
            {"id": "j6", "title": 73},
        ]
        self.write_fixture(jobs)
        request = self.request(parameters={"title_contains": "Java"}, allow_scope_widening=True)
        result = self.execute(request)

        self.assertEqual(result["contract_version"], "0.1")
        self.assertEqual(result["request"], request)
        self.assertEqual(result["mode"], "fixture")
        self.assertEqual(result["status"], "completed")
        self.assertIsNone(result["reason"])
        selection = {"title_contains": "Java"}
        self.assertEqual(result["requested_scope"], {"source": SOURCE, "selection": selection})
        self.assertEqual(result["effective_scope"], {
            "source": SOURCE, "selection": {}, "local_selection": selection, "window": "fixture",
        })
        self.assertEqual(result["observed_scope"], {"window": "fixture", "record_count": 6, "complete": True})
        self.assertEqual([item["code"] for item in result["scope_deviations"]], ["scope_widened"])
        self.assertEqual(result["counts"], {"observed": 6, "accepted": 1, "rejected": 5})
        self.assertEqual(result["disposition"], "partially_accepted")
        self.assertCountEqual(
            [(item["kind"], item["provenance"], item["evidence_id"]) for item in result["evidence"]],
            [(kind, "synthetic", result["execution_id"]) for kind in ("provider_raw", "normalized")],
        )

        evidence = self.assert_reopened(result)
        raw = json.loads(evidence["response_body"])
        self.assertEqual(raw, {"jobs": jobs})
        expected = [
            ("accepted", "hard_condition", "passed", "matched"),
            ("rejected", "hard_condition", "mismatch", "title_mismatch"),
            ("rejected", "hard_condition", "unverified", "title_unverified"),
            ("rejected", "data_quality", "invalid", "invalid_record"),
            ("rejected", "data_quality", "invalid", "invalid_record_id"),
            ("rejected", "data_quality", "invalid", "invalid_title"),
        ]
        self.assertEqual(len(result["observations"]), len(expected))
        pairs = zip(result["observations"], expected, strict=True)
        for index, (row, (disposition, kind, status, code)) in enumerate(pairs):
            with self.subTest(row_index=index):
                self.assertEqual(row["row_index"], index)
                if disposition == "accepted":
                    self.assertEqual(row["record"], jobs[index])
                else:
                    self.assertIn("record", row)
                self.assertEqual(row["disposition"], disposition)
                self.assertEqual(row["validation"]["kind"], kind)
                self.assertEqual(row["validation"]["status"], status)
                self.assertEqual(row["validation"]["code"], code)
                reference = row["evidence"]
                self.assertEqual(reference["evidence_id"], result["execution_id"])
                self.assertEqual(reference["path"], ["jobs", index])
                field, offset = reference["path"]
                self.assertEqual(raw[field][offset], jobs[index])

    def test_unfiltered_request_defaults_do_not_change_original_request(self):
        """不指定参数或放宽标志时，仍可获取无目录的样本。"""
        self.write_fixture([{"id": "j1", "title": "无关标题"}])
        request = self.request()
        result = self.execute(request)
        self.assertEqual(result["request"], request)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["requested_scope"]["selection"], {})
        self.assertEqual(result["scope_deviations"], [])
        self.assertEqual(result["counts"], {"observed": 1, "accepted": 1, "rejected": 0})
        self.assertEqual(result["disposition"], "all_accepted")

    def test_empty_sample_is_distinct_from_all_rejected(self):
        """有运行证据的零观测与观测后零采纳有不同结论。"""
        cases = [
            ([], "empty", {"observed": 0, "accepted": 0, "rejected": 0}),
            ([{"id": "j1", "title": "Go 开发"}], "all_rejected", {"observed": 1, "accepted": 0, "rejected": 1}),
        ]
        for jobs, disposition, counts in cases:
            with self.subTest(disposition=disposition):
                self.write_fixture(jobs)
                result = self.execute(self.request(parameters={"title_contains": "Java"}, allow_scope_widening=True))
                self.assertEqual(result["status"], "completed")
                self.assertIsNone(result["reason"])
                self.assertEqual(result["disposition"], disposition)
                self.assertEqual(result["counts"], counts)
                self.assertEqual(len(result["observations"]), counts["observed"])
                self.assert_reopened(result)

    def test_strict_requests_are_rejected_before_reading_fixture(self):
        """不存在的路径不应掩盖严格请求的范围拒绝原因。"""
        for scope_option in ({}, {"allow_scope_widening": False}):
            with self.subTest(scope_option=scope_option):
                request = self.request(parameters={"title_contains": "Java"}, **scope_option)
                with patch.object(RecruitmentFixture, "read_fixture", side_effect=AssertionError("不应读取夹具")):
                    result = self.execute(request)
                self.assertEqual(result["request"], request)
                self.assertEqual(result["status"], "not_executed")
                self.assertEqual(result["reason"]["code"], "scope_widening_not_allowed")
                for field in ("effective_scope", "observed_scope", "counts", "disposition"):
                    self.assertIsNone(result[field], field)
                self.assertEqual(result["observations"], [])
                self.assertIsNone(self.assert_reopened(result)["response_body"])

    def test_decode_and_shape_errors_are_not_empty_samples(self):
        """解码失败和列表结构错误都保留失败，而非确认空样本。"""
        for body in ('{"jobs":[', '{"jobs":{}}', '{}'):
            with self.subTest(body=body):
                self.fixture_path.write_text(body, encoding="utf-8")
                result = self.execute(self.request())
                self.assertEqual(result["status"], "failed")
                self.assertEqual(result["reason"]["code"], "parse_failed")
                for field in ("observed_scope", "counts", "disposition"):
                    self.assertIsNone(result[field], field)
                self.assertEqual(result["observations"], [])
                self.assert_reopened(result)

    def test_repeated_request_preserves_distinct_execution_history(self):
        """重复同一请求不覆盖以前的执行和工件。"""
        request = self.request()
        first_jobs = [{"id": "first", "title": "首个样本"}]
        self.write_fixture(first_jobs)
        first = self.execute(request)
        self.write_fixture([{"id": "second", "title": "后续样本"}])
        second = self.execute(request)

        self.assertNotEqual(first["execution_id"], second["execution_id"])
        self.assertEqual(json.loads(self.assert_reopened(first)["response_body"]), {"jobs": first_jobs})
        self.assert_reopened(second)

    def test_execution_accepts_a_non_recruitment_binding(self):
        """核心执行不假定列表路径、记录字段或验证规则属于招聘。"""
        source = "fixture-sensor"
        capability = "measurements.list"
        measurement = {"measurement": "23 C"}
        scope = {"source": source, "selection": {}}

        class MeasurementBinding:
            """只为测试提供非招聘样本的最小绑定。"""

            def describe(self):
                """声明测量列表能力与规则版本。"""
                return {"source": source, "capability": capability, "catalog_required": False, "rules_revision": "sensor-1"}

            def plan(self, parameters):
                """按请求原样取样，不需要范围偏移。"""
                return scope, {**scope, "window": "fixture"}, []

            def read_fixture(self):
                """返回合成测量响应。"""
                return json.dumps({"entries": [measurement]})

            def observe(self, body, parameters):
                """从非招聘路径定位测量记录。"""
                record = json.loads(body)["entries"][0]
                yield ["entries", 0], record, {"kind": "data_quality", "status": "passed", "code": "quality_passed"}

        with closing_store(self.state_dir) as store:
            result = ExecutionService(store, MeasurementBinding()).execute(self.request(source=source, capability=capability))

        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["disposition"], "all_accepted")
        self.assertEqual(result["rules_revision"], "sensor-1")
        row, = result["observations"]
        self.assertEqual(row["record"], measurement)
        self.assertEqual(row["evidence"], {"evidence_id": result["execution_id"], "path": ["entries", 0]})
        self.assertEqual(json.loads(self.assert_reopened(result)["response_body"]), {"entries": [measurement]})

    def test_process_exit_after_raw_checkpoint_is_inspectable(self):
        """采集工件写入后退出进程，重开仍可核验未提交状态。"""
        jobs = [{"id": "j1", "title": "JAVA 开发"}]
        self.write_fixture(jobs)
        request = self.request(parameters={"title_contains": "Java"}, allow_scope_widening=True)
        crashed = self.run_python(
            """
import json
import os
import sys
from pathlib import Path
from unittest.mock import patch
from platform_data.execution import ExecutionService
from platform_data.fixture_execution import RecruitmentFixture
from platform_data.storage import Store

service = ExecutionService(Store(sys.argv[1]), RecruitmentFixture(Path(sys.argv[2])))
with patch.object(ExecutionService, "_complete", new=lambda *args: os._exit(73)):
    service.execute(json.loads(sys.argv[3]))
""",
            self.state_dir, self.fixture_path, json.dumps(request),
        )
        self.assertEqual(crashed.returncode, 73, f"{crashed.stdout}\n{crashed.stderr}")

        inspected = self.run_python(
            """
import json
import sys
from platform_data.execution import ExecutionService
from platform_data.storage import Store

store = Store(sys.argv[1])
identifiers = [item["id"] for item in store.list(sys.argv[2])]
identifier, = identifiers
result = ExecutionService(store).inspect(identifier)
print(json.dumps({"id": identifier, "result": result, "artifact": store.show(identifier)}))
""",
            self.state_dir, SOURCE,
        )
        self.assertEqual(inspected.returncode, 0, f"{inspected.stdout}\n{inspected.stderr}")
        reopened = json.loads(inspected.stdout)
        result = reopened["result"]
        self.assertEqual(result["execution_id"], reopened["id"])
        self.assertEqual(result["status"], "incomplete")
        self.assertEqual(result["reason"]["code"], "execution_not_committed")
        self.assertIsNone(result["counts"])
        self.assertIsNone(result["disposition"])
        self.assertEqual(result["observations"], [])
        self.assertEqual(
            [(item["kind"], item["provenance"], item["evidence_id"]) for item in result["evidence"]],
            [("provider_raw", "synthetic", reopened["id"])],
        )
        self.assertEqual(json.loads(reopened["artifact"]["response_body"]), {"jobs": jobs})
