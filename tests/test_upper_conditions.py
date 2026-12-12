"""B4 验收：招聘业务三态判定。"""

import json
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from upper.business import import_execution, open_business
from upper.conditions import (MATCH, MISMATCH, RULES_VERSION, UNVERIFIED, judge,
                              judge_observation)
from upper.flexport import SOURCE


def snapshot(**overrides):
    """构造 B2 形状的业务快照。"""
    payload = {
        "source": SOURCE,
        "source_job_id": "8009198",
        "mapping_version": "flexport-v1",
        "title": "Java 开发工程师",
        "company_name": "Flexport",
        "location_text": "上海, 中国",
        "city": "上海",
        "job_url": "https://job-boards.greenhouse.io/flexport/jobs/8009198",
        "jd_text": "JD",
        "salary": "25-30K",
        "experience": "3-5年",
        "education": "本科",
    }
    payload.update(overrides)
    return payload


def states(result):
    """按条件名取单项状态，便于断言。"""
    return {item["condition"]: item["state"] for item in result["evaluated"]}


class TitleTests(unittest.TestCase):
    """T1：标题条件。"""

    def test_match_mismatch_unverified(self):
        """命中、未命中与缺失分别三态。"""
        self.assertEqual(states(judge(snapshot(), {"titleAny": ["java"]})), {"titleAny": MATCH})
        self.assertEqual(states(judge(snapshot(title="Golang 开发"), {"titleAny": ["java"]})),
                         {"titleAny": MISMATCH})
        self.assertEqual(states(judge(snapshot(title=None), {"titleAny": ["java"]})),
                         {"titleAny": UNVERIFIED})

    def test_word_boundary(self):
        """Java 不误配 JavaScript，但可紧邻中文。"""
        self.assertEqual(states(judge(snapshot(title="Java开发"), {"titleAny": ["java"]})),
                         {"titleAny": MATCH})
        self.assertEqual(states(judge(snapshot(title="JavaScript 工程师"), {"titleAny": ["java"]})),
                         {"titleAny": MISMATCH})


class SalaryTests(unittest.TestCase):
    """T2：薪资区间三态。"""

    def test_posting_inside_requirement(self):
        """岗位区间完全落在要求区间内为符合。"""
        for salary, bounds in [("25-30K", {"min": 20}), ("12-24K", {"min": 10, "max": 30}),
                               ("20-30K", {"min": 20, "max": 30})]:
            with self.subTest(salary=salary, bounds=bounds):
                self.assertEqual(judge(snapshot(salary=salary),
                                       {"monthlySalaryK": bounds})["state"], MATCH)

    def test_disjoint_is_mismatch(self):
        """区间完全不相交为不符合。"""
        for salary, bounds in [("12-18K", {"min": 20}), ("45-50K", {"max": 40}),
                               ("12-18K", {"min": 20, "max": 30})]:
            with self.subTest(salary=salary, bounds=bounds):
                self.assertEqual(judge(snapshot(salary=salary),
                                       {"monthlySalaryK": bounds})["state"], MISMATCH)

    def test_partial_overlap_is_unverified(self):
        """部分重叠只说明可能满足，不能算符合。"""
        for salary, bounds in [("12-24K", {"min": 20}), ("30-50K", {"max": 40}),
                               ("18-35K", {"min": 20, "max": 30})]:
            with self.subTest(salary=salary, bounds=bounds):
                result = judge(snapshot(salary=salary), {"monthlySalaryK": bounds})
                self.assertEqual(result["state"], UNVERIFIED)
                self.assertEqual(result["reason"], "condition_unverified")
                self.assertEqual(result["evaluated"][0]["reason"], "salary_partial_overlap")

    def test_missing_and_unparsable(self):
        """缺失与无法解析都是无法验证。"""
        self.assertEqual(judge(snapshot(salary=None), {"monthlySalaryK": {"min": 20}})["state"],
                         UNVERIFIED)
        self.assertEqual(judge(snapshot(salary="面议"), {"monthlySalaryK": {"min": 20}})
                         ["evaluated"][0]["reason"], "salary_unparsable")

    def test_units_and_boundaries(self):
        """单位换算与闭区间边界。"""
        self.assertEqual(judge(snapshot(salary="25K-30K 元/月"),
                               {"monthlySalaryK": {"min": 20}})["state"], MATCH)
        self.assertEqual(judge(snapshot(salary="15K-25K 元/月"),
                               {"monthlySalaryK": {"min": 20}})["state"], UNVERIFIED)
        # 周期不明的报价缺少月薪证据，按旧规则视为无法解析。
        self.assertEqual(judge(snapshot(salary="1.5万-2万"),
                               {"monthlySalaryK": {"max": 20}})
                         ["evaluated"][0]["reason"], "salary_unparsable")
        self.assertEqual(judge(snapshot(salary="20-30K"), {"monthlySalaryK": {"min": 20}})["state"],
                         MATCH)
        self.assertEqual(judge(snapshot(salary="20-30K"), {"monthlySalaryK": {"min": 21}})["state"],
                         UNVERIFIED)
        self.assertEqual(judge(snapshot(salary="20-30K"), {"monthlySalaryK": {"max": 30}})["state"],
                         MATCH)
        self.assertEqual(judge(snapshot(salary="20-30K"), {"monthlySalaryK": {"max": 29}})["state"],
                         UNVERIFIED)

    def test_actual_keeps_raw_and_interval(self):
        """结果保留原文与实际计算区间。"""
        item = judge(snapshot(salary="25-30K"), {"monthlySalaryK": {"min": 20}})["evaluated"][0]
        self.assertEqual(item["actual"],
                         {"raw": "25-30K", "minimum": "25", "maximum": "30"})
        self.assertEqual(item["expected"], {"min": 20})


