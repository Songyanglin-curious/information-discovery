import base64
import hashlib
import os
import shutil
import ssl
import subprocess
import sys
import unittest
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic, sleep
from urllib.parse import urlsplit
from unittest.mock import patch

from platform_data import acquire, batch, cdp, http
from platform_data.contracts import AcquisitionError, AuthRequired, ContractError
from platform_data.cli import execute, parser
from platform_data.storage import Store
from platform_data.registry import platforms, validate_auth
from platform_data.session.registry import SessionRegistry
from platform_data.session import browser
from platform_data.session import windows
from platform_data.session.acquisition import background_page, cookie_header, request_cdp, request_http
from platform_data.session.state import AccessState, AuthState, PageSignals, access_state, detect_auth
from platform_data.session.verify import trusted_page_socket, verify


class SessionStateTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt" and os.environ.get("PLATFORM_DATA_TEST_CHROME"),
                         "需要 Windows 测试 Chrome")
    def test_managed_https_uses_live_session_and_stops_after_expiry(self):
        openssl = shutil.which("openssl") or Path("C:/Program Files/Git/usr/bin/openssl.exe")
        if not Path(openssl).is_file():
            self.skipTest("需要 OpenSSL 生成一次性测试证书")

        class TestSite(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/account":
                    self.send_response(200)
                    if not self.server.issued:
                        self.send_header("Set-Cookie", "sid=fixture-private; Path=/; HttpOnly; Secure; Max-Age=3600")
                        self.server.issued = True
                    self.send_header("Content-Type", "text/html")
                    ready = self.headers.get("Cookie") == "sid=fixture-private" or not self.server.has_opened
                    self.server.has_opened = True
                    body = b'<div id="account"></div>' if ready else b"<p>Sign in</p>"
                else:
                    authorization = self.headers.get("Cookie") == "sid=fixture-private"
                    self.send_response(200 if authorization and not self.server.expired else 401)
                    self.send_header("Content-Type", "application/json")
                    body = b'{"payload":"fixture-private","jobs":[1]}'
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        with TemporaryDirectory(ignore_cleanup_errors=True) as directory, ThreadingHTTPServer(
            ("127.0.0.1", 0), TestSite
        ) as server:
            key, cert = Path(directory) / "key.pem", Path(directory) / "cert.pem"
            subprocess.run([openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                            "-keyout", key, "-out", cert, "-days", "1", "-subj", "/CN=localhost",
                            "-addext", "subjectAltName=IP:127.0.0.1"], check=True, capture_output=True)
            public_key = subprocess.check_output([openssl, "x509", "-in", cert, "-pubkey", "-noout"])
            der = subprocess.run([openssl, "pkey", "-pubin", "-outform", "DER"], input=public_key,
                                 check=True, capture_output=True).stdout
            fingerprint = base64.b64encode(hashlib.sha256(der).digest()).decode()
            tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            tls.load_cert_chain(cert, key)
            server.socket = tls.wrap_socket(server.socket, server_side=True)
            server.expired = False
            server.issued = False
            server.has_opened = False
            Thread(target=server.serve_forever, daemon=True).start()
            base = f"https://127.0.0.1:{server.server_port}"
            adapter = {"id": "demo", "auth": {"origins": [base], "verify_url": base + "/account", "signals": {
                "logged_in": [{"paths": ["/account"], "selectors": ["#account"]}],
            }}}
            registry = SessionRegistry(Path(directory) / "sessions")
            start = subprocess.Popen
            chrome = Path(os.environ["PLATFORM_DATA_TEST_CHROME"])

            def start_with_test_cert(arguments, **options):
                arguments.insert(-1, "--ignore-certificate-errors-spki-list=" + fingerprint)
                return start(arguments, **options)

            with patch.object(browser, "browser_binary", return_value=chrome), patch.object(
                browser.subprocess, "Popen", side_effect=start_with_test_cert
            ), patch.dict(os.environ, {"SSL_CERT_FILE": str(cert)}):
                try:
                    browser.launch(registry, "demo", "default", base + "/account")
                    deadline = monotonic() + 5
                    while verify(registry, "demo", "default", adapter["auth"]) != AuthState.READY:
                        if monotonic() > deadline:
                            self.fail("HTTPS 测试页面未确认登录")
                        sleep(0.05)
                    contract = {"url": base + "/jobs", "session_cookies": ["sid"]}
                    self.assertEqual(request_http(registry, adapter, "default", contract, {})[:2],
                                     (200, '{"payload":"[REDACTED]","jobs":[1]}'))
                    first = registry.read("demo", "default")
                    self.assertTrue(browser.close(registry, "demo", "default"))
                    self.assertEqual(request_http(registry, adapter, "default", contract, {})[0], 200)
                    self.assertNotEqual(first["birth"], registry.read("demo", "default")["birth"])
                    server.expired = True
                    self.assertEqual(request_http(registry, adapter, "default", contract, {})[0], 401)
                    self.assertEqual(verify(registry, "demo", "default", adapter["auth"]), AuthState.EXPIRED)
                    with self.assertRaises(AuthRequired):
                        request_http(registry, adapter, "default", contract, {})
                finally:
                    browser.close(registry, "demo", "default")
                    server.shutdown()

    def test_auth_configuration_rejects_untrusted_login_and_invalid_rules(self):
        config = {"origins": ["https://example.test"], "login_url": "https://example.test/login"}
        validate_auth(config)
        with self.assertRaises(ContractError):
            validate_auth({**config, "login_url": "https://other.example.test/login"})
        with self.assertRaises(ContractError):
            validate_auth({**config, "signals": {"logged_in": [{"selectors": "#account"}]}})

    def test_optional_auth_uses_anonymous_fallback_only_before_authenticated_response(self):
        from unittest.mock import Mock

        anonymous = Mock(return_value=(200, "[]", None))
        authenticated = Mock(side_effect=AuthRequired("需要登录"))
        self.assertEqual(acquire.optional_request(authenticated, anonymous), (200, "[]", None, False))
        anonymous.assert_called_once()
        authenticated = Mock(return_value=(401, "{}", None))
        self.assertEqual(acquire.optional_request(authenticated, anonymous), (401, "{}", None, True))
        anonymous.assert_called_once()

    @unittest.skipUnless(os.name == "nt" and os.environ.get("PLATFORM_DATA_TEST_CHROME"),
                         "需要 Windows 测试 Chrome")
    def test_verify_reads_trusted_page_in_managed_chrome(self):
        class LoginPage(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/redirect":
                    self.send_response(302)
                    self.send_header("Location", "http://localhost:" + str(self.server.server_port) + "/account")
                    self.end_headers()
                    return
                if self.path == "/api/jobs":
                    authenticated = "demo_session=fixture" in self.headers.get("Cookie", "")
                    self.send_response(200 if authenticated else 401)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(b'{"jobs":[{"id":"fixture-job"}]}')
                    return
                if self.path == "/challenge-start":
                    self.send_response(302)
                    self.send_header("Location", "/security?token=test-secret")
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                if self.path == "/account":
                    self.send_header("Set-Cookie", "demo_session=fixture; Path=/; HttpOnly; Max-Age=3600")
                    self.send_header("Set-Cookie", "other=ignored; Path=/; HttpOnly")
                self.end_headers()
                if self.path == "/search":
                    self.wfile.write(b"""<button id="search" onclick="fetch('/api/jobs')">Search</button>""")
                else:
                    self.wfile.write(b'<div id="account"></div><a id="logout">Sign out</a>')

            def log_message(self, *args):
                pass

        with TemporaryDirectory(ignore_cleanup_errors=True) as directory, ThreadingHTTPServer(
            ("127.0.0.1", 0), LoginPage
        ) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{server.server_port}"
            registry = SessionRegistry(directory)
            rules = {"origins": [base], "signals": {
                "logged_in": [{"paths": ["/account"], "selectors": ["#account", "#logout"]}],
                "challenge": [{"paths": ["/security"]}],
            }}
            chrome = Path(os.environ["PLATFORM_DATA_TEST_CHROME"])
            with patch("platform_data.session.browser.browser_binary", return_value=chrome):
                try:
                    record, endpoint = browser.launch(registry, "demo", "default", base + "/account")
                    deadline = monotonic() + 5
                    state = verify(registry, "demo", "default", rules)
                    while state == AuthState.UNKNOWN and monotonic() < deadline:
                        sleep(0.05)
                        state = verify(registry, "demo", "default", rules)
                    self.assertEqual(state, AuthState.READY)
                    address = trusted_page_socket(endpoint, record, {("http", "127.0.0.1", server.server_port)})
                    credential = cookie_header(address, base + "/account", ["demo_session"])
                    self.assertEqual(credential, "demo_session=fixture")
                    redirected = http.build_request({"url": base + "/redirect"}, {})
                    self.assertEqual(http.send(redirected, cookie=credential)[0], 302)
                    untrusted = {**rules, "origins": ["http://localhost"]}
                    self.assertEqual(verify(registry, "demo", "default", untrusted), AuthState.UNKNOWN)
                    self.assertEqual(registry.read("demo", "default")["last_auth"], AuthState.READY)
                    contract = {"page": base + "/account",
                                "trigger": {"kind": "navigate", "url": base + "/api/jobs"},
                                "response": {"url": base + "/api/jobs"}}
                    response = request_cdp(registry, {"id": "demo", "auth": rules},
                                           "default", contract, {}, required=True)
                    self.assertEqual(response[:2], (200, '{"jobs":[{"id":"fixture-job"}]}'))
                    self.assertEqual(verify(registry, "demo", "default", rules), AuthState.READY)
                    self.assertEqual(request_cdp(registry, {"id": "demo", "auth": rules},
                                                 "default", contract, {}, required=True)[0], 200)
                    from websockets.sync.client import connect

                    login_target = address.rsplit("/", 1)[1]
                    with registry.lock("demo", "default"):
                        registry.write("demo", "default",
                                       {**registry.read("demo", "default"), "login_target": login_target})
                    with background_page(endpoint[1]) as search_target:
                        search_address = cdp.page_socket(contract, endpoint[0], 2, search_target, True)
                        with connect(search_address, proxy=None) as socket:
                            cdp.Session(socket, monotonic() + 3).command("Page.navigate", url=base + "/search")
                        click = {**contract, "page": base + "/search",
                                 "trigger": {"kind": "click", "selector": "#search"}}
                        self.assertEqual(request_cdp(registry, {"id": "demo", "auth": rules},
                                                     "default", click, {}, required=True)[0], 200)
                    store = Store(Path(directory) / "evidence")
                    try:
                        adapter = {"id": "demo", "auth": rules, "version": "1",
                                   "access": {"minimum_interval": 0}}
                        challenged = {**contract, "trigger": {"kind": "navigate", "url": base + "/challenge-start"}}
                        definition = {"status": "verified", "auth": "required", "cdp": challenged}
                        with self.assertRaises(AcquisitionError) as failure:
                            acquire.execute(store, adapter, "jobs", definition, {}, session_root=directory)
                        self.assertEqual(failure.exception.code, "restricted")
                        evidence = store.show(failure.exception.evidence_id)
                        self.assertEqual(evidence["http_status"], 200)
                        self.assertNotIn("test-secret", evidence["challenge_endpoint"])
                        self.assertTrue(store.access_status("demo")["paused_reason"])
                    finally:
                        store.db.close()
                    self.assertTrue(browser.close(registry, "demo", "default"))
                    reopened_registry = SessionRegistry(directory)
                    reopened, reopened_endpoint = browser.launch(
                        reopened_registry, "demo", "default", base + "/api/jobs")
                    reopened_address = trusted_page_socket(
                        reopened_endpoint, reopened, {("http", "127.0.0.1", server.server_port)})
                    deadline = monotonic() + 5
                    while reopened_address is None and monotonic() < deadline:
                        sleep(0.05)
                        reopened_address = trusted_page_socket(
                            reopened_endpoint, reopened, {("http", "127.0.0.1", server.server_port)})
                    self.assertIsNotNone(reopened_address)
                    self.assertEqual(cookie_header(reopened_address, base + "/api/jobs", ["demo_session"]),
                                     "demo_session=fixture")
                finally:
                    browser.close(registry, "demo", "default")
                    server.shutdown()

    @unittest.skipUnless(os.name == "nt" and os.environ.get("PLATFORM_DATA_TEST_CHROME"),
                         "需要可交互的 Windows 和测试 Chrome")
    def test_login_reuses_page_and_restores_only_its_window(self):
        from websockets.sync.client import connect

        loaded = Event()
        visits = []

        class LoginPage(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                if self.path == "/login":
                    visits.append(self.path)
                    self.wfile.write(b"<title>Login</title>")
                    loaded.set()

            def log_message(self, *args):
                pass

        with TemporaryDirectory(ignore_cleanup_errors=True) as directory, ThreadingHTTPServer(
            ("127.0.0.1", 0), LoginPage
        ) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            url = f"http://127.0.0.1:{server.server_port}/login"
            registry = SessionRegistry(directory)
            chrome = Path(os.environ["PLATFORM_DATA_TEST_CHROME"])
            with patch.object(browser, "browser_binary", return_value=chrome):
                try:
                    first = browser.open_login(registry, "demo", "default", url)
                    self.assertFalse(first["minimized"])
                    self.assertTrue(loaded.wait(5))
                    record = registry.read("demo", "default")
                    target = record["login_target"]
                    _, endpoint = browser.await_endpoint(registry.profile("demo", "default"), record, 2)
                    with connect(endpoint[1], proxy=None, open_timeout=2, close_timeout=1) as socket:
                        session = cdp.Session(socket, monotonic() + 5)
                        pages = [item for item in session.command("Target.getTargets")["targetInfos"]
                                 if item["type"] == "page"]
                        self.assertEqual([page["targetId"] for page in pages], [target])
                        other = session.command("Target.createTarget", url="about:blank", newWindow=True)["targetId"]
                        windows.set_window_state(record["pid"], record["birth"], False)
                        for page in (target, other):
                            window = session.command("Browser.getWindowForTarget", targetId=page)
                            self.assertEqual(window["bounds"]["windowState"], "minimized")
                        second = browser.open_login(registry, "demo", "default", url)
                        self.assertFalse(second["minimized"])
                        self.assertEqual(registry.read("demo", "default")["login_target"], target)
                        session.deadline = monotonic() + 5
                        other_window = session.command("Browser.getWindowForTarget", targetId=other)
                        self.assertEqual(other_window["bounds"]["windowState"], "minimized")
                        self.assertEqual(visits, ["/login"])
                finally:
                    browser.close(registry, "demo", "default")
                    server.shutdown()

    @unittest.skipUnless(os.name == "nt" and os.environ.get("PLATFORM_DATA_TEST_CHROME"),
                         "需要可交互的 Windows 和测试 Chrome")
    def test_cli_controls_managed_window(self):
        with TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            def run(command, *arguments):
                state_dir = str(Path(directory) / "state")
                return execute(parser().parse_args([
                    "--state-dir", state_dir, "session", "--session-root", directory, command, *arguments
                ]))

            target = ("boss", "--account", "window-test")
            adapters = platforms()
            del adapters["boss"]["auth"]["verify_url"]
            with (patch("platform_data.cli.platforms", return_value=adapters),
                  patch("platform_data.session.browser.browser_binary",
                        return_value=Path(os.environ["PLATFORM_DATA_TEST_CHROME"]))):
                try:
                    opened = run("open", *target)
                    self.assertEqual(opened["browser"], "RUNNING")
                    self.assertEqual(opened["auth"], "UNKNOWN")
                    self.assertEqual(set(opened["operation_access"]), set(adapters["boss"]["operations"]))
                    self.assertEqual(run("list")[0]["account"], "window-test")
                    self.assertFalse(run("show", *target)["minimized"])
                    self.assertTrue(run("hide", *target)["minimized"])
                finally:
                    self.assertEqual(run("close", *target)["browser"], "STOPPED")

    @unittest.skipUnless(os.name == "nt" and os.environ.get("PLATFORM_DATA_TEST_CHROME"),
                         "需要 Windows 测试 Chrome")
    def test_close_leaves_other_chrome_instance_running(self):
        with TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            managed = SessionRegistry(Path(directory) / "managed")
            other = SessionRegistry(Path(directory) / "separate")
            chrome = Path(os.environ["PLATFORM_DATA_TEST_CHROME"])
            with patch.object(browser, "browser_binary", return_value=chrome):
                try:
                    first, first_endpoint = browser.launch(managed, "demo", "default", "about:blank")
                    second, second_endpoint = browser.launch(other, "demo", "default", "about:blank")
                    self.assertNotEqual(first["pid"], second["pid"])
                    self.assertNotEqual(first_endpoint, second_endpoint)
                    self.assertTrue(browser.close(managed, "demo", "default"))
                    self.assertFalse(browser.owns_process(first))
                    self.assertTrue(browser.owns_process(second))
                    self.assertEqual(
                        browser.owned_endpoint(other.profile("demo", "default"), second["pid"]),
                        second_endpoint)
                finally:
                    browser.close(managed, "demo", "default")
                    browser.close(other, "demo", "default")

    @unittest.skipUnless(os.name == "nt" and os.environ.get("PLATFORM_DATA_TEST_CHROME"),
                         "需要 Windows 测试 Chrome")
    def test_owned_browser_reopens_same_profile_and_rejects_pid_reuse(self):
        with TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            registry = SessionRegistry(directory)
            chrome = Path(os.environ["PLATFORM_DATA_TEST_CHROME"])
            with patch("platform_data.session.browser.browser_binary", return_value=chrome):
                try:
                    first, endpoint = browser.launch(registry, "demo", "default", "about:blank")
                    self.assertTrue(browser.owns_process(first))
                    self.assertTrue(endpoint[0].startswith("http://127.0.0.1:"))
                    port = urlsplit(endpoint[0]).port
                    self.assertTrue(windows.owns_loopback_listener(first["pid"], port))
                    self.assertFalse(windows.owns_loopback_listener(os.getpid(), port))
                    self.assertIsNone(browser.owned_endpoint(registry.profile("demo", "default"), os.getpid()))
                    self.assertFalse(browser.owns_process({**first, "birth": first["birth"] - 1}))
                    reused, _ = browser.launch(SessionRegistry(directory), "demo", "default", "about:blank")
                    self.assertEqual(first, reused)
                    profile = registry.profile("demo", "default")
                    marker = profile / "persistence-test"
                    marker.write_text("same-profile", encoding="utf-8")
                    self.assertTrue(browser.close(registry, "demo", "default"))
                    second, _ = browser.launch(registry, "demo", "default", "about:blank")
                    self.assertNotEqual(first["birth"], second["birth"])
                    self.assertEqual(marker.read_text(encoding="utf-8"), "same-profile")
                finally:
                    browser.close(registry, "demo", "default")

    def test_login_state_is_independent_of_access_state(self):
        rules = {"logged_in": [{"paths": ["/jobs"], "selectors": ["#inbox", "#profile"]}],
                 "logged_out": [{"paths": ["/login"]}],
                 "challenge": [{"paths": ["/security"]}]}
        complete = PageSignals("https://example.test/jobs", frozenset({"#inbox", "#profile"}))
        avatar_only = PageSignals("https://example.test/jobs", frozenset({"#profile"}))
        login = PageSignals("https://example.test/login")
        self.assertEqual(detect_auth(rules, complete), AuthState.READY)
        self.assertEqual(detect_auth(rules, avatar_only), AuthState.UNKNOWN)
        self.assertEqual(detect_auth(rules, login), AuthState.LOGIN_REQUIRED)
        self.assertEqual(detect_auth(rules, login, AuthState.READY), AuthState.EXPIRED)
        self.assertEqual(detect_auth(rules, PageSignals("https://example.test/security")), AuthState.CHALLENGE_REQUIRED)
        self.assertEqual(access_state({"paused": True}, {}), AccessState.PAUSED)
        self.assertEqual(access_state({}, {"paused_reason": "403"}), AccessState.ACCESS_RESTRICTED)
        self.assertEqual(access_state({}, {"cooldown_until": 1}), AccessState.RATE_LIMITED)

    def test_batch_keeps_login_required_item_pending_and_runs_public_item(self):
        with TemporaryDirectory() as directory:
            store = Store(Path(directory) / "evidence")
            base = "https://example.test"
            private = {"status": "verified", "auth": "required", "cdp": {
                "page": base + "/account", "trigger": {"kind": "navigate", "url": base + "/private"},
                "response": {"url": base + "/private"},
            }}
            public = {"status": "verified", "http": {"url": base + "/public"}}
            adapter = {"id": "demo", "version": "1", "auth": {"origins": [base]},
                       "access": {"minimum_interval": 0}, "operations": {"private": private, "public": public}}
            try:
                identifier = batch.create(store, {"items": [
                    {"platform": "demo", "operation": "private"},
                    {"platform": "demo", "operation": "public"},
                ]})["id"]
                with patch("platform_data.http.request", return_value=(200, "[]", None)):
                    first = batch.run(store, identifier, {"demo": adapter}, 2, session_root=Path(directory) / "profiles")
                self.assertEqual([item["status"] for item in first["items"]], ["pending", "ok"])
                self.assertEqual(first["attempts"], 1)
                with patch("platform_data.acquire.request_cdp", return_value=(401, "{}", None)):
                    second = batch.run(store, identifier, {"demo": adapter}, 2)
                self.assertEqual(second["items"][0]["reason"], "auth_required")
                self.assertIsNotNone(second["items"][0]["evidence_id"])
                self.assertEqual(first["items"][1], second["items"][1])
                self.assertIsNone(store.access_status("demo")["paused_reason"])
                with patch("platform_data.acquire.request_cdp", return_value=(200, "[]", None)):
                    third = batch.run(store, identifier, {"demo": adapter}, 2)
                self.assertEqual([item["status"] for item in third["items"]], ["ok", "ok"])
                self.assertEqual(third["attempts"], 1)
            finally:
                store.db.close()

    def test_missing_session_does_not_use_same_platform_request_slot(self):
        with TemporaryDirectory() as directory:
            store = Store(Path(directory) / "evidence")
            with closing(store.db):
                base = "https://example.test"
                private = {"status": "verified", "auth": "required", "cdp": {
                    "page": base, "trigger": {"kind": "navigate", "url": base + "/private"},
                    "response": {"url": base + "/private"},
                }}
                public = {"status": "verified", "http": {"url": base + "/public"}}
                adapter = {"id": "demo", "version": "1", "auth": {"origins": [base]},
                           "access": {"minimum_interval": 60}, "operations": {"private": private, "public": public}}
                identifier = batch.create(store, {"items": [
                    {"platform": "demo", "operation": "private"},
                    {"platform": "demo", "operation": "public"},
                ]})["id"]
                profiles = Path(directory) / "profiles"
                with patch("platform_data.storage.time", return_value=999), self.assertRaises(AuthRequired):
                    acquire.execute(store, adapter, "private", private, {}, session_root=profiles)
                self.assertEqual(store.access_status("demo"), {})
                with patch("platform_data.storage.time", return_value=1000), store.reserve("demo", 60):
                    pass
                with (patch("platform_data.storage.time", return_value=1061),
                      patch("platform_data.batch.time", return_value=1061),
                      patch("platform_data.http.request", return_value=(200, "[]", None)) as send):
                    with self.assertRaises(AuthRequired):
                        acquire.execute(store, adapter, "private", private, {}, session_root=profiles)
                    self.assertEqual(store.access_status("demo")["last_started"], 1000)
                    result = batch.run(store, identifier, {"demo": adapter}, 2, session_root=profiles)
                self.assertEqual([item["status"] for item in result["items"]], ["pending", "ok"])
                self.assertEqual(result["attempts"], 1)
                send.assert_called_once()
                self.assertEqual(store.access_status("demo")["last_started"], 1061)

    def test_registry_reopens_state_and_releases_session_lock(self):
        with TemporaryDirectory() as directory:
            registry = SessionRegistry(directory)
            with registry.lock("boss", "default"):
                with self.assertRaises(ContractError):
                    with registry.lock("boss", "default"):
                        self.fail("同一会话已被占用")
                registry.write("boss", "default", {"auth": "READY"})
            reopened = SessionRegistry(directory)
            with reopened.lock("boss", "default"):
                self.assertEqual(reopened.read("boss", "default"), {"auth": "READY"})
            self.assertNotEqual(reopened.profile("boss", "default"), reopened.profile("boss", "second"))
            with self.assertRaises(ContractError):
                reopened.profile("boss", "../outside")

    def test_abrupt_cli_exit_releases_os_lock_without_removing_profile(self):
        with TemporaryDirectory() as directory:
            registry = SessionRegistry(directory)
            profile = registry.profile("demo", "default")
            profile.mkdir(parents=True)
            marker = profile / "retained"
            marker.touch()
            script = (
                "import os, sys\n"
                "from platform_data.session.registry import SessionRegistry\n"
                "with SessionRegistry(sys.argv[1]).lock('demo', 'default'):\n"
                "    os._exit(7)\n"
            )
            result = subprocess.run([sys.executable, "-B", "-c", script, directory], timeout=10)
            self.assertEqual(result.returncode, 7)
            with registry.lock("demo", "default"):
                self.assertTrue(marker.exists())
