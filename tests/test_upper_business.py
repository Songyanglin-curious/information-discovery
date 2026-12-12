"""B3 验收：招聘领域模型与持久化。"""

import json
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from platform_data import api
from upper.business import SCHEMA, SCHEMA_VERSION, find_job, import_execution, open_business
from upper.execution_read import read_execution
from upper.flexport import MAPPING_VERSION, SOURCE


REAL_STATE = Path.home() / ".platform-data"
FLEXPORT_EXECUTION = "9787518f78754e51b3df9ffce43c9143"


def job_record(identifier=8009198, **overrides):
    """构造一条 Flexport 形状的 normalized 记录。"""
    payload = {
        "id": identifier,
        "title": "Account Executive",
        "location": {"name": "Atlanta, Georgia, United States"},
        "absolute_url": f"https://job-boards.greenhouse.io/flexport/jobs/{identifier}",
        "content": "&lt;p&gt;Build &amp;amp; ship.&lt;/p&gt;",
        "company_name": "Flexport",
    }
    payload.update(overrides)
    return payload


def execution(execution_id, rows, *, observed_at="2026-12-12T00:00:00+00:00",
              status="completed", sample="all_accepted", counts=None):
    """构造 B1 读取结果的形状。"""
    accepted = [{"row_index": index, "record": record, "observed_at": observed_at,
                 "evidence_id": f"ev-{execution_id}-{index}"}
                for index, record in enumerate(rows)]
    counts = counts or {"observed": len(accepted), "accepted": len(accepted), "rejected": 0}
    return {
        "execution_id": execution_id,
        "status": status,
        "mode": "live",
        "sample": sample,
        "counts": counts,
        "scope": {"requested": {"source": SOURCE, "selection": {}},
                  "effective": {"source": SOURCE, "selection": {}, "window": "jobs.list"},
                  "observed": {"window": "jobs.list", "record_count": counts["observed"],
                               "complete": True}},
        "accepted": accepted,
        "rejected": [],
        "evidence": [],
    }


class PersistenceTestCase(unittest.TestCase):
    """每个用例使用独立的业务库文件。"""

    def setUp(self):
        """在仓库外建立临时库。"""
        self.outside = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.outside / "business.sqlite3"
        self.connection = self.enterContext(closing(open_business(self.path)))

    def rows(self, table):
        """按表读取全部行。"""
        return [dict(row) for row in self.connection.execute(f"SELECT * FROM {table} ORDER BY id")]


