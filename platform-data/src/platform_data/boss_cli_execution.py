"""BOSS 直聘外部 CLI 绑定：调用 boss-agent-cli，不重写采集逻辑。"""

import json
import os
import re
import subprocess
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

from .contracts import AccessError, AcquisitionError, ContractError, rate_scope
from .registry import platforms


SOURCE = "boss"
TOOL = "boss-agent-cli"
TOOL_VERSION = "4.0.0"
SCHEMA_VERSION = "2.0"
ENVELOPE_KEYS = frozenset({"ok", "schema_version", "command", "data", "pagination", "error", "hints"})
SALARY_FLOOR_PARAMETER = "salary_min_k"
SALARY_BYPASS_PARAMETER = "allow_approximate_salary"
TITLE_PARAMETER = "title_contains"

#: 工具信封中表示"停止访问"的错误码；出现即不再重试或换通道。
RESTRICTED_CODES = frozenset({
    "ACCESS_RESTRICTED", "ENVIRONMENT_RISK", "RATE_LIMITED", "REQUEST_BUDGET_EXHAUSTED",
})
AUTH_CODES = frozenset({"AUTH_REQUIRED", "AUTH_EXPIRED", "TOKEN_REFRESH_FAILED"})
INVALID_CODES = frozenset({"INVALID_PARAM", "CONFIG_INVALID", "CONFIRMATION_REQUIRED"})

#: 工资字形使用私用区编码时无法解析，不能假装读到了金额。
SALARY_PATTERN = re.compile(r"(?P<low>\d+(?:\.\d+)?)\s*[-~]\s*(?P<high>\d+(?:\.\d+)?)\s*[kK千]")
SALARY_SINGLE = re.compile(r"(?P<value>\d+(?:\.\d+)?)\s*[kK千]")
SENSITIVE_TEXT = re.compile(r"(?i)\b(cookie|authorization|token|session|stoken)\b(\s*[:=]\s*)\S+")


def _validation(kind, status, code):
    """构造可由上层识别的逐项判定。"""
    return {"kind": kind, "status": status, "code": code}


def _redact_text(text):
    """脱敏 stderr 中的凭据片段，保留可诊断的其余文字。"""
    if not text:
        return text
    return SENSITIVE_TEXT.sub(lambda match: f"{match.group(1)}{match.group(2)}[已脱敏]", text)


def _redact_argv(argv):
    """命令参数只保留可复核的部分，不写入登录态或凭据取值。"""
    redacted, skip = [], False
    for item in argv:
        if skip:
            redacted.append("[已脱敏]")
            skip = False
            continue
        redacted.append(item)
        skip = item.lower() in {"--cdp-url", "--data-dir", "--curl-file"}
    return redacted


def _catalog_names(capability, data):
    """按工具真实结构取目录名称，不猜字段也不补编码。"""
    if capability == "cities":
        names = data.get("cities")
        if not isinstance(names, list):
            raise AcquisitionError("城市目录缺少 cities 列表", code="parse_failed", evidence_id=None)
        return ["cities"], names
    try:
        names = data["commands"]["search"]["options"]["--industry"]["choices"]
    except (KeyError, TypeError) as error:
        raise AcquisitionError("schema 缺少行业候选", code="parse_failed", evidence_id=None) from error
    if not isinstance(names, list):
        raise AcquisitionError("行业候选不是列表", code="parse_failed", evidence_id=None)
    return ["commands", "search", "options", "--industry", "choices"], names


def salary_floor(salary):
    """解析月薪下限（千元）；无法识别时返回 None，不猜测。"""
    if not isinstance(salary, str) or not salary.strip():
        return None
    text = salary.replace(" ", "")
    if "面议" in text or "元/天" in text or "元/时" in text:
        return None
    match = SALARY_PATTERN.search(text)
    if match is not None:
        return float(match.group("low"))
    single = SALARY_SINGLE.search(text)
    return float(single.group("value")) if single is not None else None


