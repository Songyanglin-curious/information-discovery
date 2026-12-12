"""使用回环 HTTP 核对 Flexport 从请求到证据的完整路径。"""

import json
import os
import subprocess
import sys
import unittest
from contextlib import closing
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch
from urllib.parse import urlsplit

from platform_data import http
from platform_data.contracts import ContractError
from platform_data.execution import ExecutionService
from platform_data.flexport_execution import FlexportHTTP
from platform_data.registry import platforms
from platform_data.storage import Store


SOURCE = "greenhouse-flexport"


class FlexportExecutionTests(unittest.TestCase):
    """验证本地请求和原始响应引用，不请求真实平台。"""

    def setUp(self):
        """将内置声明的端点全部转向隔离的本地服务器。"""
        self.calls = []
        self.routes = {}
        calls, routes = self.calls, self.routes

        class Handler(BaseHTTPRequestHandler):
            """返回预先设定的状态、头和正文，记录实际传输参数。"""

            def log_message(self, *_args):
                """不向测试终端写入回环请求日志。"""

            def do_GET(self):
                """根据包含查询字符串的原始路径选择响应。"""
                calls.append(self.path)
                status, body, headers = routes.get(self.path, (404, "{}", {}))
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(body.encode("utf-8"))

        server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), Handler))
        port = server.server_port
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)

        self.enterContext(patch.dict(os.environ, {"no_proxy": "*", "NO_PROXY": "*"}))
        real_send = http.send

        def send_loopback_only(outbound, *args, **kwargs):
            """若 URL 未被替换，则在真实 HTTP 传输之前停止测试。"""
            address = urlsplit(outbound.full_url)
            self.assertEqual((address.scheme, address.hostname, address.port), ("http", "127.0.0.1", port))
            return real_send(outbound, *args, **kwargs)

        self.enterContext(patch.object(http, "send", side_effect=send_loopback_only))
        self.adapter = deepcopy(platforms()[SOURCE])
        self.adapter["access"]["minimum_interval"] = 0
        for group in ("operations", "catalogs"):
            for definition in self.adapter[group].values():
                if "http" in definition:
                    contract = definition["http"]
                    suffix = contract["url"].split("/v1/boards/flexport", 1)[1]
                    contract["url"] = f"http://127.0.0.1:{port}{suffix}"

        self.state_dir = self.enterContext(TemporaryDirectory())
        self.store = Store(self.state_dir)
        self.enterContext(closing(self.store.db))
        self.binding = FlexportHTTP(self.adapter)
        self.service = ExecutionService(self.store, self.binding)

    def respond(self, path, payload, *, status=200, headers=None):
        """为一路请求设置 JSON 响应而不发起 I/O。"""
        self.routes[path] = (status, json.dumps(payload, ensure_ascii=False), headers or {})

    def execute(self, capability, parameters=None, *, allow_widening=False):
        """经应用层执行一个 Flexport 能力。"""
        return self.service.execute({
            "version": "0.1", "request_id": capability, "source": SOURCE, "capability": capability,
            "parameters": parameters or {}, "allow_scope_widening": allow_widening,
        })

    def raw(self, execution):
        """由执行引用读取 HTTP 工件，而不是依赖返回值顺序。"""
        identifiers = [ref["evidence_id"] for ref in execution["evidence"] if ref["kind"] == "origin_raw"]
        identifier, = identifiers
        evidence = self.store.show(identifier)
        return identifier, evidence, json.loads(evidence["response_body"])

    def test_process_exit_before_http_conversion_preserves_raw(self):
        """原始响应写入后中断，新进程仍能查到未完成执行和同一份正文。"""
        self.respond("/jobs?content=true", {"jobs": [{"id": 42, "title": "示例"}]})
        child_env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")}
        acquire_first = '''
import json, os, sys
from unittest.mock import patch
from platform_data.execution import ExecutionService
from platform_data.flexport_execution import FlexportHTTP
from platform_data.storage import Store
adapter = json.loads(sys.argv[2])
assert adapter['operations']['jobs.list']['http']['url'].startswith('http://127.0.0.1:')
with patch('platform_data.acquire.parse_response', side_effect=lambda *a, **kw: os._exit(73)):
    ExecutionService(Store(sys.argv[1]), FlexportHTTP(adapter)).execute({
        'version':'0.1', 'request_id':'crash-test', 'source':'greenhouse-flexport', 'capability':'jobs.list'})
'''
        run = subprocess.run([sys.executable, "-B", "-X", "utf8", "-c", acquire_first,
                              self.state_dir, json.dumps(self.adapter)], env=child_env,
                             capture_output=True, text=True, encoding="utf-8", timeout=15)
        self.assertEqual(run.returncode, 73, run.stderr)
        self.assertEqual(self.calls, ["/jobs?content=true"])
        inspect_only = '''
import json, sys
from platform_data.execution import ExecutionService
from platform_data.storage import Store
store = Store(sys.argv[1]); service = ExecutionService(store)
parent, = [e for e in store.list('greenhouse-flexport') if e['operation'] == 'execution']
result = service.inspect(parent['id'])
raw, = result['evidence']
print(json.dumps({'result':result, 'raw':store.show(raw['evidence_id'])}))
'''
        inspect = subprocess.run([sys.executable, "-B", "-X", "utf8", "-c", inspect_only, self.state_dir],
                                 env=child_env, capture_output=True, text=True, encoding="utf-8", timeout=15)
        self.assertEqual(inspect.returncode, 0, inspect.stderr)
        saved = json.loads(inspect.stdout)
        self.assertEqual(saved["result"]["status"], "incomplete")
        self.assertIsNone(saved["result"]["counts"])
        self.assertEqual(saved["result"]["evidence"][0]["kind"], "origin_raw")
        self.assertEqual(json.loads(saved["raw"]["response_body"])["jobs"][0]["id"], 42)

    def test_discovery_and_catalog_read_stay_local(self):
        """声明有无目录依赖，不因查看能力或快照访问平台。"""
        binding = FlexportHTTP()
        self.assertFalse(binding.describe("jobs.list")["catalog_required"])
        self.assertTrue(binding.describe("offices.jobs")["catalog_required"])
        self.assertEqual(binding.describe("offices")["adapter_version"], "1.0.0")
        self.assertIsNone(binding.get_catalog(self.store, "offices"))
        with self.assertRaises(ContractError):
            binding.describe("companies.search")
        with self.assertRaises(ContractError):
            binding.get_catalog(self.store, "cities")
        self.assertEqual(self.calls, [])

    def test_list_needs_no_catalog_and_cites_raw_response(self):
        """全板列表可直接执行，确认空与失败分开记录。"""
        self.respond("/jobs?content=true", {"jobs": []})
        result = self.execute("jobs.list")
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["disposition"], "empty")
        self.assertEqual(result["counts"], {"observed": 0, "accepted": 0, "rejected": 0})
        self.assertEqual(self.calls, ["/jobs?content=true"])
        self.assertEqual(self.raw(result)[2], {"jobs": []})
        self.assertEqual({ref["kind"] for ref in result["evidence"]}, {"origin_raw", "normalized"})
        with closing(Store(self.state_dir).db) as new_db:
            self.assertEqual(new_db.execute("PRAGMA user_version").fetchone()[0], 3)
        reader = Store(self.state_dir)
        with closing(reader.db):
            self.assertEqual(ExecutionService(reader).inspect(result["execution_id"]), result)

    def test_title_condition_needs_widening_and_is_not_sent_to_provider(self):
        """仅请求许可时取整板样本，逐条解释拒收且不发送标题参数。"""
        self.respond("/jobs?content=true", {"jobs": [
            {"id": 1, "title": "JAVA 工程师"}, {"id": 2, "title": "Go 工程师"}, {"id": 3},
        ]})
        blocked = self.execute("jobs.list", {"title_contains": "Java"})
        self.assertEqual(blocked["status"], "not_executed")
        self.assertEqual(blocked["reason"]["code"], "scope_widening_not_allowed")
        self.assertEqual(self.calls, [])
        result = self.execute("jobs.list", {"title_contains": "Java"}, allow_widening=True)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["disposition"], "partially_accepted")
        self.assertEqual(result["counts"], {"observed": 3, "accepted": 1, "rejected": 2})
        self.assertEqual(result["requested_scope"]["selection"], {"title_contains": "Java"})
        self.assertEqual(result["effective_scope"]["selection"], {})
        self.assertEqual(result["effective_scope"]["local_selection"], {"title_contains": "Java"})
        self.assertEqual(result["scope_deviations"][0]["code"], "scope_widened")
        self.assertEqual(self.calls, ["/jobs?content=true"])
        raw_id, _, body = self.raw(result)
        codes = ["matched", "title_mismatch", "title_unverified"]
        for index, row in enumerate(result["observations"]):
            self.assertEqual(row["validation"]["code"], codes[index])
            self.assertEqual(row["evidence"], {"evidence_id": raw_id, "path": ["jobs", index]})
            self.assertEqual(row["record"], body["jobs"][index])

    def test_office_mapping_requires_snapshot_and_retains_nested_paths(self):
        """使用已缓存办公室目录解析名称和编码，不把办公室当作工作地。"""
        missing = self.execute("offices.jobs", {"office": 12})
        self.assertEqual(missing["status"], "not_executed")
        self.assertEqual(self.calls, [])
        self.respond("/offices", {"offices": [{"id": 12, "name": "Shanghai", "parent_id": None}]})
        self.respond("/offices/12", {"id": 12, "departments": [
            {"jobs": [{"id": 101, "title": "Engineer", "location": {"name": "Shenzhen"}}]},
            {"jobs": [{"id": 102, "title": "Operations"}]},
        ]})
        synced = self.execute("offices")
        self.assertEqual(synced["status"], "completed")
        raw_catalog_id = self.raw(synced)[0]
        self.assertEqual(self.binding.get_catalog(self.store, "offices")["evidence_id"], raw_catalog_id)
        self.assertEqual(self.calls, ["/offices"])
        invalid = self.execute("offices.jobs", {"office": "unknown"})
        self.assertEqual(invalid["status"], "not_executed")
        self.assertEqual(self.calls, ["/offices"])

        result = self.execute("offices.jobs", {"office": "Shanghai"})
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["requested_scope"]["selection"], {"office": "Shanghai"})
        self.assertEqual(result["effective_scope"]["selection"], {"office": 12})
        self.assertEqual(result["effective_scope"]["catalog_evidence"], {"offices": raw_catalog_id})
        self.assertEqual(result["observed_scope"]["selection"], {"office": 12})
        self.assertEqual(result["counts"], {"observed": 2, "accepted": 2, "rejected": 0})
        raw_id, evidence, _ = self.raw(result)
        self.assertEqual(evidence["request"]["catalog_evidence"], {"offices": raw_catalog_id})
        first, second = result["observations"]
        self.assertEqual(first["record"]["location"], {"name": "Shenzhen"})
        self.assertEqual(first["evidence"], {"evidence_id": raw_id, "path": ["departments", 0, "jobs", 0]})
        self.assertEqual(second["evidence"]["path"], ["departments", 1, "jobs", 0])
        self.assertEqual(self.calls, ["/offices", "/offices/12"])

        self.respond("/offices/12", {"id": 13, "departments": [{"jobs": [{"id": 103}]}]})
        mismatch = self.execute("offices.jobs", {"office": 12})
        self.assertEqual(mismatch["status"], "failed")
        self.assertEqual(mismatch["reason"]["code"], "parse_failed")
        self.assertEqual(mismatch["observations"], [])
        self.assertEqual(self.raw(mismatch)[2]["id"], 13)

    def test_detail_id_mismatch_is_rejected_with_evidence(self):
        """单条详情的返回 ID 不同时不采纳，也不丢失证据。"""
        self.respond("/jobs/45", {"id": 46, "title": "Engineer", "content": "Details"})
        result = self.execute("jobs.detail", {"id": 45})
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["disposition"], "all_rejected")
        self.assertEqual(result["observations"][0]["validation"]["code"], "detail_id_mismatch")
        self.assertEqual(result["observations"][0]["evidence"]["path"], [])
        self.assertEqual(self.raw(result)[2]["id"], 46)
        self.assertEqual(self.calls, ["/jobs/45"])

    def test_invalid_list_shape_is_not_reported_as_empty(self):
        """可解码但形状错误时，仍能追溯异常 HTTP 正文。"""
        self.respond("/jobs?content=true", {"jobs": {"id": 1}})
        result = self.execute("jobs.list")
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["reason"]["code"], "parse_failed")
        self.assertIsNone(result["counts"])
        self.assertEqual(self.raw(result)[2], {"jobs": {"id": 1}})

    def test_department_catalog_reuses_existing_tree_and_last_good_snapshot(self):
        """目录字段映射、层级校验及异常刷新沿用存量实现。"""
        self.respond("/departments", {"departments": [
            {"id": 3, "name": "Operations", "parent_id": None},
        ]})
        result = self.execute("departments")
        self.assertEqual(result["status"], "completed")
        catalog = self.binding.get_catalog(self.store, "departments")
        self.assertEqual(catalog["entries"], [{"code": 3, "name": "Operations", "parent": None}])
        self.assertEqual(catalog["evidence_id"], self.raw(result)[0])
        self.assertEqual(result["observations"][0]["evidence"]["path"], ["departments", 0])

        self.respond("/departments", {"departments": [
            {"id": 3, "name": "Operations", "parent_id": 3},
        ]})
        invalid = self.execute("departments")
        self.assertEqual(invalid["status"], "failed")
        self.assertEqual(invalid["reason"]["code"], "parse_failed")
        self.assertEqual(self.binding.get_catalog(self.store, "departments"), catalog)

    def test_declared_total_does_not_hide_incomplete_window(self):
        """源方总数大于实测行数时，不把这一次观察报告为完整。"""
        self.respond("/jobs?content=true", {"jobs": [{"id": 1}], "meta": {"total": 2}})
        result = self.execute("jobs.list")
        self.assertEqual(result["counts"], {"observed": 1, "accepted": 1, "rejected": 0})
        self.assertIs(result["observed_scope"]["complete"], False)
        self.assertEqual(result["observed_scope"]["declared_total"], 2)
        self.assertEqual(result["observed_scope"]["record_count"], 1)
        self.assertEqual(self.calls, ["/jobs?content=true"])

    def test_configured_pause_blocks_without_http(self):
        """静态暂停不产生 HTTP 工件或请求，也不丢失执行诊断。"""
        self.adapter["access"]["paused"] = True
        self.service = ExecutionService(self.store, FlexportHTTP(self.adapter))
        result = self.execute("jobs.list")
        self.assertEqual(result["status"], "not_executed")
        self.assertEqual(result["attempts"], [])
        self.assertEqual(self.calls, [])
        self.assertIsNone(result["observed_scope"])

    def test_followup_http_failure_keeps_first_window(self):
        """通过测试绑定追加第二步，核对已保存窗口不被后续失败覆盖。"""
        respond = self.respond

        class TwoWindows(FlexportHTTP):
            """只在测试中扩展为两步；不把它公布为真实 Flexport 能力。"""

            def collect(self, store, capability, prepared, execution_id):
                """先返回正常窗口，再模拟下一次调用遇到 403。"""
                yield from super().collect(store, capability, prepared, execution_id)
                respond("/jobs?content=true", {"error": "forbidden"}, status=403)
                yield from super().collect(store, capability, prepared, execution_id)

        self.service = ExecutionService(self.store, TwoWindows(self.adapter))
        self.respond("/jobs?content=true", {"jobs": [{"id": 1}]})
        result = self.execute("jobs.list")
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["reason"]["code"], "restricted")
        self.assertEqual(result["counts"], {"observed": 1, "accepted": 1, "rejected": 0})
        self.assertFalse(result["observed_scope"]["complete"])
        self.assertEqual(len(result["observed_scope"]["windows"]), 1)
        observations = result["observations"]
        self.assertEqual(self.store.show(observations[0]["evidence"]["evidence_id"])["http_status"], 200)
        raw_ids = [ref["evidence_id"] for ref in result["evidence"] if ref["kind"] == "origin_raw"]
        self.assertEqual([self.store.show(identifier)["http_status"] for identifier in raw_ids], [200, 403])
        self.assertEqual(self.calls, ["/jobs?content=true", "/jobs?content=true"])

    def test_minimum_interval_is_shared_across_capabilities(self):
        """同一招聘板的目录和职位请求共享原有的最小调用间隔。"""
        interval = platforms()[SOURCE]["access"]["minimum_interval"]
        self.adapter["access"]["minimum_interval"] = interval
        self.service = ExecutionService(self.store, FlexportHTTP(self.adapter))
        self.respond("/jobs?content=true", {"jobs": []})
        self.respond("/offices", {"offices": []})
        with patch("platform_data.storage.time", return_value=1000):
            self.assertEqual(self.execute("jobs.list")["status"], "completed")
        with patch("platform_data.storage.time", return_value=1000 + interval - 1):
            self.assertEqual(self.execute("offices")["status"], "not_executed")
        self.assertEqual(self.calls, ["/jobs?content=true"])
        with patch("platform_data.storage.time", return_value=1000 + interval):
            self.assertEqual(self.execute("offices")["status"], "completed")
        self.assertEqual(self.calls, ["/jobs?content=true", "/offices"])

    def test_retry_after_and_access_pause_block_later_calls(self):
        """共享访问账本继续执行 429 冷却和 403 暂停。"""
        self.respond("/jobs?content=true", {"error": "retry later"}, status=429, headers={"Retry-After": "90"})
        limited = self.execute("jobs.list")
        self.assertEqual(limited["status"], "failed")
        self.assertEqual(self.raw(limited)[1]["http_status"], 429)
        self.assertIn("cooldown_until", self.store.access_status(SOURCE))
        self.assertEqual(self.execute("departments")["status"], "not_executed")
        self.assertEqual(self.calls, ["/jobs?content=true"])

        until = self.store.access_status(SOURCE)["cooldown_until"]
        self.respond("/jobs?content=true", {"error": "forbidden"}, status=403)
        with patch("platform_data.storage.time", return_value=until + 1):
            denied = self.execute("jobs.list")
            self.assertEqual(denied["status"], "failed")
            self.assertEqual(self.raw(denied)[1]["http_status"], 403)
            self.assertEqual(self.execute("offices")["status"], "not_executed")
        self.assertEqual(self.store.access_status(SOURCE)["paused_reason"], "HTTP 403")
        self.assertEqual(self.calls, ["/jobs?content=true", "/jobs?content=true"])


if __name__ == "__main__":
    unittest.main()
