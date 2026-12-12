"""通过受控 CLI 替身验证 BOSS 外部 Provider 的进程边界与输出映射。"""

import json
import os
import subprocess
import sys
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from platform_data import governance
from platform_data.boss_cli_execution import BossCLI, salary_floor
from platform_data.execution import ExecutionService
from platform_data.storage import Store


SOURCE = "boss"
STUB = Path(__file__).with_name("boss_cli_stub.py")
CITIES = ["北京", "上海", "广州", "深圳"]
JOBS = [
    {"job_id": "j1", "title": "Java 开发", "company": "甲公司", "salary": "25-50K",
     "city": "上海", "security_id": "-sec-1", "experience": "3-5年", "education": "本科"},
    {"job_id": "j2", "title": "Go 开发", "company": "乙公司", "salary": "12-24K",
     "city": "上海", "security_id": "-sec-2"},
]


def envelope(command, data, *, pagination=None, hints=None, error=None, ok=True, schema="2.0"):
    """构造工具声明过的七键信封。"""
    return {"ok": ok, "schema_version": schema, "command": command, "data": data,
            "pagination": pagination, "error": error, "hints": hints}


def page(*, has_more=False, total=2):
    """分页证据只声明工具实际给出的字段。"""
    return {"page": 1, "has_more": has_more, "has_more_source": "platform_hasMore",
            "total": total, "total_kind": "returned_page_count"}


