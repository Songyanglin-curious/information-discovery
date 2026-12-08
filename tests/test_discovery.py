import asyncio
import copy
import json
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from jsonschema import ValidationError

from discovery import beisen, feishu_browser, greenhouse, rate_guard, store, tencent
from discovery.batch import compare_batches, run_batch
from discovery.coverage import summarize_coverage
from discovery.lead_batch import verify_candidates
from discovery.lead_verification import verify_lead
from discovery.model import ROOT, encode, job_sources, public_pages_by_source, read_json
from discovery.report import markdown, search_markdown
from discovery.rss_leads import read_leads
from discovery.search_saved import search_saved
from discovery.series import summarize_live
from discovery.snapshots import compare_live, source_scopes
from discovery.source_leads import from_jobradar, opening_key
from discovery.workflow import execute


class FakeMcp:
    def __init__(self, fixture):
        self.fixture = fixture
        self.calls = []

    @asynccontextmanager
    async def connect(self, _registry):
        yield self

    def validate(self, _tool, _args):
        pass

    async def call(self, tool, args):
        self.calls.append((tool, args))
        if tool == "mcp_search_job":
            return self.fixture["search"], self.fixture["search"]
        response = self.fixture["details"][args["url"]]
        return response, response


class DiscoveryTest(unittest.TestCase):
    def setUp(self):
        self.directory = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(self.directory) / "tests.sqlite3"
        self.db = self.enterContext(store.open_store(self.path))
        self.task = read_json(ROOT / "examples/上海-Java-任务.json")
        self.fixture = read_json(ROOT / "examples/招聘离线样本.json")

    def run_task(self, **options):
        return asyncio.run(execute(self.db, self.path, self.task, **options))

    def test_rss_leads_distinguishes_feed_membership_from_evidence_matches(self):
        def fixture(*items):
            rows = []
            for identifier, title, body in items:
                url = f"https://jobs.ivyea.com/jobs/{identifier}"
                rows.append(f"<item><title>{title}</title><link>{url}</link><guid>{url}</guid>"
                            f"<description>上海 · 实习\n{body}</description></item>")
            return '<rss><channel><title>产品</title><link>https://jobs.ivyea.com/</link>' + "".join(rows) + "</channel></rss>"

        previous = self.path.parent / "previous.xml"
        latest = self.path.parent / "latest.xml"
        previous.write_text(fixture((1, "产品实习生", "熟悉 Agent")), encoding="utf-8")
        latest.write_text(fixture((2, "产品实习生", "熟悉 RAG"), (3, "产品实习生", "Storage")), encoding="utf-8")
        result = read_leads(latest, "上海市", ["RAG"], previous_path=previous, recruit_type="实习")
        self.assertEqual(result["comparison"], {"previousEntries": 1, "addedToFeed": 2, "noLongerInFeed": 1, "changedInFeed": 0})
        lead, = result["leads"]
        self.assertTrue(lead["newToFeed"])
        self.assertEqual(lead["matches"], {"RAG": ["feed_description"]})

    def test_jobradar_leads_exclude_known_feishu_ids_across_route_aliases(self):
        self.db.execute("INSERT INTO job_record(source, url) VALUES (?, ?)",
                        ("feishu-example", "https://example.jobs.feishu.cn/exp/position/100/detail"))
        posting = {"id": "job-a", "company": "示例雇主", "source_id": "example", "title": "AI产品经理",
                   "source_kind": "official", "record_kind": "position", "availability": "observed_recently",
                   "cities": ["上海市"], "url": "https://example.jobs.feishu.cn/index/position/100/detail"}
        new = {**posting, "id": "job-b", "url": "https://example.jobs.feishu.cn/index/position/101/detail"}
        aggregator = {**new, "source_kind": "aggregator"}
        snapshot = {"data_as_of": "2026-12-02T19:59:08Z", "results": [posting, new, aggregator]}
        result = from_jobradar(self.db, snapshot, "上海")
        self.assertEqual(result["excluded"], {"alreadyInLocalEvidence": 1, "notOfficialPositions": 1})
        self.assertEqual(result["leadCount"], 1)
        self.assertFalse(result["sources"][0]["leads"][0]["officialVerified"])

    def test_jobradar_events_keep_snapshot_time_separate_from_live_evidence(self):
        self.task["request"] = {"city": "上海", "keyword": "AI产品经理"}
        identifier = "88edd6a5-e392-4d03-9580-6539c5955100"
        entry = {"Id": identifier, "JobAdName": "AI产品经理", "LocNames": ["上海市"],
                 "Duty": "设计产品", "Require": "产品经验", "PostDate": "2026-12-01T22:12:28"}
        with patch("discovery.beisen.read_json", return_value={"Code": 200, "Data": [entry], "Count": 1}):
            live = self.run_task(beisen_tenant="gjzq")
        row = {"id": "upstream:a", "company": "国金证券", "source_id": "beisen-gjzq", "title": "AI产品经理",
               "source_kind": "official", "record_kind": "position", "availability": "observed_recently",
               "cities": ["上海"], "url": live["records"][0]["url"], "publish_at": "2026-12-01",
               "first_seen": "2026-12-02T15:37:13Z"}
        snapshot = {"data_as_of": "2026-12-02T19:59:08Z", "results": [row]}
        event = {"source_id": "beisen-gjzq", "job_id": "upstream:a", "url": row["url"],
                 "type": "open", "ts": "2026-12-02T15:37:13Z"}
        diff = {**snapshot, "since": "2026-11-26T00:00:00Z", "truncated": True, "results": [event, event]}
        result = from_jobradar(self.db, snapshot, "上海", events=[diff])
        signal, = result["eventsForReview"]
        self.assertTrue(result["eventInputs"][0]["truncated"])
        self.assertEqual(result["leadCount"], 0)
        self.assertEqual(signal["snapshotEventAt"], event["ts"])
        self.assertEqual(signal["firstLocalLiveObservation"]["runId"], live["runId"])
        self.assertEqual(signal["firstLocalLiveObservation"]["sourceDates"]["PostDate"], entry["PostDate"])
        with self.assertRaisesRegex(ValueError, "同一快照"):
            from_jobradar(self.db, snapshot, "上海", events=[{**diff, "data_as_of": "2026-12-03T00:00:00Z"}])

    def test_closed_snapshot_event_can_be_reviewed_against_current_official_detail(self):
        identifier = "6927bc99ba375d797c2405b1"
        url = f"https://wecruit.hotjob.cn/SU650d409e6202cc7d7a295264/pb/posDetail.html?postId={identifier}&postType=social"
        title = "系统工程师7932"
        response = {"data": {"postId": identifier, "postName": title, "workPlaceStr": "上海市", "company": "紫光展锐",
                             "workContent": "系统开发", "serviceCondition": "工程经验", "canDelivery": True}}
        with patch("discovery.hotjob.fetch_detail", return_value=response):
            verified = verify_lead(self.db, self.path, url, "上海", title)
        source_id = "hotjob-su650d409e6202cc7d7a295264"
        candidate = {"id": "job-a", "title": title, "company": "紫光展锐", "source_id": source_id, "url": url,
                     "source_kind": "official", "record_kind": "position", "availability": "closed", "cities": ["上海"]}
        event = {"source_id": source_id, "job_id": "job-a", "url": url, "type": "close", "ts": "2026-11-28T01:58:18Z"}
        snapshot = {"data_as_of": "2026-12-02T19:59:08Z", "results": [candidate]}
        history = {**snapshot, "since": "2026-11-20T01:00:00Z", "results": [event]}
        result = from_jobradar(self.db, snapshot, "上海", events=[history])
        reviewed, = result["eventsForReview"]
        self.assertEqual(result["leadCount"], 0)
        self.assertEqual(reviewed["snapshotEvent"], "close")
        self.assertEqual(reviewed["latestLocalDetail"]["availability"], "available_at_check")
        self.assertEqual(reviewed["latestLocalDetail"]["runId"], verified["runId"])

    def test_latest_saved_search_uses_latest_usable_scope_and_exposes_newer_failure(self):
        self.task["request"] = {"city": "上海", "keyword": "产品经理"}
        first = {"Id": "88edd6a5-e392-4d03-9580-6539c5955100", "JobAdName": "旧 AI 产品经理",
                 "LocNames": ["上海市"], "Duty": "设计产品", "Require": "产品经验"}
        second = {**first, "Id": "88edd6a5-e392-4d03-9580-6539c5955101", "JobAdName": "新 AI 产品经理"}
        with patch("time.time", return_value=5000), patch("discovery.beisen.read_json", return_value={
            "Code": 200, "Data": [first], "Count": 1,
        }):
            self.run_task(beisen_tenant="gjzq")
        with patch("time.time", return_value=5061), patch("discovery.beisen.read_json", return_value={
            "Code": 200, "Data": [second], "Count": 1,
        }):
            latest = self.run_task(beisen_tenant="gjzq", refresh=True)
        with patch("time.time", return_value=5122), patch("discovery.beisen.read_json", return_value={"Code": 429}):
            failed = self.run_task(beisen_tenant="gjzq", refresh=True)
        result = search_saved(self.db, [], "上海市", ["AI"], latest=True)
        self.assertEqual([row["title"] for row in result["jobs"]], [second["JobAdName"]])
        self.assertEqual(result["inputs"][0]["runId"], latest["runId"])
        self.assertIn("runCompletedAt", result["inputs"][0])
        self.assertEqual(result["moreRecentUnusableScopes"][0]["runId"], failed["runId"])

    def test_hotjob_exact_verification_uses_detail_budget_and_retracts_unavailable_listing(self):
        url = ("https://wecruit.hotjob.cn/SU650d409e6202cc7d7a295264/pb/posDetail.html"
               "?postId=6a6333aa53b4650cd348a6c0&postType=social")
        data = {"postId": "6a6333aa53b4650cd348a6c0", "postName": "AI产品经理8248", "workPlaceStr": "上海市-浦东新区",
                "company": "紫光展锐", "workContent": "<p>设计产品</p>", "serviceCondition": "熟悉 MCP", "canDelivery": True}
        with patch("discovery.hotjob.fetch_detail", return_value={"data": data}) as fetch:
            verified = verify_lead(self.db, self.path, url, "上海", "AI产品经理8248")
            blocked = verify_lead(self.db, self.path, url, "上海", "AI产品经理8248")
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(verified["status"], "success")
        self.assertEqual(blocked["status"], "failed")
        self.assertEqual(verified["records"][0]["fieldSources"]["requirements"]["field"], "data.serviceCondition")
        calls = list(self.db.execute("SELECT kind FROM tool_call"))
        self.assertEqual([call["kind"] for call in calls], ["detail"])
        saved = search_saved(self.db, [], "上海", ["MCP"], latest=True)
        self.assertEqual(saved["jobs"][0]["evidenceMode"], "official_detail")
        self.assertEqual(saved["jobs"][0]["matches"][0]["source"]["kind"], "detail")
        self.db.execute("UPDATE tool_call SET started_at = started_at - 60")
        data["canDelivery"] = False
        with patch("discovery.hotjob.fetch_detail", return_value={"data": data}):
            closed = verify_lead(self.db, self.path, url, "上海", "AI产品经理8248")
        self.assertEqual(closed["status"], "no_match")
        self.assertEqual(search_saved(self.db, [], "上海", ["MCP"], latest=True)["jobs"], [])

    def test_verified_hotjob_alias_collapses_only_the_known_posting(self):
        suffix = "/pb/posDetail.html?postId=6aaa3a0cb6fae46f6755523b&postType=social"
        main = "https://wecruit.hotjob.cn/SU64819a4f2f9d2433ba8b043a" + suffix
        alternate = "https://wecruit.hotjob.cn/SU62d915040dcad43c775ec12c" + suffix
        self.assertEqual(opening_key(main), opening_key(alternate))
        htsc = "/pb/posDetail.html?postId=6ab32bb8b6fae46f6764dbc6&postType=social"
        self.assertEqual(opening_key("https://wecruit.hotjob.cn/SU6013d14e5d83dc11e4a8ae4d" + htsc),
                         opening_key("https://wecruit.hotjob.cn/SU5d4bd89a9b0d7889b8422dbe" + htsc))
        unverified = alternate.replace("55523b", "55523c")
        with patch("discovery.hotjob.fetch_detail") as fetch:
            with self.assertRaisesRegex(ValueError, "已登记"):
                verify_lead(self.db, self.path, unverified, "上海", "Agent产品经理")
        fetch.assert_not_called()

    def test_hotjob_group_portal_keeps_department_out_of_employer_field(self):
        identifier = "6ab32bb8b6fae46f6764dbc6"
        url = f"https://wecruit.hotjob.cn/SU6013d14e5d83dc11e4a8ae4d/pb/posDetail.html?postId={identifier}&postType=social"
        response = {"data": {"postId": identifier, "postName": "FICC AI产品经理", "workPlaceStr": "南京市、上海市、深圳市",
                             "company": "固定收益部", "workContent": "应用效果评估", "serviceCondition": "熟悉 RAG",
                             "canDelivery": True}}
        with patch("discovery.hotjob.fetch_detail", return_value=response):
            result = verify_lead(self.db, self.path, url, "上海", "FICC AI产品经理")
        job, = result["records"]
        self.assertEqual(job["company"], "华泰证券招聘门户")
        self.assertEqual(job["fieldSources"]["company"]["field"], "registeredPortal.name")
        evidence, = store.observations(self.db, result["runId"], include_raw=True)
        self.assertEqual(evidence["raw"]["data"]["company"], "固定收益部")

    def test_verify_candidates_skips_unregistered_sources_and_already_verified_links(self):
        identifier = "6a27cf3c1d4c30777ae09297"
        path = f"/pb/posDetail.html?postId={identifier}&postType=social"
        url = "https://wecruit.hotjob.cn/SU650d409e6202cc7d7a295264" + path
        posting = {"id": "job-a", "company": "紫光展锐", "source_id": "unisoc", "title": "法务AI产品经理8210",
                   "source_kind": "official", "record_kind": "position", "availability": "observed_recently",
                   "cities": ["上海"], "url": url}
        unsupported = {**posting, "id": "job-b", "source_id": "other", "url": "https://example.com/post/123"}
        other_valid_url = url.replace("ae09297", "ae09298")
        second = {**posting, "id": "job-c", "url": other_valid_url}
        beisen_posting = {**posting, "id": "job-d", "source_id": "transsion",
                          "url": "https://transsion.zhiye.com/social/detail?jobAdId=fbb16a96-7f71-4dcf-b782-bfe41ea0097b"}
        snapshot = {"data_as_of": "2026-12-02T19:59:08Z", "results": [posting, unsupported, second, beisen_posting]}
        detail = {"data": {"postId": identifier, "postName": posting["title"], "workPlaceStr": "上海市",
                           "company": "紫光展锐", "workContent": "产品设计", "serviceCondition": "掌握 RAG", "canDelivery": True}}
        with patch("discovery.hotjob.fetch_detail", return_value=detail) as fetch:
            result = verify_candidates(self.db, self.path, snapshot, "上海", limit=1, terms=["RAG"])
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(result["detailCalls"], 1)
        self.assertEqual(result["counts"], {"verified": 1, "unsupported_source": 1, "outside_limit": 1,
                                            "employer_search_available": 1})
        self.assertEqual(next(row for row in result["outcomes"] if row["upstreamId"] == "job-d")["searchSource"],
                         "beisen-transsion")
        self.assertEqual(result["outcomes"][0]["evidence"], {"RAG": ["requirements"]})
        with patch("discovery.hotjob.fetch_detail") as repeated_fetch:
            repeated = verify_candidates(self.db, self.path, {**snapshot, "results": [posting]}, "上海", limit=1)
        repeated_fetch.assert_not_called()
        self.assertEqual(repeated["excluded"], {"alreadyInLocalEvidence": 1})

    def test_verify_candidates_matches_beisen_links_and_reuses_the_same_search_scope(self):
        identifier = "fbb16a96-7f71-4dcf-b782-bfe41ea0097b"
        other_id = "fbb16a96-7f71-4dcf-b782-bfe41ea0097c"
        title = "AI解决方案产品经理(J19221)"
        posting = {"id": "job-a", "company": "传音控股", "source_id": "transsion", "title": title,
                   "source_kind": "official", "record_kind": "position", "availability": "observed_recently",
                   "cities": ["上海"], "url": f"https://transsion.zhiye.com/social/detail?jobAdId={identifier}"}
        other = {**posting, "id": "job-b", "url": f"https://transsion.zhiye.com/social/detail?jobAdId={other_id}"}
        snapshot = {"data_as_of": "2026-12-02T19:59:08Z", "results": [posting, other]}
        row = {"Id": identifier, "JobAdName": title, "LocNames": ["上海市"], "Duty": "设计产品", "Require": "掌握 RAG"}
        response = {"Code": 200, "Data": [row], "Count": 1}
        with patch("discovery.beisen.read_json", return_value=response) as read:
            batch = verify_candidates(self.db, self.path, snapshot, "上海", limit=0, search_limit=1, terms=["RAG"])
        read.assert_called_once()
        self.assertEqual(json.loads(read.call_args.args[0].data)["KeyWords"], "AI解决方案产品经理")
        self.assertEqual(batch["searchCalls"], 1)
        self.assertEqual(batch["detailCalls"], 0)
        self.assertEqual(batch["counts"], {"verified": 1, "not_observed_in_search": 1})
        verified, missing = batch["outcomes"]
        self.assertEqual(verified["evidence"], {"RAG": ["requirements"]})
        self.assertEqual(verified["runId"], missing["runId"])

    def test_replay_stores_raw_provenance_and_platform_dedup(self):
        result = self.run_task(fixture=self.fixture)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["analysis"]["uniqueJobs"], 3)
        self.assertEqual(result["analysis"]["jdAvailable"], 1)
        self.assertEqual(result["analysis"]["companyAvailable"], 3)
        source = {item["source"]: item for item in result["sources"]}
        self.assertEqual(source["zhipin"]["duplicates"], 1)
        self.assertEqual(source["zhaopin"]["rejected"], 2)
        self.assertEqual(source["zhaopin"]["locationFilter"], "workCity")
        liepin = next(record for record in result["records"] if record["source"] == "liepin")
        self.assertEqual(liepin["city"], "上海")
        self.assertEqual(liepin["rawLocation"], "上海-徐汇区")
        self.assertEqual(liepin["company"], "示例金融科技有限公司")
        company = liepin["fieldSources"]["company"]
        evidence = self.db.execute(
            "SELECT kind, raw_json FROM job_observation WHERE id = ?", (company["observationId"],),
        ).fetchone()
        self.assertEqual(evidence["kind"], "detail")
        self.assertIn("北京", json.loads(evidence["raw_json"])["jobDetail"]["jobDescription"])
        dispositions = {row[0] for row in self.db.execute("SELECT disposition FROM job_observation")}
        self.assertTrue({"other_city", "missing_city", "duplicate"} <= dispositions)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM job_record WHERE latest_json IS NOT NULL").fetchone()[0], 3)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM tool_call").fetchone()[0], 0)
        second = self.run_task(fixture=self.fixture)
        self.assertEqual([job["id"] for job in result["records"]], [job["id"] for job in second["records"]])
        self.assertEqual(result, store.get_result(self.db, result["runId"]))
        self.assertIn("收录 3 条", markdown(result))

    def test_tencent_replay_preserves_job_identity_and_list_responsibility(self):
        self.task["request"] = {"city": "深圳", "keyword": "Agent"}
        post = {"PostId": "123", "RecruitPostName": "产品经理", "LocationName": "深圳市、北京市",
                "Responsibility": "设计和评估智能体", "LastUpdateTime": "2026年12月01日"}
        outside = dict(post, PostId="345", LocationName="上海")
        workday = "https://tencent.wd1.myworkdayjobs.com/Tencent_Careers/job/China-Shenzhen/Agent_R108051-1"
        other = dict(post, PostId="678", PostURL=workday)
        payload, _ = tencent.convert({"Code": 200, "Data": {"Count": 4, "Posts": [post, post, outside, other]}})
        fixture = {"searchArguments": {"keyword": "Agent", "city": "深圳", "page": 1, "maxPages": 1},
                   "search": payload}
        result = self.run_task(fixture=fixture, tencent_careers=True)
        found = result["records"][0]
        self.assertEqual(len(result["records"]), 2)
        self.assertEqual(result["sources"][0]["duplicates"], 1)
        self.assertEqual(result["sources"][0]["rejected"], 1)
        self.assertEqual(found["url"], "https://careers.tencent.com/jobdesc.html?postId=123")
        self.assertEqual(result["records"][1]["url"], workday)
        self.assertEqual(found["jd"], post["Responsibility"])
        evidence = found["fieldSources"]["jd"]
        row = next(store.observations(self.db, result["runId"], evidence["observationId"], include_raw=True))
        self.assertEqual(row["raw"]["LastUpdateTime"], post["LastUpdateTime"])
        self.assertEqual(row["raw"][evidence["field"]], found["jd"])
        self.assertEqual(result["details"], [])

    def test_baidu_uses_frontend_post_id_and_keeps_jd_and_date_evidence(self):
        self.task["request"] = {"city": "上海", "keyword": "产品经理"}
        post_id = "2042d620-73d0-4c0b-a540-434433f6fa41"
        post = {"postId": post_id, "jobId": "other-id", "name": "AI 产品经理", "workPlace": "北京市,上海市",
                "workContent": '评估 Agent 文本 ":undefined}"', "serviceCondition": "大模型经验",
                "publishDate": "2026-09-01", "updateDate": "2026-12-01"}
        def page():
            data = json.dumps({"listData": {"recruitType": "SOCIAL", "keyWord": "产品经理", "pageNum": 1,
                                            "total": 8, "listDetailData": [post]}}, ensure_ascii=False)
            return f'<script>window.__INITIAL_DATA__ = {{"optional":undefined,{data[1:]}; window.prefix="/jobs";</script>'.encode()

        with patch("time.time", return_value=5000), patch("discovery.baidu.read_body", return_value=page()) as read:
            before = self.run_task(baidu_careers=True)
        self.assertIn("search=%E4%BA%A7", read.call_args.args[0].full_url)
        job = before["records"][0]
        self.assertEqual(job["url"], f"https://talent.baidu.com/jobs/detail/SOCIAL/{post_id}")
        self.assertEqual(job["jd"], post["workContent"])
        self.assertEqual(job["requirements"], post["serviceCondition"])
        self.assertEqual(before["details"], [])
        post["updateDate"] = "2026-12-02"
        with patch("time.time", return_value=5061), patch("discovery.baidu.read_body", return_value=page()):
            after = self.run_task(baidu_careers=True, refresh=True)
        compared = compare_live(self.db, before["runId"], after["runId"])["sources"][0]
        self.assertTrue(compared["comparable"])
        self.assertEqual(compared["dateHintChangeCounts"], {"updateDate": 1})

    def test_moka_uses_page_offset_and_reopens_saved_rows_for_a_different_keyword(self):
        self.task["request"] = {"city": "上海", "keyword": "产品"}
        product = {"id": "2042d620-73d0-4c0b-a540-434433f6fa41", "title": "AI 产品经理", "status": "open",
                   "locations": [{"province": "上海市", "area": "黄浦区"}], "description": "<p>评估智能体</p>"}
        engineering = {**product, "id": "2042d620-73d0-4c0b-a540-434433f6fa42", "title": "工程师"}
        outside = {**product, "id": "2042d620-73d0-4c0b-a540-434433f6fa43", "locations": [{"province": "江苏省"}]}
        page = {"code": 0, "total": 23, "jobs": [product, engineering, outside]}
        with patch("discovery.moka.read_json", return_value=page) as read:
            result = self.run_task(moka_board="moonshot", source_page=2)
        self.assertIn("offset=20", read.call_args.args[0].full_url)
        job, = result["records"]
        self.assertEqual(job["url"], f"https://app.mokahr.com/apply/moonshot/148506#/job/{product['id']}")
        self.assertEqual(job["fieldSources"]["jd"]["field"], "description")
        self.assertEqual(job["jd"], "评估智能体")
        self.assertEqual(result["sources"][0]["scanned"], 3)
        found = search_saved(self.db, [result["runId"]], "上海", ["工程师"])
        self.assertEqual(found["jobs"][0]["title"], "工程师")

    def test_dreame_replay_keeps_requirements_and_individual_link(self):
        self.task["request"] = {"city": "上海", "keyword": "产品"}
        identifier = "3d32783c-f18f-4b65-b9c0-1efca6c73643"
        post = {"Id": identifier, "JobAdId": 270933335, "JobAdName": "产品营销",
                "LocNames": ["江苏省·苏州市", "上海市"], "Duty": "拟定产品策略", "Require": "三年营销经验"}
        invalid = dict(post, Id="270933335")
        payload, _ = beisen.convert({"Code": 200, "Data": [post, invalid], "Count": 2})
        fixture = {"searchArguments": {"keyword": "产品", "city": "上海", "page": 1, "maxPages": 1},
                   "search": payload}
        fixture["searchArguments"]["areaCode"] = "3100"
        result = self.run_task(fixture=fixture, dreame_careers=True)
        self.assertEqual(result["sources"][0]["rejected"], 1)
        job, = result["records"]
        self.assertEqual(job["url"], f"https://dreame.zhiye.com/social/detail?jobAdId={identifier}")
        self.assertEqual(job["requirements"], post["Require"])
        self.assertEqual(job["fieldSources"]["requirements"]["field"], "Require")
        self.assertEqual(job["jd"], post["Duty"])
        self.assertEqual(result["details"], [])

    def test_beisen_monthly_salary_qualifies_native_currency_suffix_only(self):
        self.task["request"] = {"city": "上海", "keyword": "产品", "filters": {"monthlySalaryK": {"min": 20}}}
        post = {"Id": "3d32783c-f18f-4b65-b9c0-1efca6c73643", "JobAdName": "产品营销",
                "LocNames": ["上海市"], "Duty": "产品策略", "Require": "三年经验", "Salary": "15K-25K 元/月"}
        unknown = dict(post, Id="3d32783c-f18f-4b65-b9c0-1efca6c73644", Salary="面议")
        day = dict(post, Id="3d32783c-f18f-4b65-b9c0-1efca6c73645", Salary="15K-25K 元/日")
        payload, _ = beisen.convert({"Code": 200, "Data": [post, unknown, day], "Count": 3})
        fixture = {"searchArguments": {"keyword": "产品", "city": "上海", "page": 1, "maxPages": 1, "areaCode": "3100"},
                   "search": payload}
        result = self.run_task(fixture=fixture, dreame_careers=True)
        found, = result["records"]
        self.assertEqual(found["salary"], "15K-25K 元/月")
        self.assertEqual(result["sources"][0]["filterUnverified"], 2)
        self.assertEqual(result["analysis"]["monthlySalaryK"], {"sampleCount": 1, "medianLower": "15", "medianUpper": "25"})

    def test_dreame_sends_city_and_native_page_in_shared_run(self):
        self.task["request"] = {"city": "上海", "keyword": "产品"}
        row = {"Id": "3d32783c-f18f-4b65-b9c0-1efca6c73643", "JobAdName": "产品营销",
               "LocNames": ["上海市"], "Duty": "拟定产品策略", "Require": "三年经验"}
        with patch("discovery.beisen.read_json", return_value={"Code": 200, "Data": [row], "Count": 21}) as read:
            result = self.run_task(dreame_careers=True, source_page=2)
        self.assertEqual(len(result["records"]), 1)
        query = json.loads(read.call_args.args[0].data)
        self.assertEqual(query["LocId"], ["3100"])
        self.assertEqual(query["PageIndex"], 1)
        key = self.db.execute("SELECT search_key FROM discovery_run WHERE id = ?", (result["runId"],)).fetchone()[0]
        scope = source_scopes(key)["beisen-dreame"]
        self.assertEqual((scope["page"], scope["areaCode"]), (2, "3100"))

    def test_beisen_second_employer_uses_its_own_host_and_scope(self):
        self.task["request"] = {"city": "杭州", "keyword": "产品"}
        row = {"Id": "ae989537-c26c-4cbf-b755-e9582f953b13", "JobAdName": "AI产品高级经理",
               "LocNames": ["浙江省·杭州市"], "Duty": "规划AI产品", "Require": "熟悉SQL"}
        with patch("discovery.beisen.read_json", return_value={"Code": 200, "Data": [row], "Count": 21}) as read:
            result = self.run_task(beisen_tenant="leapmotor")
        request = read.call_args.args[0]
        self.assertEqual(request.full_url, "https://leapmotor.zhiye.com/api/Jobad/GetJobAdPageList")
        self.assertEqual(json.loads(request.data)["LocId"], ["3301"])
        found, = result["records"]
        self.assertEqual(found["source"], "beisen-leapmotor")
        self.assertEqual(found["url"], f"https://leapmotor.zhiye.com/social/detail?jobAdId={row['Id']}")
        self.assertEqual(found["requirements"], "熟悉SQL")

    def test_batch_continues_after_access_restriction_and_keeps_shared_interval(self):
        self.task["request"] = {"city": "上海", "keyword": "产品", "detailLimit": 0}
        row = {"Id": "ae989537-c26c-4cbf-b755-e9582f953b13", "JobAdName": "AI产品高级经理",
               "LocNames": ["上海市"], "Duty": "规划AI产品", "Require": "熟悉SQL", "Salary": "25K-40K 元/月"}
        clock = [5000.0]

        async def advance_clock(seconds):
            clock[0] += seconds

        def fetch(keyword, _area, _page, *, tenant):
            if tenant == "dreame":
                return beisen.convert({"Code": 403}, tenant=tenant)
            self.assertEqual(keyword, "AI产品")
            return beisen.convert({"Code": 200, "Data": [row], "Count": 1}, tenant=tenant)

        selections = [("beisen-dreame", "产品"), ("beisen-leapmotor", "AI产品")]
        with (patch("discovery.workflow.time.time", side_effect=lambda: clock[0]),
              patch("discovery.workflow.asyncio.sleep", side_effect=advance_clock),
              patch("discovery.beisen.fetch", side_effect=fetch)):
            result = asyncio.run(run_batch(self.db, self.path, self.task, selections))
        first, second = result["runs"]
        self.assertEqual((first["status"], second["status"]), ("failed", "success"))
        self.assertEqual(result["records"][0]["runId"], second["evidenceRunId"])
        self.assertEqual(result["searchCalls"], 2)
        calls = [row[0] for row in self.db.execute("SELECT started_at FROM tool_call ORDER BY id")]
        self.assertGreaterEqual(calls[1] - calls[0], 60)
        self.assertIn("beisen-dreame", rate_guard.blocked_sources(self.db))

    def test_compare_batches_counts_first_seen_and_ignores_reused_observation(self):
        self.task["request"] = {"city": "上海", "keyword": "产品", "detailLimit": 0}
        row = {"Id": "ae989537-c26c-4cbf-b755-e9582f953b13", "JobAdName": "AI产品高级经理(J18373)",
               "LocNames": ["上海市"], "Duty": "规划AI产品", "Require": "熟悉SQL", "Salary": "25K-40K 元/月"}
        duplicate_scope = dict(row, Id="ae989537-c26c-4cbf-b755-e9582f953b14")
        another = dict(row, Id="ae989537-c26c-4cbf-b755-e9582f953b15", JobAdName="产品经理(J18375)")
        selection = [("beisen-dreame", "产品")]
        with patch("time.time", return_value=5000), patch("discovery.beisen.fetch", return_value=beisen.convert(
                {"Code": 200, "Data": [row], "Count": 1})):
            first = asyncio.run(run_batch(self.db, self.path, self.task, selection))
            reuse = asyncio.run(run_batch(self.db, self.path, self.task, selection))
        with patch("time.time", return_value=5061), patch("discovery.beisen.fetch", return_value=beisen.convert(
                {"Code": 200, "Data": [row, duplicate_scope, another], "Count": 3})):
            later = asyncio.run(run_batch(self.db, self.path, self.task, selection, refresh=True))
        reused = compare_batches(self.db, first, reuse)
        self.assertEqual(reused["comparableRoutes"], 0)
        self.assertEqual(reused["routes"][0]["state"], "same_observation")
        compared = compare_batches(self.db, first, later)
        self.assertEqual(compared["comparableRoutes"], 1)
        self.assertEqual(compared["counts"], {"still_observed": 1, "first_seen": 2})
        self.assertEqual(compared["requisitionFirstSeenCounts"], {"known_code": 1, "first_recorded_code": 1})
        observed = compared["routes"][0]["sources"][0]["observations"]
        known = next(job for job in observed if job.get("requisition", {}).get("state") == "known_code")
        self.assertEqual(known["requisition"]["firstRunId"], first["runs"][0]["evidenceRunId"])
        counts = summarize_coverage(self.db, [later["runs"][0]["evidenceRunId"]])["requisitions"]
        self.assertEqual((counts["codedPostings"], counts["distinctCodes"]), (3, 2))

    def test_feishu_browser_snapshot_import_keeps_preview_and_separate_observation(self):
        self.task["request"] = {"city": "上海", "keyword": "产品"}
        base = f"https://{feishu_browser.HOST}/exp/position/"
        row = {"id": "123", "url": f"{base}123/detail", "title": "研发经理",
               "location": "北京、上海", "description": "负责 AI 产品研发"}
        foreign = dict(row, id="234", url=f"{base}234/detail", location="深圳")
        capture = {"portal": feishu_browser.PORTAL, "city": "上海", "pageTotal": 50, "jobs": [row, foreign]}
        result = self.run_task(feishu_capture=capture)
        self.assertEqual((result["mode"], result["status"]), ("replay", "partial"))
        self.assertEqual(result["sources"][0]["rejected"], 1)
        self.assertFalse(result["sources"][0]["snapshotUsable"])
        found, = result["records"]
        self.assertEqual(found["descriptionPreview"], row["description"])
        self.assertEqual(result["analysis"]["jdAvailable"], 0)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM tool_call").fetchone()[0], 0)
        stored = search_saved(self.db, [], "上海", ["AI"], browser_runs=[result["runId"]], title_any=["研发经理"],
                             skills=[("产品研发", "AI"), ("产品研发", "产品研发"), ("产品研发", "AI")])
        candidate, = stored["jobs"]
        self.assertEqual(candidate["evidenceMode"], "browser_snapshot")
        self.assertEqual(candidate["matches"][0]["field"], "descriptionPreview")
        self.assertEqual(stored["inputs"][0]["reportedPageTotal"], 50)
        skill, = stored["skillMentions"]
        self.assertEqual(skill["postings"], 1)
        self.assertEqual(skill["postingsByField"], {"descriptionPreview": 1})
        self.assertEqual(skill["employers"], ["商汤科技"])
        self.assertEqual(len(candidate["skills"]), 2)
        brief = search_markdown(stored)
        self.assertIn(f"[研发经理]({row['url']})", brief)
        self.assertIn("浏览器采样，原页显示 50 条", brief)
        self.assertIn("列表片段 1 条", brief)
        with self.assertRaisesRegex(ValueError, "执行模式"):
            search_saved(self.db, [result["runId"]], "上海", ["AI"])
        row["id"] = "345"
        with self.assertRaisesRegex(ValueError, "官方职位标识"):
            self.run_task(feishu_capture=capture)

    def test_greenhouse_replay_uses_explicit_city_and_preserves_source_dates(self):
        self.task["request"] = {"city": "上海", "keyword": "Product"}
        url = "https://job-boards.greenhouse.io/miqdigital/jobs/123"
        row = {"id": 123, "title": "Product Lead", "absolute_url": url,
               "location": {"name": "Beijing, China; Shanghai, China"},
               "content": "&lt;p&gt;Develop products.&lt;/p&gt;",
               "first_published": "2026-11-20", "updated_at": "2026-12-01"}
        foreign = dict(row, id=234, absolute_url=url.replace("123", "234"), location={"name": "London"},
                       offices=[{"name": "Shanghai"}])
        alias = dict(row, absolute_url="https://boards.greenhouse.io/miqdigital/jobs/123?gh_src=ref")
        other_title = dict(row, title="Marketing Lead")
        payload, _ = greenhouse.convert("miqdigital", "Product", {"jobs": [row, foreign, alias, other_title], "meta": {"total": 4}})
        fixture = {"searchArguments": {"keyword": "Product", "city": "上海", "page": 1, "maxPages": 1},
                   "search": payload}
        result = self.run_task(fixture=fixture, greenhouse_board="miqdigital")
        record, = result["records"]
        self.assertEqual(record["url"], url)
        self.assertEqual(record["jd"], "Develop products.")
        self.assertEqual(result["sources"][0]["rejected"], 1)
        self.assertEqual(result["sources"][0]["duplicates"], 1)
        ref = record["fieldSources"]["jd"]["observationId"]
        raw = next(store.observations(self.db, result["runId"], ref, include_raw=True))["raw"]
        self.assertEqual(raw["first_published"], "2026-11-20")
        self.assertEqual(raw["updated_at"], "2026-12-01")

    def test_saved_search_finds_description_match_outside_the_original_title_query(self):
        self.task["request"] = {"city": "上海", "keyword": "Product", "detailLimit": 0}
        url = "https://job-boards.greenhouse.io/miqdigital/jobs/123"
        position = {"title": "Product Lead", "absolute_url": url,
                    "location": {"name": "Shanghai"}, "content": "Lead product discovery"}
        nearby = dict(position, title="Sales Lead", absolute_url=url.replace("123", "234"),
                      content="Coordinate go-to-market plans")
        foreign = dict(nearby, absolute_url=url.replace("123", "345"), location={"name": "London"})
        raw = {"jobs": [position, nearby, foreign], "meta": {"total": 3}}
        with patch("discovery.greenhouse.fetch", return_value=greenhouse.convert("miqdigital", "Product", raw)):
            original = self.run_task(greenhouse_board="miqdigital")
        self.assertEqual(len(original["records"]), 1)
        result = search_saved(self.db, [original["runId"]], "上海", ["go-to-market"])
        found, = result["jobs"]
        self.assertEqual(found["url"], nearby["absolute_url"])
        self.assertEqual(result["withoutTitleMatch"], 1)
        self.assertEqual(found["matches"][0]["source"]["field"], "content")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM tool_call").fetchone()[0], 1)

    def test_round_trip_over_real_stdio_without_external_requests(self):
        from mcp import StdioServerParameters
        from discovery.mcp_jobs import connect

        server = """
import asyncio, json, sys
from pathlib import Path
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import TextContent, Tool

sample = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
server = Server('mcp-jobs', version='2.0.0')

@server.list_tools()
async def tools():
    schemas = {
        'mcp_search_job': sample['searchArguments'],
        'mcp_job_detail': {'url': ''},
    }
    result = []
    for name, examples in schemas.items():
        properties = {key: {'type': 'integer' if isinstance(value, int) else 'string'}
                      for key, value in examples.items()}
        result.append(Tool(name=name, inputSchema={'type': 'object', 'properties': properties,
                                                   'required': list(examples)}))
    return result

@server.call_tool()
async def call(name, arguments):
    if name == 'mcp_search_job':
        assert arguments == sample['searchArguments']
        data = sample['search']
    else:
        data = sample['details'][arguments['url']]
    return [TextContent(type='text', text=json.dumps(data, ensure_ascii=False))]

async def main():
    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())

asyncio.run(main())
"""
        fixture_path = ROOT / "examples/招聘离线样本.json"
        params = StdioServerParameters(command=sys.executable, args=["-c", server, str(fixture_path)])
        with patch("discovery.mcp_jobs.registered_server", return_value=params):
            result = self.run_task(connection=connect)
        self.assertEqual(result["analysis"]["uniqueJobs"], 3)
        self.assertEqual(result["analysis"]["jdAvailable"], 1)
        raw_search = self.db.execute("SELECT search_json FROM discovery_run").fetchone()[0]
        self.assertEqual(json.loads(raw_search)["content"][0]["type"], "text")

    def test_empty_without_source_evidence_is_unknown(self):
        self.fixture["search"] = {"jobs": []}
        result = self.run_task(fixture=self.fixture)
        self.assertEqual(result["status"], "unknown")
        self.assertTrue(all(source["status"] == "unknown" for source in result["sources"]))

    def test_explicit_no_match_and_failed_are_distinct(self):
        metadata = self.fixture["search"]["metadata"]
        self.fixture["search"]["jobs"] = []
        for source in metadata["sources"]:
            source.update(status="empty", count=0)
        self.assertEqual(self.run_task(fixture=self.fixture)["status"], "no_match")
        metadata["sources"][0]["status"] = "timeout"
        result = self.run_task(fixture=self.fixture)
        self.assertEqual(result["sources"][0]["status"], "failed")
        self.assertEqual(result["sources"][1]["status"], "no_match")

    def test_live_guard_latches_source_and_stops_aggregate(self):
        self.fixture["search"]["metadata"]["sources"][0]["status"] = "login_required"
        self.fixture["search"]["jobs"] = [
            j for j in self.fixture["search"]["jobs"] if j["source"] != "zhipin"
        ]
        fake = FakeMcp(self.fixture)
        result = self.run_task(connection=fake.connect)
        self.assertEqual(result["sources"][0]["status"], "failed")
        self.assertEqual(rate_guard.blocked_sources(self.db), {"zhipin": "login_required"})
        self.task["request"]["keyword"] = "Python"
        denied = self.run_task(connection=fake.connect)
        self.assertEqual(denied["status"], "failed")
        self.assertEqual([name for name, _ in fake.calls], ["mcp_search_job", "mcp_job_detail"])
        attempts = self.db.execute("SELECT kind, outcome FROM tool_call ORDER BY id").fetchall()
        self.assertEqual([tuple(row) for row in attempts], [("search", "returned"), ("detail", "returned")])

    def test_detail_limit_signal_stops_remaining_source_calls(self):
        fake = FakeMcp(self.fixture)
        first_url = next(iter(self.fixture["details"]))
        self.fixture["details"][first_url] = {"metadata": {"status": "access_restricted"}}
        result = self.run_task(connection=fake.connect)
        self.assertEqual(result["details"][0]["status"], "failed")
        self.assertEqual(rate_guard.blocked_sources(self.db), {"liepin": "access_restricted"})
        self.assertEqual(len(fake.calls), 2)

    def test_requested_detail_batch_is_paced_without_retries(self):
        self.task["request"]["detailLimit"] = 2
        zhipin = self.fixture["search"]["jobs"][0]
        self.fixture["details"][zhipin["jobDetail"]] = {
            "jobDetail": {"title": zhipin["title"], "jobDescription": "示例 JD"}
        }
        fake = FakeMcp(self.fixture)
        clock = [5000]
        pauses = []

        async def pause(seconds):
            pauses.append(seconds)
            clock[0] += seconds

        with patch("time.time", side_effect=lambda: clock[0]), patch("discovery.workflow.asyncio.sleep", pause):
            result = self.run_task(connection=fake.connect)
        self.assertEqual([item["status"] for item in result["details"]], ["success", "success"])
        self.assertEqual(pauses, [15])
        self.assertEqual([name for name, _ in fake.calls].count("mcp_job_detail"), 2)

    def test_source_terminal_codes_and_verification_are_recognized(self):
        from discovery.jobs import stop_reason
        for state in (403, "HTTP 429", "安全验证", "登录失效", "access_restricted"):
            with self.subTest(state=state):
                self.assertIsNotNone(stop_reason(state))
        self.assertIsNone(stop_reason("no_match"))

    def test_live_result_reuse_does_not_call_mcp_again(self):
        fake = FakeMcp(self.fixture)
        original = self.run_task(connection=fake.connect)
        new_task = copy.deepcopy(self.task)
        new_task["taskId"] = "second-request"
        new_task["request"]["keyword"] = " java "
        new_task["request"]["city"] = "上海市"
        self.task = new_task
        reused = self.run_task(connection=fake.connect)
        self.assertEqual(reused["mode"], "reuse")
        self.assertEqual(reused["reusedFrom"], original["runId"])
        self.assertEqual(reused["taskId"], "second-request")
        self.assertEqual(len(fake.calls), 2)
        self.db.execute(
            "UPDATE discovery_run SET completed_at = ? WHERE id = ?",
            (time.time() - 86401, original["runId"]),
        )
        self.db.commit()
        stale = self.run_task(connection=fake.connect)
        self.assertEqual(stale["mode"], "live")
        self.assertIn("60 秒", stale["sources"][0]["reason"])
        self.assertEqual(len(fake.calls), 2)

    def test_search_uses_minimum_interval_without_hourly_cap(self):
        run_id = str(uuid4())
        store.begin_run(self.db, run_id, self.task, "key", "live")
        for started_at in (5000, 5060, 5120, 5180):
            rate_guard.reserve(self.db, run_id, "search", now=started_at)
        with self.assertRaisesRegex(rate_guard.GuardDenied, "60 秒"):
            rate_guard.reserve(self.db, run_id, "search", now=5239)
        rate_guard.reserve(self.db, run_id, "search", now=5240)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM tool_call").fetchone()[0], 5)

    def test_detail_enforces_minimum_interval_and_rolling_hour_cap(self):
        run_id = str(uuid4())
        store.begin_run(self.db, run_id, self.task, "key", "live")
        rate_guard.reserve(self.db, run_id, "detail", now=5000)
        with self.assertRaisesRegex(rate_guard.GuardDenied, "15 秒"):
            rate_guard.reserve(self.db, run_id, "detail", now=5014)
        for n in range(1, 10):
            rate_guard.reserve(self.db, run_id, "detail", now=5000 + 15 * n)
        with self.assertRaisesRegex(rate_guard.GuardDenied, "一小时"):
            rate_guard.reserve(self.db, run_id, "detail", now=8599)
        rate_guard.reserve(self.db, run_id, "detail", now=8600)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM tool_call").fetchone()[0], 11)

    def test_live_lock_rejects_another_process(self):
        command = """import sys
from pathlib import Path
from unittest.mock import patch
from discovery.rate_guard import live_lock, GuardDenied
try:
    with live_lock(Path(sys.argv[1])):
        pass
except GuardDenied:
    sys.exit(23)
"""
        with rate_guard.live_lock(self.path):
            result = subprocess.run([sys.executable, "-c", command, str(self.path)], timeout=10)
            self.assertEqual(result.returncode, 23)
        result = subprocess.run([sys.executable, "-c", command, str(self.path)], timeout=10)
        self.assertEqual(result.returncode, 0)

    def test_task_contract_does_not_allow_second_page(self):
        self.task["request"]["page"] = 2
        with self.assertRaises(ValidationError):
            self.run_task(fixture=self.fixture)

    def prepare_public_sample(self):
        page = "https://www.zhipin.com/zhaopin/c5de35e6fd00e40a0HV82tW0/"
        self.task["request"] = {"city": "北京", "publicPages": [page], "detailLimit": 0}
        cards = self.fixture["search"]["jobs"][:2]
        for card, address in zip(cards, ("北京·海淀区", "深圳·南山区")):
            card.pop("cityName", None)
            card["address"] = address
        self.fixture["search"] = {
            "jobs": cards, "metadata": {"sources": [
                {"source": "zhipin", "coverage": "public_page", "status": "ok", "count": 2,
                 "scanned": 27, "publicPageUrl": page},
            ]},
        }
        return page, FakeMcp(self.fixture)

    def test_public_pages_are_scoped_and_use_locally_verified_address(self):
        page, fake = self.prepare_public_sample()
        rate_guard.set_source_state(self.db, "liepin", True, "access_restricted")
        result = self.run_task(connection=fake.connect)
        self.assertEqual(fake.calls, [("mcp_search_job", {
            "keyword": "", "publicPages": [page], "page": 1, "maxPages": 1,
        })])
        self.assertEqual([item["source"] for item in result["sources"]], ["zhipin"])
        summary = result["sources"][0]
        self.assertEqual((summary["received"], summary["accepted"], summary["rejected"], summary["scanned"]), (2, 1, 1, 27))
        self.assertTrue(summary["snapshotUsable"])
        self.assertEqual(result["records"][0]["fieldSources"]["city"]["field"], "address")
        for bad in (page + "?page=2", page.replace("www.zhipin.com", "offsite.example")):
            self.task["request"]["publicPages"] = [bad]
            with self.assertRaisesRegex(ValueError, "公开列表地址"):
                self.run_task(connection=fake.connect)
        self.assertEqual(len(fake.calls), 1)

    def test_city_rejection_distinguishes_district_only_address(self):
        _, fake = self.prepare_public_sample()
        card = self.fixture["search"]["jobs"][0]
        addresses = ("杭州-西湖区", "西湖区", "余杭区", "南昌-西湖区", "")
        self.fixture["search"]["jobs"] = [
            dict(card, address=address, jobDetail=f"https://www.zhipin.com/job_detail/location-{index}.html")
            for index, address in enumerate(addresses)
        ]
        self.fixture["search"]["metadata"]["sources"][0]["count"] = len(addresses)
        self.task["request"]["city"] = "杭州"
        result = self.run_task(connection=fake.connect)
        self.assertEqual([item["rawLocation"] for item in result["records"]], ["杭州-西湖区"])
        observed = self.db.execute("SELECT disposition FROM job_observation ORDER BY id")
        self.assertEqual([row[0] for row in observed],
                         ["accepted", "unverified_city", "unverified_city", "other_city", "missing_city"])
        self.assertIn("区县级地点缺少城市证据 2 条", result["sources"][0]["reason"])

    def test_report_flags_same_employer_and_title_without_merging_postings(self):
        _, fake = self.prepare_public_sample()
        card = self.fixture["search"]["jobs"][0]
        second = dict(card, title="Ｊａｖａ 开发工程师（演示）", jobDetail="https://www.zhipin.com/job_detail/second.html")
        anonymous = [dict(card, company="某知名公司", jobDetail=f"https://www.zhipin.com/job_detail/masked-{n}.html")
                     for n in (1, 2)]
        self.fixture["search"]["jobs"] = [card, second, card, *anonymous]
        self.fixture["search"]["metadata"]["sources"][0]["count"] = 5

        result = self.run_task(connection=fake.connect)

        self.assertEqual(result["analysis"]["uniqueJobs"], 4)
        self.assertEqual(result["sources"][0]["duplicates"], 1)
        self.assertEqual(result["analysis"]["duplicateCandidates"], [{
            "city": "北京", "company": card["company"], "title": card["title"], "postings": [
                {"source": "zhipin", "url": card["jobDetail"]},
                {"source": "zhipin", "url": second["jobDetail"]},
            ],
        }])
        self.assertIn("## 重复刊登候选", markdown(result))

    def test_job_filters_save_verified_matches_and_excluded_raw_cards(self):
        page, fake = self.prepare_public_sample()
        card = self.fixture["search"]["jobs"][0]
        cards = [
            dict(card, salary="8千-1.2万/月", jobExperience="1年以内", jobDegree="统招本科"),
            dict(card, salary="10-12K·15薪", jobExperience="经验不限", jobDegree="学历不限"),
            dict(card, salary="10-12K", jobExperience="2-3年", jobDegree="硕士"),
            dict(card, salary="10-12K", jobExperience="经验不限", jobDegree=""),
            dict(card, salary="100元/时", jobExperience="经验不限", jobDegree="本科"),
        ]
        for index, item in enumerate(cards):
            item["jobDetail"] = f"https://www.zhipin.com/job_detail/filter-{index}.html"
        self.fixture["search"]["jobs"] = cards
        self.fixture["search"]["metadata"]["sources"][0]["count"] = len(cards)
        self.task["request"]["filters"] = {
            "monthlySalaryK": {"min": 11}, "maxRequiredEducation": "本科", "experienceYears": 0.5,
        }

        result = self.run_task(connection=fake.connect)

        self.assertEqual(fake.calls, [("mcp_search_job", {
            "keyword": "", "publicPages": [page], "page": 1, "maxPages": 1,
        })])
        self.assertEqual([job["salary"] for job in result["records"]], ["8千-1.2万/月", "10-12K·15薪"])
        source = result["sources"][0]
        self.assertEqual((source["rejected"], source["filterMismatch"], source["filterUnverified"]), (3, 1, 2))
        self.assertFalse(source["snapshotUsable"])
        excluded = list(self.db.execute(
            "SELECT job_id, raw_json, disposition FROM job_observation WHERE normalized_json IS NULL ORDER BY id",
        ))
        self.assertEqual([row["disposition"] for row in excluded],
                         ["filter_mismatch", "filter_unverified", "filter_unverified"])
        self.assertTrue(all(row["job_id"] is None for row in excluded))
        self.assertEqual(json.loads(excluded[-1]["raw_json"])["salary"], "100元/时")

    def test_title_filters_match_bilingual_phrases_and_reuse_normalized_scope(self):
        page, fake = self.prepare_public_sample()
        card = self.fixture["search"]["jobs"][0]
        titles = ("Ｊａｖａ开发", "Senior Product　Manager", "JavaScript开发", "Project Manager（云）")
        self.fixture["search"]["jobs"] = [
            dict(card, title=title, jobDetail=f"https://www.zhipin.com/job_detail/title-{index}.html")
            for index, title in enumerate(titles)
        ]
        self.fixture["search"]["metadata"]["sources"][0]["count"] = len(titles)
        filters = {"titleAny": [" Java ", "Ｐｒｏｄｕｃｔ Manager"], "monthlySalaryK": {"min": 18}}
        self.task["request"]["filters"] = filters
        result = self.run_task(connection=fake.connect)
        self.assertEqual([item["title"] for item in result["records"]], list(titles[:2]))
        self.assertEqual(result["sources"][0]["filterMismatch"], 2)
        self.assertEqual(result["sources"][0]["filterUnverified"], 0)

        filters["titleAny"] = ["product   manager", "JAVA", "java"]
        reused = self.run_task(connection=fake.connect)
        self.assertEqual(reused["reusedFrom"], result["runId"])
        self.assertEqual(fake.calls, [("mcp_search_job", {
            "keyword": "", "publicPages": [page], "page": 1, "maxPages": 1,
        })])

    def test_job_filters_isolate_reuse_and_snapshot_scope(self):
        _, fake = self.prepare_public_sample()
        self.fixture["search"]["jobs"][1]["address"] = "北京·海淀区"
        with patch("time.time", return_value=5000):
            baseline = self.run_task(connection=fake.connect)
        self.task["request"]["filters"] = {"monthlySalaryK": {"min": 100}}
        with patch("time.time", return_value=5060):
            filtered = self.run_task(connection=fake.connect)
            reused = self.run_task(connection=fake.connect)
        self.assertEqual(len(fake.calls), 2)
        self.assertEqual(filtered["records"], [])
        self.assertEqual(filtered["sources"][0]["filterMismatch"], 2)
        self.assertTrue(filtered["sources"][0]["snapshotUsable"])
        self.assertEqual(reused["reusedFrom"], filtered["runId"])
        with self.assertRaisesRegex(ValueError, "共享一个采样范围"):
            compare_live(self.db, baseline["runId"], filtered["runId"])
        with self.assertRaisesRegex(ValueError, "采样范围相同"):
            summarize_live(self.db, [baseline["runId"], filtered["runId"]])

        self.fixture["search"]["jobs"][0]["salary"] = "100-120K"
        with patch("time.time", return_value=5120):
            later = self.run_task(connection=fake.connect, refresh=True)
        comparison = compare_live(self.db, filtered["runId"], later["runId"])["sources"][0]
        self.assertTrue(comparison["comparable"])
        self.assertEqual(comparison["counts"], {"previously_seen": 1})

    def test_job_filters_reject_reversed_salary_and_nonfinite_experience(self):
        for filters in ({"monthlySalaryK": {"min": 25, "max": 12}}, {"experienceYears": float("nan")}):
            self.task["request"]["filters"] = filters
            with self.subTest(filters=filters), self.assertRaises(ValueError):
                self.run_task(fixture=self.fixture)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM discovery_run").fetchone()[0], 0)

    def test_series_skips_cached_round_and_profiles_each_unique_job_once(self):
        _, fake = self.prepare_public_sample()
        search = self.fixture["search"]
        upstream = search["metadata"]["sources"][0]
        first_job = dict(search["jobs"][0], salary="20-30K", skills=["Java", "Java", " SQL "])
        one_time_job = dict(first_job, jobDetail="https://www.zhipin.com/job_detail/once.html", salary="面议", skills=[])
        cached_job = dict(first_job, jobDetail="https://www.zhipin.com/job_detail/cached.html", salary="90-100K")
        new_job = dict(first_job, jobDetail="https://www.zhipin.com/job_detail/new.html", salary="100元/时",
                       skills=["Python"])
        updated_job = dict(first_job, salary="30-40K", skills=["Java"])
        rounds = [([first_job, one_time_job], False), ([cached_job], True),
                  ([updated_job, new_job], False), ([new_job], False)]
        ids = []
        for index, (cards, cached) in enumerate(rounds):
            search["jobs"] = cards
            upstream.update(count=len(cards), cached=cached)
            with patch("time.time", return_value=5000 + 60 * index):
                ids.append(self.run_task(connection=fake.connect, refresh=True)["runId"])

        summary = summarize_live(self.db, ids)
        self.assertEqual(summary["searchCalls"], 4)
        source = summary["sources"][0]
        self.assertEqual((source["usableRuns"], source["repeatObservations"]), (3, 2))
        self.assertEqual(source["baselineRunId"], ids[0])
        initial, excluded, later, last = source["rounds"]
        self.assertEqual(initial["profile"]["skillTagCounts"], {"Java": 1, "SQL": 1})
        self.assertEqual((initial["firstInSeries"], initial["firstRecorded"]), (2, 2))
        follow_up = initial["firstRecordedFollowUp"]
        self.assertEqual(follow_up["nextUsableRunId"], ids[2])
        self.assertEqual(follow_up["counts"], {"reobserved": 1, "not_observed": 1, "pending": 0})
        confirmed, missing = follow_up["jobs"]
        self.assertEqual(confirmed["state"], "reobserved")
        self.assertNotEqual(confirmed["firstObservationId"], confirmed["nextObservationId"])
        self.assertEqual(missing["state"], "not_observed")
        self.assertNotIn("nextObservationId", missing)
        self.assertFalse(excluded["usable"])
        self.assertNotIn("profile", excluded)
        self.assertEqual(later["comparison"]["previousRunId"], ids[0])
        self.assertEqual(later["comparison"]["counts"], {"changed": 1, "first_seen": 1, "not_observed": 1})
        self.assertEqual(later["comparison"]["changedFieldCounts"], {"salary": 1})
        self.assertEqual(later["firstRecordedFollowUp"]["counts"]["reobserved"], 1)
        self.assertEqual(last["comparison"]["counts"], {"not_observed": 1, "still_observed": 1})
        profile = source["profile"]
        self.assertEqual(profile["uniqueJobs"], 3)
        self.assertEqual(profile["monthlySalaryK"], {"sampleCount": 1, "medianLower": "30", "medianUpper": "40"})
        self.assertEqual(profile["skillTagCounts"], {"Java": 1, "Python": 1})
        truncated = summarize_live(self.db, ids[:3])["sources"][0]["rounds"][-1]["firstRecordedFollowUp"]
        self.assertEqual(truncated["counts"], {"reobserved": 0, "not_observed": 0, "pending": 1})
        self.assertIsNone(truncated["nextUsableRunId"])
        with self.assertRaisesRegex(ValueError, "完成时间顺序"):
            summarize_live(self.db, [ids[2], ids[0]])

    def test_coverage_counts_shared_call_once_and_separates_cached_sample(self):
        self.task["request"]["detailLimit"] = 0
        fake = FakeMcp(self.fixture)
        with patch("time.time", return_value=5000):
            aggregate = self.run_task(connection=fake.connect)

        _, fake = self.prepare_public_sample()
        self.task["request"]["city"] = "上海"
        search = self.fixture["search"]
        card = dict(search["jobs"][0], address="上海-浦东区")
        second = dict(card, jobDetail="https://www.zhipin.com/job_detail/coverage-second.html")
        search["jobs"] = [card, second]
        with patch("time.time", return_value=5060):
            page = self.run_task(connection=fake.connect)
        search["metadata"]["sources"][0].update(cached=True, count=1)
        search["jobs"] = [dict(second, jobDetail="https://www.zhipin.com/job_detail/coverage-cached.html")]
        with patch("time.time", return_value=5120):
            cached = self.run_task(connection=fake.connect, refresh=True)

        ids = [aggregate["runId"], page["runId"], cached["runId"]]
        result = summarize_coverage(self.db, [*ids, page["runId"]])
        self.assertEqual(result, summarize_coverage(self.db))
        self.assertEqual((result["runCount"], result["searchCalls"], result["detailCalls"]), (3, 3, 0))
        self.assertEqual((result["uniqueJobs"], result["jobsInMultipleScopes"], result["repeatObservations"]), (4, 1, 1))
        public_scope = next(scope for scope in result["scopes"] if scope["coverage"] == "public_page")
        self.assertEqual((public_scope["runCount"], public_scope["usableRuns"]), (2, 1))
        self.assertEqual((public_scope["scannedLinks"], public_scope["linksNotReturned"]), (27, 25))
        self.assertFalse(public_scope["rounds"][1]["usable"])
        aggregate_scope = next(scope for scope in result["scopes"] if scope["coverage"] == "search_api")
        self.assertIsNone(aggregate_scope["scannedLinks"])

    def test_fresh_snapshot_compares_observations_and_leaves_source_date_unverified(self):
        _, fake = self.prepare_public_sample()
        with patch("time.time", return_value=5000):
            baseline = self.run_task(connection=fake.connect)
            reuse = self.run_task(connection=fake.connect)
            with self.assertRaisesRegex(ValueError, "复用"):
                compare_live(self.db, baseline["runId"], reuse["runId"])
            denied = self.run_task(connection=fake.connect, refresh=True)
            self.assertIn("60 秒", denied["sources"][0]["reason"])
        with patch("time.time", return_value=5061):
            jobs = self.fixture["search"]["jobs"]
            jobs[0]["salary"] = "12-16K"
            jobs[0]["publishedAt"] = "2026-12-01"
            jobs[1]["address"] = "北京－海淀区"
            # 第二张卡需要独立身份，样本原来的前两张使用同一链接。
            jobs[1]["jobDetail"] = "https://www.zhipin.com/job_detail/new-position.html"
            live = self.run_task(connection=fake.connect, refresh=True)
            report = compare_live(self.db, baseline["runId"], live["runId"])
        source = report["sources"][0]
        self.assertEqual(source["counts"], {"changed": 1, "first_seen": 1})
        changed, first_seen = source["observations"]
        self.assertEqual(changed["changedFields"], ["salary"])
        self.assertEqual(changed["later"]["sourceDateHints"], {"publishedAt": "2026-12-01"})
        self.assertIsNone(changed["later"]["publishedAt"])
        self.assertEqual(first_seen["firstSeenAt"], first_seen["later"]["observedAt"])

        with patch("time.time", return_value=5122):
            self.fixture["search"]["metadata"]["sources"][0]["cached"] = True
            stale = self.run_task(connection=fake.connect, refresh=True)
        self.assertFalse(compare_live(self.db, live["runId"], stale["runId"])["sources"][0]["comparable"])

    def test_compare_cli_finds_a_rejected_listing_before_the_liepin_page_date(self):
        page = "https://www.liepin.com/city-sh/zpchanpinjingli/"
        url = "https://www.liepin.com/job/1986619395.shtml"
        title = "AI 产品经理"
        self.task["request"] = {"city": "上海", "publicPages": [page], "detailLimit": 0}
        first = {"source": "liepin", "title": "产品经理", "address": "上海-徐汇区",
                 "jobDetail": "https://www.liepin.com/job/1986619396.shtml"}
        target = {"source": "liepin", "title": title, "address": "杨浦区", "jobDetail": url}
        self.fixture["search"] = {"jobs": [first, target], "metadata": {"sources": [
            {"source": "liepin", "coverage": "public_page", "publicPageUrl": page, "status": "ok", "count": 2},
        ]}}
        fake = FakeMcp(self.fixture)
        with patch("time.time", return_value=5000):
            baseline = self.run_task(connection=fake.connect)
        target["address"] = "上海-杨浦区"
        with patch("time.time", return_value=5061):
            later = self.run_task(connection=fake.connect, refresh=True)

        raw_date = "1970-01-01T01:24:00+00:00"
        posting = {"@type": "JobPosting", "url": url, "title": title, "datePosted": raw_date}
        detail = Path(self.directory) / "liepin.html"
        html = ('<script type="application/ld+json">' + json.dumps(posting) + '</script>'
                '<span class="update-time">今日更新</span>'
                '<section class="time-factor-wrap">更新时间：1970-01-01</section>')
        detail.write_text(html, encoding="utf-8")
        command = [sys.executable, "-X", "utf8", "-m", "discovery", "--db", str(self.path), "compare",
                   baseline["runId"], later["runId"], "--liepin-detail", url, "1970-01-01T01:30:00+00:00", str(detail)]
        result = subprocess.run(command, capture_output=True, encoding="utf-8", check=True, timeout=10)
        source = json.loads(result.stdout)["sources"][0]
        self.assertEqual(source["counts"], {"still_observed": 1, "first_seen": 1})
        job = next(item for item in source["observations"] if item["url"] == url)
        proof = job["liepinDetailDateEvidence"]
        self.assertEqual(proof["fields"], {
            "JobPosting.datePosted": raw_date, "headerUpdateLabel": "今日更新", "footerUpdateLabel": "更新时间：1970-01-01",
        })
        self.assertEqual(proof["publicationStatus"], "observed_before_page_date")
        self.assertEqual(proof["priorSearchObservation"]["disposition"], "unverified_city")
        self.assertEqual(proof["priorSearchObservation"]["runId"], baseline["runId"])
        self.assertIsNone(job["later"]["publishedAt"])
        self.assertIsNone(job["later"]["updatedAt"])

        detail.write_text(html.replace(url, first["jobDetail"]), encoding="utf-8")
        mismatched = subprocess.run(command, capture_output=True, encoding="utf-8", timeout=10)
        self.assertEqual(mismatched.returncode, 2)
        self.assertIn("一致的 JobPosting", mismatched.stderr)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM tool_call").fetchone()[0], 2)

    def test_public_task_cannot_also_add_keyword_or_select_same_source_twice(self):
        page, fake = self.prepare_public_sample()
        self.task["request"]["keyword"] = "前端"
        with self.assertRaises(ValidationError):
            self.run_task(connection=fake.connect)
        self.task["request"].pop("keyword")
        self.task["request"]["publicPages"].append(page.replace("www.", "m."))
        with self.assertRaisesRegex(ValueError, "只取一个"):
            self.run_task(connection=fake.connect)
        self.assertEqual(fake.calls, [])

    def test_snapshot_can_compare_one_source_when_other_page_is_removed(self):
        page, fake = self.prepare_public_sample()
        self.task["request"]["publicPages"].append("https://www.liepin.com/city-bj/zpqhdkfgcs/")
        with patch("time.time", return_value=5000):
            baseline = self.run_task(connection=fake.connect)
        self.task["request"]["publicPages"] = [page]
        rate_guard.set_source_state(self.db, "liepin", True, "access_restricted")
        with patch("time.time", return_value=5061):
            later = self.run_task(connection=fake.connect, refresh=True)
        result = compare_live(self.db, baseline["runId"], later["runId"])
        self.assertEqual(len(result["sources"]), 1)
        self.assertEqual(result["sources"][0]["counts"], {"still_observed": 1})

    def test_stored_native_page_scope_remains_readable_with_current_request_rules(self):
        native_page = "https://www.liepin.com/city-hz/zpapicpjlc8a6/pn1/"
        registry = job_sources()
        registry["server"] = "experimental-native-page"
        registry["sources"] = [source for source in registry["sources"] if source["id"] == "liepin"]
        key = encode({"keyword": "", "city": "杭州", "page": 1, "maxPages": 1,
                      "publicPages": [native_page], "registry": registry})

        with self.assertRaises(ValueError):
            public_pages_by_source([native_page])
        scope = source_scopes(key)["liepin"]
        self.assertEqual(scope["publicPage"], native_page)
        self.assertEqual(scope["registry"]["server"], "experimental-native-page")
        mobile_page = native_page.replace("www.liepin.com", "m.liepin.com")
        self.assertEqual(source_scopes(key.replace(native_page, mobile_page))["liepin"]["publicPage"], mobile_page)

    def test_liepin_candidate_uses_shared_guard_and_records_explicit_page_limit(self):
        page = "https://www.liepin.com/city-hz/zpapicpjlc8a6/pn1/"
        card = next(row for row in self.fixture["search"]["jobs"] if row["source"] == "liepin")
        self.task["request"] = {"city": "杭州", "publicPages": [page], "detailLimit": 0}
        self.fixture["search"] = {"jobs": [dict(card, address="杭州-西湖区")], "metadata": {"sources": [
            {"source": "liepin", "coverage": "public_page", "publicPageUrl": page, "status": "ok", "count": 1},
        ]}}
        fake = FakeMcp(self.fixture)
        registry = {**job_sources(), "candidateSha256": "example"}
        rate_guard.set_source_state(self.db, "zhipin", True, "access_restricted")
        with patch("discovery.workflow.prepare_liepin_candidate", return_value=(registry, fake.connect)):
            result = self.run_task(liepin_candidate=Path("dist/mcp.js"))
            rate_guard.set_source_state(self.db, "liepin", True, "access_restricted")
            blocked = self.run_task(liepin_candidate=Path("dist/mcp.js"), refresh=True)

        self.assertEqual(fake.calls, [("mcp_search_job", {
            "keyword": "", "publicPages": [page], "page": 1, "maxPages": 1, "publicPageLimit": 50,
        })])
        self.assertEqual(blocked["status"], "failed")
        key = self.db.execute("SELECT search_key FROM discovery_run WHERE id = ?", (result["runId"],)).fetchone()[0]
        self.assertEqual(source_scopes(key)["liepin"]["registry"]["candidateSha256"], "example")

    def test_snapshot_requires_returned_public_page_to_match_request(self):
        _, fake = self.prepare_public_sample()
        source = self.fixture["search"]["metadata"]["sources"][0]
        source["publicPageUrl"] = "https://www.zhipin.com/zhaopin/other-topic/"
        with patch("time.time", return_value=5000):
            earlier = self.run_task(connection=fake.connect)
        with patch("time.time", return_value=5061):
            later = self.run_task(connection=fake.connect, refresh=True)
        results = compare_live(self.db, earlier["runId"], later["runId"])["sources"][0]
        self.assertFalse(results["comparable"])
        self.assertEqual(results["observations"], [])

    def test_snapshot_flags_location_detail_only_changes_without_dropping_evidence(self):
        _, fake = self.prepare_public_sample()
        card = self.fixture["search"]["jobs"][0]
        with patch("time.time", return_value=5000):
            baseline = self.run_task(connection=fake.connect)
        card["address"] = "北京市"
        with patch("time.time", return_value=5061):
            city_only = self.run_task(connection=fake.connect, refresh=True)
        source = compare_live(self.db, baseline["runId"], city_only["runId"])["sources"][0]
        self.assertEqual(source["counts"], {"changed": 1})
        self.assertEqual(source["locationDetailOnlyCount"], 1)
        self.assertTrue(source["observations"][0]["locationDetailOnly"])
        self.assertEqual(source["observations"][0]["changedFields"], ["rawLocation"])

        card["address"] = "北京·朝阳区"
        with patch("time.time", return_value=5122):
            different_district = self.run_task(connection=fake.connect, refresh=True)
        source = compare_live(self.db, baseline["runId"], different_district["runId"])["sources"][0]
        self.assertEqual(source["locationDetailOnlyCount"], 0)
        self.assertEqual(source["observations"][0]["changedFields"], ["rawLocation"])

    def test_snapshot_reports_refresh_hint_separately_from_content_update(self):
        _, fake = self.prepare_public_sample()
        job = self.fixture["search"]["jobs"][0]
        job["refreshTime"] = "20261201143000"
        with patch("time.time", return_value=5000):
            baseline = self.run_task(connection=fake.connect)
        job["refreshTime"] = "20261201144100"
        job["publishTime"] = "2026-12-01 14:00:00"
        with patch("time.time", return_value=5061):
            later = self.run_task(connection=fake.connect, refresh=True)
        source = compare_live(self.db, baseline["runId"], later["runId"])["sources"][0]
        self.assertEqual(source["counts"], {"still_observed": 1})
        self.assertEqual(source["dateHintChangeCounts"], {"refreshTime": 1})
        job = source["observations"][0]
        self.assertEqual(job["changedFields"], [])
        self.assertEqual(job["changedDateHints"], ["refreshTime"])
        self.assertIsNone(job["later"]["publishedAt"])
        self.assertIsNone(job["later"]["updatedAt"])

    def test_position_returning_after_missing_snapshot_keeps_first_seen(self):
        _, fake = self.prepare_public_sample()
        card = self.fixture["search"]["jobs"][0]
        original_url = card["jobDetail"]
        with patch("time.time", return_value=5000):
            first = self.run_task(connection=fake.connect)
        card["jobDetail"] = "https://www.zhipin.com/job_detail/different-position.html"
        with patch("time.time", return_value=5061):
            middle = self.run_task(connection=fake.connect, refresh=True)
        card["jobDetail"] = original_url
        with patch("time.time", return_value=5122):
            last = self.run_task(connection=fake.connect, refresh=True)

        source = compare_live(self.db, middle["runId"], last["runId"])["sources"][0]
        self.assertEqual(source["counts"], {"previously_seen": 1, "not_observed": 1})
        observed_again = next(job for job in source["observations"] if job["state"] == "previously_seen")
        first_observation = compare_live(self.db, first["runId"], last["runId"])["sources"][0]["observations"][0]
        self.assertEqual(observed_again["firstSeenAt"], first_observation["earlier"]["observedAt"])

    def test_task_contract_does_not_allow_other_domain(self):
        self.task["domain"] = "other"
        with self.assertRaises(ValidationError):
            self.run_task(fixture=self.fixture)