def _record(row):
    """核验岗位标识，只保留可复核的规范字段。"""
    if not isinstance(row, dict):
        return None, _validation("data_quality", "invalid", "invalid_record")
    job_id = row.get("job_id")
    record = {key: row[key] for key in (
        "job_id", "title", "company", "salary", "city", "district", "experience", "education",
        "industry", "scale", "stage", "skills", "welfare", "security_id", "employment_type",
        "days_per_week", "least_month", "job_labels", "job_url",
    ) if key in row}
    if not isinstance(job_id, str) or not job_id.strip():
        return record, _validation("data_quality", "invalid", "invalid_record_id")
    title = row.get("title")
    if not isinstance(title, str) or not title.strip():
        return record, _validation("data_quality", "invalid", "invalid_title")
    return record, _validation("data_quality", "passed", "quality_passed")


def _apply_hard_conditions(record, selection):
    """按请求中明确、可复验的规则判定；不推断关键词语义相关性。"""
    term = selection.get(TITLE_PARAMETER)
    if term is not None:
        title = record.get("title") if record else None
        if not isinstance(title, str):
            return _validation("hard_condition", "unverified", "title_unverified")
        if term.casefold() not in title.casefold():
            return _validation("hard_condition", "mismatch", "title_mismatch")
        return _validation("hard_condition", "passed", "matched")
    floor = selection.get(SALARY_FLOOR_PARAMETER)
    if floor is not None:
        low = salary_floor(record.get("salary") if record else None)
        if low is None:
            return _validation("hard_condition", "unverified", "salary_unverified")
        if low < floor:
            return _validation("hard_condition", "mismatch", "salary_below_floor")
        return _validation("hard_condition", "passed", "salary_floor_met")
    return None


