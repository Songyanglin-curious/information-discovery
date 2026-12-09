import json
import os
import sqlite3
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path

from platform_data import batch, verification
from platform_data.cli import replay_evidence
from platform_data.registry import platforms


class ReadOnlyEvidence:
    def __init__(self, root):
        self.root = root

    def show(self, identifier):
        return json.loads((self.root / f"{identifier}.json").read_text(encoding="utf-8"))


@unittest.skipUnless(os.environ.get("PLATFORM_DATA_ACCEPTANCE_DIR"), "未指定真实证据目录")
class RecordedAcceptanceTests(unittest.TestCase):
    def setUp(self):
        data = Path(os.environ["PLATFORM_DATA_ACCEPTANCE_DIR"])
        self.http = ReadOnlyEvidence(data / "platform-data-flexport-acceptance")
        self.browser = ReadOnlyEvidence(data / "platform-data-public-cdp-acceptance")
        self.adapter = platforms()["greenhouse-flexport"]

    def test_adapter_claims_match_real_catalogs_and_calls(self):
        result = verification.audit(self.http, self.adapter)
        for name in ("offices", "departments"):
            self.assertEqual(result["catalogs"][name]["status"], "confirmed")
        for name in ("jobs.list", "jobs.detail", "offices.jobs", "job_board.get"):
            self.assertEqual(result["operations"][name]["status"], "confirmed")
        self.assertEqual(result["operations"]["offices.jobs"]["parameters"]["office"]["status"], "confirmed")

    def test_http_and_cdp_match_and_entity_fields_survive_replay(self):
        listing_evidence = self.http.show("dd5ec9876d2d4252b0c15559f856acf6")
        browser_evidence = self.browser.show("2aa61bdecb434f0d9a74f1470dbbcc4a")
        rows = replay_evidence(listing_evidence)
        browser_rows = replay_evidence(browser_evidence)
        self.assertEqual(len(rows), 213)
        self.assertEqual({row["id"] for row in rows}, {row["id"] for row in browser_rows})
        request = browser_evidence["request"]["observed"]
        self.assertEqual(request["method"], "GET")
        self.assertEqual(request["endpoint"], listing_evidence["request"]["endpoint"])
        self.assertEqual(browser_evidence["transport"], "cdp")
        company = replay_evidence(self.http.show("d53e4d01b7a64b758922ad520bd99e36"))["name"]
        self.assertEqual({row["company_name"] for row in rows}, {company})
        detail_evidence = self.http.show("493a1665ad6442d182e3543a28d043fa")
        detail = replay_evidence(detail_evidence)
        original = next(row for row in rows if row["id"] == detail["id"])
        self.assertEqual(detail["internal_job_id"], original["internal_job_id"])
        self.assertEqual(detail["company_name"], company)
        self.assertTrue(detail["content"])
        self.assertLess(datetime.fromisoformat(detail["first_published"]),
                        datetime.fromisoformat(detail_evidence["observed_at"]))

    def test_real_batch_has_four_distinct_evidence_records_and_respects_spacing(self):
        database = (self.http.root / "index.sqlite3").resolve()
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
            self.http.db = db
            result = batch.show(self.http, "f8f4bf0856d342d6a8ec298b6e025c92")
        self.assertEqual(result["summary"]["total"], 4)
        self.assertEqual(result["summary"]["ok"], 4)
        self.assertEqual(len({item["evidence_id"] for item in result["items"]}), 4)
        all_jobs = set()
        observed = []
        for item in result["items"]:
            evidence = self.http.show(item["evidence_id"])
            payload = replay_evidence(evidence)
            self.assertEqual(evidence["request"]["parameters"]["office"], payload["id"])
            self.assertTrue(evidence["request"]["catalog_evidence"]["offices"])
            observed.append(datetime.fromisoformat(evidence["observed_at"]))
            all_jobs.update(job["id"] for group in payload["departments"] for job in group.get("jobs", []))
        self.assertEqual(len(all_jobs), 57)
        self.assertTrue(all((right - left).total_seconds() >= 60
                            for left, right in zip(observed, observed[1:])))