class EducationTests(unittest.TestCase):
    """T3：学历层级。"""

    def test_levels(self):
        """岗位要求不高于用户上限即符合。"""
        cases = [("大专", "本科", MATCH), ("本科", "本科", MATCH), ("硕士", "本科", MISMATCH),
                 ("博士", "硕士", MISMATCH), ("不限", "大专", MATCH), ("统招本科", "本科", MATCH)]
        for requirement, ceiling, expected in cases:
            with self.subTest(requirement=requirement, ceiling=ceiling):
                self.assertEqual(judge(snapshot(education=requirement),
                                       {"maxRequiredEducation": ceiling})["state"], expected)

    def test_missing_and_unrecognized(self):
        """缺失与未登记学历都是无法验证。"""
        self.assertEqual(judge(snapshot(education=None), {"maxRequiredEducation": "本科"})
                         ["evaluated"][0]["reason"], "education_missing")
        self.assertEqual(judge(snapshot(education="MBA"), {"maxRequiredEducation": "本科"})
                         ["evaluated"][0]["reason"], "education_unrecognized")


class ExperienceTests(unittest.TestCase):
    """T4：经验区间。"""

    def test_ranges(self):
        """给定年数落在岗位区间内即符合。"""
        cases = [("3-5年", 3, MATCH), ("3-5年", 4, MATCH), ("3-5年", 2, MISMATCH),
                 ("3-5年", 6, MISMATCH), ("3年以上", 10, MATCH), ("5年以下", 2, MATCH),
                 ("经验不限", 0, MATCH), ("应届", 0, MATCH), ("应届生", 1, MISMATCH)]
        for requirement, years, expected in cases:
            with self.subTest(requirement=requirement, years=years):
                self.assertEqual(judge(snapshot(experience=requirement),
                                       {"experienceYears": years})["state"], expected)

    def test_missing_and_unparsable(self):
        """缺失与无法解析都是无法验证。"""
        self.assertEqual(judge(snapshot(experience=None), {"experienceYears": 3})["evaluated"][0]
                         ["reason"], "experience_missing")
        self.assertEqual(judge(snapshot(experience="多年"), {"experienceYears": 3})["evaluated"][0]
                         ["reason"], "experience_unparsable")