class BossCLI:
    """通过子进程调用已安装的 boss-agent-cli，并把七键信封接入执行契约。"""

    mode = "live"
    #: 外部工具输出只能证明工具返回了什么，不是源站原始响应。
    raw_kind = "provider_raw"
    raw_provenance = "external_cli"
    #: 搜索有分页；目录、详情与状态查询没有。
    paginates = True
    session = {"kind": "provider", "required": True, "provider": TOOL,
               "account_scope": "tool-data-dir", "capabilities": ["status"]}

    def __init__(self, executable=("boss",), *, data_dir=None, cdp_url=None, timeout=180,
                 browser_source="stored-cookie", platform="zhipin", cwd=None, version=None,
                 declaration=None):
        """固定可执行文件、数据目录与超时；不安装、不升级外部工具。"""
        self.executable = (executable,) if isinstance(executable, str) else tuple(executable)
        if not self.executable:
            raise ContractError("需要配置 boss-agent-cli 可执行文件")
        self.data_dir = Path(data_dir) if data_dir is not None else Path.home() / ".boss-agent"
        self.cdp_url = cdp_url
        self.timeout = timeout
        self.browser_source = browser_source
        self.platform = platform
        self.cwd = Path(cwd) if cwd is not None else None
        self.expected_version = version or TOOL_VERSION
        self.declaration = platforms()["boss"] if declaration is None else declaration
        self._version = None

    def _global_argv(self):
        """全局选项必须位于子命令之前，这是工具自身的解析规则。"""
        argv = [*self.executable, "--json", "--data-dir", str(self.data_dir),
                "--platform", self.platform, "--browser-source", self.browser_source]
        if self.cdp_url:
            argv.extend(["--cdp-url", self.cdp_url])
        return argv

    @staticmethod
    def _environment():
        """子进程固定 UTF-8 输出，避免按控制台代码页截断中文。"""
        environment = dict(os.environ)
        environment["PYTHONIOENCODING"] = "utf-8"
        environment["PYTHONUTF8"] = "1"
        return environment

    def _run(self, arguments):
        """以参数数组执行子进程，捕获 stdout、stderr、退出码与超时。"""
        argv = [*self._global_argv(), *arguments]
        try:
            completed = subprocess.run(
                argv, capture_output=True, encoding="utf-8", errors="replace",
                timeout=self.timeout, check=False, cwd=None if self.cwd is None else str(self.cwd),
                env=self._environment(),
            )
        except subprocess.TimeoutExpired as error:
            raise AcquisitionError(f"等待 {TOOL} 响应超时", code="timeout",
                                   evidence_id=None) from error
        except OSError as error:
            raise AcquisitionError(f"无法启动 {TOOL}：{error}", code="provider_unavailable",
                                   evidence_id=None) from error
        return argv, completed

    def tool_version(self):
        """核对已安装版本；不匹配时在发请求前阻断。"""
        if self._version is not None:
            return self._version
        argv = [*self.executable, "--version"]
        try:
            completed = subprocess.run(argv, capture_output=True, encoding="utf-8",
                                       errors="replace", timeout=min(self.timeout, 30),
                                       check=False, env=self._environment())
        except (OSError, subprocess.TimeoutExpired) as error:
            raise AccessError(f"无法核验 {TOOL} 版本：{error}") from error
        output = (completed.stdout or "") + (completed.stderr or "")
        if completed.returncode != 0 or self.expected_version not in output:
            raise AccessError(f"{TOOL} 版本不是 {self.expected_version}：{output.strip()[:120]}")
        self._version = self.expected_version
        return self._version

    def session_status(self, account=None):
        """用工具自带的本地诊断查登录态；不发平台请求，也不读凭据内容。"""
        try:
            _, completed = self._run(["doctor"])
        except AcquisitionError as error:
            return {"state": "UNAVAILABLE", "reason": str(error)}
        envelope, failure = self._envelope(completed)
        if envelope is None:
            return {"state": "UNKNOWN", "reason": failure}
        data = envelope.get("data")
        if envelope.get("ok") is True and isinstance(data, dict):
            state = data.get("auth_state")
            if state in {"complete", "ready"}:
                return {"state": "READY", "reason": None, "logged_in": True}
            if state in {"missing", "none", None}:
                return {"state": "AUTH_REQUIRED", "reason": "未检测到本地登录态"}
            if state == "expired":
                return {"state": "EXPIRED", "reason": "登录态已过期"}
            return {"state": "UNKNOWN", "reason": f"未识别的登录态：{state}"}
        error = envelope.get("error") or {}
        if error.get("code") in AUTH_CODES:
            return {"state": "AUTH_REQUIRED", "reason": error.get("message")}
        return {"state": "UNAVAILABLE", "reason": error.get("message") or "状态查询失败"}

    def _definition(self, capability):
        """只暴露本阶段实际映射的能力。"""
        definitions = {
            "jobs.search": {
                "catalog": {"cities": False, "industries": False},
                "required": {"query"},
                "options": {"--city": "city", "--salary": "salary", "--experience": "experience",
                            "--education": "education", "--industry": "industry", "--scale": "scale",
                            "--stage": "stage", "--job-type": "job_type"},
                "runtime": {"page": int, "no_cache": bool},
                "local": {TITLE_PARAMETER: str, SALARY_FLOOR_PARAMETER: (int, float),
                          SALARY_BYPASS_PARAMETER: bool},
            },
            "jobs.detail": {
                "catalog": {},
                "required": {"security_id"},
                "options": {"--lid": "lid", "--job-id": "job_id"},
                "runtime": {},
                "local": {},
            },
            "cities": {"catalog": {}, "required": set(), "options": {}, "runtime": {}, "local": {}},
            "industries": {"catalog": {}, "required": set(), "options": {}, "runtime": {}, "local": {}},
            "tool.status": {"catalog": {}, "required": set(), "options": {}, "runtime": {}, "local": {}},
        }
        if capability not in definitions:
            raise ContractError("BOSS 绑定不支持所请求能力")
        return definitions[capability]

    def describe(self, capability="jobs.search"):
        """声明能力与限制；不启动进程、不访问平台。"""
        definition = self._definition(capability)
        limitations = ["城市目录为工具内置的 44 个名称，不含编码和层级，不代表全国覆盖",
                       "行业为工具内置映射，不是平台官方完整目录", "岗位分类树未实现"]
        return {"source": SOURCE, "capability": capability,
                "catalog_required": any(definition["catalog"].values()),
                "provider": TOOL, "adapter_version": self.expected_version,
                "envelope_schema_version": SCHEMA_VERSION,
                "status": "discovered",
                "rules_revision": "boss-cli-1",
                "parameters": {name: {"type": "string"} for name in definition["required"]},
                "limitations": limitations}

    def prepare(self, store, capability, parameters):
        """校验参数与版本，固定实际命令和本地硬条件。"""
        definition = self._definition(capability)
        provided, local = deepcopy(parameters), {}
        for name, kind in definition["local"].items():
            if name not in provided:
                continue
            value = provided.pop(name)
            if kind is bool:
                valid = type(value) is bool
            else:
                valid = type(value) in ((int, float) if isinstance(kind, tuple) else (kind,))
            if not valid:
                raise ContractError(f"{name} 的参数类型错误")
            local[name] = value
        missing = definition["required"] - provided.keys()
        if missing:
            raise ContractError(f"缺少必填参数：{', '.join(sorted(missing))}")
        unexpected = provided.keys() - definition["required"] - set(definition["options"].values()) - \
            set(definition["runtime"])
        if unexpected:
            raise ContractError(f"未声明的参数：{', '.join(sorted(unexpected))}")
        if local.get(SALARY_FLOOR_PARAMETER) is not None and not local.get(SALARY_BYPASS_PARAMETER):
            raise ContractError("BOSS 的薪资格式是区间重叠，严格下限需显式允许近似匹配")
        self.tool_version()
        deviations = [{
            "code": "filter_semantics", "effect": "informational",
            "requested": {"salary": "严格区间"},
            "applied": {"salary": "区间重叠命中"},
            "reason": "工具按薪资区间重叠筛选，返回岗位可能低于请求下限",
        }] if "salary" in provided else []
        if local.get(TITLE_PARAMETER) is not None:
            deviations.append({"code": "local_narrowing", "effect": "narrowed",
                               "requested": {"title_contains": local[TITLE_PARAMETER]},
                               "applied": {"title_contains": "本地硬条件"},
                               "reason": "关键词搜索不等同标题包含，采样后在本地核验"})
        if local.get(SALARY_FLOOR_PARAMETER) is not None:
            deviations.append({"code": "local_narrowing", "effect": "narrowed",
                               "requested": {"salary_min_k": local[SALARY_FLOOR_PARAMETER]},
                               "applied": {"salary_min_k": "本地硬条件"},
                               "reason": "在工具区间重叠的结果上本地复核薪资下限"})
        used_catalogs = {}
        city = provided.get("city")
        if city is not None:
            catalog = store.catalog_snapshot(SOURCE, "cities")
            if catalog is not None:
                used_catalogs["cities"] = catalog["evidence_id"]
            names = {row.get("name") for row in (catalog or {}).get("entries", [])}
            if not names:
                deviations.append({"code": "catalog_unknown", "effect": "informational",
                                   "requested": {"city": city}, "applied": {"city": city},
                                   "reason": "尚未同步城市目录，无法核对覆盖"})
            elif city not in names:
                deviations.append({"code": "city_not_in_catalog", "effect": "informational",
                                   "requested": {"city": city}, "applied": {"city": city},
                                   "reason": "城市不在工具内置的 44 个名称中，按原值请求"})
        arguments, selection = self._command(capability, provided)
        requested_scope = {"source": SOURCE, "selection": deepcopy(parameters)}
        effective = {"source": SOURCE, "selection": selection, "local_selection": local,
                     "window": capability, "catalog_evidence": used_catalogs}
        return requested_scope, effective, deviations, (arguments, local)

    def _command(self, capability, provided):
        """把领域参数翻成工具命令；位置参数放在 -- 之后。"""
        if capability == "jobs.search":
            query = provided["query"]
            if not isinstance(query, str) or not query.strip():
                raise ContractError("关键词不能为空")
            arguments = ["search", query.strip()]
            selection = {"query": query.strip()}
            for option, name in (("--city", "city"), ("--salary", "salary"),
                                 ("--experience", "experience"), ("--education", "education"),
                                 ("--industry", "industry"), ("--scale", "scale"),
                                 ("--stage", "stage"), ("--job-type", "job_type")):
                value = provided.get(name)
                if value is None:
                    continue
                if not isinstance(value, str) or not value.strip():
                    raise ContractError(f"{name} 必须是非空字符串")
                arguments.extend([option, value.strip()])
                selection[name] = value.strip()
            page = provided.get("page", 1)
            if type(page) is not int or page < 1:
                raise ContractError("page 必须是正整数")
            arguments.extend(["--page", str(page)])
            selection["page"] = page
            if provided.get("no_cache"):
                arguments.append("--no-cache")
                selection["no_cache"] = True
            return arguments, selection
        if capability == "jobs.detail":
            security_id = provided["security_id"]
            if not isinstance(security_id, str) or not security_id.strip():
                raise ContractError("security_id 不能为空")
            options, selection = [], {"security_id": security_id.strip()}
            for option, name in (("--lid", "lid"), ("--job-id", "job_id")):
                value = provided.get(name)
                if value is None:
                    continue
                if not isinstance(value, str) or not value.strip():
                    raise ContractError(f"{name} 必须是非空字符串")
                options.extend([option, value.strip()])
                selection[name] = value.strip()
            # "--" 结束选项解析，security_id 以连字符开头时不会被当成选项。
            return ["detail", *options, "--", security_id.strip()], selection
        if capability == "cities":
            return ["cities"], {}
        if capability == "industries":
            return ["schema"], {}
        return ["status"], {}

    def collect(self, store, capability, prepared, execution_id):
        """执行子进程，先登记 provider_raw，再产出规范观测。"""
        arguments, local = prepared
        # 调用槽由执行服务统一预约；外部工具不能自建独立配额。
        argv, completed = self._run(arguments)
        evidence = {
            "platform": SOURCE, "operation": capability, "execution_id": execution_id,
            "provider": TOOL, "provider_version": self._version or self.expected_version,
            "adapter_version": self.expected_version,
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "request": {"argv": _redact_argv(argv), "data_dir": str(self.data_dir),
                        "cdp_url": "[已配置]" if self.cdp_url else None,
                        "browser_source": self.browser_source, "platform": self.platform},
            "process": {"exit_code": completed.returncode, "timed_out": False},
            "http_status": None, "redaction": None,
            "response_body": completed.stdout,
            "stderr": _redact_text(completed.stderr),
        }
        envelope, failure = self._envelope(completed)
        evidence["diagnostics"] = {
            "command": envelope.get("command") if envelope else None,
            "schema_version": envelope.get("schema_version") if envelope else None,
            "hints": envelope.get("hints") if envelope else None,
            "error": (envelope or {}).get("error"),
            "stdout_saved": isinstance(completed.stdout, str),
        }
        if failure is not None:
            evidence["failure_code"] = failure
        # 只发布一次工件：失败与成功共用同一条 provider_raw，避免留下悬空副本。
        identifier = store.save(evidence)
        if failure is not None:
            raise AcquisitionError(failure, code=failure, evidence_id=identifier)
        records = self._records(capability, envelope, local)
        if capability in {"cities", "industries"}:
            # 目录快照与本次执行的证据同源，后续参数解析可追溯。
            self.save_catalog(store, capability, identifier,
                              [record for _, record, _ in records if record is not None])
        scope = self._scope(capability, envelope, records)
        yield identifier, records, scope

    def _envelope(self, completed):
        """按七键信封解析；失败信封同样带出真实错误码。"""
        raw = completed.stdout
        if not isinstance(raw, str) or not raw.strip():
            return None, "empty_output"
        try:
            envelope = json.loads(raw)
        except ValueError:
            return None, "parse_failed"
        if not isinstance(envelope, dict) or set(envelope) != ENVELOPE_KEYS:
            return None, "parse_failed"
        if envelope.get("schema_version") != SCHEMA_VERSION:
            return envelope, "schema_version_mismatch"
        if envelope.get("ok") is not True:
            error = envelope.get("error")
            code = error.get("code") if isinstance(error, dict) else None
            return envelope, self._failure_code(code)
        if completed.returncode != 0:
            # ok 为真但退出码非零，工具契约自相矛盾，不能按成功处理。
            return envelope, "failed"
        return envelope, None

    @staticmethod
    def _failure_code(code):
        """把工具错误码归入执行原因；未知码不猜成成功。"""
        if code in AUTH_CODES:
            return "auth_required"
        if code in RESTRICTED_CODES:
            return "restricted"
        if code in INVALID_CODES:
            return "invalid_parameters"
        if code == "CDP_UNAVAILABLE":
            return "provider_unavailable"
        return "provider_error"

    def _records(self, capability, envelope, local):
        """把信封 data 映射为规范观测，路径从 response_body 根可直达。"""
        rows = self._map_records(capability, envelope, local)
        return [(["data", *path], record, validation) for path, record, validation in rows]

    def _map_records(self, capability, envelope, local):
        data = envelope.get("data")
        if not isinstance(data, dict if capability != "jobs.search" else list):
            raise AcquisitionError("信封 data 类型与能力声明不符", code="parse_failed", evidence_id=None)
        if capability == "tool.status":
            record = {key: data[key] for key in ("logged_in", "live", "auth_state") if key in data}
            return [([], record, _validation("data_quality", "passed", "quality_passed"))]
        if capability in {"cities", "industries"}:
            path, names = _catalog_names(capability, data)
            rows = []
            for index, name in enumerate(names):
                location = [*path, index]
                if not isinstance(name, str) or not name.strip():
                    rows.append((location, None, _validation("data_quality", "invalid", "invalid_name")))
                    continue
                rows.append((location, {"name": name},
                             _validation("data_quality", "passed", "quality_passed")))
            return rows
        if capability == "jobs.detail":
            if not isinstance(data, dict):
                raise AcquisitionError("信封 data 不是对象", code="parse_failed", evidence_id=None)
            record, validation = _record(data)
            return [([], record, validation)]
        rows = []
        for index, row in enumerate(data):
            record, validation = _record(row)
            if validation["status"] == "passed":
                condition = _apply_hard_conditions(record, local)
                if condition is not None:
                    validation = condition
            rows.append(([index], record, validation))
        return rows

    @staticmethod
    def _scope(capability, envelope, records):
        """记录窗口与分页证据，不把工具成功当成结果完整。"""
        pagination = envelope.get("pagination")
        scope = {"window": capability, "record_count": len(records)}
        if isinstance(pagination, dict):
            scope["pagination"] = {key: pagination.get(key) for key in
                                   ("page", "has_more", "has_more_source", "total", "total_kind")}
            scope["complete"] = pagination.get("has_more") is False
        else:
            scope["complete"] = True
        return scope

    def get_catalog(self, store, name):
        """只读取已保存的目录快照；不触发请求。"""
        if name not in {"cities", "industries"}:
            raise ContractError("BOSS 绑定不支持所请求目录")
        return store.catalog_snapshot(SOURCE, name)

    def save_catalog(self, store, name, execution_id, entries):
        """目录观测由执行登记后再写入快照，引用同一条证据。"""
        store.save_catalog(SOURCE, name, execution_id, entries)
