"""B2 验收：Flexport 来源字段映射（flexport-v1）。"""

import unittest
from contextlib import closing
from pathlib import Path

from platform_data import api
from upper.execution_read import read_execution
from upper.flexport import MAPPING_VERSION, SOURCE, map_execution, map_record


REAL_STATE = Path.home() / ".platform-data"
FLEXPORT_EXECUTION = "9787518f78754e51b3df9ffce43c9143"


def record(**overrides):
    """构造一条真实形状的 normalized 记录。"""
    payload = {
        "id": 8009198,
        "title": "Account Executive ",
        "location": {"name": "Atlanta, Georgia, United States"},
        "absolute_url": "https://job-boards.greenhouse.io/flexport/jobs/8009198",
        "content": "&lt;div&gt;&lt;p&gt;Build &amp;amp; ship.&lt;/p&gt;&lt;/div&gt;",
        "company_name": "Flexport",
    }
    payload.update(overrides)
    return payload


class FieldMappingTests(unittest.TestCase):
    """基础字段映射：类型、清洗与未知字段。"""

    def test_maps_every_field(self):
        """真实形状的记录映射为稳定业务字段。"""
        mapped = map_record(record())
        self.assertTrue(mapped["ok"])
        job = mapped["job"]
        self.assertEqual(job["source"], SOURCE)
        self.assertEqual(job["mapping_version"], MAPPING_VERSION)
        self.assertEqual(job["source_job_id"], "8009198")
        self.assertEqual(job["title"], "Account Executive")
        self.assertEqual(job["company_name"], "Flexport")
        self.assertEqual(job["location_text"], "Atlanta, Georgia, United States")
        self.assertEqual(job["city"], "Atlanta")
        self.assertEqual(job["job_url"], "https://job-boards.greenhouse.io/flexport/jobs/8009198")
        self.assertEqual(job["jd_text"], "Build & ship.")
        self.assertIsNone(job["salary"])
        self.assertIsNone(job["experience"])
        self.assertIsNone(job["education"])

    def test_integer_identifier_keeps_precision(self):
        """整数标识转字符串且不丢精度。"""
        self.assertEqual(map_record(record(id=80091981234567))["job"]["source_job_id"],
                         "80091981234567")
        self.assertEqual(map_record(record(id="8009198"))["job"]["source_job_id"], "8009198")

    def test_location_object_and_city_alias(self):
        """地点对象取原文；命中别名表时转中文。"""
        self.assertEqual(map_record(record(location={"name": "Shanghai, China"}))["job"]["city"], "上海")
        job = map_record(record(location={"name": "Berlin, Germany"}))["job"]
        self.assertEqual((job["location_text"], job["city"]), ("Berlin, Germany", "Berlin"))

    def test_jd_cleaning_preserves_structure(self):
        """JD 还原实体与标签，保留段落与列表项边界。"""
        mapped = map_record(record(content="&lt;ul&gt;&lt;li&gt;A&amp;B&lt;/li&gt;&lt;li&gt;C&lt;/li&gt;&lt;/ul&gt;"))
        self.assertEqual(mapped["job"]["jd_text"], "A&B" + chr(10) + "C")

    def test_url_whitelist_normalizes_host(self):
        """链接只接受白名单主机，并统一到规范主机。"""
        mapped = map_record(record(absolute_url="https://boards.greenhouse.io/flexport/jobs/1/"))
        self.assertEqual(mapped["job"]["job_url"], "https://job-boards.greenhouse.io/flexport/jobs/1")

    def test_unprovided_fields_stay_null(self):
        """来源不提供薪资、经验、学历时保持 null，标题原样保留不解析。"""
        job = map_record(record(title="Senior Java 30k-50k 本科"))["job"]
        self.assertIsNone(job["salary"])
        self.assertIsNone(job["experience"])
        self.assertIsNone(job["education"])
        self.assertEqual(job["title"], "Senior Java 30k-50k 本科")


class AnomalyTests(unittest.TestCase):
    """异常数据：区分整条无法映射与字段级诊断。"""

    def test_record_level_failures(self):
        """整条无法映射时给出明确原因码。"""
        cases = [
            (None, "invalid_record"),
            ("not-a-dict", "invalid_record"),
            (record(id=None), "invalid_record_id"),
            (record(id=True), "invalid_record_id"),
            (record(id=1.5), "invalid_record_id"),
            (record(id="abc"), "invalid_record_id"),
            (record(title="   "), "invalid_title"),
            (record(title=None), "invalid_title"),
        ]
        for payload, code in cases:
            with self.subTest(code=code):
                mapped = map_record(payload)
                self.assertFalse(mapped["ok"])
                self.assertEqual(mapped["reason"]["code"], code)
                self.assertTrue(mapped["reason"]["message"])

    def test_field_level_diagnostics_keep_the_record(self):
        """字段问题只产生诊断，不丢弃整条岗位。"""
        cases = [
            (record(location=None), "location_missing"),
            (record(location={}), "location_name_missing"),
            (record(location=[]), "location_shape_unexpected"),
            (record(location={"name": "   "}), "location_name_missing"),
            (record(absolute_url=None), "job_url_missing"),
            (record(absolute_url="http://job-boards.greenhouse.io/flexport/jobs/1"), "job_url_invalid"),
            (record(absolute_url="https://evil.example.com/flexport/jobs/1"), "job_url_invalid"),
            (record(absolute_url="https://job-boards.greenhouse.io/flexport/jobs/abc"), "job_url_invalid"),
            (record(content=None), "jd_missing"),
            (record(content="   "), "jd_empty"),
        ]
        for payload, code in cases:
            with self.subTest(code=code):
                mapped = map_record(payload)
                self.assertTrue(mapped["ok"])
                self.assertIn(code, mapped["diagnostics"])

    def test_empty_jd_does_not_block_other_fields(self):
        """空正文保留为空，其他字段照常映射。"""
        job = map_record(record(content=None))["job"]
        self.assertIsNone(job["jd_text"])
        self.assertEqual(job["source_job_id"], "8009198")
        self.assertEqual(job["company_name"], "Flexport")

    def test_missing_company_and_location_are_null(self):
        """缺失的公司与地点保持 null，不伪造。"""
        job = map_record(record(company_name=None, location=None))["job"]
        self.assertIsNone(job["company_name"])
        self.assertIsNone(job["location_text"])
        self.assertIsNone(job["city"])

    def test_special_characters_survive(self):
        """标题只去空白，不改变来源文本。"""
        job = map_record(record(title="  R&D 工程师（上海）· 远程  "))["job"]
        self.assertEqual(job["title"], "R&D 工程师（上海）· 远程")


