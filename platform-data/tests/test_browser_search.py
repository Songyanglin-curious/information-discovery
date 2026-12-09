import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager, nullcontext, redirect_stderr
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic, sleep
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from websockets.sync.client import connect

from platform_data import boss_search_page, browser_page, browser_search, cdp
from platform_data.cli import execute, parser
from platform_data.contracts import AcquisitionError, ContractError
from platform_data.lab import capture_fixture
from platform_data.registry import platforms
from platform_data.session import browser
from platform_data.session.registry import SessionRegistry
from platform_data.session.state import AuthState, PageSignals, detect_auth
from platform_data.storage import Store


def result_page(number, identifier, has_more=True):
    body = {"code": 0, "zpData": {"hasMore": has_more, "jobList": [
        {"encryptJobId": identifier, "jobName": "Engineer", "cityName": "Beijing", "salaryDesc": "8-10K"},
    ]}}
    query = [{"name": key, "value": value} for key, value in
             (("query", "engineer"), ("city", "101010100"), ("page", str(number)))]
    return 200, json.dumps(body), None, {"query": query}


class BrowserSearchTests(unittest.TestCase):
    def setUp(self):
        self.args = parser().parse_args(["page", "search", "boss", "--query", "engineer", "--city", "101010100",
                                         "--pages", "2"])
        self.adapter = {**platforms()["boss"], "browser_search": {"status": "verified", "verified_pages": 3},
                        "access": {"minimum_interval": 0}}
        self.browser = Mock()
        self.browser.command.return_value = {"targetId": "1", "sessionId": "test", "targetInfos": [
            {"type": "page", "url": "https://www.zhipin.com/", "browserContextId": "profile"},
        ], "windowId": 1, "bounds": {"windowState": "normal"}}

    def connect(self):
        return nullcontext(self.browser)

    def test_two_pages_deduplicate_and_are_reusable(self):
        with TemporaryDirectory() as directory:
            store = Store(directory)
            with closing(store.db), patch.object(browser_search.SearchPage, "capture", autospec=True, side_effect=[
                result_page(1, "same"), result_page(2, "same", has_more=False),
            ]) as capture:
                result = browser_search.search_pages(self.connect, store, self.args, self.adapter, verification=False)
                self.assertEqual(result["page_count"], 2)
                self.assertEqual(result["count"], 1)
                self.assertEqual(result["jobs"][0]["salary"], "8-10K")
                self.assertEqual([call.args[3]["page"] for call in capture.call_args_list], [1, 2])
                self.assertEqual(browser_search.run(self.args, store, self.adapter)["pages"], result["pages"])
                self.browser.command.assert_any_call("Target.closeTarget", targetId="1")

    def test_restriction_on_second_page_keeps_first_and_stops(self):
        self.args.pages = 3
        with TemporaryDirectory() as directory:
            store = Store(directory)
            with closing(store.db), patch.object(browser_search.SearchPage, "capture", autospec=True, side_effect=[
                result_page(1, "only"), (403, "", None, {}),
            ]) as capture:
                result = browser_search.search_pages(self.connect, store, self.args, self.adapter, verification=False)
                self.assertEqual(result["status"], "partial")
                self.assertEqual(result["count"], 1)
                self.assertEqual(capture.call_count, 2)
                evidence = store.show(result["failure"]["evidence_id"])
                self.assertEqual(evidence["http_status"], 403)
                self.assertIn("HTTP 403", store.access_status("boss")["paused_reason"])

    def test_waits_a_full_interval_after_first_result(self):
        self.adapter["access"] = {"minimum_interval": 60}
        now = 1000
        starts = []

        def advance(seconds):
            nonlocal now
            now += seconds

        def capture(session, url, origin, parameters, interval):
            starts.append(now)
            advance(2)
            number = parameters["page"]
            return result_page(number, str(number), has_more=number == 1)

        with TemporaryDirectory() as directory:
            store = Store(directory)
            with (closing(store.db), patch("platform_data.storage.time", side_effect=lambda: now),
                  patch.object(browser_search, "monotonic", side_effect=lambda: now),
                  patch.object(browser_search, "sleep", side_effect=advance),
                  patch.object(browser_search.SearchPage, "capture", autospec=True, side_effect=capture)):
                result = browser_search.search_pages(self.connect, store, self.args, self.adapter, verification=False)
                self.assertEqual(result["page_count"], 2)
                self.assertEqual(starts, [1000, 1062])

    def test_cooldown_and_out_of_order_pagination(self):
        with TemporaryDirectory() as directory:
            store = Store(directory)
            with closing(store.db), patch.object(browser_search.SearchPage, "capture", return_value=(429, "", "5", {})):
                with self.assertRaises(AcquisitionError) as outcome:
                    browser_search.search_pages(self.connect, store, self.args, self.adapter, verification=False)
                self.assertEqual(outcome.exception.code, "restricted")
                self.assertIn("cooldown_until", store.access_status("boss"))
        _, body, _, observed = result_page(1, "same")
        with self.assertRaisesRegex(ContractError, "范围"):
            browser_search.parse_page(body, observed, "engineer", "101010100", 2)

    def test_boss_search_page_login_uses_both_signals(self):
        rules = platforms()["boss"]["auth"]["signals"]
        selectors = frozenset(rules["logged_in"][0]["selectors"])
        url = "https://www.zhipin.com/web/geek/jobs?city=101010100"
        self.assertEqual(detect_auth(rules, PageSignals(url, selectors)), AuthState.READY)
        self.assertEqual(detect_auth(rules, PageSignals(url, frozenset(list(selectors)[:1]))), AuthState.UNKNOWN)

    def test_unverified_live_page_limit_stops_before_browser_connection(self):
        with TemporaryDirectory() as directory:
            store = Store(directory)
            with closing(store.db), patch.object(browser_page, "managed_session") as connect:
                with self.assertRaisesRegex(ContractError, "只验收了 1 页"):
                    browser_search.run(self.args, store, platforms()["boss"])
                connect.assert_not_called()

    def test_security_document_and_callback_stop_before_dom_or_response_reads(self):
        origin = "https://www.zhipin.com"
        location = origin + "/web/geek/jobs?query=engineer&city=101010100"
        blocked = [origin + "/web/passport/zp/security.html", location + "&_security_check=fixture"]
        for address in blocked:
            with self.subTest(address=address):
                session = Mock()
                session.command.side_effect = [{}, {"frameTree": {"frame": {"id": "main", "url": "about:blank"}}}, {}]
                session.event.return_value = {"method": "Network.requestWillBeSent", "params": {
                    "frameId": "main", "type": "Document", "request": {"url": address},
                }}
                with self.assertRaisesRegex(boss_search_page.ManualHandoff, "安全验证"):
                    boss_search_page.SearchPage(session).capture(
                        location, origin, {"query": "engineer", "city": "101010100", "page": 1}, 60)
                self.assertEqual([call.args[0] for call in session.command.call_args_list],
                                 ["Page.enable", "Page.getFrameTree", "Page.navigate"])

    def test_cancelled_confirmation_keeps_window_and_does_not_reconnect(self):
        connected = False
        connections = 0

        @contextmanager
        def open_browser():
            nonlocal connected, connections
            connections += 1
            connected = True
            try:
                yield self.browser
            finally:
                connected = False

        def closed_stdin():
            self.assertFalse(connected)
            raise EOFError

        with TemporaryDirectory() as directory:
            store = Store(directory)
            with (closing(store.db), patch("builtins.input", side_effect=closed_stdin), redirect_stderr(StringIO()),
                  patch.object(browser_search.SearchPage, "capture", side_effect=boss_search_page.ManualHandoff("验证"))):
                with self.assertRaisesRegex(AcquisitionError, "终端输入已关闭"):
                    browser_search.search_pages(open_browser, store, self.args, self.adapter, verification=False)
                self.assertEqual(connections, 1)
                self.assertFalse(store.access_status("boss")["in_progress"])
                self.assertTrue(store.access_status("boss")["paused_reason"])
                self.assertNotIn("Target.closeTarget", [call.args[0] for call in self.browser.command.call_args_list])

    def test_boss_lab_rejects_an_endpoint_outside_its_managed_session(self):
        with patch("platform_data.lab.managed_endpoint") as endpoint:
            endpoint.return_value.__enter__.return_value = ("http://127.0.0.1:12345", "ws://localhost")
            with patch("platform_data.lab.capture_from_endpoint") as capture:
                with self.assertRaisesRegex(ContractError, "只连接已登记"):
                    capture_fixture({"platform": "boss"}, "http://127.0.0.1:9222", observe_seconds=1)
                capture.assert_not_called()

    def test_chrome_navigates_scrolls_and_reuses_two_pages(self):
        self.check_chrome_search()

    def test_chrome_waits_on_login_and_home_and_reads_manual_result(self):
        self.check_chrome_search("network")

    def test_chrome_reads_rendered_jobs_after_manual_recovery(self):
        self.check_chrome_search("dom")

    def test_chrome_resumes_interrupted_pagination_once(self):
        self.check_chrome_search("pagination")

    def check_chrome_search(self, recovery=None):
        if os.name != "nt" or not os.environ.get("PLATFORM_DATA_TEST_CHROME"):
            self.skipTest("需要 Windows 和真实 Chrome")
        requests = []
        initial_search = Event()
        prompts = Queue()
        confirmations = Queue()
        connections = []
        network_resumed = Event()
        results_sent = Event()
        self.args.pages = 1 if recovery in {"dom", "network"} else 2
        connect_endpoint = browser_page.connect_endpoint
        command = cdp.AttachedSession.command

        @contextmanager
        def trace_connection(endpoint):
            with connect_endpoint(endpoint) as session:
                connections.append("open")
                yield session
            connections.append("close")
            self.assertIsNotNone(session.socket.close_code)

        def trace_attached_command(session, method, **parameters):
            result = command(session, method, **parameters)
            if method == "Network.enable" and "close" in connections:
                network_resumed.set()
            return result

        class Diagnostics(StringIO):
            def write(self, message):
                if "已断开浏览器控制" in message:
                    prompts.put(message)
                return super().write(message)

        class Fixture(BaseHTTPRequestHandler):
            def respond(self, body, content_type):
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                url = urlsplit(self.path)
                if url.path == "/account":
                    self.respond(b"<!doctype html><title>Existing profile</title><link rel='icon' href='data:,'>", "text/html")
                    return
                if url.path == "/await-reattach":
                    if network_resumed.wait(8):
                        self.respond(b"ready", "text/plain")
                    else:
                        self.send_error(503)
                    return
                if url.path in {"/web/user/", "/", "/web/passport/zp/security.html"}:
                    requests.append(("blocked", url.path))
                    self.respond(b"<!doctype html><title>Manual recovery</title><link rel='icon' href='data:,'>", "text/html")
                    return
                if url.path != "/web/geek/jobs":
                    self.send_error(404)
                    return
                requests.append(("navigate", parse_qs(url.query)))
                first_visit = not initial_search.is_set()
                initial_search.set()
                if first_visit and recovery in {"network", "dom"}:
                    self.send_response(302)
                    self.send_header("Location", "/web/user/" if recovery == "network" else "/")
                    self.end_headers()
                    return
                page = b"""<!doctype html><title>Search fixture</title><link rel="icon" href="data:,">
                    <div class="job-list-container" style="padding-top:3000px">
                      <ul><li class="job-card-box"><a class="job-name" href="/job_detail/local.html">Loaded job</a></li></ul>
                      <div class="loading-wait" style="display:none"></div>
                    </div>"""
                script = b"""<script>
                    const search = Object.fromEntries(new URLSearchParams(location.search));
                    function load(page) {
                      fetch('/wapi/zpgeek/search/joblist.json', {method: 'POST',
                        body: new URLSearchParams({...search, page, privateKey: 'omit-me'})});
                    }
                    LOAD_FIRST;
                    window.addEventListener('scroll', () => SCROLL_ACTION, {once:true});
                    </script>"""
                action = (b"location.assign('/web/passport/zp/security.html')"
                          if first_visit and recovery == "pagination" else b"load(2)")
                delayed = not first_visit and recovery in {"network", "pagination"}
                load_first = (b"fetch('/await-reattach').then(response => {if (response.ok) load(1);})"
                              if delayed else b"load(1)")
                self.respond(page + script.replace(b"SCROLL_ACTION", action).replace(b"LOAD_FIRST", load_first),
                             "text/html")

            def do_POST(self):
                if self.path != browser_search.RESULT_PATH:
                    self.send_error(404)
                    return
                encoded = self.rfile.read(int(self.headers["Content-Length"])).decode()
                fields = parse_qs(encoded)
                payload = {"query": fields["query"][0], "city": fields["city"][0], "page": int(fields["page"][0])}
                requests.append(("results", payload))
                number = payload["page"]
                _, body, _, _ = result_page(number, str(number), has_more=number == 1)
                self.respond(body.encode(), "application/json")
                results_sent.set()

            def log_message(self, *args):
                pass

        with TemporaryDirectory(ignore_cleanup_errors=True) as directory, ThreadingHTTPServer(
            ("127.0.0.1", 0), Fixture
        ) as server:
            Thread(target=server.serve_forever, daemon=True).start()
            origin = f"http://127.0.0.1:{server.server_port}"
            registry = SessionRegistry(Path(directory) / "sessions")
            chrome = Path(os.environ["PLATFORM_DATA_TEST_CHROME"])
            self.args.state_dir = Path(directory) / "state"
            self.args.session_root = registry.root
            with (patch.object(browser, "browser_binary", return_value=chrome),
                  patch.object(browser_page, "BOSS_ORIGINS", (origin,)),
                  patch.object(browser_page, "connect_endpoint", side_effect=trace_connection),
                  patch.object(cdp.AttachedSession, "command", trace_attached_command),
                  patch("builtins.input", side_effect=lambda: confirmations.get(timeout=8)),
                  patch("platform_data.cli.platforms", return_value={"boss": self.adapter}),
                  redirect_stderr(Diagnostics()) as diagnostics):
                try:
                    _, endpoint = browser.launch(registry, "boss", "default", origin + "/account")
                    with ThreadPoolExecutor(max_workers=1) as executor:
                        worker = executor.submit(execute, self.args)
                        if recovery:
                            self.assertIn("已断开浏览器控制", prompts.get(timeout=5))
                            self.assertEqual(connections, ["open", "close"])
                            with connect(endpoint[1], proxy=None) as socket:
                                session = cdp.Session(socket, monotonic() + 5)
                                wrong_path = {"network": "/web/user/", "dom": "/", "pagination": "/web/passport/zp/security.html"}[recovery]
                                target = self.wait_for_target(session, origin + wrong_path)
                                self.assertFalse(session.command("Target.getTargetInfo", targetId=target)["targetInfo"]["attached"])
                                before = requests.copy()
                                sleep(0.7)
                                self.assertEqual(requests, before)
                                self.assertFalse(worker.done())
                                if recovery == "network":
                                    confirmations.put("")
                                    self.assertIn("已断开浏览器控制", prompts.get(timeout=4))
                                    self.assertEqual(connections, ["open", "close", "open", "close"])
                                    self.assertFalse(session.command("Target.getTargetInfo", targetId=target)["targetInfo"]["attached"])
                                page = cdp.AttachedSession(session, target)
                                destination = origin + "/web/geek/jobs?query=engineer&city=101010100"
                                page.command("Page.navigate", url=destination)
                                self.wait_for_target(session, destination)
                            if recovery == "dom":
                                self.assertTrue(results_sent.wait(3), requests)
                            confirmations.put("")
                        result = worker.result(timeout=10)
                    self.assertEqual(result["status"], "ok", (result, requests))
                    if recovery == "dom":
                        self.assertEqual(result["source"], "browser_page")
                        self.assertEqual([job["id"] for job in result["jobs"]], ["local"])
                        self.assertEqual(len(requests), 4)
                        return
                    expected_ids = ["1"] if recovery == "network" else ["1", "2"]
                    self.assertEqual([job["id"] for job in result["jobs"]], expected_ids)
                    self.assertNotIn("omit-me", json.dumps(result))
                    self.assertEqual(execute(self.args)["pages"], result["pages"])
                    search = ("navigate", {"query": ["engineer"], "city": ["101010100"]})
                    first = ("results", {"query": "engineer", "city": "101010100", "page": 1})
                    second = ("results", {"query": "engineer", "city": "101010100", "page": 2})
                    if recovery == "network":
                        self.assertEqual(requests.count(search), 2)
                        self.assertEqual(requests.count(first), 1)
                        self.assertNotIn(second, requests)
                        self.assertIn("已断开浏览器控制", diagnostics.getvalue())
                    elif recovery == "pagination":
                        self.assertEqual(requests, [search, first, ("blocked", "/web/passport/zp/security.html"),
                                                    search, first, second])
                    else:
                        self.assertEqual(requests, [search, first, second])
                finally:
                    browser.close(registry, "boss", "default")
                    server.shutdown()

    def wait_for_target(self, session, url):
        while monotonic() < session.deadline:
            for target in session.command("Target.getTargets")["targetInfos"]:
                if target["url"] == url:
                    return target["targetId"]
            sleep(0.05)
        self.fail(f"本地浏览器未切换到 {url}")
