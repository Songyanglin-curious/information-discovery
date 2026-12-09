import json
import io
import os
import subprocess
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.util import find_spec
from pathlib import Path
from socket import socket
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
from urllib.request import urlopen
from unittest.mock import Mock, patch
from urllib.error import URLError
from urllib.parse import parse_qs, urlsplit

from platform_data import batch, cdp, http
from platform_data.acquire import execute
from platform_data.cli import main, observation_status, replay_evidence
from platform_data.contracts import AcquisitionError, ContractError
from platform_data.lab import capture_fixture, main as lab_main
from platform_data.storage import Store


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "/unexpected")
            self.end_headers()
            return
        if self.path == "/browser":
            content_type = "text/html"
            body = b"""<button id="search" onclick="for (const page of [1,2]) fetch('/jobs',
                       {method:'POST',body:JSON.stringify({search:{page},token:'demo-secret'})})">Search</button>"""
        else:
            content_type = "application/json"
            row = {"code": "31", "name": "上海", "internal": "source-only"}
            body = json.dumps({"items": [row], "detail": row, "path": self.path}).encode()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.path += "?page=" + str(request["search"]["page"])
        self.do_GET()


VALIDATION_CITIES = (
    "北京 上海 天津 重庆 石家庄 太原 呼和浩特 沈阳 长春 哈尔滨 南京 杭州 合肥 福州 南昌 济南 "
    "郑州 武汉 长沙 广州 南宁 海口 成都 贵阳 昆明 拉萨 西安 兰州 西宁 银川 乌鲁木齐 深圳 苏州 宁波 厦门 青岛"
).split()