class CityTests(unittest.TestCase):
    """T5：城市匹配与别名。"""

    def test_city_states(self):
        """全等、别名与不一致。"""
        self.assertEqual(judge(snapshot(city="上海"), {"cities": ["上海"]})["state"], MATCH)
        self.assertEqual(judge(snapshot(city="上海"), {"cities": ["shanghai"]})["state"], MATCH)
        self.assertEqual(judge(snapshot(city=" 上海 "), {"cities": ["上海"]})["state"], MATCH)
        self.assertEqual(judge(snapshot(city="Atlanta"), {"cities": ["上海"]})["state"], MISMATCH)

    def test_city_missing(self):
        """缺城市为无法验证。"""
        self.assertEqual(judge(snapshot(city=None), {"cities": ["上海"]})["evaluated"][0]["reason"],
                         "city_missing")


class CombinationTests(unittest.TestCase):
    """T6/T7/T8：组合、优先级与无条件。"""

    def test_and_combination(self):
        """全部命中才符合；任一无法验证则整体无法验证。"""
        conditions = {"titleAny": ["java"], "monthlySalaryK": {"min": 20},
                      "maxRequiredEducation": "本科", "experienceYears": 3, "cities": ["上海"]}
        self.assertEqual(judge(snapshot(), conditions)["state"], MATCH)
        self.assertEqual(judge(snapshot(city="Atlanta"), conditions)["state"], MISMATCH)
        self.assertEqual(judge(snapshot(salary="12-24K"), conditions)["state"], UNVERIFIED)

    def test_mismatch_wins_over_unverified(self):
        """明确不符合优先于无法验证。"""
        result = judge(snapshot(salary=None, city="Atlanta"),
                       {"monthlySalaryK": {"min": 20}, "cities": ["上海"]})
        self.assertEqual(result["state"], MISMATCH)
        self.assertEqual(result["counts"], {MATCH: 0, MISMATCH: 1, UNVERIFIED: 1})
        self.assertEqual(result["reason"], "condition_mismatch")

    def test_no_conditions(self):
        """没有有效条件时为无法验证，不是符合。"""
        result = judge(snapshot(), {})
        self.assertEqual((result["state"], result["reason"]), (UNVERIFIED, "no_conditions"))
        self.assertEqual(result["evaluated"], [])

    def test_flexport_missing_fields(self):
        """Flexport 缺失薪资、学历、经验时三项均为无法验证。"""
        result = judge(snapshot(salary=None, education=None, experience=None),
                       {"monthlySalaryK": {"min": 20}, "maxRequiredEducation": "本科",
                        "experienceYears": 3})
        self.assertEqual(result["state"], UNVERIFIED)
        self.assertEqual(result["counts"], {MATCH: 0, MISMATCH: 0, UNVERIFIED: 3})
        self.assertEqual({item["reason"] for item in result["evaluated"]},
                         {"salary_missing", "education_missing", "experience_missing"})


class ValidationTests(unittest.TestCase):
    """条件与快照的合法性。"""

    def test_rejects_unknown_condition(self):
        """未知条件键直接拒绝。"""
        with self.assertRaises(ValueError):
            judge(snapshot(), {"companySize": 100})

    def test_rejects_bad_types(self):
        """非法参数类型与取值直接拒绝。"""
        cases = [
            {"titleAny": "java"}, {"titleAny": []}, {"titleAny": ["", "go"]},
            {"titleAny": ["java", "java"]}, {"monthlySalaryK": {}}, {"monthlySalaryK": {"min": -1}},
            {"monthlySalaryK": {"min": 30, "max": 20}}, {"monthlySalaryK": {"min": True}},
            {"monthlySalaryK": {"minimum": 20}}, {"maxRequiredEducation": "小学"},
            {"experienceYears": -1}, {"experienceYears": True}, {"cities": []},
            {"cities": ["上海", "上海"]},
        ]
        for conditions in cases:
            with self.subTest(conditions=conditions):
                with self.assertRaises(ValueError):
                    judge(snapshot(), conditions)

    def test_rejects_bad_snapshot(self):
        """快照不是字典时拒绝。"""
        with self.assertRaises(ValueError):
            judge(None, {"titleAny": ["java"]})

    def test_empty_strings_are_missing(self):
        """空白字段按缺失处理。"""
        result = judge(snapshot(title="   ", salary="  ", city=""), {"titleAny": ["java"]})
        self.assertEqual(result["evaluated"][0]["state"], UNVERIFIED)


