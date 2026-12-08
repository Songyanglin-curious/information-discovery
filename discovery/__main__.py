import argparse
import asyncio
import json
import sys
from pathlib import Path
from xml.etree.ElementTree import ParseError

from jsonschema import ValidationError

from . import baidu, beisen, greenhouse, hotjob, moka, tencent
from .batch import compare_batches, run_batch, source_options
from .coverage import summarize_coverage
from .lead_batch import verify_candidates
from .lead_verification import verify_lead
from .model import ROOT, job_sources, read_json
from .rate_guard import GuardDenied, live_lock, set_source_state
from .mcp_jobs import connect
from .report import markdown, search_markdown
from .rss_leads import read_leads
from .search_saved import search_saved
from .series import summarize_live
from .snapshots import compare_live
from .source_leads import from_jobradar
from .store import get_result, observations, open_store
from .workflow import execute


def arguments():
    parser = argparse.ArgumentParser(description="信息发现本地执行入口")
    parser.add_argument("--db", type=Path, default=ROOT / "data/discovery.sqlite3")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="按任务文件发起一次受控发现")
    run.add_argument("task", type=Path)
    provider = run.add_mutually_exclusive_group()
    provider.add_argument("--liepin-candidate", type=Path, help="显式指定猎聘公开页候选的 dist/mcp.js")
    provider.add_argument("--tencent", action="store_true", help="使用腾讯招聘官方网站列表")
    provider.add_argument("--baidu", action="store_true", help="使用百度社招官方网站关键词首屏")
    provider.add_argument("--dreame", action="store_true", help="使用追觅招聘官方社招列表")
    provider.add_argument("--beisen", choices=beisen.EMPLOYERS, help="使用指定雇主的北森社招列表")
    provider.add_argument("--greenhouse", choices=greenhouse.BOARDS, help="使用指定雇主的 Greenhouse 招聘板")
    provider.add_argument("--moka", choices=moka.BOARDS, help="使用指定雇主的 Moka 公开招聘列表")
    run.add_argument("--source-page", type=int, help="北森或 Moka 原站页码，从 1 开始")
    run_mode = run.add_mutually_exclusive_group()
    run_mode.add_argument("--replay", type=Path, help="从离线样本导入，零外部请求")
    run_mode.add_argument("--refresh", action="store_true", help="获取同范围实时复测，继续遵守限频和来源暂停")
    run_mode.add_argument("--feishu-snapshot", type=Path, help="导入已保存的商汤公开职位卡片")
    batch = commands.add_parser("run-batch", help="按一个任务顺序查询多个来源")
    batch.add_argument("task", type=Path)
    batch.add_argument("--source", action="append", nargs=2, required=True, metavar=("来源", "关键词"),
                       help=f"可重复指定。支持：{'、'.join(source_options())}")
    batch.add_argument("--refresh", action="store_true", help="逐一采集新的来源快照")
    batch_compare = commands.add_parser("compare-batch", help="对照同城市的两批多来源观测")
    batch_compare.add_argument("before", type=Path)
    batch_compare.add_argument("after", type=Path)
    compare = commands.add_parser("compare", help="比较同一范围的两次实时观测")
    compare.add_argument("earlier_run_id")
    compare.add_argument("later_run_id")
    compare.add_argument("--liepin-detail", action="append", nargs=3, default=[],
                         metavar=("URL", "采集时间", "HTML"), help="核对已保存的猎聘详情，可重复指定")
    series = commands.add_parser("series", help="汇总同一范围的多轮实时观测")
    series.add_argument("run_ids", nargs="+", metavar="run_id")
    coverage = commands.add_parser("coverage", help="汇总多个城市、专题和来源的采样覆盖及调用成本")
    coverage.add_argument("run_ids", nargs="*", metavar="run_id", help="省略时纳入所有已完成的实时执行")
    saved = commands.add_parser("search-saved", help="按城市和正文线索检索已保存的响应和浏览器卡片")
    saved.add_argument("run_ids", nargs="*", metavar="run_id")
    saved.add_argument("--browser-run", action="append", default=[], help="加入已保存的浏览器采样执行，可重复指定")
    saved.add_argument("--title-any", action="append", default=[], help="限定标题至少匹配一个短语，可重复指定")
    saved.add_argument("--skill", action="append", nargs=2, default=[], metavar=("能力", "短语"),
                       help="核对已命中岗位的能力证据。同一能力可重复指定不同短语")
    saved.add_argument("--markdown", action="store_true", help="输出带原站链接和样本范围的 Markdown 简报")
    saved.add_argument("--city", required=True)
    saved.add_argument("--latest", action="store_true", help="使用该城市每个采样范围的最近有效实时响应")
    saved.add_argument("--term", action="append", required=True, help="匹配标题、职责或要求，可重复指定")
    leads = commands.add_parser("source-leads", help="从 jobradar 查询 JSON 提取待核实的官网岗位线索")
    leads.add_argument("jobradar_json", type=Path)
    leads.add_argument("--city", required=True)
    leads.add_argument("--events", action="append", type=Path, default=[], help="纳入同一快照的 jobradar diff JSON")
    rss = commands.add_parser("rss-leads", help="从保存的 Ivyea 招聘 RSS 提取和比较索引线索")
    rss.add_argument("feed", type=Path)
    rss.add_argument("--previous", type=Path, help="同一频道的上一份快照")
    rss.add_argument("--city", required=True)
    rss.add_argument("--term", action="append", required=True)
    rss.add_argument("--title-any", action="append", default=[])
    rss.add_argument("--recruit-type", choices=["社招", "校招", "实习"])
    verify = commands.add_parser("verify-lead", help="按已登记的官网详情核对一条职位线索")
    verify.add_argument("url")
    verify.add_argument("--city", required=True)
    verify.add_argument("--title", required=True, help="线索中的职位标题")
    verify_batch = commands.add_parser("verify-leads", help="从 jobradar 查询 JSON 选择已登记职位并回查官网")
    verify_batch.add_argument("jobradar_json", type=Path)
    verify_batch.add_argument("--city", required=True)
    verify_batch.add_argument("--limit", type=int, default=1, help="本批最多发出的详情请求数")
    verify_batch.add_argument("--search-limit", type=int, default=0, help="允许用官网列表核验的查询范围数，默认关闭")
    verify_batch.add_argument("--term", action="append", default=[], help="在官网职责和要求中复核短语，可重复指定")
    report = commands.add_parser("report", help="读取已完成的执行")
    report.add_argument("run_id")
    report.add_argument("--json", action="store_true")
    evidence = commands.add_parser("observations", help="按执行标识查询观测证据")
    evidence.add_argument("run_id")
    evidence.add_argument("--id", type=int)
    evidence.add_argument("--raw", action="store_true")
    commands.add_parser("tools", help="只握手和读取已安装 MCP 的工具 schema")
    reset = commands.add_parser("unblock", help="人工核实后解除本地来源暂停")
    sources = job_sources()["sources"] + tencent.REGISTRY["sources"] + baidu.REGISTRY["sources"]
    sources += [beisen.registry(tenant)["sources"][0] for tenant in beisen.EMPLOYERS]
    sources += [greenhouse.registry(board)["sources"][0] for board in greenhouse.BOARDS]
    sources += [moka.registry(board)["sources"][0] for board in moka.BOARDS]
    sources += [hotjob.registry(source_id)["sources"][0] for source_id in hotjob.PORTALS]
    reset.add_argument("source", choices=[source["id"] for source in sources])
    reset.add_argument("--reason", required=True)
    return parser.parse_args()