class ExecutionMappingTests(unittest.TestCase):
    """整次执行的汇总统计。"""

    def test_counts_and_failures(self):
        """汇总区分映射成功、整条失败与字段缺失。"""
        execution = {
            "execution_id": "exec-1",
            "accepted": [
                {"row_index": 0, "record": record(), "evidence_id": "e1", "observed_at": "t1"},
                {"row_index": 1, "record": record(id=2, location=None), "evidence_id": "e1",
                 "observed_at": "t2"},
                {"row_index": 2, "record": record(id=3), "evidence_id": "e2", "observed_at": "t3"},
            ],
        }
        mapped = map_execution(execution)
        self.assertEqual(mapped["execution_id"], "exec-1")
        self.assertEqual(mapped["mapping_version"], MAPPING_VERSION)
        self.assertEqual(len(mapped["records"]), 3)
        self.assertEqual(mapped["failures"], [])
        self.assertEqual(mapped["stats"]["mapped"], 3)
        self.assertEqual(mapped["stats"]["unique_ids"], 3)
        self.assertEqual(mapped["stats"]["duplicate_ids"], 0)
        self.assertEqual(mapped["stats"]["field_missing"], {"location_text": 1, "city": 1})
        self.assertEqual(mapped["records"][1]["row_index"], 1)
        self.assertEqual(mapped["records"][1]["evidence_id"], "e1")

    def test_duplicate_identifier_is_counted(self):
        """同一执行内重复标识计入统计，不静默丢弃。"""
        execution = {"execution_id": "exec-2", "accepted": [
            {"row_index": 0, "record": record(), "evidence_id": "e1", "observed_at": "t1"},
            {"row_index": 1, "record": record(), "evidence_id": "e1", "observed_at": "t2"},
        ]}
        stats = map_execution(execution)["stats"]
        self.assertEqual((stats["mapped"], stats["unique_ids"], stats["duplicate_ids"]), (2, 1, 1))

    def test_record_failure_is_reported_with_position(self):
        """整条失败带行号与证据引用，便于回溯。"""
        execution = {"execution_id": "exec-3", "accepted": [
            {"row_index": 5, "record": record(id=None), "evidence_id": "e9", "observed_at": "t"},
        ]}
        mapped = map_execution(execution)
        self.assertEqual(mapped["records"], [])
        self.assertEqual(mapped["stats"]["failed"], 1)
        self.assertEqual(mapped["failures"][0]["row_index"], 5)
        self.assertEqual(mapped["failures"][0]["evidence_id"], "e9")
        self.assertEqual(mapped["failures"][0]["code"], "invalid_record_id")


class RealSampleMappingTests(unittest.TestCase):
    """用 B1 已验证的真实执行核对 226 条记录，不重新发起请求。"""

    @classmethod
    def setUpClass(cls):
        """真实样本缺失时跳过，并说明跳过不等于通过。"""
        if not (REAL_STATE / "index.sqlite3").exists():
            raise unittest.SkipTest("本机没有已保存的 platform-data 状态目录")
        store = api.open_store(REAL_STATE)
        try:
            api.inspect(store, FLEXPORT_EXECUTION)
        except (ValueError, KeyError) as error:
            raise unittest.SkipTest(f"未找到真实执行样本：{error}") from error
        finally:
            store.db.close()

    def test_real_sample_statistics(self):
        """226 条记录全部映射，字段类型与统计一致。"""
        store = api.open_store(REAL_STATE)
        with closing(store.db):
            execution = read_execution(store, FLEXPORT_EXECUTION)
        mapped = map_execution(execution)
        stats = mapped["stats"]
        self.assertEqual(stats["total"], 226)
        self.assertEqual(stats["mapped"], 226)
        self.assertEqual(stats["failed"], 0)
        self.assertEqual(stats["unique_ids"], 226)
        self.assertEqual(stats["duplicate_ids"], 0)
        self.assertEqual(stats["city_recognized"], 226)
        self.assertEqual(stats["city_unrecognized"], 0)
        self.assertEqual(stats["job_url_valid"], 226)
        self.assertEqual(stats["job_url_invalid"], 0)
        self.assertEqual(stats["jd_empty"], 0)
        self.assertEqual(stats["field_missing"], {})
        self.assertEqual(stats["diagnostics"], {"city_not_in_alias_table": 226})

        job = mapped["records"][0]["job"]
        self.assertEqual(job["source_job_id"], "8009198")
        self.assertIsInstance(job["source_job_id"], str)
        self.assertEqual(job["title"], "Account Executive")
        self.assertEqual(job["location_text"], "Atlanta, Georgia, United States")
        self.assertTrue(job["job_url"].startswith("https://job-boards.greenhouse.io/flexport/jobs/"))
        self.assertIn(chr(10), job["jd_text"])
        self.assertNotIn("&lt;", job["jd_text"])
        self.assertNotIn("<div", job["jd_text"])