class ObservationTests(unittest.TestCase):
    """T9/T10：历史快照、独立判定与可复现。"""

    def setUp(self):
        """在仓库外建立业务库并导入两次观测。"""
        self.outside = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.outside / "business.sqlite3"
        self.connection = self.enterContext(closing(open_business(self.path)))
        self.import_execution("exec-old", "旧标题", "2026-12-12T00:00:00+00:00")
        self.import_execution("exec-new", "新标题", "2026-12-13T00:00:00+00:00")

    def import_execution(self, execution_id, title, observed_at):
        """导入一次观测。"""
        record = {"id": 8009198, "title": title,
                  "location": {"name": "Shanghai, China"},
                  "absolute_url": "https://job-boards.greenhouse.io/flexport/jobs/8009198",
                  "content": "&lt;p&gt;JD&lt;/p&gt;", "company_name": "Flexport"}
        execution = {
            "execution_id": execution_id, "status": "completed", "mode": "live",
            "sample": "all_accepted",
            "counts": {"observed": 1, "accepted": 1, "rejected": 0},
            "scope": {"requested": {"source": SOURCE, "selection": {}},
                      "effective": {"source": SOURCE, "selection": {}, "window": "jobs.list"},
                      "observed": {"window": "jobs.list", "record_count": 1, "complete": True}},
            "accepted": [{"row_index": 0, "record": record, "evidence_id": f"ev-{execution_id}",
                          "observed_at": observed_at}],
            "rejected": [], "evidence": [],
        }
        import_execution(self.connection, execution)

    def observations(self):
        """按观测时间读取全部 Observation 行。"""
        return list(self.connection.execute(
            "SELECT * FROM job_observation ORDER BY observed_at"))

    def test_judges_historical_snapshot_not_current_job(self):
        """旧 Observation 用旧快照判定，不受 Job 当前值影响。"""
        old, new = self.observations()
        self.assertEqual(self.connection.execute("SELECT title FROM job").fetchone()[0], "新标题")
        old_result = judge_observation(old, {"titleAny": ["旧"]})
        new_result = judge_observation(new, {"titleAny": ["新"]})
        self.assertEqual(old_result["state"], MATCH)
        self.assertEqual(new_result["state"], MATCH)
        self.assertEqual(judge_observation(old, {"titleAny": ["新"]})["state"], MISMATCH)

    def test_same_observation_different_conditions(self):
        """同一 Observation 按不同条件独立判定。"""
        old = self.observations()[0]
        self.assertEqual(judge_observation(old, {"titleAny": ["旧"]})["state"], MATCH)
        self.assertEqual(judge_observation(old, {"titleAny": ["不存在"]})["state"], MISMATCH)
        self.assertEqual(judge_observation(old, {"monthlySalaryK": {"min": 20}})["state"],
                         UNVERIFIED)

    def test_result_is_traceable_and_reproducible(self):
        """结果包含追溯字段，重复判定完全一致。"""
        old = self.observations()[0]
        first = judge_observation(old, {"titleAny": ["旧"]})
        second = judge_observation(old, {"titleAny": ["旧"]})
        self.assertEqual(json.dumps(first, ensure_ascii=False, sort_keys=True),
                         json.dumps(second, ensure_ascii=False, sort_keys=True))
        self.assertEqual(first["observation_id"], old["id"])
        self.assertEqual(first["rules_version"], RULES_VERSION)
        self.assertEqual(first["conditions"], {"titleAny": ["旧"]})
        self.assertEqual(first["evaluated"][0]["actual"], "旧标题")
        self.assertEqual(first["evaluated"][0]["expected"], ["旧"])

    def test_rejects_malformed_observation(self):
        """缺少快照的 Observation 行直接拒绝。"""
        with self.assertRaises(ValueError):
            judge_observation({"id": 1}, {"titleAny": ["旧"]})
