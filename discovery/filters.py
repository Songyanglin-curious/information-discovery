import re
from decimal import Decimal
from unicodedata import normalize


NUMBER = r"[0-9]+(?:\.[0-9]+)?"
SALARY = re.compile(
    rf"({NUMBER})(k|千|万|元)?(?:[-–—~至]({NUMBER})(k|千|万|元)?)?"
    rf"(/月)?(?:[·•×x][0-9]+薪)?",
)
SALARY_FACTORS = {"k": 1, "千": 1, "万": 10, "元": Decimal("0.001")}
EDUCATION_RANKS = {
    "初中": 0, "初中及以下": 0, "高中": 1, "中专": 1, "中技": 1, "职高": 1,
    "大专": 2, "本科": 3, "硕士": 4, "博士": 5,
}
EXPERIENCE = re.compile(rf"({NUMBER})(?:[-–—~至]({NUMBER}))?年(以上|及以上|以下|及以下|以内)?")
ASCII_WORD = r"[a-z0-9_]"


def compact(value):
    return re.sub(r"\s+", "", normalize("NFKC", value or "")).lower()


def title_text(value):
    return " ".join(normalize("NFKC", value).casefold().split())


def normalize_filters(filters):
    if "titleAny" not in filters:
        return filters
    phrases = sorted({title_text(phrase) for phrase in filters["titleAny"]})
    return {**filters, "titleAny": phrases}


def title_matches(value, phrases):
    title = title_text(value)
    # 允许 Java 紧邻中文，同时防止将 JavaScript 视为 Java。
    for phrase in phrases:
        pattern = re.escape(phrase)
        if re.fullmatch(ASCII_WORD, phrase[0]):
            pattern = rf"(?<!{ASCII_WORD}){pattern}"
        if re.fullmatch(ASCII_WORD, phrase[-1]):
            pattern = rf"{pattern}(?!{ASCII_WORD})"
        if re.search(pattern, title):
            return True
    return False


def monthly_salary_range(value):
    value = compact(value)
    match = SALARY.fullmatch(value)
    if not match:
        # 北森部分雇主在千元或万元单位后附加人民币月薪说明。
        value = re.sub(r"(?<=[k千万])元(?=/月)", "", value)
        match = SALARY.fullmatch(value)
    if not match:
        return None
    low, low_unit, high, high_unit, period = match.groups()
    low_unit, high_unit = low_unit or high_unit, high_unit or low_unit
    if not low_unit or (not period and {low_unit, high_unit} - {"k", "千"}):
        return None
    minimum = Decimal(low) * SALARY_FACTORS[low_unit]
    maximum = Decimal(high or low) * SALARY_FACTORS[high_unit]
    if not 0 < minimum <= maximum:
        return None
    return minimum, maximum


def salary_matches(value, bounds):
    salary = monthly_salary_range(value)
    if salary is None:
        return None
    minimum, maximum = salary
    return (
        ("max" not in bounds or minimum <= Decimal(str(bounds["max"])))
        and ("min" not in bounds or maximum >= Decimal(str(bounds["min"])))
    )


def education_matches(value, ceiling):
    requirement = compact(value)
    if requirement in {"不限", "学历不限", "不限学历"}:
        return True
    requirement = requirement.removeprefix("统招").removeprefix("全日制").removesuffix("及以上")
    rank = EDUCATION_RANKS.get(requirement)
    return None if rank is None else rank <= EDUCATION_RANKS[ceiling]


def experience_matches(value, years):
    requirement = compact(value)
    if requirement in {"不限", "经验不限", "不限经验", "工作经验不限", "无经验要求"}:
        return True
    if requirement in {"应届", "应届生", "应届毕业生", "无经验"}:
        return years == 0
    match = EXPERIENCE.fullmatch(requirement)
    if not match:
        return None
    start, end, qualifier = match.groups()
    if end and qualifier:
        return None
    minimum, maximum = Decimal(start), Decimal(end or start)
    if qualifier in {"以上", "及以上"}:
        maximum = Decimal("Infinity")
    elif qualifier in {"以下", "及以下", "以内"}:
        minimum = 0
    if minimum > maximum:
        return None
    return minimum <= Decimal(str(years)) <= maximum


def rejection(record, filters):
    matches = []
    if "titleAny" in filters:
        matches.append(title_matches(record["title"], filters["titleAny"]))
    if "monthlySalaryK" in filters:
        matches.append(salary_matches(record.get("salary"), filters["monthlySalaryK"]))
    if "maxRequiredEducation" in filters:
        matches.append(education_matches(record.get("education"), filters["maxRequiredEducation"]))
    if "experienceYears" in filters:
        matches.append(experience_matches(record.get("experience"), filters["experienceYears"]))
    if False in matches:
        return "filter_mismatch"
    if None in matches:
        return "filter_unverified"
    return None