class SchemaTests(PersistenceTestCase):
    """结构与约束。"""

    def test_schema_version_and_foreign_keys(self):
        """结构版本、外键开关与表齐全。"""
        self.assertEqual(self.connection.execute("PRAGMA user_version").fetchone()[0],
                         SCHEMA_VERSION)
        self.assertEqual(self.connection.execute("PRAGMA foreign_keys").fetchone()[0], 1)
        tables = {row["name"] for row in self.connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'")}
        self.assertEqual(tables, {"job", "job_observation", "job_import"})
        self.assertTrue(SCHEMA.exists())

    def test_rejects_unknown_schema_version(self):
        """结构版本不匹配时拒绝打开。"""
        other = self.outside / "other.sqlite3"
        connection = sqlite3.connect(other, isolation_level=None)
        connection.execute("PRAGMA user_version = 99")
        connection.close()
        with self.assertRaises(ValueError):
            open_business(other)


class BasicPersistenceTests(PersistenceTestCase):
    """A. 基础持久化。"""

    def test_creates_job_observation_and_import(self):
        """一次导入产生岗位、观测与导入记录。"""
        result = import_execution(self.connection, execution("exec-1", [job_record()]))
        self.assertEqual(result["status"], "imported")
        self.assertEqual((result["jobs_created"], result["jobs_updated"], result["observations"]),
                         (1, 0, 1))
        job = self.rows("job")[0]
        self.assertEqual((job["source"], job["source_job_id"]), (SOURCE, "8009198"))
        self.assertEqual(job["city_text"], "Atlanta")
        self.assertEqual(job["jd_text"], "Build & ship.")
        self.assertEqual(job["mapping_version"], MAPPING_VERSION)
        observation = self.rows("job_observation")[0]
        self.assertEqual(observation["job_id"], job["id"])
        self.assertEqual(observation["evidence_id"], "ev-exec-1-0")
        self.assertEqual(observation["record_index"], 0)
        imported = self.rows("job_import")[0]
        self.assertEqual((imported["source"], imported["execution_id"]), (SOURCE, "exec-1"))
        self.assertEqual(json.loads(imported["counts_json"]),
                         {"observed": 1, "accepted": 1, "rejected": 0})

    def test_foreign_key_is_enforced(self):
        """外键约束生效。"""
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute(
                "INSERT INTO job_observation (job_id, source, source_job_id, execution_id,"
                " record_index, mapping_version, snapshot_json, imported_at)"
                " VALUES (999, 's', 'j', 'e', 0, 'v', '{}', 't')")

    def test_long_jd_is_not_truncated(self):
        """长 JD 正文完整保存。"""
        text = "长正文" * 20000
        import_execution(self.connection, execution("exec-long", [job_record(content=text)]))
        stored = self.rows("job")[0]["jd_text"]
        self.assertEqual(len(stored), len(text))
        self.assertEqual(stored, text)

    def test_snapshot_is_complete_json(self):
        """快照保存完整业务字段。"""
        import_execution(self.connection, execution("exec-snap", [job_record()]))
        snapshot = json.loads(self.rows("job_observation")[0]["snapshot_json"])
        self.assertEqual(sorted(snapshot), ["city", "company_name", "education", "experience",
                                             "jd_text", "job_url", "location_text",
                                             "mapping_version", "salary", "source",
                                             "source_job_id", "title"])
        self.assertIsNone(snapshot["salary"])


class IdempotencyTests(PersistenceTestCase):
    """B. 幂等。"""

    def test_same_execution_is_not_imported_twice(self):
        """同一执行重复导入不新增记录。"""
        first = import_execution(self.connection, execution("exec-1", [job_record()]))
        second = import_execution(self.connection, execution("exec-1", [job_record()]))
        self.assertEqual(first["status"], "imported")
        self.assertEqual(second["status"], "already_imported")
        self.assertEqual(second["job_import_id"], first["job_import_id"])
        self.assertEqual((second["jobs_created"], second["observations"]), (0, 0))
        self.assertEqual(len(self.rows("job")), 1)
        self.assertEqual(len(self.rows("job_observation")), 1)
        self.assertEqual(len(self.rows("job_import")), 1)

    def test_same_job_across_executions_reuses_entity(self):
        """不同执行发现同一岗位时复用实体并新增观测。"""
        import_execution(self.connection, execution("exec-1", [job_record()],
                                                   observed_at="2026-12-12T00:00:00+00:00"))
        result = import_execution(self.connection, execution("exec-2", [job_record()],
                                                             observed_at="2026-12-13T00:00:00+00:00"))
        self.assertEqual((result["jobs_created"], result["jobs_updated"]), (0, 1))
        self.assertEqual(len(self.rows("job")), 1)
        self.assertEqual(len(self.rows("job_observation")), 2)

    def test_duplicate_identifier_in_one_execution(self):
        """同一执行内重复岗位 ID 只建一个实体，观测逐条保留。"""
        rows = [job_record(8009198), job_record(8009198, title="Account Executive II")]
        result = import_execution(self.connection, execution("exec-dup", rows))
        self.assertEqual(result["duplicates"], 1)
        self.assertEqual(len(self.rows("job")), 1)
        observations = self.rows("job_observation")
        self.assertEqual([row["record_index"] for row in observations], [0, 1])
        diagnostics = json.loads(observations[1]["diagnostics_json"])
        self.assertIn("duplicate_in_execution", diagnostics)
        self.assertEqual(observations[0]["record_index"], 0)


class HistoryTests(PersistenceTestCase):
    """C. 历史正确性。"""

    def test_newer_observation_updates_job(self):
        """较新观测更新岗位当前字段。"""
        import_execution(self.connection, execution("exec-1", [job_record(title="旧标题")],
                                                   observed_at="2026-12-12T00:00:00+00:00"))
        import_execution(self.connection, execution("exec-2", [job_record(title="新标题")],
                                                   observed_at="2026-12-13T00:00:00+00:00"))
        self.assertEqual(find_job(self.connection, SOURCE, "8009198")["title"], "新标题")

    def test_older_observation_does_not_overwrite(self):
        """较旧观测只留历史，不覆盖当前值。"""
        import_execution(self.connection, execution("exec-new", [job_record(title="新标题")],
                                                   observed_at="2026-12-13T00:00:00+00:00"))
        result = import_execution(self.connection, execution("exec-old", [job_record(title="旧标题")],
                                                             observed_at="2026-12-12T00:00:00+00:00"))
        self.assertEqual((result["jobs_created"], result["jobs_updated"]), (0, 0))
        self.assertEqual(find_job(self.connection, SOURCE, "8009198")["title"], "新标题")
        self.assertEqual(len(self.rows("job_observation")), 2)

    def test_equal_timestamp_does_not_overwrite(self):
        """时间相同的观测不覆盖当前值。"""
        import_execution(self.connection, execution("exec-1", [job_record(title="先到")],
                                                   observed_at="2026-12-12T00:00:00+00:00"))
        result = import_execution(self.connection, execution("exec-2", [job_record(title="后到")],
                                                             observed_at="2026-12-12T00:00:00+00:00"))
        self.assertEqual(result["jobs_updated"], 0)
        self.assertEqual(find_job(self.connection, SOURCE, "8009198")["title"], "先到")

    def test_history_snapshot_is_immutable(self):
        """更新岗位不改变历史快照。"""
        import_execution(self.connection, execution("exec-1", [job_record(title="旧标题")],
                                                   observed_at="2026-12-12T00:00:00+00:00"))
        before = self.rows("job_observation")[0]["snapshot_json"]
        import_execution(self.connection, execution("exec-2", [job_record(title="新标题")],
                                                   observed_at="2026-12-13T00:00:00+00:00"))
        self.assertEqual(self.rows("job_observation")[0]["snapshot_json"], before)
        self.assertEqual(json.loads(before)["title"], "旧标题")

    def test_missing_field_replaces_previous_value(self):
        """当前字段始终等于某次完整快照，缺失时置空而不是保留旧值。"""
        import_execution(self.connection, execution("exec-1", [job_record(company_name="Flexport")],
                                                   observed_at="2026-12-12T00:00:00+00:00"))
        import_execution(self.connection, execution("exec-2", [job_record(company_name=None)],
                                                   observed_at="2026-12-13T00:00:00+00:00"))
        self.assertIsNone(find_job(self.connection, SOURCE, "8009198")["company_name"])


class TransactionTests(PersistenceTestCase):
    """D. 异常与事务。"""

    def test_all_rejected_leaves_import_record(self):
        """全部拒收仍留下导入记录。"""
        read = execution("exec-rej", [], sample="all_rejected",
                         counts={"observed": 0, "accepted": 0, "rejected": 2})
        result = import_execution(self.connection, read)
        self.assertEqual((result["status"], result["observations"]), ("imported", 0))
        imported = self.rows("job_import")[0]
        self.assertEqual(imported["sample_status"], "all_rejected")
        self.assertEqual(json.loads(imported["counts_json"])["rejected"], 2)

    def test_confirmed_empty_is_recorded(self):
        """确认空样本单独记录。"""
        read = execution("exec-empty", [], sample="empty",
                         counts={"observed": 0, "accepted": 0, "rejected": 0})
        import_execution(self.connection, read)
        self.assertEqual(self.rows("job_import")[0]["sample_status"], "empty")
        self.assertEqual(self.rows("job"), [])

    def test_mapping_failure_is_recorded_with_position(self):
        """映射失败的记录写入导入摘要，不产生岗位。"""
        read = execution("exec-bad", [job_record(id=None)])
        read["accepted"][0]["record"] = {"title": "无标识"}
        result = import_execution(self.connection, read)
        self.assertEqual((result["observations"], result["failures"]), (0, 1))
        issues = json.loads(self.rows("job_import")[0]["mapping_issues_json"])
        self.assertEqual(issues["failures"][0]["code"], "invalid_record_id")
        self.assertEqual(issues["failures"][0]["row_index"], 0)
        self.assertEqual(self.rows("job"), [])

    def test_failure_mid_write_rolls_back(self):
        """写入中途异常时整体回滚。"""
        rows = [job_record(1), job_record(2), job_record(3)]
        with patch("upper.business._import_record",
                   side_effect=[("created", []), RuntimeError("写入失败")]):
            with self.assertRaises(RuntimeError):
                import_execution(self.connection, execution("exec-roll", rows))
        self.assertEqual(self.rows("job"), [])
        self.assertEqual(self.rows("job_observation"), [])
        self.assertEqual(self.rows("job_import"), [])

        result = import_execution(self.connection, execution("exec-roll", rows))
        self.assertEqual(result["status"], "imported")
        self.assertEqual(len(self.rows("job")), 3)

    def test_reimport_after_rollback_succeeds(self):
        """回滚后重新导入成功。"""
        with patch("upper.business._import_row", side_effect=RuntimeError("写入失败")):
            with self.assertRaises(RuntimeError):
                import_execution(self.connection, execution("exec-retry", [job_record()]))
        self.assertEqual(self.rows("job_import"), [])
        self.assertEqual(import_execution(self.connection, execution("exec-retry", [job_record()]))
                         ["status"], "imported")


class EvidenceTraceTests(PersistenceTestCase):
    """E. 证据追溯。"""

    def test_every_observation_is_traceable(self):
        """每条观测都能找到执行、证据、记录位置、时间与映射版本。"""
        import_execution(self.connection, execution("exec-trace", [job_record(1), job_record(2)]))
        for observation in self.rows("job_observation"):
            self.assertTrue(observation["execution_id"])
            self.assertTrue(observation["evidence_id"])
            self.assertIsInstance(observation["record_index"], int)
            self.assertTrue(observation["observed_at"].endswith("+00:00"))
            self.assertEqual(observation["mapping_version"], MAPPING_VERSION)
            self.assertIsNotNone(observation["imported_at"])


class RealSampleImportTests(unittest.TestCase):
    """真实执行 226 条记录的持久化验收；与自动化回归分开。"""

    @classmethod
    def setUpClass(cls):
        """真实样本缺失时跳过，跳过不等于通过。"""
        if not (REAL_STATE / "index.sqlite3").exists():
            raise unittest.SkipTest("本机没有已保存的 platform-data 状态目录")
        store = api.open_store(REAL_STATE)
        try:
            api.inspect(store, FLEXPORT_EXECUTION)
        except (ValueError, KeyError) as error:
            raise unittest.SkipTest(f"未找到真实执行样本：{error}") from error
        finally:
            store.db.close()

    def test_imports_226_records(self):
        """226 条记录导入为 226 岗位、226 观测、1 条导入记录。"""
        outside = Path(self.enterContext(TemporaryDirectory()))
        path = outside / "business.sqlite3"
        store = api.open_store(REAL_STATE)
        with closing(store.db):
            execution_result = read_execution(store, FLEXPORT_EXECUTION)
        with closing(open_business(path)) as connection:
            result = import_execution(connection, execution_result)
            self.assertEqual(result["status"], "imported")
            self.assertEqual(result["observations"], 226)
            self.assertEqual(result["jobs_created"], 226)
            self.assertEqual(result["failures"], 0)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM job").fetchone()[0], 226)
            self.assertEqual(connection.execute("SELECT COUNT(DISTINCT source_job_id) FROM job")
                             .fetchone()[0], 226)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM job_observation")
                             .fetchone()[0], 226)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM job_import").fetchone()[0], 1)
            self.assertEqual(connection.execute(
                "SELECT COUNT(*) FROM job_observation WHERE evidence_id IS NULL").fetchone()[0], 0)

            lengths = [len(row[0] or "") for row in connection.execute("SELECT jd_text FROM job")]
            self.assertEqual(sum(1 for length in lengths if length), 226)
            self.assertGreater(max(lengths), 0)
            self.assertLess(max(lengths), 100000)

            snapshot = json.loads(connection.execute(
                "SELECT snapshot_json FROM job_observation ORDER BY id LIMIT 1").fetchone()[0])
            self.assertEqual(snapshot["source_job_id"], "8009198")
            self.assertEqual(snapshot["city"], "Atlanta")

            second = import_execution(connection, execution_result)
            self.assertEqual(second["status"], "already_imported")
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM job_observation")
                             .fetchone()[0], 226)
        self.assertGreater(path.stat().st_size, 0)
        self.path = path