class BossCliTests(unittest.TestCase):
    """只通过应用层执行与查询，进程边界由替身程序承担。"""

    def setUp(self):
        """为每个用例隔离状态目录、控制文件和调用日志。"""
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.control = directory / "control.json"
        self.log = directory / "calls.log"
        self.state = directory / "state"
        self.data_dir = directory / "tool-data"
        self.binding = BossCLI(
            executable=(sys.executable, "-B", str(STUB)), data_dir=self.data_dir,
            cdp_url="http://127.0.0.1:9333", timeout=2,
            declaration={"id": "boss", "access": {"paused": False, "minimum_interval": 0}},
        )
        self.enterContext(self._env())
        self.respond(*[])

    def _env(self):
        """把替身控制文件路径注入子进程环境。"""
        class _Env:
            """临时环境变量上下文。"""

            def __enter__(inner):
                """设置控制文件与日志路径。"""
                self._saved = {key: os.environ.get(key) for key in ("BOSS_STUB_CONTROL", "BOSS_STUB_LOG")}
                os.environ["BOSS_STUB_CONTROL"] = str(self.control)
                os.environ["BOSS_STUB_LOG"] = str(self.log)

            def __exit__(inner, *_args):
                """还原原始环境。"""
                for key, value in self._saved.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value
                return False

        return _Env()

    def respond(self, *responses, session=None):
        """写入按调用顺序消费的业务响应，并给出会话探测结果。"""
        healthy = session or {
            "stdout": json.dumps(envelope("doctor", {"summary": "healthy", "auth_state": "complete"}),
                                 ensure_ascii=False)}
        self.control.write_text(json.dumps({"session": healthy, "responses": list(responses)},
                                           ensure_ascii=False), encoding="utf-8")
        self.log.write_text("", encoding="utf-8")
        Path(f"{self.log}.index").unlink(missing_ok=True)

    def probe_calls(self):
        """返回版本核验与会话探测的参数。"""
        return [argv for argv in self.all_calls() if argv[:1] == ["--version"] or argv[-1:] == ["doctor"]]

    def all_calls(self):
        """返回替身实际收到的全部命令参数。"""
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines() if line]

    def calls(self):
        """只返回业务调用，排除版本核验与会话探测。"""
        return [argv for argv in self.all_calls()
                if argv[:1] != ["--version"] and argv[-1:] != ["doctor"]]

    def execute(self, capability, parameters=None):
        """经应用层执行一次能力，执行后关闭索引连接。"""
        store = Store(self.state)
        with closing(store.db):
            return ExecutionService(store, self.binding).execute({
                "version": "0.1", "request_id": f"t-{capability}", "source": SOURCE,
                "capability": capability, "parameters": parameters or {},
            })

    def raw(self, execution):
        """读取 provider_raw 工件与解析后的信封。"""
        identifier, = [ref["evidence_id"] for ref in execution["evidence"] if ref["kind"] == "provider_raw"]
        store = Store(self.state)
        with closing(store.db):
            artifact = store.show(identifier)
        return identifier, artifact, json.loads(artifact["response_body"])

    def snapshot(self, name):
        """在关闭索引连接后读取目录快照。"""
        store = Store(self.state)
        with closing(store.db):
            return store.catalog_snapshot(SOURCE, name)

    def test_search_maps_envelope_to_observations(self):
        """正常信封映射为观测、判定与两层证据。"""
        self.respond({"stdout": json.dumps(envelope("search", JOBS, pagination=page(),
                                                     hints={"next_actions": ["boss search x"]}),
                                            ensure_ascii=False)})
        result = self.execute("jobs.search", {"query": "Java 开发", "city": "上海"})

        self.assertEqual(result["status"], "completed")
        self.assertIsNone(result["reason"])
        self.assertEqual(result["mode"], "live")
        self.assertIsNone(result["counts"] and None)
        self.assertEqual(result["counts"], {"observed": 2, "accepted": 2, "rejected": 0})
        self.assertEqual(result["disposition"], "all_accepted")
        self.assertEqual(result["observed_scope"]["pagination"]["page"], 1)
        self.assertIs(result["observed_scope"]["complete"], True)
        self.assertEqual(result["request"]["parameters"], {"query": "Java 开发", "city": "上海"})
        self.assertEqual(result["effective_scope"]["selection"],
                         {"query": "Java 开发", "city": "上海", "page": 1})
        self.assertEqual(result["attempts"][0]["process"]["exit_code"], 0)

        identifier, artifact, saved = self.raw(result)
        self.assertEqual(set(saved), {"ok", "schema_version", "command", "data", "pagination", "error", "hints"})
        self.assertEqual(saved["data"], JOBS)
        self.assertEqual(artifact["execution_id"], result["execution_id"])
        self.assertEqual(artifact["provider"], "boss-agent-cli")
        self.assertEqual(artifact["provider_version"], "4.0.0")
        self.assertEqual(artifact["http_status"], None)
        self.assertEqual([ref["kind"] for ref in result["evidence"]], ["provider_raw", "normalized"])
        self.assertEqual(result["evidence"][0]["provenance"], "external_cli")
        row = result["observations"][0]
        self.assertEqual(row["record"]["job_id"], "j1")
        self.assertEqual(row["evidence"]["path"], ["data", 0])
        self.assertEqual(saved[row["evidence"]["path"][0]][row["evidence"]["path"][1]], JOBS[0])

        argv = self.calls()[-1]
        self.assertEqual(argv[:4], ["--json", "--data-dir", str(self.data_dir), "--platform"])
        self.assertIn("--browser-source", argv)
        self.assertIn("stored-cookie", argv)
        self.assertIn("--cdp-url", argv)
        self.assertIn("search", argv)

    def test_failure_envelope_keeps_tool_code(self):
        """非零退出但信封可解析时，保留工具给出的真实原因。"""
        error = {"code": "CDP_UNAVAILABLE", "message": "CDP 不可用", "recoverable": True}
        self.respond({"stdout": json.dumps(envelope("search", None, error=error, ok=False),
                                            ensure_ascii=False), "exit_code": 1})
        result = self.execute("jobs.search", {"query": "Java"})
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["reason"]["code"], "provider_unavailable")
        _, artifact, saved = self.raw(result)
        self.assertEqual(saved["error"]["code"], "CDP_UNAVAILABLE")
        self.assertEqual(artifact["process"]["exit_code"], 1)

    def test_nonzero_exit_code_is_failure(self):
        """退出码非零时即使正文可解析也不能算成功。"""
        self.respond({"stdout": json.dumps(envelope("search", JOBS, pagination=page())), "exit_code": 2})
        result = self.execute("jobs.search", {"query": "Java"})
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["reason"]["code"], "failed")
        self.assertIsNone(result["counts"])
        self.assertIsNone(result["disposition"])
        self.assertEqual(result["observations"], [])
        self.assertEqual(result["attempts"][0]["process"]["exit_code"], 2)

    def test_ok_false_is_not_success(self):
        """退出码为零但 ok 为假时按错误码失败，并保留工具输出。"""
        error = {"code": "AUTH_REQUIRED", "message": "未登录", "recoverable": True,
                 "recovery_action": "boss login"}
        self.respond({"stdout": json.dumps(envelope("search", None, error=error, ok=False),
                                            ensure_ascii=False)})
        result = self.execute("jobs.search", {"query": "Java"})
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["reason"]["code"], "auth_required")
        _, artifact, saved = self.raw(result)
        self.assertEqual(saved["error"]["code"], "AUTH_REQUIRED")
        self.assertEqual(artifact["diagnostics"]["error"]["code"], "AUTH_REQUIRED")

    def test_restricted_and_invalid_codes(self):
        """访问限制与参数错误分别给出明确原因。"""
        cases = [("ACCESS_RESTRICTED", "restricted"), ("RATE_LIMITED", "restricted"),
                 ("INVALID_PARAM", "invalid_parameters"), ("SOMETHING_NEW", "provider_error")]
        for tool_code, expected in cases:
            with self.subTest(code=tool_code):
                self.respond({"stdout": json.dumps(envelope("search", None, ok=False,
                                                            error={"code": tool_code, "message": "x"}))})
                result = self.execute("jobs.search", {"query": "Java"})
                self.assertEqual(result["status"], "failed")
                self.assertEqual(result["reason"]["code"], expected)

    def test_invalid_json_is_parse_failed(self):
        """stdout 不是 JSON 时记录解析失败。"""
        self.respond({"stdout": "not json"})
        result = self.execute("jobs.search", {"query": "Java"})
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["reason"]["code"], "parse_failed")

    def test_empty_stdout_is_not_an_empty_sample(self):
        """空输出不能冒充确认空样本。"""
        self.respond({"stdout": ""})
        result = self.execute("jobs.search", {"query": "Java"})
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["reason"]["code"], "empty_output")
        self.assertIsNone(result["counts"])
        self.assertIsNone(result["disposition"])

    def test_envelope_shape_drift_is_rejected(self):
        """缺键或版本漂移都按解析失败处理。"""
        self.respond({"stdout": json.dumps({"ok": True, "command": "search", "data": []})})
        self.assertEqual(self.execute("jobs.search", {"query": "Java"})["reason"]["code"], "parse_failed")
        self.respond({"stdout": json.dumps(envelope("search", [], pagination=page(), schema="1.0"))})
        self.assertEqual(self.execute("jobs.search", {"query": "Java"})["reason"]["code"],
                         "schema_version_mismatch")

    def test_stderr_is_saved_and_redacted(self):
        """标准错误作为独立诊断保存，凭据取值被脱敏。"""
        self.respond({"stdout": json.dumps(envelope("search", [], pagination=page())),
                      "stderr": "warning: retry\nCookie: stoken=SECRET-VALUE\n"})
        result = self.execute("jobs.search", {"query": "Java"})
        _, artifact, _ = self.raw(result)
        self.assertIn("warning: retry", artifact["stderr"])
        self.assertNotIn("SECRET-VALUE", artifact["stderr"])
        self.assertEqual(artifact["diagnostics"]["stdout_saved"], True)

    def test_timeout_is_reported(self):
        """超时返回明确状态，不留下成功摘要。"""
        self.respond({"stdout": "", "sleep": 5})
        result = self.execute("jobs.search", {"query": "Java"})
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["reason"]["code"], "timeout")

    def test_detail_passes_dash_prefixed_security_id_after_separator(self):
        """以连字符开头的 security_id 作为位置参数传递。"""
        detail = {"job_id": "j1", "title": "Java 开发", "company": "甲公司", "salary": "25-50K",
                  "city": "上海", "security_id": "-sec-1", "description": "职责"}
        self.respond({"stdout": json.dumps(envelope("detail", detail, pagination=None),
                                            ensure_ascii=False)})
        result = self.execute("jobs.detail", {"security_id": "-sec-1", "lid": "l1"})
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["observations"][0]["record"]["security_id"], "-sec-1")
        argv = self.calls()[-1]
        separator = argv.index("--")
        self.assertEqual(argv[separator + 1:], ["-sec-1"])
        self.assertIn("--lid", argv[:separator])

    def test_cities_catalog_is_saved_with_evidence(self):
        """城市目录保存名称与证据引用，不编造编码。"""
        self.respond({"stdout": json.dumps(envelope("cities", {"count": len(CITIES), "cities": CITIES},
                                                     hints={"next_actions": ["boss search"]}),
                                            ensure_ascii=False)})
        result = self.execute("cities", {})
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["observed_scope"]["record_count"], len(CITIES))
        snapshot = self.snapshot("cities")
        self.assertEqual(snapshot["evidence_id"], result["evidence"][0]["evidence_id"])
        self.assertEqual(snapshot["entries"], [{"name": name} for name in CITIES])

    def test_city_not_in_catalog_is_recorded_not_replaced(self):
        """目录外的城市按原值请求并留差异，不悄悄替换。"""
        self.respond({"stdout": json.dumps(envelope("cities", {"count": len(CITIES), "cities": CITIES}), ensure_ascii=False)},
                     {"stdout": json.dumps(envelope("search", [], pagination=page(total=0)),
                                           ensure_ascii=False)})
        self.execute("cities", {})
        result = self.execute("jobs.search", {"query": "Java", "city": "天津"})
        codes = [item["code"] for item in result["scope_deviations"]]
        self.assertIn("city_not_in_catalog", codes)
        self.assertEqual(result["effective_scope"]["selection"]["city"], "天津")
        self.assertIn("cities", result["effective_scope"]["catalog_evidence"])
        self.assertEqual(result["disposition"], "empty")
        self.assertEqual(result["counts"]["observed"], 0)

    def test_industries_come_from_schema_choices(self):
        """行业候选取自 schema 的 --industry 选项，不补编码。"""
        schema = {"commands": {"search": {"options": {"--industry": {"choices": ["电子商务", "游戏"]}}}}}
        self.respond({"stdout": json.dumps(envelope("schema", schema), ensure_ascii=False)})
        result = self.execute("industries", {})
        self.assertEqual(result["status"], "completed")
        self.assertEqual([row["record"] for row in result["observations"]],
                         [{"name": "电子商务"}, {"name": "游戏"}])
        self.assertEqual(result["observations"][0]["evidence"]["path"],
                         ["data", "commands", "search", "options", "--industry", "choices", 0])
        snapshot = self.snapshot("industries")
        self.assertEqual(snapshot["entries"], [{"name": "电子商务"}, {"name": "游戏"}])

    def test_unknown_catalog_is_declared(self):
        """未同步目录时不能假装核对过覆盖。"""
        self.respond({"stdout": json.dumps(envelope("search", [], pagination=page(total=0)),
                                           ensure_ascii=False)})
        result = self.execute("jobs.search", {"query": "Java", "city": "上海"})
        self.assertIn("catalog_unknown", [item["code"] for item in result["scope_deviations"]])

    def test_salary_semantics_require_explicit_approximation(self):
        """严格薪资下限在未获许可时于请求前阻断。"""
        result = self.execute("jobs.search", {"query": "Java", "salary": "20-50K", "salary_min_k": 20})
        self.assertEqual(result["status"], "not_executed")
        self.assertEqual(result["reason"]["code"], "invalid_parameters")
        self.assertEqual(self.calls(), [])

    def test_salary_floor_rejects_low_records(self):
        """允许近似后仍在本地拒收低于下限的岗位。"""
        self.respond({"stdout": json.dumps(envelope("search", JOBS, pagination=page()),
                                           ensure_ascii=False)})
        result = self.execute("jobs.search", {"query": "Java", "salary": "20-50K",
                                              "salary_min_k": 20, "allow_approximate_salary": True})
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["counts"], {"observed": 2, "accepted": 1, "rejected": 1})
        self.assertEqual(result["disposition"], "partially_accepted")
        self.assertEqual([row["validation"]["code"] for row in result["observations"]],
                         ["salary_floor_met", "salary_below_floor"])
        codes = [item["code"] for item in result["scope_deviations"]]
        self.assertIn("filter_semantics", codes)
        self.assertIn("local_narrowing", codes)

    def test_title_condition_is_local_and_rejects_mismatch(self):
        """标题包含是本地硬条件，不发送给工具。"""
        self.respond({"stdout": json.dumps(envelope("search", JOBS, pagination=page()),
                                           ensure_ascii=False)})
        result = self.execute("jobs.search", {"query": "开发", "title_contains": "go"})
        self.assertEqual(result["counts"], {"observed": 2, "accepted": 1, "rejected": 1})
        self.assertEqual([row["validation"]["code"] for row in result["observations"]],
                         ["title_mismatch", "matched"])
        self.assertNotIn("--title-contains", " ".join(self.calls()[-1]))

    def test_incomplete_records_are_invalid(self):
        """缺少标识或标题的记录按数据质量拒收。"""
        rows = [{"title": "无标识"}, {"job_id": "j2", "title": " "}, {"job_id": "j3", "title": "正常"}]
        self.respond({"stdout": json.dumps(envelope("search", rows, pagination=page(total=3)),
                                           ensure_ascii=False)})
        result = self.execute("jobs.search", {"query": "Java"})
        self.assertEqual([row["validation"]["code"] for row in result["observations"]],
                         ["invalid_record_id", "invalid_title", "quality_passed"])

    def test_window_completeness_follows_platform_evidence(self):
        """平台没有声明没有下一页时窗口不算完整。"""
        self.respond({"stdout": json.dumps(envelope("search", JOBS,
                                                    pagination={**page(), "has_more": None,
                                                                "has_more_source": "unknown"}),
                                           ensure_ascii=False)})
        result = self.execute("jobs.search", {"query": "Java"})
        self.assertIs(result["observed_scope"]["complete"], False)

    def session_case(self, data=None, *, ok=True, error=None):
        """构造一次会话探测的返回，不消耗业务响应。"""
        self.respond(session={"stdout": json.dumps(envelope("doctor", data, ok=ok, error=error),
                                                   ensure_ascii=False)})

    def test_session_states_map_from_local_diagnosis(self):
        """本地诊断映射为统一会话状态，不猜可用。"""
        cases = [
            ({"summary": "healthy", "auth_state": "complete"}, "READY"),
            ({"summary": "broken", "auth_state": "missing"}, "AUTH_REQUIRED"),
            ({"summary": "broken", "auth_state": "expired"}, "EXPIRED"),
            ({"summary": "broken", "auth_state": "confused"}, "UNKNOWN"),
        ]
        for data, expected in cases:
            with self.subTest(expected=expected):
                self.session_case(data)
                store = Store(self.state)
                with closing(store.db):
                    status = governance.session_status(store, self.binding)
                self.assertEqual(status["state"], expected)
                self.assertEqual(status["provider"], "boss-agent-cli")

    def test_missing_login_blocks_before_business_call(self):
        """未登录时不启动业务命令，也不产生观测。"""
        self.session_case({"summary": "broken", "auth_state": "missing"})
        result = self.execute("jobs.search", {"query": "Java"})
        self.assertEqual(result["status"], "not_executed")
        self.assertEqual(result["reason"]["code"], "auth_required")
        self.assertEqual(self.calls(), [])

    def test_unavailable_diagnosis_is_not_ready(self):
        """诊断不可用时按不可用处理，不降级成未知可用。"""
        self.session_case(None, ok=False,
                          error={"code": "LOCAL_IO_ERROR", "message": "数据目录不可读"})
        store = Store(self.state)
        with closing(store.db):
            status = governance.session_status(store, self.binding)
        self.assertEqual(status["state"], "UNAVAILABLE")
        self.assertIn("数据目录不可读", status["reason"])

    def test_session_ready_but_paused_source_still_blocks(self):
        """会话就绪不解除来源暂停。"""
        self.session_case({"summary": "healthy", "auth_state": "complete"})
        binding = BossCLI(
            executable=(sys.executable, "-B", str(STUB)), data_dir=self.data_dir, timeout=2,
            declaration={"id": "boss", "access": {"paused": True, "reason": "安全验证"}},
        )
        store = Store(self.state)
        with closing(store.db):
            result = ExecutionService(store, binding).execute({
                "version": "0.1", "request_id": "t", "source": SOURCE,
                "capability": "jobs.search", "parameters": {"query": "Java"},
            })
        self.assertEqual(result["status"], "not_executed")
        self.assertEqual(result["reason"]["code"], "paused_static")

    def test_unknown_parameter_blocks_before_spawn(self):
        """未声明参数在启动工具前拒绝。"""
        result = self.execute("jobs.search", {"query": "Java", "industry_code": "100001"})
        self.assertEqual(result["status"], "not_executed")
        self.assertEqual(result["reason"]["code"], "invalid_parameters")
        self.assertEqual(self.calls(), [])

    def test_shared_rate_window_blocks_second_call(self):
        """同一来源共用最小间隔，过近的调用在启动工具前被拒绝。"""
        binding = BossCLI(
            executable=(sys.executable, "-B", str(STUB)), data_dir=self.data_dir, timeout=2,
            declaration={"id": "boss", "access": {"paused": False, "minimum_interval": 60}},
        )
        self.respond({"stdout": json.dumps(envelope("cities", {"count": len(CITIES), "cities": CITIES}), ensure_ascii=False)},
                     {"stdout": json.dumps(envelope("search", JOBS, pagination=page()),
                                           ensure_ascii=False)})
        store = Store(self.state)
        with closing(store.db):
            service = ExecutionService(store, binding)
            first = service.execute({"version": "0.1", "request_id": "a", "source": SOURCE,
                                     "capability": "cities", "parameters": {}})
            second = service.execute({"version": "0.1", "request_id": "b", "source": SOURCE,
                                      "capability": "jobs.search", "parameters": {"query": "Java"}})
        self.assertEqual(first["status"], "completed")
        self.assertEqual(second["status"], "not_executed")
        self.assertEqual(second["reason"]["code"], "rate_limit")
        self.assertEqual(len(self.calls()), 1)

    def test_source_pause_blocks_before_spawn(self):
        """既有访问暂停不清除、不绕过，也不启动业务命令。"""
        binding = BossCLI(
            executable=(sys.executable, "-B", str(STUB)), data_dir=self.data_dir, timeout=2,
            declaration={"id": "boss", "access": {"paused": True, "reason": "access_restricted"}},
        )
        self.respond({"stdout": json.dumps(envelope("search", JOBS, pagination=page()))})
        store = Store(self.state)
        with closing(store.db):
            result = ExecutionService(store, binding).execute({
                "version": "0.1", "request_id": "t-paused", "source": SOURCE,
                "capability": "jobs.search", "parameters": {"query": "Java"},
            })
        self.assertEqual(result["status"], "not_executed")
        self.assertEqual(result["reason"]["code"], "paused_static")
        self.assertIn("access_restricted", result["reason"]["message"])
        self.assertEqual(self.calls(), [])

    def test_version_mismatch_blocks_execution(self):
        """工具版本不是 4.0.0 时停止，不执行采集。"""
        self.control.write_text(json.dumps({"version": "boss, version 3.9.0\n", "responses": []}),
                                encoding="utf-8")
        result = self.execute("jobs.search", {"query": "Java"})
        self.assertEqual(result["status"], "not_executed")
        self.assertEqual(result["reason"]["code"], "invalid_parameters")

    def test_tool_status_is_recorded(self):
        """状态查询作为独立能力保留诊断。"""
        self.respond({"stdout": json.dumps(envelope("status", {"logged_in": True, "live": False,
                                                              "auth_state": "ready"}))})
        result = self.execute("tool.status", {})
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["observations"][0]["record"], {"logged_in": True, "live": False,
                                                               "auth_state": "ready"})

    def test_salary_floor_parses_common_forms(self):
        """月薪下限只解析可识别形式，不猜测。"""
        self.assertEqual(salary_floor("25-50K"), 25.0)
        self.assertEqual(salary_floor("15K-25K 元/月"), 15.0)
        self.assertIsNone(salary_floor("面议"))
        self.assertIsNone(salary_floor(None))

    def test_cross_process_inspect_and_evidence(self):
        """另一进程按执行标识复核摘要、观测与 provider_raw。"""
        self.respond({"stdout": json.dumps(envelope("search", JOBS, pagination=page()),
                                           ensure_ascii=False)})
        result = self.execute("jobs.search", {"query": "Java 开发"})
        self.assertEqual(result["status"], "completed")
        script = """
import json, sys
from contextlib import closing
from platform_data.execution import ExecutionService
from platform_data.storage import Store
store = Store(sys.argv[1])
with closing(store.db):
    execution = ExecutionService(store).inspect(sys.argv[2])
    raw, = [ref for ref in execution["evidence"] if ref["kind"] == "provider_raw"]
    artifact = store.show(raw["evidence_id"])
    payload = json.loads(artifact["response_body"])
    rows = []
    for observation in execution["observations"]:
        value = payload
        for part in observation["evidence"]["path"]:
            value = value[part]
        rows.append((observation["record"]["job_id"], value["job_id"]))
    print(json.dumps({"status": execution["status"], "rows": rows,
                      "kinds": [ref["kind"] for ref in execution["evidence"]]}))
"""
        completed = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", "-c", script, str(self.state), result["execution_id"]],
            capture_output=True, encoding="utf-8", timeout=20,
            env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")},
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        reopened = json.loads(completed.stdout)
        self.assertEqual(reopened["status"], "completed")
        self.assertEqual(reopened["rows"], [["j1", "j1"], ["j2", "j2"]])
        self.assertEqual(reopened["kinds"], ["provider_raw", "normalized"])
