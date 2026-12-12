"""B4：招聘业务条件的三态判定。

只做确定性字段比较：不访问数据库、不调用 Provider、不发起网络请求、不修改快照。
判定输入是 Observation 的历史快照，不是 Job 的当前字段。
"""

from decimal import Decimal

from discovery.filters import (education_matches, experience_matches, monthly_salary_range,
                               normalize_filters, title_matches)
# 城市别名是 B2 映射与判定共用的同一张表；该模块只依赖标准库。
from discovery.greenhouse import CITY_ALIASES

#: 判定规则版本；条件语义变化时必须同步升级。
RULES_VERSION = "conditions-v1"

#: 三态，顺序即优先级：不符合优先于无法验证。
MATCH = "match"
MISMATCH = "mismatch"
UNVERIFIED = "unverified"

#: 允许的条件键；未知键直接拒绝，不做静默忽略。
CONDITIONS = ("titleAny", "monthlySalaryK", "maxRequiredEducation", "experienceYears", "cities")

#: 学历枚举，与任务契约一致。
EDUCATION_LEVELS = ("初中及以下", "高中", "中专", "大专", "本科", "硕士", "博士")


def _require(condition, value, predicate, expected):
    """校验单个条件参数的形状；不合法时给出可读原因。"""
    if not predicate(value):
        raise ValueError(f"{condition} 需要{expected}")


def _validate(conditions):
    """校验条件集合；空集合合法，表示没有有效条件。"""
    if not isinstance(conditions, dict):
        raise ValueError("conditions 需要字典")
    unknown = set(conditions) - set(CONDITIONS)
    if unknown:
        raise ValueError(f"未知条件：{sorted(unknown)}")
    for name in ("titleAny", "cities"):
        if name in conditions:
            value = conditions[name]
            _require(name, value, lambda item: isinstance(item, list) and item, "非空列表")
            _require(name, value, lambda item: all(isinstance(entry, str) and entry.strip()
                                                   for entry in item), "非空字符串元素")
            _require(name, value, lambda item: len(set(item)) == len(item), "互不重复的元素")
    if "monthlySalaryK" in conditions:
        bounds = conditions["monthlySalaryK"]
        _require("monthlySalaryK", bounds, lambda item: isinstance(item, dict) and item, "非空字典")
        _require("monthlySalaryK", bounds, lambda item: set(item) <= {"min", "max"},
                 "只包含 min 与 max")
        for key, value in bounds.items():
            _require(f"monthlySalaryK.{key}", value,
                     lambda item: isinstance(item, (int, float)) and not isinstance(item, bool)
                     and item > 0, "正数")
        if "min" in bounds and "max" in bounds:
            _require("monthlySalaryK", bounds, lambda item: item["min"] <= item["max"],
                     "min 不大于 max")
    if "maxRequiredEducation" in conditions:
        _require("maxRequiredEducation", conditions["maxRequiredEducation"],
                 lambda item: item in EDUCATION_LEVELS, f"以下之一：{list(EDUCATION_LEVELS)}")
    if "experienceYears" in conditions:
        _require("experienceYears", conditions["experienceYears"],
                 lambda item: isinstance(item, (int, float)) and not isinstance(item, bool)
                 and item >= 0, "非负数")


def _result(field, condition, expected, actual, state, reason):
    """构造单项判定结果。"""
    return {"field": field, "condition": condition, "expected": expected, "actual": actual,
            "state": state, "reason": reason}


def _text(value):
    """取可能缺失的文本字段。"""
    return value if isinstance(value, str) and value.strip() else None


def _title(snapshot, conditions):
    """标题：词边界命中任一短语即符合。"""
    phrases = conditions["titleAny"]
    title = _text(snapshot.get("title"))
    if title is None:
        return _result("title", "titleAny", phrases, snapshot.get("title"), UNVERIFIED, "title_missing")
    matched = title_matches(title, normalize_filters({"titleAny": phrases})["titleAny"])
    return _result("title", "titleAny", phrases, title, MATCH if matched else MISMATCH,
                   "title_contains_phrase" if matched else "title_without_phrase")