async def tool_schemas():
    async with connect(job_sources()) as client:
        return client.schemas


def main():
    args = arguments()
    try:
        if args.command == "tools":
            print(json.dumps(asyncio.run(tool_schemas()), ensure_ascii=False, indent=2))
            return 0
        db_path = args.db.resolve()
        live_command = args.command in {"run-batch", "verify-lead", "verify-leads"} or (
            args.command == "run" and args.replay is None and args.feishu_snapshot is None
        )
        if live_command and db_path != (ROOT / "data/discovery.sqlite3").resolve():
            raise ValueError("实时任务只使用项目默认数据库，以共享频率与暂停记录")
        with open_store(db_path) as db:
            if args.command == "run-batch":
                result = asyncio.run(run_batch(db, db_path, read_json(args.task), args.source, refresh=args.refresh))
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return 0 if any(run["status"] in {"success", "partial", "no_match"} for run in result["runs"]) else 1
            if args.command == "compare-batch":
                result = compare_batches(db, read_json(args.before), read_json(args.after))
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return 0 if result["comparableRoutes"] else 1
            if args.command == "run":
                task = read_json(args.task)
                fixture = read_json(args.replay) if args.replay else None
                result = asyncio.run(execute(db, db_path, task, fixture, refresh=args.refresh,
                                             liepin_candidate=args.liepin_candidate, tencent_careers=args.tencent,
                                             dreame_careers=args.dreame, greenhouse_board=args.greenhouse,
                                             source_page=args.source_page, beisen_tenant=args.beisen,
                                             baidu_careers=args.baidu, moka_board=args.moka,
                                             feishu_capture=read_json(args.feishu_snapshot) if args.feishu_snapshot else None))
                print(markdown(result), end="")
                return 1 if result["status"] in {"failed", "unknown"} else 0
            if args.command == "compare":
                details = [(url, captured_at, Path(path)) for url, captured_at, path in args.liepin_detail]
                result = compare_live(db, args.earlier_run_id, args.later_run_id, liepin_details=details)
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return 0 if any(item["comparable"] for item in result["sources"]) else 1
            if args.command == "series":
                result = summarize_live(db, args.run_ids)
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return 0 if any(item["usableRuns"] >= 2 for item in result["sources"]) else 1
            if args.command == "coverage":
                result = summarize_coverage(db, args.run_ids)
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return 0 if result["usableScopeCount"] else 1
            if args.command == "search-saved":
                result = search_saved(db, args.run_ids, args.city, args.term, browser_runs=args.browser_run,
                                      title_any=args.title_any, skills=args.skill, latest=args.latest)
                if args.markdown:
                    print(search_markdown(result), end="")
                else:
                    print(json.dumps(result, ensure_ascii=False, indent=2))
                return 0 if result["inputs"] else 1
            if args.command == "report":
                result = get_result(db, args.run_id)
                print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else markdown(result))
                return 0
            if args.command == "source-leads":
                result = from_jobradar(db, read_json(args.jobradar_json), args.city,
                                       events=[read_json(path) for path in args.events])
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return 0
            if args.command == "rss-leads":
                result = read_leads(args.feed, args.city, args.term, previous_path=args.previous,
                                    recruit_type=args.recruit_type, title_any=args.title_any)
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return 0
            if args.command == "verify-lead":
                result = verify_lead(db, db_path, args.url, args.city, args.title)
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return 0 if result["status"] in {"success", "no_match"} else 1
            if args.command == "verify-leads":
                result = verify_candidates(db, db_path, read_json(args.jobradar_json), args.city,
                                           limit=args.limit, terms=args.term, search_limit=args.search_limit)
                print(json.dumps(result, ensure_ascii=False, indent=2))
                counts = result["counts"]
                return 1 if counts.get("verification_failed") and not (counts.get("verified") or counts.get("unavailable")) else 0
            if args.command == "observations":
                items = list(observations(db, args.run_id, args.id, args.raw))
                print(json.dumps(items, ensure_ascii=False, indent=2))
                return 0
            if not args.reason.strip():
                raise ValueError("解除暂停需要说明核实依据")
            with live_lock(db_path):
                set_source_state(db, args.source, False, args.reason.strip())
            print(f"已解除本地来源暂停：{args.source}")
            return 0
    except (OSError, ParseError, ValueError, ValidationError, GuardDenied, RuntimeError, ExceptionGroup) as error:
        print(f"执行失败：{error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
