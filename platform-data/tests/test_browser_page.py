import io
import json
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from unittest.mock import patch

from platform_data import browser_page
from platform_data.cli import main
from platform_data.contracts import ContractError
from platform_data.session import browser
from platform_data.session.registry import SessionRegistry


class BrowserPageTests(unittest.TestCase):
    def test_selects_only_one_matching_boss_page(self):
        first = {"type": "page", "url": "https://www.zhipin.com/web/geek/jobs?city=1&query=engineer"}
        second = {**first, "url": "https://zhipin.com/web/geek/jobs?city=2&query=engineer"}
        other = {**first, "url": "https://example.test/web/geek/jobs?city=1&query=engineer"}
        worker = {**first, "type": "service_worker"}
        target, params = browser_page.choose_page([first, second, other, worker], "engineer", "1")
        self.assertEqual(target, first)
        self.assertEqual(params, {"city": ["1"], "query": ["engineer"]})
        with self.assertRaisesRegex(ContractError, "多个"):
            browser_page.choose_page([first, second], "engineer")
        with self.assertRaisesRegex(ContractError, "安全验证"):
            browser_page.choose_page([{**first, "url": "https://www.zhipin.com/web/passport/zp/security.html"}])

    def test_cli_rejects_unregistered_debug_endpoint_before_connection(self):
        with TemporaryDirectory() as directory:
            port_file = Path(directory) / "DevToolsActivePort"
            port_file.write_text("9222\nws://example.test/browser\n", encoding="ascii")
            stdout, stderr = io.StringIO(), io.StringIO()
            with (redirect_stdout(stdout), redirect_stderr(stderr),
                  patch("websockets.sync.client.connect") as connect):
                code = main(["page", "read", "boss", "--session-root", directory,
                             "--devtools-port-file", str(port_file)])
                connect.assert_not_called()
            self.assertEqual(code, 2)
            self.assertEqual(json.loads(stdout.getvalue())["status"], "error")
            self.assertIn("受管 Profile", stderr.getvalue())

    @unittest.skipUnless(os.name == "nt" and os.environ.get("PLATFORM_DATA_TEST_CHROME"),
                         "需要 Windows 和真实 Chrome")
    def test_cli_reads_loaded_cards_without_sending_new_web_requests(self):
        loaded = Event()
        visits = []

        class Fixture(BaseHTTPRequestHandler):
            def do_GET(self):
                visits.append(self.path)
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                if self.path.startswith("/web/geek/jobs?"):
                    self.wfile.write(b"""<!doctype html><title>Job fixture</title>
                        <link rel="icon" href="data:,">
                        <div class="job-card-wrap active"><ul><li class="job-card-box">
                            <a class="job-name" href="/job_detail/fixture.html?securityId=secret">Engineer</a>
                            <span class="job-salary">&#xE001;K</span>
                            <ul class="tag-list"><li>3 years</li></ul>
                            <div class="job-card-footer"><span class="boss-name">Company</span>
                                <span class="company-location">City</span></div>
                        </li></ul></div>
                        <div class="job-card-wrap"><ul><li class="job-card-box">
                            <a class="job-name" href="/job_detail/second.html">Technician</a>
                            <span class="job-salary">8-10K</span>
                        </li></ul></div>
                        <div class="job-detail-body"><p class="desc">Responsibilities<br>Work</p>
                            <a class="more-job-btn" href="/job_detail/fixture.html?securityId=secret">More</a>
                        </div>""")
                    loaded.set()

            def log_message(self, *args):
                pass

        with TemporaryDirectory(ignore_cleanup_errors=True) as directory, ThreadingHTTPServer(
            ("127.0.0.1", 0), Fixture
        ) as server:
            worker = Thread(target=server.serve_forever, daemon=True)
            worker.start()
            origin = f"http://127.0.0.1:{server.server_port}"
            href = "/web/geek/jobs?query=engineer&city=1&token=secret"
            registry = SessionRegistry(directory)
            chrome = Path(os.environ["PLATFORM_DATA_TEST_CHROME"])
            with (patch.object(browser, "browser_binary", return_value=chrome),
                  patch.object(browser_page, "BOSS_ORIGINS", (origin,))):
                try:
                    browser.launch(registry, "boss", "default", origin + href)
                    self.assertTrue(loaded.wait(5))
                    stdout = io.StringIO()
                    with redirect_stdout(stdout):
                        code = main(["page", "read", "boss", "--query", "engineer", "--city", "1",
                                     "--session-root", str(registry.root)])
                    self.assertEqual(code, 0)
                    self.assertNotIn("secret", stdout.getvalue())
                    snapshot = json.loads(stdout.getvalue())["data"]
                    self.assertEqual(snapshot["source"], "browser_page")
                    self.assertEqual(snapshot["url"], origin + "/web/geek/jobs")
                    self.assertEqual(snapshot["count"], 2)
                    first, second = snapshot["jobs"]
                    self.assertEqual(first, {"id": "fixture", "url": origin + "/job_detail/fixture.html",
                                             "title": "Engineer", "company": "Company", "location": "City",
                                             "tags": ["3 years"], "salary": None, "salary_status": "font_encoded"})
                    self.assertEqual(second["salary"], "8-10K")
                    self.assertEqual(snapshot["selected_detail"], {"job_id": "fixture", "description": "Responsibilities\nWork"})
                    self.assertEqual(visits, [href])
                finally:
                    browser.close(registry, "boss", "default")
                    server.shutdown()
