import io
import json
import sqlite3
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from platform_data import batch
from platform_data.cli import main
from platform_data.registry import platforms
from platform_data.storage import Store


class CommandTests(unittest.TestCase):
    def test_corrupt_index_reports_json_and_keeps_existing_file(self):
        with TemporaryDirectory() as directory:
            index = Path(directory) / "index.sqlite3"
            original = b"corrupt index sample"
            index.write_bytes(original)
            code, reply = self.invoke(directory, "evidence", "list", "boss")
            self.assertEqual(code, 2)
            self.assertEqual(reply["status"], "error")
            self.assertIn("not a database", reply["reason"])
            self.assertEqual(index.read_bytes(), original)

    def test_capability_audit_rejects_unreferenced_and_mismatched_claims(self):
        with TemporaryDirectory() as directory:
            store = Store(directory)
            with closing(store.db):
                identifier = store.save({
                    "platform": "demo", "operation": "items.detail", "adapter_version": "2",
                    "http_status": 200, "response_body": '{"id": 7}', "response_path": [],
                    "request": {"parameters": {"id": 7, "city": "31"}},
                })
            adapter = Path(directory) / "demo.json"
            reference = {"evidence_id": identifier}
            adapter.write_text(json.dumps({
                "id": "demo", "version": "2", "catalogs": {"cities": {"status": "verified"}},
                "operations": {
                    "items.detail": {"status": "verified", "verification": reference, "parameters": {
                        "id": {"status": "verified", "type": "integer", "verification": {
                            **reference, "response_equals_parameter": ["id"],
                        }},
                        "city": {"status": "verified", "type": "string", "verification": reference},
                        "ignored": {"status": "verified", "type": "string", "verification": {
                            **reference, "response_equals_parameter": ["id"],
                        }},
                    }},
                    "items.list": {"status": "verified", "verification": reference},
                },
            }))
            code, reply = self.invoke(directory, "--adapter", str(adapter), "capability", "audit", "demo")
            self.assertEqual(code, 0)
            actual = reply["data"]
            self.assertEqual(actual["catalogs"]["cities"]["status"], "missing_reference")
            self.assertEqual(actual["operations"]["items.list"]["status"], "mismatch")
            parameters = actual["operations"]["items.detail"]["parameters"]
            self.assertEqual(parameters["id"]["status"], "confirmed")
            self.assertEqual(parameters["city"]["status"], "sample_contains_parameter")
            self.assertEqual(parameters["ignored"]["status"], "parameter_absent")

    def test_v1_index_migrates_with_existing_catalog_and_pause(self):
        baseline_path = (Path(__file__).resolve().parents[2] / "docs" / "persistence-changes"
                         / "2026-12-08-platform-data-v1.schema.json")
        baseline = json.loads(baseline_path.read_text(encoding="utf-8"))["sqlite"]
        with TemporaryDirectory() as directory:
            with closing(sqlite3.connect(Path(directory) / "index.sqlite3")) as db, db:
                for item in baseline["objects"]:
                    db.execute(item["sql"])
                db.execute("PRAGMA user_version = 1")
                db.execute("INSERT INTO access VALUES ('demo', 0, NULL, 0, 'paused')")
                db.execute("INSERT INTO catalog VALUES ('demo','cities','e1','[]')")
            store = Store(directory)
            with closing(store.db):
                self.assertEqual(store.db.execute("PRAGMA user_version").fetchone()[0], 3)
                self.assertEqual(store.catalogs("demo"), {"cities": []})
                self.assertEqual(store.access_status("demo")["paused_reason"], "paused")

    def test_interrupted_batch_keeps_completed_and_requires_explicit_retry(self):
        with TemporaryDirectory() as directory:
            store = Store(directory)
            adapter = {"id": "demo", "version": "1", "access": {"minimum_interval": 0},
                       "operations": {"items.list": {
                           "status": "verified", "http": {"url": "https://example.test/list",
                                                          "mapping": {"page": "page"}},
                           "parameters": {"page": {"status": "verified", "type": "integer"}},
                       }}}
            with closing(store.db):
                identifier = batch.create(store, {"items": [
                    {"platform": "demo", "operation": "items.list", "vary": {"page": [1, 2, 3]}},
                ]})["id"]
                with (patch("platform_data.batch.time", return_value=1000) as clock,
                      patch("platform_data.storage.time", return_value=1000),
                      patch("platform_data.http.request",
                            side_effect=[(200, "[]"), KeyboardInterrupt, (200, "[]"), (200, "[]")]) as send):
                    with self.assertRaises(KeyboardInterrupt):
                        batch.run(store, identifier, {"demo": adapter}, 3)
                    with self.assertRaisesRegex(ValueError, "无法处置"):
                        batch.resolve(store, identifier, 2, True)
                    clock.return_value = 1181
                    advanced = batch.run(store, identifier, {"demo": adapter}, 3)
                    self.assertEqual([item["status"] for item in advanced["items"]],
                                     ["ok", "interrupted", "ok"])
                    batch.resolve(store, identifier, 2, True)
                    complete = batch.run(store, identifier, {"demo": adapter}, 3)
                    self.assertEqual(complete["summary"]["ok"], 3)
                self.assertEqual([call.args[1]["page"] for call in send.call_args_list], [1, 2, 3, 2])

    def test_evidence_time_and_scope_list_and_reparse_with_new_adapter(self):
        with TemporaryDirectory() as directory:
            store = Store(directory)
            base = {"platform": "demo", "operation": "jobs.search", "http_status": 200,
                    "adapter_version": "1", "response_body": '{"job":{"id":"1","text":"Agent"} }',
                    "response_path": ["job"], "response_fields": {"id": ["id"]}}
            with closing(store.db):
                first = store.save({**base, "observed_at": "2026-12-07T16:00:00Z",
                                    "request": {"parameters": {"city": "31"}}})
                store.save({**base, "observed_at": "2026-12-08T16:00:00Z",
                            "request": {"parameters": {"city": "31"}}})
                store.save({**base, "observed_at": "2026-12-08T01:00:00Z",
                            "request": {"parameters": {"city": "11"}}})
            code, reply = self.invoke(directory, "evidence", "list", "demo", "--operation", "jobs.search",
                                      "--from", "2026-12-08T00:00:00+08:00",
                                      "--before", "2026-12-09T00:00:00+08:00",
                                      "--parameters", '{"city":"31"}')
            self.assertEqual(code, 0)
            self.assertEqual([row["id"] for row in reply["data"]], [first])
            adapter = Path(directory) / "demo.json"
            adapter.write_text(json.dumps({
                "id": "demo", "version": "2", "catalogs": {},
                "operations": {"jobs.search": {"status": "discovered", "response_path": ["job"],
                                               "response_fields": {"description": ["text"]}}},
            }))
            _, original = self.invoke(directory, "replay", first)
            _, updated = self.invoke(directory, "--adapter", str(adapter), "replay", first,
                                     "--current-adapter")
            self.assertEqual(original["data"], {"id": "1"})
            self.assertEqual(updated["data"], {"adapter_version": "2", "data": {"description": "Agent"}})
            _, retained = self.invoke(directory, "evidence", "show", first)
            self.assertEqual(retained["data"]["adapter_version"], "1")

    def test_batch_waits_for_pacing_and_uses_other_source_first(self):
        with TemporaryDirectory() as directory:
            store = Store(directory)
            clock = [1000.0]
            sent = []
            adapters = {
                source: {"id": source, "version": "1", "access": {"minimum_interval": 2},
                         "operations": {"items.list": {
                             "status": "verified", "http": {"url": f"https://example.test/{source}",
                                                            "mapping": {"page": "page"}},
                             "parameters": {"page": {"status": "verified", "type": "integer"}},
                         }}}
                for source in ("one", "two")
            }
            def send(contract, params):
                sent.append((contract["url"].rsplit("/", 1)[1], params["page"], clock[0]))
                return 200, "[]"

            def advance(delay):
                clock[0] += delay

            with closing(store.db):
                manifest = {"items": [
                    {"platform": source, "operation": "items.list", "parameters": {"page": page}}
                    for source in adapters for page in range(1, 7)
                ]}
                identifier = batch.create(store, manifest)["id"]
                with (patch("platform_data.batch.time", side_effect=lambda: clock[0]),
                      patch("platform_data.batch.monotonic", side_effect=lambda: clock[0]),
                      patch("platform_data.batch.sleep", side_effect=advance),
                      patch("platform_data.storage.time", side_effect=lambda: clock[0]),
                      patch("platform_data.http.request", side_effect=send)):
                    result = batch.run(store, identifier, adapters, 12, wait_seconds=10)
            self.assertEqual(result["attempts"], 12)
            self.assertEqual(sent[:2], [("one", 1, 1000), ("two", 1, 1000)])
            for source in adapters:
                self.assertEqual([at for item, _, at in sent if item == source],
                                 [1000, 1002, 1004, 1006, 1008, 1010])

    def test_batch_budget_resumes_without_repeating_completed_pages(self):
        with TemporaryDirectory() as directory:
            adapter = Path(directory) / "demo.json"
            adapter.write_text(json.dumps({
                "id": "demo", "version": "1", "catalogs": {}, "access": {"minimum_interval": 0},
                "operations": {"jobs.search": {
                    "status": "verified",
                    "http": {"url": "https://example.test/jobs", "mapping": {"page": "page"}},
                    "parameters": {"page": {"type": "integer", "status": "verified"}},
                }},
            }))
            manifest = Path(directory) / "batch.json"
            manifest.write_text(json.dumps({"items": [
                {"platform": "demo", "operation": "jobs.search", "parameters": {"page": page}}
                for page in (1, 2, 3)
            ]}))
            _, created = self.invoke(directory, "batch", "create", str(manifest))
            identifier = created["data"]["id"]
            run = ("--adapter", str(adapter), "batch", "run", identifier, "--max-requests")
            with patch("platform_data.http.request", return_value=(200, "[]")) as request:
                _, first = self.invoke(directory, *run, "2")
                _, second = self.invoke(directory, *run, "2")
                _, third = self.invoke(directory, *run, "2")
            self.assertEqual(first["data"]["attempts"], 2)
            self.assertEqual(second["data"]["attempts"], 1)
            self.assertEqual(third["data"]["attempts"], 0)
            self.assertEqual([call.args[1]["page"] for call in request.call_args_list], [1, 2, 3])
            self.assertTrue(all(item["evidence_id"] for item in third["data"]["items"]))

    def test_catalog_sync_all_preserves_first_result_and_stops_after_restriction(self):
        with TemporaryDirectory() as directory:
            adapter = Path(directory) / "demo.json"
            definitions = {
                name: {"status": "verified", "http": {"url": f"https://example.test/{name}"}}
                for name in ("cities", "job_categories", "industries")
            }
            definitions["education"] = {"status": "unknown"}
            adapter.write_text(json.dumps({"id": "demo", "version": "1", "catalogs": definitions,
                                           "access": {"minimum_interval": 0}, "operations": {}}))
            city_body = json.dumps([{"code": "31", "name": "上海"}])
            with patch("platform_data.http.request", side_effect=[(200, city_body), (429, "{}")]) as request:
                code, reply = self.invoke(directory, "--adapter", str(adapter), "catalog",
                                          "sync", "demo", "--all")
            self.assertEqual(request.call_count, 2)
            self.assertEqual(code, 1)
            self.assertEqual(reply["status"], "partial")
            results = reply["data"]["catalogs"]
            self.assertEqual(results["cities"]["status"], "ok")
            self.assertEqual(results["job_categories"]["code"], "restricted")
            self.assertEqual(results["industries"]["status"], "skipped")
            self.assertEqual(results["education"]["capability_status"], "unknown")

    def invoke(self, directory, *arguments):
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(io.StringIO()):
            code = main(["--state-dir", directory, *arguments])
        return code, json.loads(output.getvalue())

    def test_catalog_snapshots_tree_diff_and_export(self):
        with TemporaryDirectory() as directory:
            store = Store(directory)
            root = {"code": "A", "name": "职业"}
            child = {"code": "A1", "name": "开发", "parent": "A"}
            with closing(store.db):
                evidence = {
                    "platform": "boss", "operation": "job_categories", "adapter_version": "1",
                    "observed_at": "2026-12-08T00:00:00Z", "http_status": 200, "response_path": [],
                }
                before = store.save({**evidence, "response_body": json.dumps([root])},
                                    ("job_categories", [root]))
                after = store.save({**evidence, "response_body": json.dumps([root, child])},
                                   ("job_categories", [root, child]))
            code, reply = self.invoke(directory, "catalog", "tree", "boss", "job_categories")
            self.assertEqual(code, 0)
            self.assertEqual(reply["data"]["entries"][0]["children"][0]["code"], "A1")
            code, reply = self.invoke(directory, "catalog", "diff", "boss", "job_categories",
                                      "--before", before)
            self.assertEqual(code, 0)
            self.assertEqual(reply["data"]["added"], [child])
            destination = Path(directory) / "fixture.json"
            code, _ = self.invoke(directory, "evidence", "export", after, "--output", str(destination))
            self.assertEqual(code, 0)
            code, reply = self.invoke(directory, "replay", str(destination), "--fixture")
            self.assertEqual(code, 0)
            self.assertEqual(reply["data"], [root, child])

    def test_diagnose_reports_configuration_and_bad_arguments_return_json(self):
        with TemporaryDirectory() as directory:
            code, reply = self.invoke(directory, "diagnose", "boss", "--operation", "jobs.search")
            self.assertEqual(code, 0)
            self.assertEqual(reply["data"]["configured_access"], platforms()["boss"].get("access", {}))
            self.assertEqual(reply["data"]["operation"]["status"], "unknown")
            code, reply = self.invoke(directory, "fetch")
            self.assertEqual(code, 2)
            self.assertEqual(reply["status"], "error")

    def test_coverage_preserves_parameter_status_and_distinguishes_outcomes(self):
        with TemporaryDirectory() as directory:
            store = Store(directory)
            with closing(store.db):
                for status, body in [(200, '{"items":[]}'), (403, None), (200, '{}')]:
                    store.save({"platform": "boss", "operation": "jobs.search",
                                "http_status": status, "response_body": body,
                                "request": {"parameters": {"city": "31", "category": "A"}},
                                "response_path": ["items"]})
            code, reply = self.invoke(directory, "capability", "coverage", "boss", "jobs.search")
            self.assertEqual(code, 0)
            data = reply["data"]
            self.assertEqual(data["operation"]["parameters"]["category"]["status"], "unknown")
            self.assertEqual(data["catalogs"]["job_categories"]["status"], "unknown")
            self.assertEqual([row["status"] for row in data["observations"]],
                             ["empty", "restricted", "parse_failed"])
            self.assertTrue(all(row["evidence_id"] for row in data["observations"]))
