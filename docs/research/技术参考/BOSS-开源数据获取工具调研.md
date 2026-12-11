# BOSS 直聘开源数据获取工具调研

> 调研时间：2026-12-11。范围：公开资料、GitHub 源码、Issue/PR、README，以及本项目已有记录。未安装、未运行任何候选项目，未启动 Chrome，未访问 BOSS 实时页面，未调用旧 MCP。Star、Fork、Issue 等为当日快照，会随时间变化。所有能力状态只在“源码、文档、测试、真实运行记录”四类证据内判断，取不到证据的标为“未确认”。

## 1. 执行摘要

本轮共核对 10 个仓库：任务给出的 7 个候选，加上按“更活跃、更成熟”条件补充检索到的 3 个。结论如下。

1. **原候选清单里只有 OpenCLI 属于全面活跃项目**（33,094 Star、最近 90 天 125 次提交、v2.1.0 于 2026-12-10 发布），但它的 BOSS 适配器只覆盖求职端搜索与详情读取，最后一次功能性修改是 2026-08-23（[#2291](https://github.com/jackwener/OpenCLI/pull/2291)），近 90 天没有 BOSS 适配器提交；修复 BOSS 分页的 PR [#2851](https://github.com/jackwener/OpenCLI/pull/2851) 至今未合并。
2. **mcp-jobs fix/mcp-search-stability 分支与本项目已注册的 mcp-jobs 2.0.0 同源**，能力已在用；但它以 MCP 为第一入口、独占一个带调试端口的 Chrome、城市表只有 10 个名称、经验/薪资编码与 OpenCLI 的实测结果不一致，不适合作为新的统一 CLI 底座。
3. **其余原候选成熟度不足**：Enmani/boss-job-search 的异常状态设计很好但能力窄（只读当前页、无翻页）且仅支持 Windows 重安装；jobpilot-cn 是停滞的 fork；bosszp-crawler 已停更约 11 个月且没有 License；两个排除项分别是 App 私有协议逆向加验证码打码、反调试补丁加重型服务，均不进入正常获准范围。
4. **补充检索发现 3 个明显更成熟的项目**：boss-agent-cli（2,354 Star、MIT、v4.0.0 于 2026-12-10 发布）、boss-zhipin-scraper（1,873 Star、MIT、v2.4.0）、BossHunter（1,915 Star、PolyForm 非商业许可）。前两个进入代表项目比较，BossHunter 因许可不是 OSI 开源而只作观察。
5. **浏览器与安全验证风险是所有候选的共性问题**，不是某一个项目独有。OpenCLI 的 Issue、scraper 的 Issue 以及本项目自己的记录都出现了 code 37“环境存在异常”、页面跳转或 about:blank；但各方归因并不一致（CDP 端口探测、代理出口 IP、请求节奏、失效 SPA 路由），仅凭源码或 Issue 无法判定因果关系，必须真实环境复测。
6. **推荐 boss-agent-cli 作为下一阶段快速实测对象**，理由是它同时具备城市目录、多维筛选、详情、可恢复翻页、七键 JSON 信封、风险码停止与独立 profile；OpenCLI 作为第二顺位与浏览器架构对照。两者都必须先在只读、低频、专用 profile 的边界内验证。

## 2. 候选项目清单

优先级按任务给定顺序，补充项单列。状态为 2026-12-11 快照。

| 仓库 | 来源 | Star / Fork | 最近 push | BOSS 适配器现状 | 本轮处置 |
| --- | --- | ---: | --- | --- | --- |
| [jackwener/OpenCLI](https://github.com/jackwener/OpenCLI) | 第一优先级 | 33,094 / 3,322 | 2026-12-10 | 求职端搜索、详情、聊天、招聘端命令；搜索/详情有单测，无真实链路自动化测试 | 详细比较 |
| [mergedao/mcp-jobs](https://github.com/mergedao/mcp-jobs/tree/fix/mcp-search-stability) | 第一优先级 | 158 / 35 | 2026-11-26 | 分支 2.0 重写，CDP 搜索 + 公开页/详情兜底；与既有 MCP 同源 | 详细比较 |
| [Enmani/boss-job-search](https://github.com/Enmani/boss-job-search) | 第二优先级 | 0 / 0 | 2026-10-16 | MV3 扩展 + Native Messaging，只读当前页 | 简要评估 |
| [to-real/jobpilot-cn](https://github.com/to-real/jobpilot-cn) | 第二优先级 | 3 / 0 | 2026-12-09（来自 dependabot 分支） | fork 后自研 Playwright 扫描，无 JD、无 JSON | 简要评估 |
| [meetchen/bosszp-crawler](https://github.com/meetchen/bosszp-crawler) | 第三优先级 | 3 / 1 | 2026-01-03 | Playwright + storage_state，停更约 11 个月，无 License | 简要评估 |
| [1013503897/boss-cli](https://github.com/1013503897/boss-cli) | 排除参考 | 19 / 12 | 2026-10-19 | App 私有协议逆向 + 验证码打码 | 排除 |
| [jason-haha-69135/boss-zhipin-crawler](https://github.com/jason-haha-69135/boss-zhipin-crawler) | 排除参考 | 1 / 0 | 2026-11-30 | ADK 2.0 + 局域网 CDP 桥 + 反调试补丁 | 排除 |
| [can4hou6joeng4/boss-agent-cli](https://github.com/can4hou6joeng4/boss-agent-cli) | 补充检索 | 2,354 / 211 | 2026-12-10 | 自研 CDP/patchright 浏览器客户端，39 个命令 + MCP + SDK | 详细比较 |
| [eatmoreduck/boss-zhipin-scraper](https://github.com/eatmoreduck/boss-zhipin-scraper) | 补充检索 | 1,873 / 246 | 2026-12-01 | 纯 CDP + 被动捕获 joblist.json，单脚本 | 详细比较 |
| [shengjidaguai-china/BossHunter](https://github.com/shengjidaguai-china/BossHunter) | 补充检索 | 1,915 / 263 | 2026-12-07 | CDP + 本地面板，多平台串行采集 | 仅观察（许可） |

补选口径：优先找“近 90 天有提交、有 BOSS 求职端数据能力、许可证允许评估”的项目；B 端（招聘者侧）、闭源软件、账号池/批量触达、私有协议逆向一律不纳入。BossHunter 的 PolyForm 非商业许可意味着我们不能按当前计划自由修改与分发，因此不进入代表项目。

## 3. 各项目基本情况

### 3.1 OpenCLI

| 项 | 值 |
| --- | --- |
| 地址 | https://github.com/jackwener/OpenCLI |
| Star / Fork | 33,094 / 3,322（open issues 376） |
| 创建 / 最近 push | 2026-03-14 / 2026-12-09 |
| 默认分支 HEAD | 249b403e4ba5f3fd899fa94f8571237e4b9afcbf |
| License | Apache-2.0 |
| 技术栈 | TypeScript、Node.js ≥20.18.1、MV3 Chrome 扩展、Tauri 桌面应用（可选）、测试用 Vitest |
| Release | v2.1.0（2026-12-10）、v2.0.0（2026-10-17）等 |
| 活跃度 | 近 90 天 125 次提交、1,717 次总提交；BOSS 适配器近 90 天无提交 |
| 最近有效提交 | 2026-12-10 feat(app): open-source OpenCLIApp… |
| 最近 BOSS 相关提交 | 2026-08-23 fix(boss): restore read-only job search and detail (#2291)；此前 2026-07-30 #2198、2026-07-29 #2127 |

OpenCLI 的定位是“把任意网站变成 CLI”，通过内置适配器（170+ 站点）和通用浏览器指令操作真实登录态 Chrome。BOSS 适配器位于 [clis/boss](https://github.com/jackwener/OpenCLI/tree/249b403e4ba5f3fd899fa94f8571237e4b9afcbf/clis/boss)，包含 search、detail、auth、chatlist、chatmsg、greet 等命令，求职端与招聘端混在同一个 site 下，命令通过 access: read|write 与 side 参数区分。搜索走“导航到职位页并被动捕获 joblist.json 响应”，详情走“渲染后的 DOM 快照”，两者分别是 Strategy.INTERCEPT 与 Strategy.UI（[search.js](https://github.com/jackwener/OpenCLI/blob/249b403e4ba5f3fd899fa94f8571237e4b9afcbf/clis/boss/search.js)、[detail.js](https://github.com/jackwener/OpenCLI/blob/249b403e4ba5f3fd899fa94f8571237e4b9afcbf/clis/boss/detail.js)）。

### 3.2 mcp-jobs 的 2.0 分支

| 项 | 值 |
| --- | --- |
| 地址 | https://github.com/mergedao/mcp-jobs/tree/fix/mcp-search-stability |
| Star / Fork | 158 / 35（fork 自 diverseforest/mcp-jobs，上游仓库现无法访问） |
| 创建 / 分支 HEAD 时间 | 2025-03-28 / 2026-11-26 |
| 分支 HEAD | a689b2abee9664c78b1c02bcd30137d14ae74173 |
| License | ISC（LICENSE 注明 derived from diverseforest/mcp-jobs） |
| 技术栈 | TypeScript、Node.js ≥22、Playwright、MCP SDK、SQLite（投递追踪） |
| Release | 无 tag、无 release；npm latest 仍是 1.4.0 |
| 活跃度 | 全库 18 次提交，其中 7 次在 2026-11-26 一天内完成；分支与 main 已分叉（ahead 5、behind 4） |
| 与我们关系 | 本项目 README 与 contracts/job-sources.json 登记的 mcp-jobs 2.0.0 与它同源；本机已按 stdio MCP 使用 |

分支把 BOSS 搜索实现为“CDP 连接本机已登录 Chrome，被动旁听页面自己发出的 joblist.json”，详情和公开页兜底则用 Playwright 爬取，投递追踪、登录检测、增量监控是另外的能力层（[zhipin.ts](https://github.com/mergedao/mcp-jobs/blob/a689b2abee9664c78b1c02bcd30137d14ae74173/src/platforms/zhipin.ts)、[browser.ts](https://github.com/mergedao/mcp-jobs/blob/a689b2abee9664c78b1c02bcd30137d14ae74173/src/core/browser.ts)、[cdp.ts](https://github.com/mergedao/mcp-jobs/blob/a689b2abee9664c78b1c02bcd30137d14ae74173/src/core/cdp.ts)）。

### 3.3 boss-agent-cli（补充检索）

| 项 | 值 |
| --- | --- |
| 地址 | https://github.com/can4hou6joeng4/boss-agent-cli |
| Star / Fork | 2,354 / 211（open issues 2） |
| 创建 / 最近 push | 2026-03-20 / 2026-12-10 |
| HEAD | 111f9ed639030de5eac4975e0dda81fa2749924f |
| License | MIT |
| 技术栈 | Python ≥3.11、patchright（Playwright 分支）、httpx、Click、SQLite，可选 crawl 依赖；提供 MCP 与 Python SDK |
| Release | v4.0.0（2026-12-10） |
| 活跃度 | 2026-12-01 至 12-10 发布 20 个版本（v3.9.80→v4.0.0），当前版本当天发布；测试文件内约 7,903 处 def test_（仓库自述“2900+”为旧数字） |

能力面明显大于其他候选：关键词搜索 + 八类筛选（薪资、经验、学历、行业、规模、融资阶段等）、福利真实匹配、HR 活跃度过滤、详情、城市目录（boss cities）、可恢复批量采集（SQLite 断点、请求/详情/时长预算、crawl resume/stop）、七键 JSON 信封、MCP 与 Python SDK。浏览器层有两条通道：CDP 连接用户已有 Chrome，失败时回退到 patchright 启动 headless Chromium；v3.0.0 已移除旧的 Browser Bridge daemon 与扩展（[browser_client.py](https://github.com/can4hou6joeng4/boss-agent-cli/blob/111f9ed639030de5eac4975e0dda81fa2749924f/src/boss_agent_cli/api/browser_client.py)、[browser_source.py](https://github.com/can4hou6joeng4/boss-agent-cli/blob/111f9ed639030de5eac4975e0dda81fa2749924f/src/boss_agent_cli/api/browser_source.py)）。

### 3.4 boss-zhipin-scraper（补充检索）

| 项 | 值 |
| --- | --- |
| 地址 | https://github.com/eatmoreduck/boss-zhipin-scraper |
| Star / Fork | 1,873 / 246（open issues 14，多为功能 PR/需求） |
| 创建 / 最近 push | 2026-06-11 / 2026-12-01 |
| HEAD | 1614843f8c05d8fd8f39af4b5071106ae2347227 |
| License | MIT |
| 技术栈 | Python ≥3.10、标准库 + WebSocket 直连 CDP、JSON/CSV，无 Selenium/Playwright |
| Release | v2.4.0（2026-11-03） |
| 活跃度 | 2026-11 至 12 月仍有提交；14 个 open issue/PR |

它是最“薄”的一条路：一个约 12.5 万字节的单脚本 scripts/boss_cdp_raw.py，要求用户先用 --setup-chrome 启动一个独立 profile 的 Chrome/Edge 并开启调试端口，脚本通过 CDP 让页面自己发请求，再被动捕获 joblist.json 响应；薪酬取接口里的明文 salaryDesc，因此不需要解析前端字体加密。城市表 374 条（[city_codes.json](https://github.com/eatmoreduck/boss-zhipin-scraper/blob/1614843f8c05d8fd8f39af4b5071106ae2347227/data/city_codes.json)），支持多页、详情 JD、多维筛选（规模、融资、薪资、经验、学历、行业）、JSON/CSV、增量标记与分析摘要（[boss_cdp_raw.py](https://github.com/eatmoreduck/boss-zhipin-scraper/blob/1614843f8c05d8fd8f39af4b5071106ae2347227/scripts/boss_cdp_raw.py)）。代价是单文件、两个测试文件（Chrome 启动、摘要）未覆盖 joblist 捕获与分页、无统一错误码与包结构。

### 3.5 其余候选简评

| 项目 | 结论 | 关键证据 |
| --- | --- | --- |
| Enmani/boss-job-search | **值得参考，不适合直接采用**。MV3 扩展用 chrome.scripting.executeScript 只读页面可见 DOM，不接触 Cookie、不注入接口；状态机区分未登录、安全验证、结构变化、详情身份不符，且明确“不把验证页当空结果”。但只读当前页（≤30 条）、无翻页/排序/筛选参数、城市只能填 9 位编码，安装需要扩展 + Native Messaging 注册表 + 命名管道，且仅 Windows。 | [reader.js](https://github.com/Enmani/boss-job-search/blob/eeb0ea85528225ee13567449c3b2f711583dec9e/plugin/chrome-extension/reader.js)、[worker.js](https://github.com/Enmani/boss-job-search/blob/eeb0ea85528225ee13567449c3b2f711583dec9e/plugin/chrome-extension/worker.js)、[install-native.ps1](https://github.com/Enmani/boss-job-search/blob/eeb0ea85528225ee13567449c3b2f711583dec9e/plugin/scripts/install-native.ps1) |
| to-real/jobpilot-cn | **不建议**。fork 自 career-ops，本仓库只有 2 个自有提交，main 自 2026-05 停滞；Playwright 扫描只抽列表卡片（无 JD、无 JSON），被风控后仍继续扫完所有关键词/城市组合；npm run update 会用上游覆盖 BOSS 相关配置与文档。 | [boss-scan.mjs](https://github.com/to-real/jobpilot-cn/blob/853d8cca859f3b4b228bc351b01a9baa5ac9ab46/boss-scan.mjs)、[update-system.mjs](https://github.com/to-real/jobpilot-cn/blob/853d8cca859f3b4b228bc351b01a9baa5ac9ab46/update-system.mjs) |
| meetchen/bosszp-crawler | **不建议**。Playwright + storage_state 单文件，3 次提交集中在 2026-01-03/04，之后约 11 个月无提交；无 LICENSE（默认保留所有权利）；安全验证页会被当作空结果继续翻页；373 条城市码是唯一亮点。 | [boss_crawler.py](https://github.com/meetchen/bosszp-crawler/blob/2b9fe120477327b002027c38ba0c35af9952204c/boss_crawler.py)、[city_map.json](https://github.com/meetchen/bosszp-crawler/blob/2b9fe120477327b002027c38ba0c35af9952204c/city_map.json) |
| 1013503897/boss-cli | **排除**。纯 HTTP 直连 App 接口，复现 libyzwg 原生加签，需真实账号 token/设备指纹，Geetest 用 CapSolver 付费打码、易盾用 patchright 打码。属于私有协议逆向 + 验证码对抗，与“正常获准的数据获取”前提冲突。 | [yzwg.py](https://github.com/1013503897/boss-cli/blob/9923cf4dc3b0ff29ad53465ad37dcccbfbb9689f/bosscli/yzwg.py)、[gt3solver/README.md](https://github.com/1013503897/boss-cli/blob/9923cf4dc3b0ff29ad53465ad37dcccbfbb9689f/gt3solver/README.md) |
| jason-haha-69135/boss-zhipin-crawler | **排除**。ADK 2.0 + FastAPI + 局域网反向 WebSocket CDP 桥，依赖 Gemini Key；采集前拦截并改写 BOSS 前端脚本以禁用 devtools 跳转（this.seact(), 改写为 return;this.seact(),），属于对站点防护的规避，且暴露 9222/8000 端口。 | [boss_crawler.py](https://github.com/jason-haha-69135/boss-zhipin-crawler/blob/bbec8373960cbf27156053ab11c412d58645a989/core/boss_crawler.py#L631-L643)、[cdp_bridge.py](https://github.com/jason-haha-69135/boss-zhipin-crawler/blob/bbec8373960cbf27156053ab11c412d58645a989/core/cdp_bridge.py) |
| shengjidaguai-china/BossHunter | **暂不选**。CDP + 本地面板、多平台串行采集、有维护者制度与合规停止表述；但许可证是 PolyForm 非商业（source-available），不是 OSI 开源，商业使用需另行授权。仅作后续观察。 | 仓库 README、GitHub API 元数据（license: NOASSERTION） |

## 4. 核心能力对比表

状态标记：✅ 已实现且有测试依据；🟡 已实现但缺乏真实验证；🟠 部分实现；❌ 未实现；❓ 未确认。测试依据指仓库内的自动化测试；真实平台运行记录指提交信息、Release note、Issue 或截图中的可复核运行证据。

| 维度 | OpenCLI | mcp-jobs 2.0 分支 | boss-agent-cli | boss-zhipin-scraper |
| --- | --- | --- | --- | --- |
| 浏览器控制方式 | 🟡 MV3 扩展 + 本地 daemon，扩展用 chrome.debugger 发 CDP；默认不占用远程调试端口 | 🟡 Node 直连 CDP，托管 Chrome（--remote-debugging-port，默认 9223） | 🟡 CDP 连已有 Chrome（默认探测 9222）或 patchright headless 回退；页面内 fetch() 调接口 | 🟡 原生 WebSocket CDP 连独立 Chrome/Edge（9222） |
| 登录态持久化 | 🟡 复用用户 Chrome 的登录态；BOSS 命令用 siteSession: persistent 保留标签 | 🟡 独立 profile（MCP_JOBS_PROFILE_DIR）+ wt2 Cookie 检测，登录窗口 240s 轮询 | 🟡 本地加密凭据 + CDP/页面登录；crawl 用隔离 profile | 🟡 独立 profile 中人工登录，登录态由 profile 保存 |
| 独立 Profile | 🟠 --profile 选择的是扩展实例，不是 user-data-dir；隔离需另建 Chrome profile 装扩展 | ✅ 有独立 profile 目录与端口，可用环境变量另起一套 | ✅ crawl/login 使用隔离 data-dir/crawl/chrome-profile | ✅ --setup-chrome 建独立 profile，不复制主 Chrome Cookie |
| 后台运行 | 🟠 有 background 窗口模式与标签租约；原生点击/输入要求页面可见；存在后台窗口抢焦点、劫持用户标签的 open issue | 🟠 Chrome 窗口常驻；仅在登录时置前；无 daemon | 🟡 headless 回退可后台；CDP 模式仍是可见 Chrome | 🟠 依赖可见 Chrome 窗口；无后台服务 |
| 关键词搜索 | ✅ 适配器 + 映射单测（[search.js](https://github.com/jackwener/OpenCLI/blob/249b403e4ba5f3fd899fa94f8571237e4b9afcbf/clis/boss/search.js)、[search.test.js](https://github.com/jackwener/OpenCLI/blob/249b403e4ba5f3fd899fa94f8571237e4b9afcbf/clis/boss/search.test.js)） | 🟡 已实现，仅有 harvest/参数单测，无搜索链路测试 | 🟡 已实现；测试为 mock/fixture，未在真实账号跑 | 🟡 已实现；测试未覆盖采集链路 |
| 城市筛选 | ✅ 名称或 9 位编码，未知城市抛参数错误 | 🟠 只接受 10 个城市名，未知城市静默去掉 city 参数 | ✅ 城市名或编码，boss cities 校验 | ✅ 城市名/编码，374 条码表 |
| 城市目录 | 🟠 源码硬编码 43 条（含全国），无完整目录命令 | ❌ 仅 10 城映射，无目录查询 | ✅ boss cities 命令输出支持城市 | ✅ 374 条 city_codes.json，--list-cities 可查 |
| 岗位分类 | ❌ 无职类参数 | ❌ 无职类参数 | ❓ 未见官方职类参数；筛选维度以薪资/经验/学历/行业/规模等为主 | ❌ 无；相关 PR #99（position 码表）未合并 |
| 筛选条件 | ✅ 经验/学历/薪资/行业（8 条映射）/职位类型，含编码映射单测 | 🟠 经验/薪资原生码 + 学历/职位类型客户端过滤；编码表与 OpenCLI 冲突 | ✅ 八类筛选 + 福利匹配 + HR 活跃度（多页补抓） | ✅ 规模/融资/薪资/经验/学历/行业等 |
| 翻页 | 🟡 按 hasMore 连续取页、去重、随机 1–2s 间隔；分页修复 PR #2851 未合并 | 🟠 最多 10 页、页间 12s；page>10 直接停止 | ✅ --pages + crawl 断点续跑；默认预算受限 | 🟡 --pages 多页；未见 hasMore 语义 |
| 完整 JD | 🟡 渲染页 DOM 快照（17 字段），有解析单测与 fixture | 🟠 详情走 Playwright 爬 job_detail.html，选择器来自旧版页面，未验证 | 🟡 detail 命令取详情；测试为 mock | 🟡 详情页 JD；测试未覆盖 |
| JSON 输出 | ✅ 默认 {ok,data} 信封 + 失败 {ok:false,error}；exit code 遵循 sysexits | 🟠 MCP 工具返回 JSON 文本；dist/index.js 可打印，但不是稳定 CLI 契约 | ✅ 七键信封 {ok,schema_version,command,data,pagination,error,hints} + schema 自描述 | ✅ JSON/CSV 文件输出，无统一信封 |
| 异常识别 | ✅ 类型化错误（AUTH_REQUIRED/EMPTY_RESULT/TIMEOUT…）；code 7/37 登录过期、37 环境拒绝、24 身份不符分别有测试 | ✅ ok/empty/login_required/access_restricted/rate_limited/timeout/unavailable/unrecognized_page 状态；37/31/9 归为受限 | ✅ ACCOUNT_RISK/ENVIRONMENT_RISK/ENVIRONMENT_RISK_LOCKED/AUTH_EXPIRED 等，命中即停止并保存 checkpoint | 🟠 能识别 code 37 并停止；无错误码体系 |
| Windows 支持 | ✅ Node CLI + 官方 Windows 安装器（OpenCLIApp）；Issue 中有 Windows 历史问题 | 🟡 Node 22 + Chrome 路径需配置（默认路径为 macOS） | 🟡 文档给出 PowerShell 用法；未在 Windows 实测 | ✅ README 称已通过 Windows 单测与基础 CLI 验证 |
| 最近维护情况 | ✅ 项目整体极活跃；BOSS 适配器 110 天未改，分页修复 PR 未合并 | 🟠 单日集中开发、未合并、无 release | ✅ v4.0.0 当天发布，持续提交 | ✅ v2.4.0 + 12 月仍有提交 |
| 集成复杂度 | 🟠 需装扩展 + daemon；CLI/JSON 简单 | ❌ 必须 MCP + 托管 Chrome + Playwright；配置项多 | 🟠 功能面大（39 命令 + MCP + AI + SQLite），但可只调 search/detail 子命令 | ✅ 单脚本 + 一次 Chrome 配置；无包结构 |

**补充能力（主表未单列）：**

| 维度 | OpenCLI | mcp-jobs 2.0 | boss-agent-cli | boss-zhipin-scraper |
| --- | --- | --- | --- | --- |
| 排序 | ❌ 无排序参数，只有站点默认顺序 | ❌ 无排序参数 | 🟠 --sort score 是按本地匹配分排序，不是平台排序 | ❌ 无排序参数 |
| 公司信息 | ✅ 详情含公司名、行业、规模、融资阶段（DOM 快照） | 🟠 列表只有公司名 | 🟡 详情含公司信息；测试为 mock | 🟠 列表含公司名、规模、融资、行业字段，详情未展开 |
| 原始响应保留 | 🟠 joblist.json 只在内部捕获，不随结果输出；browser network 可另行导出 | 🟠 harvest 把原始 item 字段透传进结果，但不保存响应体 | ❓ 未见原始响应输出；导出默认脱敏 security_id | 🟠 保存映射后的 JSON，未注明保留原始响应 |
| 编码表来源 | 🟠 经验码称按筛选页 URL 实测（#1231）；薪资/行业/城市表来源不一 | 🟠 称“有公开实证”，但与 OpenCLI 冲突 | ❓ 支持城市目录与八类筛选，编码来源未在文档说明 | ❌ 未见编码表出处；374 城来源未注明 |

**表格外的重要限定：**

- OpenCLI 的“✅ 关键词搜索”只指适配器代码与映射函数有单测，不代表真实 BOSS 会话可用；[#683](https://github.com/jackwener/OpenCLI/issues/683) 曾出现 Windows 搜索 Network Error，后在 v1.7.21 由用户确认修复。
- mcp-jobs 的 BOSS 经验/薪资编码与 OpenCLI 冲突：mcp-jobs 用 应届生=101、1年以内=102、1-3年=103 与 10-20K=404、20-50K=405（[filters.ts](https://github.com/mergedao/mcp-jobs/blob/a689b2abee9664c78b1c02bcd30137d14ae74173/src/platforms/filters.ts)），OpenCLI #1231 的实测结论是 经验不限=101、应届=102、1年以内=103 与 10-15K=404…50K以上=408（[#1231](https://github.com/jackwener/OpenCLI/pull/1231)）。两者都声称有依据，因此当前不能采信任何一方的编码表，必须以真实筛选页 URL 为准。
- boss-agent-cli 的“翻页/详情”测试覆盖来自 mock 与 fixture；仓库自述有真实账号节奏实测（见第 5.3 节），但没有可复核的运行日志。
- boss-zhipin-scraper 的 374 条城市码来源未注明，是否为 BOSS 官方目录的完整快照未确认。

## 5. 浏览器与认证机制分析

### 5.1 四种架构

| 架构 | 代表 | 控制方式 | 登录态归属 | 插件/常驻依赖 | 对 BOSS 的可见差异 |
| --- | --- | --- | --- | --- | --- |
| 扩展 + daemon | OpenCLI | MV3 扩展的 chrome.debugger 对目标标签发 CDP；CLI ↔ 本地 daemon（127.0.0.1:19825）↔ 扩展 | 用户日常 Chrome profile | 需装扩展；daemon 自动启动且常驻 | 不需要 --remote-debugging-port；但技术上仍是 CDP，页面可见 debugger 附着 |
| 扩展 + 脚本注入 | Enmani/boss-job-search | chrome.scripting.executeScript（ISOLATED 世界）读 DOM，不附加 debugger | 用户日常 Chrome profile | 扩展 + Native Messaging 主机 + 命名管道 | 不产生 CDP 附着；代价是拿不到接口响应与翻页 |
| 原生 CDP + 独立 Chrome | mcp-jobs、boss-zhipin-scraper、本项目 platform-data | Node/Python 直连 ws://127.0.0.1:<port>/devtools/page/<id>；Chrome 以调试端口 + 独立 profile 启动 | 独立 profile（可配置） | 无扩展；需常驻/可复用的 Chrome | 调试端口长期监听；页面可被 Page.navigate/网络捕获驱动 |
| 浏览器自动化库 | boss-agent-cli、jobpilot、bosszp | patchright/Playwright；boss-agent-cli 优先 CDP、失败回退 headless | 已有 Chrome 或隔离 profile | 无扩展；Python/Node 依赖 | 与原生 CDP 同类，但库自身可能注入初始化脚本 |

### 5.2 登录态、Profile 与后台行为

- **OpenCLI** 的优势是“零 Cookie 导出”：用用户日常 Chrome 的登录态，BOSS 命令设置 siteSession: persistent，配合标签租约与 idle timeout 维持同一页面；--profile 只选择扩展实例（同一 Chrome profile 下的扩展上下文），不是独立的 user-data-dir。因此“独立 Profile”必须靠另建 Chrome profile 并安装扩展实现，项目本身不创建浏览器 profile。登录命令 boss auth login/whoami 通过 Cookie wt2/t 与页面路径判定身份（[auth.js](https://github.com/jackwener/OpenCLI/blob/249b403e4ba5f3fd899fa94f8571237e4b9afcbf/clis/boss/auth.js)）。
- **mcp-jobs** 由 ensureManagedChrome() 用 --remote-debugging-port + --user-data-dir 启动独立 Chrome，进程 detach、常驻；登录时打开登录页并置前，之后每 3.5–5.5s 轮询 wt2 Cookie。登录态随 profile 存活，CLI 退出后可复用（[browser.ts](https://github.com/mergedao/mcp-jobs/blob/a689b2abee9664c78b1c02bcd30137d14ae74173/src/core/browser.ts)、[login.ts](https://github.com/mergedao/mcp-jobs/blob/a689b2abee9664c78b1c02bcd30137d14ae74173/src/core/login.ts)）。
- **boss-agent-cli** 有三类来源策略：auto（CDP → headless）、existing-browser（只复用已打开页面，不导航、不新建标签）、stored-cookie（只连显式 --cdp-url）；crawl 使用独立 chrome-profile。登录态保存在本地加密凭据中，wt2 存在但 __zp_stoken__ 缺失被视为“部分登录态”（[browser_source.py](https://github.com/can4hou6joeng4/boss-agent-cli/blob/111f9ed639030de5eac4975e0dda81fa2749924f/src/boss_agent_cli/api/browser_source.py)、[platform-risk.md](https://github.com/can4hou6joeng4/boss-agent-cli/blob/111f9ed639030de5eac4975e0dda81fa2749924f/docs/platform-risk.md)）。
- **boss-zhipin-scraper** 用 --setup-chrome 启动独立 profile 的 Chrome（不复制主 Chrome Cookie），人工登录一次后复用；脚本退出不关浏览器（另有 --stop-chrome）。
- **后台与前台窗口**：OpenCLI 有 background 窗口模式和“原生输入要求页面可见”的硬条件；mcp-jobs 只在登录时置前标签；boss-agent-cli 的 existing-browser 通道明确“不导航、不新建页面”；scraper 依赖可见 Chrome。四者都无法承诺完全不出现窗口或标签变化，差异在于是否主动抢焦点。OpenCLI 还有 [#2364](https://github.com/jackwener/OpenCLI/issues/2364)（容器关闭后劫持用户标签到 about:blank）、[#2167](https://github.com/jackwener/OpenCLI/issues/2167)（macOS 后台窗口创建时抢焦点）两个未关闭问题，说明窗口管理并非零风险。进程与并发方面：OpenCLI 用 daemon + 标签租约，写命令冲突返回 SESSION_BUSY；mcp-jobs 对同一平台加 busy 锁，并发请求直接返回 null；scraper 与 boss-agent-cli 是单进程串行。四者都不会无限排队，但也都没有跨进程的统一预算。

### 5.3 BOSS 安全验证与页面跳转：证据链与归因分歧

这是本次调研最重要的部分。我们此前遇到的现象是：原生 CDP 连接 BOSS 后触发安全验证页、页面跳转，甚至影响后续操作；本项目记录还显示“CLI 停止导航后页面仍连续跳转”，因此实现了“断开 WebSocket、保留窗口、人工恢复”的会话控制（[Agent Note](../../../.agents/notes/implemented/architecture/2026-12-09-BOSS专用窗口与人工恢复.md)、[交付记录](../../../dev-tasks/archive/delivered/2026-12-09-BOSS安全验证断开调试连接.md)）。公开项目里能找到的对应证据如下，必须按证据类型区分。

**源码可确认的事实：**

- OpenCLI 的 BOSS 工具函数把 BOSS 返回的 code=37 分为两种：消息含“环境存在异常/环境异常”时抛 CommandExecutionError，并提示“重新登录通常无法解决”；消息是登录状态失效时才抛 AuthRequiredError。这条分支有单测（[utils.js](https://github.com/jackwener/OpenCLI/blob/249b403e4ba5f3fd899fa94f8571237e4b9afcbf/clis/boss/utils.js)、[utils.test.js](https://github.com/jackwener/OpenCLI/blob/249b403e4ba5f3fd899fa94f8571237e4b9afcbf/clis/boss/utils.test.js)）。这说明维护者已经遇到过“环境异常”并把它与登录失效分开处理。
- boss-agent-cli 的文档记录了 2026-10-29 的一次受控对照：请求间隔 15 秒时，连续第 3 次 search 命中 code 37“您的环境存在异常”；30 秒两轮共 6 次通过；60/90 秒各 3 次通过。因此默认间隔为 30–60 秒，并在低于 30 秒时给出 warn（[platform-risk.md](https://github.com/can4hou6joeng4/boss-agent-cli/blob/111f9ed639030de5eac4975e0dda81fa2749924f/docs/platform-risk.md)）。这是当前所有候选里对 code 37 最具体的运行证据，但仍是作者单方记录，无日志附件。
- boss-zhipin-scraper 的 master 能识别 code 37 并停止重复探测（维护者在 Issue #30 中确认）；其 README 把“连接真实已登录 Chrome、调用页面同源搜索 API”作为降低风控命中的理由。
- OpenCLI 的扩展事实上仍通过 chrome.debugger 发送 CDP 命令（[extension/src/cdp.ts](https://github.com/jackwener/OpenCLI/blob/249b403e4ba5f3fd899fa94f8571237e4b9afcbf/extension/src/cdp.ts)）；它还有默认注入的 stealth 脚本（[stealth.ts](https://github.com/jackwener/OpenCLI/blob/249b403e4ba5f3fd899fa94f8571237e4b9afcbf/src/browser/stealth.ts)），这是反检测手段，超出本报告“正常获准方式”的评价范围，但属于采用前必须知晓的事实。

**Issue/PR 中的用户反馈（未经维护者复核，不能当作定论）：**

- OpenCLI [#1024](https://github.com/jackwener/OpenCLI/issues/1024)（2026-04，已按 stale 关闭）：用户执行一次 boss chatlist/stats 后 BOSS 立即掉登录；另一位用户复现“page.goto 完成即强制跳登录页”。维护者当时判断是 v1.7.3 的注入式路径触发风控，称后续改为“cookie-pass-through”，但要求用户在 v1.7.22+ 重新提交证据；没有确认修复。
- OpenCLI [#1769](https://github.com/jackwener/OpenCLI/pull/1769)（未合并，2026-09 关闭）：PR 声称 BOSS 在约 100ms 内检测到 chrome.debugger 附着并跳转 about:blank，证据包括“debugger 提示条引起 visualViewport 重排”“Runtime.enable 对 console/Function.prototype/微任务时序有可观测副作用”。维护者没有合并该 PR，对应 feature request [#1757](https://github.com/jackwener/OpenCLI/issues/1757) 仍开放。这是“检测 CDP”说法的来源之一，但**未经验证、未进入主线**。
- OpenCLI [#2192](https://github.com/jackwener/OpenCLI/issues/2192)：用户报告 BOSS 页面持续自刷新，初判为反爬；维护者追查后确认是**失效 SPA 路由** /web/geek/job-recommend 导致客户端反复跳转，修复是把探针改到 /web/geek/jobs（[#2198](https://github.com/jackwener/OpenCLI/pull/2198)）。这条案例说明“页面跳转”不一定等于反爬。
- boss-zhipin-scraper [#30](https://github.com/eatmoreduck/boss-zhipin-scraper/issues/30)（2026-07，仍 open）：用户在 Windows 上复刻“raw CDP + 注入 XHR”，页面约 4 秒后跳 about:blank，注入 XHR 始终返回 code 37；其反编译 BOSS 安全脚本（55344995.js）后声称检测手段包括 CDP 端口扫描（9222/9223/9229）、navigator.webdriver、CDP 运行时属性、Canvas/WebGL 指纹。后续评论出现反例：另一位用户关闭 Clash 代理后恢复抓取，且并未出现 about:blank；维护者因此认为 code 37 至少部分与代理出口 IP/网络风控有关，并已在 master 中识别 code 37 后停止。**同一 Issue 内存在两种归因，均未形成可复核结论。**

**必须实际运行才能确认的问题：**

- code 37 的触发条件究竟是“调试端口可被页面探测”“出口 IP/代理”“请求节奏”还是“失效路由”，现有公开证据互相矛盾，无法从源码判定。
- 扩展 + chrome.debugger（OpenCLI）与原生 WebSocket CDP（mcp-jobs/scraper/本项目）在 BOSS 看来是否等价，也没有对照实验。
- “关闭 CLI 后页面继续跳转”是否与调试连接存在因果关系，本项目记录明确写着“仍待原站复测”。

**结论：** 不能因为“使用了 Playwright/CDP”就断言一定会触发安全验证，也不能因为“用了扩展”就断言不会。可以确定的是：①BOSS 会返回 code 37 并可能跳转页面；②至少三个独立来源报告过类似现象；③归因尚未统一；④所有候选都没有公开的、可复核的对照实验。因此下一阶段实测必须把“触发条件”作为首要观测项，而不是假设某架构天然安全。

## 6. GitHub 活跃度及近期问题

统计窗口 2026-09-12 至 2026-12-11；数据来自本地克隆的 git 历史与 GitHub API。

| 项目 | 90 天提交 | BOSS 相关提交/PR | Open/Closed Issue | 近期关键反馈 | 维护判断 |
| --- | ---: | --- | --- | --- | --- |
| OpenCLI | 125 | 0 次 BOSS 适配器提交；#2851（分页修复，open，2444+/236−）、#2887（求职端聊天读取，open） | 376 open；近 90 天无新建 BOSS Issue | #2192 页面自刷新（已定位为失效路由）、#2127 环境拒绝与登录失效分离、#2291 恢复搜索与详情 | 项目极活跃，BOSS 适配器进入低维护状态 |
| mcp-jobs 2.0 分支 | 7（均在 2026-11-26） | 分支整体重写；无后续 BOSS 修复 | 2 open（#11 询问封号风险，作者答“最多让你验证账号”） | 无近期失效反馈；无 release、未合并 main | 单日冲刺，后续未知 |
| boss-agent-cli | 12-01～12-10 发布 20 个版本 | 搜索/详情/crawl/风险码均在本季维护 | 2 open（均为功能类） | 无 BOSS 搜索失效反馈；文档含 code 37 节奏实测 | 高活跃、维护规范 |
| boss-zhipin-scraper | 2026-09 后仍有提交 | 风险识别、城市表、筛选、增量标记 | 14 open（多为功能 PR/需求） | #30 CDP 检测争议（open）、#99 职类码表 PR 未合并 | 活跃但以单人脚本演进为主 |
| Enmani/boss-job-search | 8（全部在 2026-10-12～17） | BOSS 读取器、Native Bridge 恢复 | 0 open | 无外部反馈；作者自述真实运行 | 弱活跃，单人六天完成 |
| jobpilot-cn | 0（main） | 2 个自有提交（2026-05-06） | 3 open（计数，页面无 issue） | 无 BOSS 反馈 | 停滞 fork |
| bosszp-crawler | 0 | 3 次提交集中在 2026-01 | 1 open（登录问题，无回复） | 无 | 停更约 11 个月 |

**是否出现“近期大面积失效”：** 没有直接证据。OpenCLI 近 90 天没有新建 BOSS Issue，也没有“搜索整体失效”的集中反馈；但 BOSS 适配器 110 天未修改、分页修复 PR 长期未合并，属于“低维护但未证实失效”。mcp-jobs 分支 11 月底才完成重写，尚无可观察的长期失效样本。scraper 的 #30 是环境相关失败，不是全体失效。

**已合并与未合并的修复：**

- 已合并：OpenCLI #2291（恢复只读搜索与详情，2026-08-22 合入）、#2198（探针路由修复）、#2127（环境拒绝与登录过期分离）、#1573（code 24 身份不符映射为 AuthRequiredError）。
- 未合并：OpenCLI #2851（BOSS 分页修复，2026-11-22 提出，mergeable，无评论）、#2887（求职端聊天读取）、#1769（debugger 检测绕过，已关闭未合并）；scraper #99（职类码表）。

## 7. 工程复用成本

| 维度 | OpenCLI | mcp-jobs 2.0 | boss-agent-cli | boss-zhipin-scraper |
| --- | --- | --- | --- | --- |
| CLI 直接调用 | ✅ opencli boss search/detail -f json | ❌ 需 MCP 客户端；node dist/index.js 仅打印 | ✅ boss search/detail --json | ✅ python scripts/boss_cdp_raw.py … |
| JSON 输入/输出 | ✅ JSON 信封；无 JSON 输入（参数即 CLI） | 🟠 MCP 参数；无 CLI JSON 入参 | ✅ JSON 信封；crawl 支持 run_id | ✅ 输出 JSON/CSV；无 JSON 输入 |
| 作为子进程被上层调用 | ✅ 退出码语义清晰 | 🟠 需维护 stdio 会话 | ✅ 适合；但需先完成登录/profile | ✅ 单脚本，适合包装 |
| 必须 MCP Server | ❌ 不必 | ✅ 是 | ❌ 不必（MCP 可选） | ❌ 不必 |
| 常驻 daemon | ✅ 有（Node daemon，自动启动） | ❌ 无 daemon，但 Chrome 常驻 | ❌ 无 daemon | ❌ 无 daemon |
| 依赖复杂度 | 中：Node + 扩展 + daemon | 高：Node 22 + pnpm + Playwright + Chrome | 中高：Python/uv + patchright + 可选 crawl | 低：Python + WebSocket + Chrome |
| Windows 11 | ✅ 官方安装器 + 文档 | 🟡 需显式配置 Chrome 路径 | 🟡 文档支持，未实测 | ✅ README 声明已验证 |
| Docker/数据库/额外服务 | 无 | 无 Docker；SQLite 用于投递 | 无 Docker 必需（有可选镜像）；SQLite | 无 |
| 只复用 BOSS 适配器 | 🟠 支持 adapter eject boss 导出源码，但依赖内部注册表与 _shared | 🟠 平台文件可单独读，但强依赖 CDP 核心与 MCP 编排 | 🟠 平台层与 CLI 耦合，但可只调命令；不建议拆 | ✅ 单脚本本身就是适配器 |
| Profile 可配置 | 🟠 通过多 Chrome profile + 扩展实例；CLI 只能选实例 | ✅ MCP_JOBS_PROFILE_DIR、端口 | ✅ 三种 browser-source + 独立 crawl profile | ✅ --setup-chrome + --cdp-port |
| 升级维护难度 | 中：npm 升级，适配器随版本 | 高：分支未合并、无版本 | 中：pip/uv 升级，命令面大 | 中：单文件，改动需自行维护 |

**工程结论：** 若目标是“薄封装 + CLI 子进程 + JSON”，OpenCLI 与 boss-agent-cli 都可直接调用；前者额外带一个常驻 daemon 和扩展安装，后者额外带一套较大的功能面但可以只使用少量子命令。mcp-jobs 必须通过 MCP 会话调用，与本项目“不要为了采集器再引入运行平台”的目标冲突。scraper 最薄，但缺少包化、版本化与统一错误契约。

## 8. 我们的能力缺口

结合本项目已有基础（platform-data 的 BOSS 专用 Chrome/CDP 读取、会话与暂停机制、目录状态全为 unknown、BOSS fetch 因 access_restricted 暂停）判断。

**已有开源项目可以解决的能力：**

- 关键词搜索、城市名称/编码筛选、经验/学历/薪资筛选、详情 JD、公司基础信息、分页：四个代表项目都能覆盖，差异在编码来源与真实可用性。
- 城市目录：boss-zhipin-scraper 有 374 条码表，boss-agent-cli 有 boss cities 命令；可作为目录快照的候选来源，但都需要核对官方性与完整性。
- 访问受限/风险码的停止与人工恢复：boss-agent-cli 的错误码与 checkpoint 机制最完整；OpenCLI 的类型化错误与退出码也够用。
- 原始响应留存：OpenCLI 的 browser network 与 scraper/mcp-jobs 的被动捕获都基于原站响应；可以直接复用“监听 joblist.json”的思路，而不是解析 DOM。

**多个项目组合才能解决的能力：**

- “完整城市/职类/行业目录 + 编码校验”：城市可借 scraper/boss-agent-cli，职类目前只有 scraper 的未合并 PR #99，行业编码 OpenCLI 只有 8 条、boss-agent-cli 支持行业筛选但目录未公开，需要组合并实测。
- “原始响应证据 + 稳定结构化输出”：需要 OpenCLI 的 network capture（或自建 CDP 捕获）与某个项目的字段归一化组合。
- “独立 profile + 可复用登录态 + 后台/不抢焦点”：没有任何单一项目同时满足；OpenCLI 依赖用户 Chrome，其余依赖独立 Chrome 窗口。

**需要我们自行封装的能力：**

- 统一 CLI 契约：把不同项目的输出映射成同一套发现结果契约、错误码（未登录/登录失效/安全验证/受限/超时/空结果/解析失败/翻页结束）与退出码。
- 请求预算与暂停状态机：本项目已有频率规则、暂停与恢复语义，开源项目都不提供可直接嵌入的等价物（boss-agent-cli 的 SQLite 预算最接近，但绑定它自己的运行模型）。
- 证据留档：把原站响应、页面快照、观测时间、页码、请求参数一起保存；现有项目大多只输出归一化结果，原始响应要么不留、要么只在调试命令里暴露。
- 浏览器进程/端口归属校验与人工恢复：本项目已有专用 Chrome 与“断开调试连接再恢复”的机制，开源项目没有同等的安全边界。

**目前没有合适实现的能力：**

- BOSS 官方城市/职类/行业目录的权威、可版本化来源（现有码表均无出处或只有部分实证）。
- 对“安全验证页”的确定性识别：各家只能靠 code 37、页面路径、文本关键词或 DOM 特征组合，仍可能把验证页误判为空结果或网络错误。
- 跨平台统一的登录态管理（本次只研究 BOSS，但这是统一数据获取能力的长期缺口）。

**必须通过真实环境验证的能力：**

- code 37 / 页面跳转 / about:blank 的触发条件，以及扩展 CDP 与原生 CDP 的差异（第 5.3 节）。
- OpenCLI BOSS 分页在当前主站的行为（#2851 未合并说明现有实现可能取不满页）。
- mcp-jobs 详情页选择器是否仍匹配当前 DOM（其规则来自旧版页面）。
- 经验/薪资编码表哪一套正确（OpenCLI 与 mcp-jobs 冲突）。
- 城市码表是否完整、职类/行业目录是否可获得。
- Windows 11 上各项目的实际安装、焦点与进程行为。

## 9. 推荐实测项目及理由

### 推荐：boss-agent-cli（can4hou6joeng4/boss-agent-cli）

1. **为什么选它。** 它是本次候选中唯一同时具备“城市目录 + 多维筛选 + 详情 + 可恢复翻页 + 七键 JSON 信封 + 风险码停止 + 独立 profile”的项目，且 MIT、当天仍在发布（v4.0.0），12 月上旬连续发布多个版本；相比 OpenCLI 的 BOSS 适配器，它更接近“可直接供给业务的数据获取能力”，而不是“通用浏览器 CLI 的一个站点适配器”。
2. **哪些能力可以直接复用。** 只读的 search、detail、cities、schema 与 JSON 信封；风险码到错误码的映射；请求间隔与预算模型；crawl 的断点续跑思路（若要批量）。默认 --delay 30–60 与 code 37 的实测关系可以直接作为我们频率规则的对照。
3. **哪些能力需要我们补充。** 统一结果契约与错误码映射、原始响应与页面证据留档、平台暂停/恢复状态机、目录快照的版本与出处、Windows 下的端口/进程归属校验。它的七键信封只解决“输出结构”，不解决“证据与状态”。
4. **是否适合封装成统一 CLI。** 适合作为被包装的子进程：上层调用 boss search --json 等固定子命令并解析信封，不引入它的 MCP、AI、SQLite 投递追踪。但它本身是“平台专用 harness”，不是通用采集框架，因此应放在适配器层而不是编排层。
5. **是否能独立管理登录态。** 能。它支持独立 crawl chrome-profile、本地加密凭据、CDP 连接既有 Chrome，以及 existing-browser 只读通道；登录态与日常 Chrome 可以分离。
6. **是否可能出现我们此前遇到的浏览器问题。** **可能。** 它的主路径仍是 CDP；文档自己记录了 code 37 与节奏的关系，也明确“命中风险页立即停止、不用 CDP/patchright/Cookie 提取绕过”。它的优势是“遇到风险会停并留 checkpoint”，不是“不会遇到”。实测必须同时记录是否跳转、是否掉登录、code 37 出现时的请求序号与间隔。
7. **主要风险。** ①功能面大，容易把不需要的 AI/SQLite/投递能力带进运行边界；②patchright 与可选 hook（含 AntiDebug_Breaker）属于反检测能力，必须显式禁用，只走 CDP 只读路径；③仓库版本迭代快（v4.0.0 刚发布），契约可能变化；④其“真实账号节奏实测”是作者单方记录，需要复现；⑤Python/uv 依赖与 Windows 行为待实测。

### 第二顺位：OpenCLI

保留它作为对照的原因是浏览器架构完全不同（扩展 + chrome.debugger + daemon，不占用远程调试端口），且 CLI/JSON/退出码契约最成熟。实测时应只使用 boss search、boss detail、boss auth status/whoami 这些只读命令，观察：是否出现验证页、页面是否跳转、标签是否被复用/劫持、关闭命令行后是否残留窗口；同时验证 #2851 描述的分页问题。它的主要不足是 BOSS 能力面窄（无城市目录、无职类、无排序、行业仅 8 条）和 BOSS 适配器维护放缓。

### 其他候选为什么暂不选

- **mcp-jobs 2.0 分支**：已在本项目使用，继续作为现状基线保留；不适合作为新底座的原因是 MCP 强依赖、无 release、单日开发、城市/编码表有限且编码与 OpenCLI 冲突、详情选择器可能过期。
- **boss-zhipin-scraper**：最薄的 CDP 基线，适合作为“第二对照”或目录码表来源；但单脚本、无统一错误码、测试覆盖低，且 #30 显示其技术路线在 Windows 上存在未解决的 CDP/环境问题。
- **Enmani/boss-job-search**：状态机与“不把验证页当空结果”的设计值得借鉴，但能力天花板（只读当前页、无翻页/JSON 目录）和 Windows-only 重安装不适合作为底座。
- **jobpilot-cn / bosszp-crawler**：停滞或停更，且分别缺少 JSON/JD 与 License。
- **boss-cli / jason-haha**：技术路线越过正常获准边界（私有协议逆向 + 打码；反调试补丁 + 局域网 CDP），直接排除。
- **BossHunter**：能力与活跃度都够，但 PolyForm 非商业许可不符合我们“可修改、可分发”的预期，暂不投入。

## 10. 参考资料和源码链接

**源码（均按 2026-12-11 的 HEAD 固定）：**

- OpenCLI：<https://github.com/jackwener/OpenCLI>（HEAD 249b403e4ba5f3fd899fa94f8571237e4b9afcbf）；[BOSS 适配器](https://github.com/jackwener/OpenCLI/tree/249b403e4ba5f3fd899fa94f8571237e4b9afcbf/clis/boss)；[Browser Bridge 文档](https://github.com/jackwener/OpenCLI/blob/249b403e4ba5f3fd899fa94f8571237e4b9afcbf/docs/guide/browser-bridge.md)；[CDP 远程模式](https://github.com/jackwener/OpenCLI/blob/249b403e4ba5f3fd899fa94f8571237e4b9afcbf/docs/advanced/cdp.md)；[扩展 manifest](https://github.com/jackwener/OpenCLI/blob/249b403e4ba5f3fd899fa94f8571237e4b9afcbf/extension/manifest.json)；[错误类型](https://github.com/jackwener/OpenCLI/blob/249b403e4ba5f3fd899fa94f8571237e4b9afcbf/src/errors.ts)。
- mcp-jobs 2.0 分支：<https://github.com/mergedao/mcp-jobs/tree/fix/mcp-search-stability>（HEAD a689b2abee9664c78b1c02bcd30137d14ae74173）；[zhipin.ts](https://github.com/mergedao/mcp-jobs/blob/a689b2abee9664c78b1c02bcd30137d14ae74173/src/platforms/zhipin.ts)；[browser.ts](https://github.com/mergedao/mcp-jobs/blob/a689b2abee9664c78b1c02bcd30137d14ae74173/src/core/browser.ts)；[cdp.ts](https://github.com/mergedao/mcp-jobs/blob/a689b2abee9664c78b1c02bcd30137d14ae74173/src/core/cdp.ts)；[filters.ts](https://github.com/mergedao/mcp-jobs/blob/a689b2abee9664c78b1c02bcd30137d14ae74173/src/platforms/filters.ts)；[index.ts](https://github.com/mergedao/mcp-jobs/blob/a689b2abee9664c78b1c02bcd30137d14ae74173/src/index.ts)。
- boss-agent-cli：<https://github.com/can4hou6joeng4/boss-agent-cli>（HEAD 111f9ed639030de5eac4975e0dda81fa2749924f）；[平台风险边界](https://github.com/can4hou6joeng4/boss-agent-cli/blob/111f9ed639030de5eac4975e0dda81fa2749924f/docs/platform-risk.md)；[browser_client.py](https://github.com/can4hou6joeng4/boss-agent-cli/blob/111f9ed639030de5eac4975e0dda81fa2749924f/src/boss_agent_cli/api/browser_client.py)；[browser_source.py](https://github.com/can4hou6joeng4/boss-agent-cli/blob/111f9ed639030de5eac4975e0dda81fa2749924f/src/boss_agent_cli/api/browser_source.py)；[架构](https://github.com/can4hou6joeng4/boss-agent-cli/blob/111f9ed639030de5eac4975e0dda81fa2749924f/docs/architecture.md)。
- boss-zhipin-scraper：<https://github.com/eatmoreduck/boss-zhipin-scraper>（HEAD 1614843f8c05d8fd8f39af4b5071106ae2347227）；[boss_cdp_raw.py](https://github.com/eatmoreduck/boss-zhipin-scraper/blob/1614843f8c05d8fd8f39af4b5071106ae2347227/scripts/boss_cdp_raw.py)；[city_codes.json](https://github.com/eatmoreduck/boss-zhipin-scraper/blob/1614843f8c05d8fd8f39af4b5071106ae2347227/data/city_codes.json)。
- 其他：Enmani/boss-job-search（eeb0ea8）、to-real/jobpilot-cn（853d8cc）、meetchen/bosszp-crawler（2b9fe12）、1013503897/boss-cli（9923cf4）、jason-haha-69135/boss-zhipin-crawler（bbec837）、shengjidaguai-china/BossHunter。

**关键 Issue / PR：**

- OpenCLI [#1024 一次调用后掉登录](https://github.com/jackwener/OpenCLI/issues/1024)、[#1769 debugger 检测绕过（未合并）](https://github.com/jackwener/OpenCLI/pull/1769)、[#1757 无 debugger 模式（open）](https://github.com/jackwener/OpenCLI/issues/1757)、[#2192 页面自刷新](https://github.com/jackwener/OpenCLI/issues/2192)、[#2127 环境拒绝与登录失效分离](https://github.com/jackwener/OpenCLI/pull/2127)、[#2198 探针路由](https://github.com/jackwener/OpenCLI/pull/2198)、[#2291 恢复搜索与详情](https://github.com/jackwener/OpenCLI/pull/2291)、[#2851 BOSS 分页修复（open）](https://github.com/jackwener/OpenCLI/pull/2851)、[#2887 求职端聊天读取（open）](https://github.com/jackwener/OpenCLI/pull/2887)、[#683 Windows 搜索 Network Error](https://github.com/jackwener/OpenCLI/issues/683)、[#2364 标签劫持](https://github.com/jackwener/OpenCLI/issues/2364)、[#2167 后台窗口抢焦点](https://github.com/jackwener/OpenCLI/issues/2167)。
- mcp-jobs [#11 封号风险询问](https://github.com/mergedao/mcp-jobs/issues/11)。
- boss-zhipin-scraper [#30 Windows CDP 检测与 code 37](https://github.com/eatmoreduck/boss-zhipin-scraper/issues/30)、[#99 职类码表 PR](https://github.com/eatmoreduck/boss-zhipin-scraper/pull/99)。

**本项目既有记录：**

- [BOSS 专用窗口与人工恢复](../../../.agents/notes/implemented/architecture/2026-12-09-BOSS专用窗口与人工恢复.md)
- [BOSS 安全验证断开调试连接交付记录](../../../dev-tasks/archive/delivered/2026-12-09-BOSS安全验证断开调试连接.md)
- [招聘公开列表与增量验证](../招聘公开列表与增量验证.md)（2026-12-01 BOSS access_restricted 与暂停记录）
- [BOSS 适配器状态](../../../platform-data/src/platform_data/adapters/boss.json)（access.paused，目录状态全部 unknown）
- [信息发现子系统调用约束](../../subsystems/信息发现.md#调用约束与恢复)

**方法与局限：** 本报告只读取公开源码、README、Issue/PR 与 git 历史，未执行任何候选项目，未访问 BOSS 页面。Star/Fork/Issue 数量为快照；Issue 中的用户描述、PR 中的技术分析均为第三方陈述，未获维护者复核的已标注。凡不能由源码、文档、测试或可复核运行记录确认的能力，均按“未确认”处理。下一阶段的实测结论应回填本页或另立记录，并保留原始响应与观测时间。