class CoverageHandler(Handler):
    def do_GET(self):
        url = urlsplit(self.path)
        if url.path == "/cities":
            data = [{"code": str(index), "name": city}
                    for index, city in enumerate(VALIDATION_CITIES, 1)]
        elif url.path == "/categories":
            data = [{"code": "A", "name": "产品"}, {"code": "B", "name": "技术"}]
        else:
            scope = {key: values[0] for key, values in parse_qs(url.query).items()}
            data = [{"scope": scope, "id": f"{scope['city_code']}-{scope['category_code']}-{scope['page']}"}]
        body = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class TransportTests(unittest.TestCase):
    @unittest.skipUnless(find_spec("playwright"), "未安装 Lab 可选依赖")
    def test_lab_reports_unavailable_browser_without_traceback(self):
        with TemporaryDirectory() as directory, socket() as guard:
            guard.bind(("127.0.0.1", 0))
            endpoint = f"http://127.0.0.1:{guard.getsockname()[1]}"
            recipe = Path(directory) / "recipe.json"
            recipe.write_text('{"platform":"demo"}', encoding="utf-8")
            stderr = io.StringIO()
            with redirect_stderr(stderr):
                result = lab_main([str(recipe), "--cdp-endpoint", endpoint, "--discover"])
            self.assertEqual(result, 2)
            self.assertIn("浏览器", stderr.getvalue())

    def test_invalid_catalog_refresh_preserves_last_good_snapshot(self):
        with TemporaryDirectory() as directory:
            store = Store(directory)
            try:
                self.check_catalog_rejection(store)
            finally:
                store.db.close()

    def check_catalog_rejection(self, store):
        definition = {"status": "verified", "http": {"url": "https://example.test/cities"}}
        adapter = {"id": "demo", "version": "1", "access": {"minimum_interval": 0}}
        good = [{"code": 1, "name": "City"}, {"code": "district", "name": "District", "parent": 1}]
        with patch("platform_data.http.request", return_value=(200, json.dumps(good))):
            first = execute(store, adapter, "cities", definition, {}, catalog=True)
        invalid_catalogs = [
            [good[0], good[0]],
            [{"code": [], "name": "City"}],
            [{"code": 1, "name": 123}],
            [{"code": 1, "name": "City", "parent": 2}],
            [{"code": 1, "name": "City", "parent": 1}],
        ]
        for rows in invalid_catalogs:
            with self.subTest(rows=rows), patch("platform_data.http.request", return_value=(200, json.dumps(rows))):
                with self.assertRaises(AcquisitionError) as raised:
                    execute(store, adapter, "cities", definition, {}, catalog=True)
                self.assertEqual(raised.exception.code, "parse_failed")
                evidence = store.show(raised.exception.evidence_id)
                self.assertEqual(observation_status(evidence), "parse_failed")
                self.assertEqual(json.loads(evidence["response_body"]), rows)
                snapshot = store.catalog_snapshot("demo", "cities")
                self.assertEqual(snapshot["evidence_id"], first["evidence_id"])
                self.assertEqual(snapshot["entries"], good)

    def test_http_redirect_is_reported_and_not_followed(self):
        with TemporaryDirectory() as directory, ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            worker = Thread(target=server.serve_forever)
            worker.start()
            try:
                store = Store(directory)
                route = f"http://127.0.0.1:{server.server_port}/redirect"
                with closing(store.db), self.assertRaises(AcquisitionError) as raised:
                    execute(store, {"id": "demo", "version": "1"}, "items.list",
                            {"status": "verified", "http": {"url": route}}, {})
                self.assertEqual(raised.exception.code, "http_failed")
                reopened = Store(directory)
                with closing(reopened.db):
                    self.assertEqual(reopened.show(raised.exception.evidence_id)["http_status"], 302)
            finally:
                server.shutdown()
                worker.join()

    def test_shared_rate_group_applies_spacing_and_cooldown_across_sources(self):
        with TemporaryDirectory() as directory:
            store = Store(directory)
            policy = {"rate_group": "provider", "minimum_interval": 5}
            first = {"id": "board-one", "version": "1", "access": policy}
            second = {**first, "id": "board-two"}
            operation = {"status": "verified", "http": {"url": "https://example.test/jobs"}}
            with closing(store.db), patch("platform_data.storage.time", return_value=1000) as clock:
                with patch("platform_data.http.request", side_effect=[
                    (200, "[]"), (429, "{}", "20"), (200, "[]"),
                ]) as request:
                    execute(store, first, "jobs.list", operation, {})
                    with self.assertRaisesRegex(ContractError, "请求间隔"):
                        execute(store, second, "jobs.list", operation, {})
                    clock.return_value = 1005
                    with self.assertRaises(AcquisitionError):
                        execute(store, second, "jobs.list", operation, {})
                    clock.return_value = 1024
                    with self.assertRaisesRegex(ContractError, "限流冷却期"):
                        execute(store, first, "jobs.list", operation, {})
                    clock.return_value = 1025
                    execute(store, first, "jobs.list", operation, {})
                    self.assertEqual(request.call_count, 3)

    def test_verification_trial_only_runs_discovered_and_does_not_relabel_it(self):
        with TemporaryDirectory() as directory:
            store = Store(directory)
            adapter = {"id": "demo", "version": "1"}
            action = {"status": "discovered", "http": {"url": "https://example.test/jobs"},
                      "parameters": {"city": {"status": "discovered", "type": "string"}}}
            action["http"]["mapping"] = {"city": "city_code"}
            with closing(store.db), patch("platform_data.http.request", return_value=(200, "[]")) as send:
                with self.assertRaisesRegex(ContractError, "操作尚未验证"):
                    execute(store, adapter, "jobs.search", action, {"city": "31"})
                result = execute(store, adapter, "jobs.search", action, {"city": "31"},
                                 verification_trial=True)
                self.assertTrue(store.show(result["evidence_id"])["verification_trial"])
                self.assertEqual(action["status"], "discovered")
                with self.assertRaisesRegex(ContractError, "操作尚未验证"):
                    execute(store, adapter, "jobs.search", {**action, "status": "unknown"}, {},
                            verification_trial=True)
                send.assert_called_once()

    def test_national_style_batch_verifies_every_wire_combination_and_resume(self):
        with TemporaryDirectory() as directory, ThreadingHTTPServer(("127.0.0.1", 0), CoverageHandler) as server:
            worker = Thread(target=server.serve_forever)
            worker.start()
            try:
                base = f"http://127.0.0.1:{server.server_port}"
                catalogs = {
                    name: {"status": "verified", "http": {"url": f"{base}/{name}"}}
                    for name in ("cities", "categories")
                }
                adapter = {
                    "id": "demo", "version": "1", "access": {"minimum_interval": 0},
                    "catalogs": catalogs, "operations": {"jobs.search": {
                        "status": "verified",
                        "parameters": {
                            "city": {"status": "verified", "type": "string", "catalog": "cities"},
                            "category": {"status": "verified", "type": "string", "catalog": "categories"},
                            "page": {"status": "verified", "type": "integer"},
                        },
                        "http": {"url": base + "/jobs",
                                 "mapping": {"city": "city_code", "category": "category_code", "page": "page"}},
                    }},
                }
                store = Store(directory)
                with closing(store.db):
                    for name, definition in catalogs.items():
                        execute(store, adapter, name, definition, {}, catalog=True)
                    manifest = {"items": [{"platform": "demo", "operation": "jobs.search",
                                           "vary": {"city": VALIDATION_CITIES,
                                                    "category": ["产品", "技术"], "page": [1, 2]}}]}
                    identifier = batch.create(store, manifest)["id"]
                    first = batch.run(store, identifier, {"demo": adapter}, 50)
                    second = batch.run(store, identifier, {"demo": adapter}, 100)
                    self.assertEqual(first["attempts"], 50)
                    self.assertEqual(first["summary"]["pending"], 94)
                    self.assertEqual(second["attempts"], 94)
                    self.assertEqual(second["summary"]["ok"], 144)
                    job_ids = set()
                    for item in second["items"]:
                        evidence = store.show(item["evidence_id"])
                        expected = item["parameters"]
                        self.assertEqual(evidence["batch"], {"id": identifier, "ordinal": item["ordinal"]})
                        row, = replay_evidence(evidence)
                        self.assertEqual(row["scope"], {
                            "city_code": str(VALIDATION_CITIES.index(expected["city"]) + 1),
                            "category_code": {"产品": "A", "技术": "B"}[expected["category"]],
                            "page": str(expected["page"]),
                        })
                        self.assertEqual(set(evidence["request"]["catalog_evidence"]), {"cities", "categories"})
                        job_ids.add(row["id"])
                    self.assertEqual(len(job_ids), 144)
                    self.assertEqual(len(store.list("demo")), 146)
            finally:
                server.shutdown()
                worker.join()
    def test_http_path_parameter_is_encoded_and_not_added_to_query(self):
        request = http.build_request(
            {"url": "https://example.test/jobs/{id}?content=true", "path_params": ["id"]},
            {"id": "north/1"},
        )
        self.assertEqual(request.full_url, "https://example.test/jobs/north%2F1?content=true")
        with self.assertRaisesRegex(ContractError, "路径参数无效"):
            http.build_request({"url": "https://example.test/jobs/{id}", "path_params": ["id"]},
                               {"id": ".."})

    def test_retry_after_is_persisted_and_future_calls_resume_when_due(self):
        with TemporaryDirectory() as directory:
            store = Store(directory)
            adapter = {"id": "demo", "version": "1", "access": {"minimum_interval": 3}}
            operation = {"status": "verified", "http": {"url": "https://example.test/jobs"}}
            with closing(store.db), patch("platform_data.storage.time", return_value=1000) as clock:
                with patch("platform_data.http.request", side_effect=[(429, "{}", "15"), (200, "[]")]) as request:
                    with self.assertRaises(AcquisitionError) as raised:
                        execute(store, adapter, "jobs.search", operation, {})
                    self.assertEqual(store.show(raised.exception.evidence_id)["cooldown_until"], 1015)
                    self.assertIsNone(store.access_status("demo")["paused_reason"])
                    clock.return_value = 1014
                    with self.assertRaisesRegex(ContractError, "限流冷却期"):
                        execute(store, adapter, "jobs.search", operation, {})
                    clock.return_value = 1015
                    self.assertEqual(execute(store, adapter, "jobs.search", operation, {})["data"], [])
                    self.assertEqual(request.call_count, 2)

    def test_unmapped_valid_parameter_does_not_consume_request_slot(self):
        with TemporaryDirectory() as directory:
            store = Store(directory)
            operation = {
                "status": "verified",
                "parameters": {"city": {"status": "verified", "type": "string"}},
                "http": {"url": "https://example.test/jobs"},
            }
            with closing(store.db), patch("platform_data.http.request") as request:
                with self.assertRaisesRegex(ContractError, "HTTP 参数缺少请求映射：city"):
                    execute(store, {"id": "demo", "version": "1"}, "jobs.search", operation,
                            {"city": "31"})
                request.assert_not_called()
                self.assertEqual(store.access_status("demo"), {})

    def test_http_timeout_retains_evidence_and_rate_slot(self):
        with TemporaryDirectory() as directory:
            store = Store(directory)
            adapter = {"id": "demo", "version": "1"}
            operation = {"status": "verified", "http": {"url": "https://example.test/jobs"}}
            with closing(store.db), patch("platform_data.http.request",
                                          side_effect=URLError(TimeoutError("socket timeout"))) as request:
                with self.assertRaises(AcquisitionError) as raised:
                    execute(store, adapter, "jobs.search", operation, {})
                self.assertEqual(raised.exception.code, "timeout")
                evidence = store.show(raised.exception.evidence_id)
                self.assertIsNone(evidence["http_status"])
                self.assertEqual(evidence["failure_code"], "timeout")
                with self.assertRaisesRegex(ContractError, "请求间隔"):
                    execute(store, adapter, "jobs.search", operation, {})
                request.assert_called_once()

    def test_cli_loads_local_adapter_and_uses_cached_city_code(self):
        with TemporaryDirectory() as directory, ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            worker = Thread(target=server.serve_forever)
            worker.start()
            try:
                base = f"http://127.0.0.1:{server.server_port}"
                adapter = Path(directory) / "demo.json"
                adapter.write_text(json.dumps({
                    "id": "demo", "version": "1", "access": {"minimum_interval": 0},
                    "catalogs": {"cities": {"status": "verified", "http": {"url": base + "/cities"},
                                           "response_path": ["items"]}},
                    "operations": {"jobs.search": {
                        "status": "verified",
                        "parameters": {"city": {"type": "string", "catalog": "cities",
                                                "status": "verified", "required": True}},
                        "http": {"url": base + "/jobs", "mapping": {"city": "city_code"}},
                        "response_path": ["path"],
                    }},
                }), encoding="utf-8")
                params = Path(directory) / "params.json"
                params.write_text('{"city":"上海"}', encoding="utf-8")
                prefix = ["--state-dir", directory, "--adapter", str(adapter)]
                with redirect_stdout(io.StringIO()):
                    self.assertEqual(main([*prefix, "catalog", "sync", "demo", "cities"]), 0)
                output = io.StringIO()
                with redirect_stdout(output):
                    self.assertEqual(main([*prefix, "fetch", "demo", "jobs.search",
                                           "--params-file", str(params)]), 0)
                self.assertEqual(json.loads(output.getvalue())["data"]["data"], "/jobs?city_code=31")
                store = Store(directory)
                with closing(store.db):
                    snapshot = store.catalog_snapshot("demo", "cities")
                    saved = store.show(json.loads(output.getvalue())["data"]["evidence_id"])
                    self.assertEqual(saved["request"]["catalog_evidence"], {"cities": snapshot["evidence_id"]})
                    self.assertEqual(saved["request"]["wire_fields"], [{"name": "city_code", "value": "31"}])
            finally:
                server.shutdown()
                worker.join()

    def test_http_200_challenge_is_a_paused_request_not_empty_data(self):
        with TemporaryDirectory() as directory:
            store = Store(directory)
            adapter = {"id": "demo", "version": "1"}
            operation = {
                "status": "verified", "http": {"url": "https://example.test/jobs"},
                "response_path": ["items"], "access_signals": [
                    {"path": ["challenge", "type"], "equals": "captcha", "reason": "验证码"},
                ],
            }
            with closing(store.db), patch("platform_data.http.request",
                                          return_value=(200, '{"challenge":{"type":"captcha"},"items":[]}')):
                with self.assertRaisesRegex(ContractError, "验证码"):
                    execute(store, adapter, "jobs.search", operation, {})
                evidence = store.show(store.list("demo")[0]["id"])
                self.assertEqual(evidence["access_restriction"], "验证码")
                self.assertEqual(store.access_status("demo")["paused_reason"], "验证码")
                with self.assertRaisesRegex(ContractError, "访问限制"):
                    replay_evidence(evidence)

    def test_http_pagination_and_detail_use_contract_and_replay(self):
        with TemporaryDirectory() as directory, ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            worker = Thread(target=server.serve_forever)
            worker.start()
            store = Store(directory)
            try:
                base = f"http://127.0.0.1:{server.server_port}"
                adapter = {"id": "demo", "version": "1", "access": {"minimum_interval": 0}}
                listing = {
                    "status": "verified", "http": {"url": base + "/jobs", "mapping": {"page": "p"}},
                    "parameters": {"page": {"status": "verified", "type": "integer", "minimum": 1,
                                            "required": True}},
                    "response_path": ["items"], "response_fields": {"job_id": ["code"]},
                }
                detail = {**listing, "http": {"url": base + "/detail", "mapping": {"id": "id"}},
                          "parameters": {"id": {"status": "verified", "type": "string",
                                                 "required": True}},
                          "response_path": ["detail"]}
                with closing(store.db):
                    for page in (1, 2):
                        result = execute(store, adapter, "jobs.search", listing, {"page": page})
                        saved = store.show(result["evidence_id"])
                        self.assertEqual(result["data"], [{"job_id": "31"}])
                        self.assertEqual(json.loads(saved["response_body"])["path"], f"/jobs?p={page}")
                        self.assertEqual(replay_evidence(saved), result["data"])
                    result = execute(store, adapter, "jobs.detail", detail, {"id": "31"})
                    saved = store.show(result["evidence_id"])
                    self.assertEqual(result["data"], {"job_id": "31"})
                    self.assertEqual(json.loads(saved["response_body"])["detail"]["internal"], "source-only")
                    self.assertEqual(replay_evidence(saved), result["data"])
            finally:
                server.shutdown()
                worker.join()

    @unittest.skipUnless(os.environ.get("PLATFORM_DATA_TEST_CHROME"), "未指定测试浏览器")
    def test_cdp_click_captures_real_browser_response(self):
        chrome = os.environ["PLATFORM_DATA_TEST_CHROME"]
        with TemporaryDirectory(ignore_cleanup_errors=True) as profile, ThreadingHTTPServer(
            ("127.0.0.1", 0), Handler
        ) as server:
            worker = Thread(target=server.serve_forever)
            worker.start()
            origin = f"http://127.0.0.1:{server.server_port}"
            process = None
            try:
                process = subprocess.Popen(
                    [chrome, "--headless", "--no-first-run", "--remote-debugging-port=0",
                     f"--user-data-dir={profile}", origin + "/browser"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
                port_file = Path(profile) / "DevToolsActivePort"
                deadline = monotonic() + 15
                while monotonic() < deadline:
                    if process.poll() is not None:
                        self.fail("测试浏览器提前退出")
                    try:
                        port = port_file.read_text().splitlines()[0]
                        endpoint = f"http://127.0.0.1:{port}"
                        with urlopen(endpoint + "/json/list", timeout=1) as response:
                            targets = json.load(response)
                        if any(item.get("url") == origin + "/browser" for item in targets):
                            break
                    except (OSError, IndexError):
                        pass
                    sleep(0.05)
                else:
                    self.fail("测试页面未出现在 CDP 端点")
                status, body, observed = cdp.request({
                    "page": origin + "/browser",
                    "trigger": {"kind": "click", "selector": "#search"},
                    "response": {"url": origin + "/jobs", "method": "POST", "json": {"page": ["search", "page"]}},
                }, {"page": 2}, endpoint, include_request=True)
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(body)["path"], "/jobs?page=2")
                self.assertEqual(observed["method"], "POST")
                self.assertEqual(observed["body"]["search"]["page"], 2)
                self.assertNotIn("demo-secret", json.dumps(observed))
                if find_spec("playwright") is not None:
                    discovery = capture_fixture({"platform": "demo", "page": origin + "/browser",
                                                 "selector": "#search"}, endpoint, discover=True)
                    self.assertEqual({row["request"]["body"]["search"]["page"]
                                      for row in discovery["candidates"]}, {1, 2})
                    self.assertNotIn("demo-secret", json.dumps(discovery))
                    passive = capture_fixture({"platform": "demo", "page": origin + "/browser",
                                               "selector": "#search"}, endpoint, discover=True, observe_seconds=1)
                    self.assertEqual(passive, {"platform": "demo", "candidates": [], "documents": []})
                    fixture = capture_fixture({
                        "platform": "demo", "operation": "jobs.search", "adapter_version": "1",
                        "page": origin + "/browser", "selector": "#search", "parameters": {"page": 2},
                        "response": {"url": origin + "/jobs", "method": "POST", "json": {"page": ["search", "page"]}},
                        "response_path": ["path"],
                    }, endpoint)
                    self.assertEqual(fixture["transport"], "playwright_lab")
                    self.assertEqual(replay_evidence(fixture), "/jobs?page=2")
                    self.assertEqual(fixture["request"]["body"], observed["body"])
                    contract = {
                        "page": origin + "/browser",
                        "trigger": {"kind": "click", "selector": "#search"},
                        "response": {"url": origin + "/jobs", "method": "POST",
                                     "json": {"page": ["search", "page"]}},
                    }
                    def send_from_existing_page():
                        sleep(1.5)
                        cdp.request(contract, {"page": 2}, endpoint)

                    sender = Thread(target=send_from_existing_page)
                    sender.start()
                    try:
                        recorded = capture_fixture({
                            "platform": "demo", "operation": "jobs.search", "adapter_version": "1",
                            "page": origin + "/browser", "parameters": {"page": 2},
                            "response": contract["response"], "response_path": ["path"],
                        }, endpoint, observe_seconds=5)
                        self.assertEqual(recorded["transport"], "playwright_observed")
                        self.assertEqual(replay_evidence(recorded), "/jobs?page=2")
                    finally:
                        sender.join()
            finally:
                if process is not None and process.poll() is None:
                    process.terminate()
                    process.wait(timeout=10)
                server.shutdown()
                worker.join()

    def test_denial_pauses_platform_and_sanitizes_persisted_response(self):
        with TemporaryDirectory() as directory:
            store = Store(directory)
            adapter = {"id": "demo", "version": "1"}
            operation = {"status": "verified", "http": {"url": "https://example.test/jobs"}}
            denial = (403, '{"extra":{"access_token":"secret-value"},"reason":"denied"}')
            with closing(store.db), patch("platform_data.http.request", return_value=denial) as request:
                with self.assertRaisesRegex(ContractError, "HTTP 403"):
                    execute(store, adapter, "jobs.search", operation, {})
                item = store.list("demo")[0]
                evidence = store.show(item["id"])
                self.assertNotIn("secret-value", evidence["response_body"])
                self.assertEqual(evidence["redaction"], "credential_fields_redacted")
            reopened = Store(directory)
            with closing(reopened.db):
                with self.assertRaisesRegex(ContractError, "平台已暂停"):
                    execute(reopened, adapter, "jobs.search", operation, {})
            request.assert_called_once()

    def test_rate_interval_and_active_lease(self):
        with TemporaryDirectory() as directory:
            first = Store(directory)
            second = Store(directory)
            with closing(first.db), closing(second.db):
                with first.reserve("demo", 60):
                    with self.assertRaisesRegex(ContractError, "已有采集请求"):
                        with second.reserve("demo", 60):
                            self.fail("第二个请求不应获得调用槽")
                with self.assertRaisesRegex(ContractError, "请求间隔"):
                    with second.reserve("demo", 60):
                        self.fail("请求间隔内不应获得调用槽")

    def test_http_catalog_saves_and_reads_evidence(self):
        with TemporaryDirectory() as directory, ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            worker = Thread(target=server.serve_forever)
            worker.start()
            try:
                url = f"http://127.0.0.1:{server.server_port}/cities"
                store = Store(directory)
                with closing(store.db):
                    result = execute(
                        store, {"id": "demo", "version": "1"}, "cities",
                        {"status": "verified", "http": {"url": url}, "response_path": ["items"]},
                        {}, catalog=True,
                    )
                    self.assertEqual(store.catalogs("demo")["cities"], result["data"])
                    evidence = store.show(result["evidence_id"])
                    self.assertEqual(json.loads(evidence["response_body"])["items"], result["data"])
                    self.assertEqual(http.request({"url": url}, {})[0], 200)
            finally:
                server.shutdown()
                worker.join()

    def test_cdp_uses_matching_request_id_and_waits_for_body(self):
        session = Mock()
        session.event.side_effect = [
            {"method": "Network.requestWillBeSent", "params": {
                "requestId": identifier, "request": {
                    "url": f"http://localhost/jobs?page={page}", "method": "GET"},
            }}
            for identifier, page in [("unrelated", 1), ("wanted", 2)]
        ] + [
            {"method": "Network.responseReceived", "params": {
                "requestId": identifier, "response": {"status": 200}}}
            for identifier in ["unrelated", "wanted"]
        ] + [
            {"method": "Network.loadingFinished", "params": {"requestId": identifier}}
            for identifier in ["unrelated", "wanted"]
        ]
        session.command.return_value = {"body": '{"items":[]}'}
        result = cdp.capture(session, {"url": "http://localhost/jobs", "query": {"page": "page"}},
                             {"page": 2})
        self.assertEqual(result, (200, '{"items":[]}'))
        session.command.assert_called_once_with("Network.getResponseBody", requestId="wanted")