def _salary(snapshot, conditions):
    """薪资：岗位区间完全落在要求区间内为符合，完全不相交为不符合，部分重叠为无法验证。"""
    bounds = conditions["monthlySalaryK"]
    raw = snapshot.get("salary")
    parsed = monthly_salary_range(raw) if _text(raw) else None
    if parsed is None:
        reason = "salary_missing" if _text(raw) is None else "salary_unparsable"
        return _result("salary", "monthlySalaryK", bounds, raw, UNVERIFIED, reason)
    minimum, maximum = parsed
    low = Decimal(str(bounds["min"])) if "min" in bounds else None
    high = Decimal(str(bounds["max"])) if "max" in bounds else None
    actual = {"raw": raw, "minimum": str(minimum), "maximum": str(maximum)}
    if ((low is not None and maximum < low) or (high is not None and minimum > high)):
        return _result("salary", "monthlySalaryK", bounds, actual, MISMATCH, "salary_disjoint")
    if ((low is None or minimum >= low) and (high is None or maximum <= high)):
        return _result("salary", "monthlySalaryK", bounds, actual, MATCH, "salary_within_range")
    return _result("salary", "monthlySalaryK", bounds, actual, UNVERIFIED, "salary_partial_overlap")


def _education(snapshot, conditions):
    """学历：岗位最低要求在用户可接受层级以内即为符合。"""
    ceiling = conditions["maxRequiredEducation"]
    raw = snapshot.get("education")
    value = _text(raw)
    if value is None:
        return _result("education", "maxRequiredEducation", ceiling, raw, UNVERIFIED,
                       "education_missing")
    matched = education_matches(value, ceiling)
    if matched is None:
        return _result("education", "maxRequiredEducation", ceiling, value, UNVERIFIED,
                       "education_unrecognized")
    return _result("education", "maxRequiredEducation", ceiling, value,
                   MATCH if matched else MISMATCH,
                   "education_within_ceiling" if matched else "education_above_ceiling")


def _experience(snapshot, conditions):
    """经验：给定年数落在岗位原文区间内即为符合。"""
    years = conditions["experienceYears"]
    raw = snapshot.get("experience")
    value = _text(raw)
    if value is None:
        return _result("experience", "experienceYears", years, raw, UNVERIFIED,
                       "experience_missing")
    matched = experience_matches(value, years)
    if matched is None:
        return _result("experience", "experienceYears", years, value, UNVERIFIED,
                       "experience_unparsable")
    return _result("experience", "experienceYears", years, value,
                   MATCH if matched else MISMATCH,
                   "experience_within_range" if matched else "experience_outside_range")


def _city(snapshot, conditions):
    """城市：归一后全等，支持别名转中文；不做地理推断。"""
    wanted = {_city_key(name) for name in conditions["cities"]}
    raw = snapshot.get("city")
    value = _text(raw)
    if value is None:
        return _result("city", "cities", conditions["cities"], raw, UNVERIFIED, "city_missing")
    return _result("city", "cities", conditions["cities"], value,
                   MATCH if _city_key(value) in wanted else MISMATCH,
                   "city_matches" if _city_key(value) in wanted else "city_differs")


def _city_key(value):
    """把城市文本归一为可比较的键，并处理已知别名。"""
    text = "".join(value.split()).casefold()
    return CITY_ALIASES.get(text, text)


def _summarize(evaluated):
    """按“不符合优先于无法验证”汇总三态。"""
    counts = {MATCH: 0, MISMATCH: 0, UNVERIFIED: 0}
    for item in evaluated:
        counts[item["state"]] += 1
    if not evaluated:
        return UNVERIFIED, "no_conditions", counts
    if counts[MISMATCH]:
        return MISMATCH, "condition_mismatch", counts
    if counts[UNVERIFIED]:
        return UNVERIFIED, "condition_unverified", counts
    return MATCH, "all_matched", counts


def judge(snapshot, conditions, *, observation_id=None):
    """按硬条件判定一份业务快照，返回整体三态与逐条依据。"""
    _validate(conditions)
    if not isinstance(snapshot, dict):
        raise ValueError("snapshot 需要字典")
    evaluated = []
    for name, handler in (("titleAny", _title), ("monthlySalaryK", _salary),
                          ("maxRequiredEducation", _education),
                          ("experienceYears", _experience), ("cities", _city)):
        if name in conditions:
            evaluated.append(handler(snapshot, conditions))
    state, reason, counts = _summarize(evaluated)
    return {
        "state": state,
        "reason": reason,
        "rules_version": RULES_VERSION,
        "observation_id": observation_id,
        "conditions": dict(conditions),
        "evaluated": evaluated,
        "counts": counts,
    }


def judge_observation(observation_row, conditions):
    """从 Observation 的历史快照判定；不使用 Job 当前字段。"""
    try:
        snapshot_json = observation_row["snapshot_json"]
        observation_id = observation_row["id"]
    except (TypeError, KeyError) as error:
        raise ValueError("observation_row 需要 id 与 snapshot_json") from error
    import json

    return judge(json.loads(snapshot_json), conditions, observation_id=observation_id)
