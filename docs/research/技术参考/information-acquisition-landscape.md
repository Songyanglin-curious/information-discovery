# 信息搜索与获取能力选型

> 2026-12-01 归入技术参考。当前研发先验证招聘数据源和增量发现，文中通用工具是当时调研建议。

2026-12-01｜面向 Information Discovery 的第三层选型。试用范围见[决策摘要](信息获取选型摘要.md)。

## 1. 研究结论

建议采用混合方案。让 **Brave Search API** 承担公开网页广域检索，让 **GitHub REST API 与原生 RSS/Atom，经 Miniflux 纳管** 提供可追踪的事件，让 **Crawl4AI** 读取少数需要核验的公开网页。**Exa** 作为语义探索对照，只在能带来独有且可验证的线索时增加调用。研究产物沿用现有任务、结果和证据约定，本地查询先复用 SQLite。招聘已有独立实测路径，使用开源岗位快照扩展候选，使用已验证的雇主官网及招聘平台采样确认。 [项目架构](../../architecture.md) · [招聘工具实测](../招聘公开列表与增量验证.md#招聘信息获取工具的实际组合)

广域搜索最有价值的产出是可继续追查的来源。持续发现最依赖稳定条目标识、源时间和可回填窗口。未知探索则需要多入口、来源之间的转引和人工判断。一次购买多个搜索接口很容易增加重复结果。应先量化第二种搜索方式发现的独有证据，再决定预算。

以下区分三种证据。**实测**来自现有搜索与公开接口的小样本或本地内存测试。**文档**来自接口、源码、发布页或供应商报价。**判断**是基于能力与项目约束的试用建议。供应商宣称的索引规模、效果和延迟没有独立复核。费用是当日公开美元标价，未含税、网络、模型和人力。

## 2. 能力分类

| 能力 | 输入 → 产出 | 主要限制 |
| --- | --- | --- |
| 广域网页搜索 | 查询或主题 → 候选 URL、域名、片段和部分时间线索 | 相关性排序和时间筛选只覆盖供应商已索引的页面。 |
| 语义检索与来源扩展 | 自然语言意图 → 相关文档、主题词和待追查来源 | 相似度只能决定调查顺序。来源质量和新颖性需要另行核验。 |
| 网页内容提取 | 已知 URL → 正文、链接、结构字段和提取状态 | 动态渲染、登录、站点规则和模板变化影响完整性。 |
| 订阅与差异监控 | 已知信息源或页面 → 新条目、版本差异和通知 | 流有保留窗口，网页差异需要筛选噪声与解释变化。 |
| 专业数据源 | 仓库、站点、市场或领域参数 → 结构化对象和事件 | 各自定义时间、权限、翻页和删除语义。覆盖随平台边界变化。 |
| 本地查询 | 已收集证据 → 全文命中、语义命中、元数据过滤 | 只能从已有证据召回结果。 |

## 3. 候选清单

| 方向 | 优先进入验证 | 条件候选 |
| --- | --- | --- |
| 外部搜索 | Brave Search API、Exa | SearXNG 用于开源基线，Tavily 用于搜索与正文一站式对照，SerpApi 用于指定引擎和地区的 SERP。 |
| 内容提取 | Crawl4AI | Firecrawl、Jina Reader、Apify。已有明确站点且需要持久队列和复杂恢复时看 Crawlee。 |
| 信息流与监控 | 原生 RSS/Atom、Miniflux | feedparser 用于轻量解析，RSSHub 用于补缺失订阅，changedetection.io 用于无流关键页面，FreshRSS 和 Huginn 按既有运维条件选择。 |
| 本地索引 | SQLite，按实测决定是否加 FTS5 | Meilisearch、Typesense、OpenSearch。 |
| 专业源 | GitHub Releases/Search、Hacker News、arXiv | Hugging Face Daily Papers、Forem、GDELT、SEC EDGAR、Product Hunt、OpenAlex、Greenhouse/Lever。招聘平台沿用 mcp-jobs，使用边界见[来源登记](../../source-registry.md)。 |

## 4. 重点项目

### 网页搜索与语义探索

- **Brave** 的 Web 接口提供每页最多 20 条和页号 0～9，可用 `more_results_available` 提前停止。支持 `country`、`search_lang` 和 `freshness` 日期窗口。它有自己的网页索引，适合作为广域搜索主路。这里的日期筛选可用于定位候选，原文发布时间仍需核验。Web 结果主要是 URL 与摘要，LLM Context 返回供模型阅读的内容块。公开标准条款只允许为运行应用而临时保存搜索结果，并限制再分发及用于评估 AI 模型或服务等用途。对照试验先核验适用订阅条款，持久证据从获准访问的源站取得。 [Web API](https://api-dashboard.search.brave.com/app/documentation/web-search/query) · [条款](https://api-dashboard.search.brave.com/documentation/resources/terms-of-service)
- **Exa** 提供不同成本的相关性和深度检索模式，支持域名及部分分类的发布日期过滤，并能返回 highlights 或正文。对陌生领域可先从自然语言目标找到研究、项目主页和术语，再由 Codex 选择追查方向。搜索参考公开 `numResults`，常规接口没有供持续追踪的游标。Monitors 可作为托管的主题重复搜索，其发现月份或首次报告时间需要与源发布时间独立记录。People、Company 类别有日期参数限制。 [Search 参数](https://exa.ai/docs/reference/search) · [Monitors API](https://exa.ai/docs/reference/monitors/create-a-monitor)
- **SearXNG** 提供元搜索和统一输出，自托管可配置可用上游与 JSON 格式。其 Bing 适配器源码明确提示上游可能限制翻页和时间范围，API 文档里的 `pageno`、`time_range` 取值因此不能当作所有引擎的保证。它适合做免费基线，但应记录实际参与的上游、失败和域名重合度。 [Search API](https://docs.searxng.org/dev/search_api.html) · [Bing 适配器源码](https://github.com/searxng/searxng/blob/master/searx/engines/bing.py)
- **Tavily** 在搜索响应中可附上抽取正文，适合验证合并两步是否减少总成本。官方接口允许未知发布日期的结果穿过日期窗口，除非显式设 `filter_by_published_date`。返回的 `published_date` 可能表示发布或更新的估计。严格筛选也可能丢失有效页面，需同时量化时间验证通过率和漏报。 [Search API](https://docs.tavily.com/documentation/api-reference/endpoint/search)

### 网页提取与持续发现

- **Crawl4AI** 的 Playwright 路径支持动态渲染、等待、会话与抽取策略，`arun_many()` 的调度器负责并发和内存，源码显示按域控制节奏并对配置的状态码退避。缓存可省重复提取，但版本更新、断点和跨轮次去重需由调用方记录。优先用于公开文档与允许访问的动态页面，保留原 URL、提取时间、失败原因和足以核验的原文片段。 [批量调度](https://docs.crawl4ai.com/advanced/multi-url-crawling/) · [调度器源码](https://github.com/unclecode/crawl4ai/blob/main/crawl4ai/async_dispatcher.py) · [缓存模式](https://docs.crawl4ai.com/core/cache-modes/)
- **Firecrawl** 的托管 API 能把搜索结果或 URL 变成 Markdown、JSON 或页面差异。Crawl 异步结果用 `next` 分页，终止须查状态，失败或取消也可能带 `next`。Change Tracking 在再次取样时比较快照，调度监控是另一个能力。自托管 Compose 含 API、队列、浏览器和多个存储服务，托管与自托管应按不同能力表验收。首轮选型没有理由同时维护这套服务和 Crawl4AI。 [Crawl](https://docs.firecrawl.dev/features/crawl) · [Change Tracking](https://docs.firecrawl.dev/features/change-tracking) · [自托管源码说明](https://github.com/firecrawl/firecrawl/blob/main/SELF_HOST.md) · [版本差异](https://docs.firecrawl.dev/contributing/open-source-or-cloud)
- **Miniflux** 接收原生订阅并通过 REST 查询。条目 API 支持 `offset`/`limit`、`changed_after` 和 `published_after` 等过滤。存储层按 `feed_id`、条目 hash 查重，更新条目时保留原有发布时间。拉取按更新时间排序时，同一秒的条目应留重叠窗口并用 ID 去重，跨源仍需按原站标识或内容归并。RSSHub 可把特定来源转成流，只有关键页面缺原生流且无合理 RSSHub 路由时才加页面监控。 [API](https://miniflux.app/docs/api.html) · [条目存储源码](https://github.com/miniflux/v2/blob/main/internal/storage/entry.go) · [RSSHub 路由](https://docs.rsshub.app/routes/)

### 本地检索与来源优先级

- **SQLite FTS5** 自带全文索引、BM25、前缀和 trigram；业务元数据可用 SQL 过滤。实测 Python 自带 SQLite 3.50.4 在无空格中文句子里，默认 `unicode61` 对「框架」「智能体」均未命中，trigram 对三字「智能体」命中、两字「框架」未命中，`LIKE` 对两者均命中。小规模可用 SQL 制作基线，实际语料再决定分词、短查询回退或外部索引。该样例不能给出性能或中文相关性排名。 [FTS5](https://www.sqlite.org/fts5.html)
- **GitHub** 优先用 Releases API 或 Releases Atom 跟踪已知项目，用 Search 发掘候选，再看项目文档、发布资产和版本风险。Search 每次查询最多给出 1,000 项，动态结果翻页可能漂移，且 `pushed_at` 表示仓库推送而非发版。已知项目拉取用条件 HTTP 与重叠窗口。小样本已见首次 200 和 ETag 条件请求 304。 [Search](https://docs.github.com/en/rest/search/search) · [Releases](https://docs.github.com/en/rest/releases/releases) · [调用建议](https://docs.github.com/en/rest/using-the-rest-api/best-practices-for-using-the-rest-api)

## 5. 统一能力对比

下表将能力与维护分开。中文列描述可用机制或覆盖边界，商业搜索排序和中文正文抽取质量仍需实测。分页涵盖搜索结果、事件读取或任务结果，各栏注明对象。自托管方案的直接成本是依赖、主机、存储与运维时间，有上游收费时另计。SaaS 为商业条款，购买前要核对长期留存、再发布和数据地域。抓取工具的开源许可只管工具代码，页面与接口数据权利按原来源判断。AGPL 软件若修改后提供网络访问，复核相应源码提供义务。

### 外部搜索

| 候选 | 覆盖、方式与内容 | 时间与分页 | 中文与接入 | 部署、成本和工程判断 |
| --- | --- | --- | --- | --- |
| Brave Search API | 自有索引，关键词、站点查询和网页/新闻等类别，摘要与独立 Context | freshness 窗口，公开 Web 页号 0～9，相关性为主，无增量游标 | 地区与语言参数，中文待测；HTTP、官方 MCP | SaaS，Search $5/千次，每月 $5 额度，50 请求/秒。接入低，须核对存储权。 [价格](https://api-dashboard.search.brave.com/documentation/pricing) · [Web](https://api-dashboard.search.brave.com/app/documentation/web-search/query) · [MCP](https://github.com/brave/brave-search-mcp-server) |
| SearXNG | 多上游关键词和分类，来源与片段随引擎变化 | 相对时间、页号依引擎，无统一增量或稳定顺序 | 语言和引擎可配，受上游覆盖限制；HTTP JSON 或命令行 HTTP 客户端 | Linux/Docker 自托管，无软件按次费，预算取决于上游和实例。运维重点是引擎变化、访问条件和失败率。 [接口](https://docs.searxng.org/dev/search_api.html) |
| Tavily | 通用、新闻、金融和按域检索，搜索可带抽取稿，另有 Extract/Map/Crawl | 日期窗口和缓存年龄，`max_results` 控制规模，Search 无公开翻页游标 | 可偏好或筛语言与国家，中文待测；HTTP、Python/JS、MCP | SaaS，免费 1,000 credits/月，按量 $0.008/credit，基础及进阶搜索各 1/2 credits，免费组 100 RPM，端点另有限制。省接入工作，搜索与提取应分别验证。 [计费](https://docs.tavily.com/documentation/api-credits) · [限频](https://docs.tavily.com/documentation/rate-limits) · [接口](https://docs.tavily.com/documentation/api-reference/endpoint/search) · [条款](https://www.tavily.com/terms) |
| Exa | 网页与特定数据分类，语义检索、深度查询，返回链接、片段或正文 | 发布窗口，部分模式支持索引时间过滤；`numResults` 和 Monitor，无常规 Search 游标 | 中文相关性待测；HTTP、Python/JS、官方 MCP | SaaS，Starter 每月 $10 加一次性 $10 入门奖励，10 QPS；lite/auto $4/$7 每千次，deep $12 每千次，基础定价包含每次最多 10 个结果，单独 Contents $1/千页起。接入低，国际语义发现价值需对照。 [价格](https://exa.ai/pricing) · [额度](https://exa.ai/docs/admin/billing) · [接口](https://exa.ai/docs/reference/search) · [MCP](https://exa.ai/mcp) |
| SerpApi | 搜索引擎 SERP，Google 网页/新闻等接口以及指定引擎，结构化摘要 | Google 例用 `tbs` 与 `start`、`serpapi_pagination.next`，依上游，无增量 | `hl`、`gl` 和地点参数，中文及目标引擎待测；HTTP、SDK | SaaS，免费 250 次/月、50 次/小时；Starter $25/1,000 次/月、200 次/小时。适合验证单引擎、地区缺口，术语化 SERP 与正文需要两步。 [价格](https://serpapi.com/pricing) · [Google API](https://serpapi.com/search-api) · [条款](https://serpapi.com/legal) |

### 内容提取

| 候选 | 覆盖、方式与内容 | 时间、批量、恢复 | 中文与接入 | 部署、成本和工程判断 |
| --- | --- | --- | --- | --- |
| Crawl4AI | URL/站内深度遍历，静态和浏览器动态，Markdown、CSS/XPath 或 LLM 结构抽取 | 批处理流和域名限速、缓存、调度器退避。项目负责跨任务续跑、历史版本 | 能读取中文正文，质量需按站测；Python SDK、CLI、Docker API | Windows/Linux Python + 浏览器或 Docker。开源无请求费，主要是浏览器资源、升级和提取规则。 [文档](https://docs.crawl4ai.com/) · [批处理](https://docs.crawl4ai.com/advanced/multi-url-crawling/) |
| Firecrawl | 搜索、Map、Scrape、Batch、Crawl，动态操作及 Markdown/JSON | 异步状态、结果页、Webhook；托管差异与 Monitor，逐计划确认并发和恢复 | 中文质量待测；HTTP、SDK、CLI、MCP | 云免费 1,000 credits/月，Hobby $19/月 5,000 credits；基本 1 页 1 credit，JSON 等加 4 credits/页。免费计划 Scrape 10 RPM、Crawl 2 RPM。Linux/Docker 自托管，Windows 可考虑 Docker Linux 容器。自托管运维较重。 [价格](https://www.firecrawl.dev/pricing) · [限频](https://docs.firecrawl.dev/rate-limits) · [自托管](https://github.com/firecrawl/firecrawl/blob/main/SELF_HOST.md) |
| Jina Reader | `r.jina.ai` 按 URL 返回清洗稿，能选择引擎和格式；`s.jina.ai` 是另一个搜索端点 | 通用读取单 URL，缓存参数，无通用任务游标、调度、增量历史和恢复 | 读中文页面需实测；HTTP、官方 MCP | 云 Reader 无密钥 20 RPM，免费/付费 key 500 RPM，按输出 token 计量。官网称新 key 含 1,000 万免费 tokens，当前充值单价待仪表板确认。开源源码可自行部署，Windows 原生待验。低接入，外发 URL 须审查。 [Reader](https://jina.ai/reader/) · [价格](https://jina.ai/api-dashboard/pricing/) · [限频](https://jina.ai/api-dashboard/rate-limit/) |
| Apify | SaaS Actor 目录，按 Actor 选择 HTTP/浏览器与结构输出，适合明确的领域目标 | 排程、运行 ID、Webhook、Dataset 分页，恢复和增量由特定 Actor 决定 | 取决于 Actor；HTTP、SDK、CLI、MCP | Free $5 用量，Starter $19/月起，两者 $0.20/CU，部分 Actor 另按事件收费；并发分别 5/32。云从 Windows/Linux 调用，本地可运行自有 Actor 容器。验收每个 Actor 的有效产出与授权。 [价格](https://apify.com/pricing) · [限制](https://docs.apify.com/account/limits) · [运行](https://docs.apify.com/actors/running/runs-and-builds) |
| Crawlee | 给定入口的 HTTP/Playwright/Puppeteer 队列，提取规则由项目提供 | RequestQueue 按 `uniqueKey` 区分任务，可保存进度并重试；没有发布增量 | 中文取决于页面及规则；Node.js SDK，另有 Python 项目 | 自托管，Windows/Linux Node 与浏览器或 Docker，无软件按次费。擅长明确的站点任务，实装工作量高。 [RequestQueue](https://crawlee.dev/js/api/core/class/RequestQueue) · [源码与发布](https://github.com/apify/crawlee/releases) |

### 订阅与页面监控

| 候选 | 覆盖、方式与内容 | 时间、分页与去重 | 中文与接入 | 部署、成本和工程判断 |
| --- | --- | --- | --- | --- |
| RSSHub | 已知站点或账号按路由产出 RSS/Atom；结合站点声明和 Radar 候选发现；正文/摘要由路由决定 | 按路由缓存与时间字段，回溯一般受上游窗口限制，调用方按 GUID/原文来源去重 | 有大量中文站点路由，登录及稳定性按路由验证；HTTP feed | Linux/Docker 自托管免软件按次费，路由升级和依赖维护中等。仅启用访问获准的路由。 [官方文档](https://docs.rsshub.app/) |
| Miniflux | 拉取 RSS/Atom 等订阅，存条目与可选网页正文 | 轮询、日期和 offset 分页，条目内去重；跨源与长期归档需第二层 | 读取中文无语言门槛；REST、CLI 管理，有集成通知；中文搜索质量待测 | Linux/容器加 PostgreSQL，自托管免软件费，需备份与监控源失败。 [API](https://miniflux.app/docs/api.html) · [配置](https://miniflux.app/docs/configuration.html) |
| FreshRSS | RSS/Atom 阅读与管理，视配置获取全文 | Cron 刷新；兼容 Google Reader API 以 continuation 分页，保留期和条目标识依源与配置 | 读中文；Web UI、兼容 REST API、CLI 管理 | PHP + SQLite 或外部 DB，Linux/Docker 自托管免软件费。已有实例时可替 Miniflux，先验证变更查询语义。 [接口](https://freshrss.github.io/FreshRSS/en/developers/06_GoogleReader_API.html) |
| changedetection.io | 已知 URL 快照、可选浏览器、CSS 等筛选、差异通知 | 周期可调、快照历史与差异，事件时间是检测时间；按 watch 读历史，重复噪声需配置 | 中文页面可做文本比较；REST、通知/Webhook | Docker/Python 自托管，动态页可加浏览器，官网托管 $8.99/月。只给没有可靠订阅的重点页配 watch。 [API](https://changedetection.io/docs/api_v1/) · [托管](https://changedetection.io/) |
| Huginn | Website/RSS/Webhook 等 Agent 产生和转发可配置事件 | 调度、Agent 内存及唯一事件策略因类型而异，无统一全局增量或分页 | 中文文本随解析器；Web UI、Webhook、可写自有 Agent | 自托管 Ruby/Rails、数据库和 worker，免软件费，定制与运维较高。 [Website Agent 源码](https://github.com/huginn/huginn/blob/master/app/models/agents/website_agent.rb) |
| feedparser | 解析已有 RSS/Atom，输出条目和源元数据 | 暴露 ETag/Last-Modified 与 304，调度、存储、跨轮去重及分页均交调用方 | 解析中文需看源编码；Python 库 | Windows/Linux 本地，免软件费。适合少量源的轻量方案，源规模一大要核算运维。 [条件请求](https://feedparser.readthedocs.io/en/latest/http-etag.html) |

### 本地索引

| 候选 | 检索与内容范围 | 更新、过滤与分页 | 中文与接入 | 部署与成本 |
| --- | --- | --- | --- | --- |
| SQLite FTS5 | 现有证据全文，BM25/前缀/trigram；无内置向量或混合检索 | 事务更新，SQL 元数据过滤，可用业务 ID 分页；正文保留在本地证据表 | 默认中文无可靠词切分，短词需回退或预分词；Python/SQL/CLI | 嵌入，免软件费和服务进程；最省维护。 [FTS5](https://www.sqlite.org/fts5.html) |
| Meilisearch | 本地文档全文、语义、混合检索，可接 embedding | 文档 upsert 走任务队列，支持过滤与分页 | 中文分词和排序用项目语料验收；HTTP/SDK，有 MCP | CE 可自托管二进制或 Docker，云 $20/月起、14 天试用；外部 embedding 和新增服务需计价。 [混合检索](https://www.meilisearch.com/docs/capabilities/hybrid_search/getting_started) · [托管报价](https://www.meilisearch.com/pricing) |
| Typesense | 本地文档全文、向量、混合 | 单条 upsert、批量 import、过滤与分页 | 可配置 `zh` locale，效果需测；HTTP/SDK | 自托管 Linux/Docker，云按配置计价，向量占用内存。 [向量](https://typesense.org/docs/latest/api/vector-search.html) · [多语言](https://typesense.org/docs/guide/locale.html) · [云报价](https://typesense.org/pricing/) |
| OpenSearch | 本地索引全文、k-NN、神经和混合检索 | Bulk、过滤和 `search_after`，深分页可配 PIT | 可配 SmartCN 或 ICU，效果需测；REST/SDK | Linux/Docker，自托管 Apache 许可，JVM、插件、备份与升级成本高。 [混合检索](https://docs.opensearch.org/latest/vector-search/ai-search/hybrid-search/index/) · [插件](https://docs.opensearch.org/latest/install-and-configure/additional-plugins/index/) |

### 专业数据源和来源发现

| 入口 | 值得获取的内容 | 时间、分页、限制与选型判断 |
| --- | --- | --- |
| GitHub | 用 Topics、搜索和文档链接发现仓库与组织；用 Releases、Tags、仓库元数据和项目文档核查版本 | HTTPS JSON/Atom、GitHub CLI；GitHub REST 匿名一般 60 次/小时，搜索另限，本次匿名仓库搜索头为 10 次/分钟。翻页读 `Link`，更新可用 ETag，发布和推送时间分别使用。中文 README 可命中部分项目，Topics 有语言与标注偏差。数据再利用看仓库及 API 条款。 [接口](https://docs.github.com/en/rest/search/search) · [频控](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api) |
| Hacker News、Forem | HN 的 top/new/show 列表与 item API 发现社区、项目和作者，Forem 的站点/API 发现文章、作者和标签 | HN 热门列表有限，排名会漂移，条目有 Unix 时间，外链正文要回原站，官方 API 说明当前无请求上限。Forem 文章支持页号和按标签读，实例设置不同，盯具体作者或社区时优先用其公开流。英文占主导，补中文需登记中文社区原生流。 [HN API](https://github.com/HackerNews/API) · [Forem API](https://developers.forem.com/api/) |
| arXiv、OpenAlex、Hugging Face Papers | 预印本元数据、论文关联、作者及机构、社区论文榜；从论文回链到实验材料和代码 | arXiv API 支持日期排序、分页，遵循其 3 秒间隔和单连接建议。OpenAlex 大结果集用 cursor，深分页需免费 key，按现行额度核算；其索引与条目更新存在滞后。HF Daily Papers 的社区时间和论文时间有差异，公开 JSON 实测可读，接口长期稳定性待验。原语种和全文权限随论文来源。 [arXiv API](https://info.arxiv.org/help/api/user-manual.html) · [OpenAlex 身份认证](https://help.openalex.org/api/authentication/) · [HF Daily Papers](https://huggingface.co/papers) |
| 行业新闻、GDELT、SEC EDGAR 与 Data.gov | 媒体、公司工程博客、监管和行业机构优先用原生流或更新 API。GDELT 可发现跨语言新闻来源，EDGAR 提供美股公司披露，Data.gov 提供开放数据目录 | GDELT 提供约 15 分钟更新的新闻事件数据，适合聚类后查原文，转载和时间语义需去重。EDGAR 以申报记录和档案为证据，按公平访问政策；Data.gov 是目录，各数据集许可和更新节奏不同。都应先按目标行业取小样本。 [GDELT](https://www.gdeltproject.org/data.html) · [EDGAR API](https://www.sec.gov/search-filings/edgar-application-programming-interfaces) · [Data.gov API](https://data.gov/developers/apis/) |
| Product Hunt | 产品发布、分类、评论、创建者与项目站点，可作市场线索 | 需要 token，GraphQL 支持分页和筛选；官方默认不允许未经许可的商业用途，商业试用须先获许可。时间表示站内发布，热门排序衡量平台反响。中文市场代表性低。 [Product Hunt API](https://api.producthunt.com/v2/docs) |
| Greenhouse Job Board、Lever Postings | 已知雇主公开职位。Greenhouse 支持取内容与 `updated_at`，Lever 输出职位列表及申请 URL | 公共职位 GET 接口，但需已知 board/site。Lever 支持 `skip`/`limit`；Greenhouse 公开列表缺少面向全市场的增量游标，两者可在允许范围内比较快照，区分撤下与抓取失败。适合登记目标公司，国内招聘平台覆盖待另证。 [Greenhouse](https://docs.greenhouse.io/job-board.html) · [Lever](https://github.com/lever/postings-api) |
| mcp-jobs 2.0.0 | 项目现有关键词列表和详情，验证过 BOSS 与猎聘，智联作为补充 | 时间语义和稳定排序不足。项目已有平台会话、调用频率、暂停和恢复约束。开放式搜索可找企业公开招聘页，企业公开职位接口可覆盖已知雇主，平台内结果仍需平台授权与接口。 [项目调用约束](../../subsystems/信息发现.md#调用约束与恢复) |

### 发布与许可快照

开源版本采用公开 GitHub `releases/latest` 或项目发布历史，发布时间按 UTC 日期。标为无 release 的项目给文档构建或源码包版本。下表 Issues 是 GitHub API 的开放对象计数，可能包含 PR，只衡量待处理量级；结合最近推送和发布间隔判断维护风险。SaaS 的后台版本通常未公开，维护证据为现有官方接口、计费资料与可用发布说明，支持响应和语言质量待试用。

| 项目 | 最新公开版本或构建 | 维护信号及许可 |
| --- | --- | --- |
| SearXNG | 2026.11.30+ac80ddb03，官方文档构建，无 GitHub release | 11-30 推送，214 开放项；AGPL-3.0-or-later。 [仓库](https://github.com/searxng/searxng) · [文档构建](https://docs.searxng.org/dev/search_api.html) |
| Firecrawl | v2.11.0，06-19 | 12-01 推送，853 开放项，发布版本与主分支和托管功能有时间差；源码 AGPL-3.0，云另计。 [发布](https://github.com/firecrawl/firecrawl/releases) · [云与开源](https://docs.firecrawl.dev/contributing/open-source-or-cloud) |
| Crawl4AI | v0.9.6，11-20 | 11-30 推送，373 开放项；Apache-2.0，使用时复核仓库的署名说明。 [发布](https://github.com/unclecode/crawl4ai/releases) · [许可](https://github.com/unclecode/crawl4ai/blob/main/LICENSE) |
| Jina Reader | package.json 0.5.0，无 GitHub release | 源码记录最近推送 05-22，39 开放项；Apache-2.0，云服务另计。 [源码版本](https://github.com/jina-ai/reader/blob/main/package.json) · [仓库](https://github.com/jina-ai/reader) |
| Crawlee | v3.18.2，09-29 | 12-01 推送，125 开放项；Apache-2.0，本地框架和 Apify 云是两种部署。 [发布](https://github.com/apify/crawlee/releases) |
| RSSHub | v2026.12.1-8801.g12d4d38，12-01 | 12-01 推送，16 开放项；AGPL-3.0，仍需监测所选路由。 [发布](https://github.com/DIYgod/RSSHub/releases) |
| Miniflux | 2.3.6，11-29 | 11-29 推送，292 开放项；Apache-2.0。 [发布](https://github.com/miniflux/v2/releases) |
| FreshRSS | 1.31.0，11-23 | 11-30 推送，690 开放项；AGPL-3.0。 [发布](https://github.com/FreshRSS/FreshRSS/releases) |
| changedetection.io | 0.71.1，11-30 | 11-30 推送，380 开放项；Apache-2.0，托管另计。 [发布](https://github.com/dgtlmoon/changedetection.io/releases) |
| Huginn | v2026.11.30，11-29 | 11-30 推送，689 开放项；MIT。 [发布](https://github.com/huginn/huginn/releases) |
| feedparser | v6.0.14，07-30 | 11-02 推送，127 开放项；代码和测试 BSD 三条款，文档另列。 [发布](https://github.com/kurtmckee/feedparser/releases) · [许可](https://github.com/kurtmckee/feedparser/blob/main/LICENSE) |
| Meilisearch | v1.59.0，11-30 | 11-30 推送，322 开放项；社区版 MIT，LMDB 需同时考虑 OpenLDAP 许可，EE 有 BUSL-1.1/商业约束。 [发布](https://github.com/meilisearch/meilisearch/releases) · [许可](https://github.com/meilisearch/meilisearch/blob/main/LICENSE) |
| Typesense | v30.2，04-19 | 11-27 推送，951 开放项，活跃分支和稳定发布不同步；服务端 GPL-3.0，SDK/云另核。 [发布](https://github.com/typesense/typesense/releases) |
| OpenSearch | 3.10.1，11-24 | 12-01 推送，3,412 开放项；Apache-2.0，需匹配插件版本。 [发布](https://github.com/opensearch-project/OpenSearch/releases) |
| SQLite / FTS5 | 3.54.1，10-16；本地探针运行时 3.50.4 | SQLite 与 FTS5 属公有领域，系统运行库随 Python 构建变化。 [发布](https://www.sqlite.org/changes.html) · [许可](https://www.sqlite.org/copyright.html) |
| Brave / Tavily / Exa / SerpApi / Apify | SaaS 内部构建未公开，HTTP API 路径和公开文档可核 | 依各自商业条款，优先核对凭据、可留存字段和下游使用。SDK、MCP、Actor 的开源许可与服务使用许可分别核对。 [Brave 条款](https://api-dashboard.search.brave.com/documentation/resources/terms-of-service) · [Tavily 条款](https://www.tavily.com/terms) · [Exa 条款](https://exa.ai/terms) · [SerpApi 条款](https://serpapi.com/legal) · [Apify 条款](https://docs.apify.com/legal/general-terms-and-conditions) |

### 单位信息成本

计数单位是**人工复核通过的独有证据**。每条证据对应具体的结论、新发布或新方向，并可回到原始来源。同一发布的 Atom、API、转载和正文算一个事件，内容实质更新可另算。记录两种成本分别计算。现金成本包括查询、抽取、浏览器运行、模型和主机增量开销。全成本用现金加审核和运维工时乘内部时薪。没有通过证据的批次记录零产出，单条成本记为不可计算。

| 同一任务的假设用量 | 可推导的账面费用 | 若人工确认 10 条独有证据 |
| --- | --- | --- |
| Brave 20 次 Web + 本地 Crawl4AI 取 20 页 | 搜索 $0.10，另计本地取页和工时 | 仅搜索 $0.010/条。 |
| Tavily 20 次 basic + 20 次成功的 basic Extract | 24 credits，超额按量价约 $0.192 | 约 $0.0192/条，未含审核。 |
| Exa 20 次 auto，均不超过 10 个结果，另取 20 页单独 Contents | $0.14 + $0.02 = $0.16；如果 Search 已含足够正文，则无须追加 Contents | 约 $0.016/条，未含审核。 |
| Brave 主路后加 20 次 Exa auto，实得 2 条主路没有的证据 | 增量搜索 $0.14，另计补读与复核 | 增量 $0.070/条。 |

这些是未抵扣免费额度的情景算式，保持相同通过条数是为了比较计费口径，三个服务均未实测产出。如果主路已有相同证据，增量价值为零。低频订阅虽然没有按次费用，也要记录失败排查、噪声处理与重复核验时间。

## 6. 三类场景验证

### 场景 A｜调查成熟的 AI Agent 开发框架

先以中英文搜索开发框架和工作流，再用 GitHub 仓库检索找候选，最后按项目打开发布和文档。中文查询发现了有中文手册的 Go 框架 **Eino**，官方发布页有 v0.9.23。GitHub 搜索用 `topic:agent-framework pushed:>=2026-10-01`，按 updated 降序，每页 3 条，两页 HTTP 200、返回翻页链接，样本包含 HKUDS/nanobot 和多个小仓库。该榜单对找线索有帮助，不能直接形成 SDK 成熟度排序。 [Eino 手册](https://www.cloudwego.io/zh/docs/eino/) · [Eino 发布](https://github.com/cloudwego/eino/releases/tag/v0.9.23) · [GitHub 搜索定义](https://docs.github.com/en/rest/search/search#search-repositories)

| 复核候选 | 实际找到的一手证据 | 适合追问的场景 |
| --- | --- | --- |
| LangGraph | PyPI 核心包 1.2.24，文档可核验图状态 checkpoint。仓库 Latest 是 CLI 发布，因此以包发布交叉确认。 | 带人工介入与恢复的工作流。 [PyPI](https://pypi.org/project/langgraph/) · [持久化](https://docs.langchain.com/oss/python/langgraph/persistence) |
| OpenAI Agents SDK | 公开 Releases 返回 v0.26.1，文档可核验 handoff 与 tracing。 | 工具调用、转交和运行追踪。 [发布](https://github.com/openai/openai-agents-python/releases/tag/v0.26.1) · [Handoffs](https://openai.github.io/openai-agents-python/handoffs/) · [Tracing](https://openai.github.io/openai-agents-python/tracing/) |
| Pydantic AI | GitHub 最新 release v2.77.0，官方文档说明类型化工具及结构化输出。 | Python 数据契约与结果校验。 [发布](https://github.com/pydantic/pydantic-ai/releases/tag/v2.77.0) · [官方文档](https://pydantic.dev/docs/ai/overview/) |
| Microsoft Agent Framework | GitHub 最新 release 为 `python-1.26.0`，官方 checkpoint 文档展示工作流恢复，另有 .NET 表面。 | 已用 Microsoft 技术栈且需要工作流持久化的团队。 [发布](https://github.com/microsoft/agent-framework/releases/tag/python-1.26.0) · [检查点](https://learn.microsoft.com/en-us/agent-framework/user-guide/workflows/checkpoints?pivots=programming-language-python) |

**实测结论。** 已跑通广域候选到官方证据的路径，得到四条有版本和能力依据的候选记录，以及 Eino 这一额外地区和语言入口。使用的是会话搜索和公开源码/API，Brave、Exa 的相对召回未经实测。项目是否成熟还需由维护者结合 API 稳定性、依赖、升级和真实项目约束判断，当前样本不构成框架榜单。

### 场景 B｜追踪 AI Agent 项目的重要更新

首批可登记 5 个项目流，其 Atom 地址均返回 HTTP 200，其中列表后四个流各返回 10 条。LangGraph 流首条是 CLI，Pydantic AI 首条是 clai2 的 bleeding 构建。来源清单需要记录关注的组件与发布渠道，同一仓库内的事件也要按组件判断价值。 [OpenAI Agents SDK](https://github.com/openai/openai-agents-python/releases.atom) · [LangGraph](https://github.com/langchain-ai/langgraph/releases.atom) · [Pydantic AI](https://github.com/pydantic/pydantic-ai/releases.atom) · [Microsoft Agent Framework](https://github.com/microsoft/agent-framework/releases.atom) · [Eino](https://github.com/cloudwego/eino/releases.atom)

取 [Agents SDK Releases Atom](https://github.com/openai/openai-agents-python/releases.atom) 前 3 条，对照 [Releases JSON](https://api.github.com/repos/openai/openai-agents-python/releases?per_page=3)。两种入口都看到 v0.26.1、v0.26.0、v1.0.0-alpha.2。v0.26.1 的发布 ID 为 463802507，接口的发布时间是 2026-11-30 18:53:08 UTC，更新与 Atom 对应时间是 18:58:53 UTC。ETag 复请求实际返回 304。记录预发布标签，避免把新看见的 alpha 直接当作最新稳定版。

| 回放步骤 | 新增 | 实质更新 | 重复 |
| --- | --- | --- | --- |
| 先收录两条较旧的真实条目 | 2 | 0 | 0 |
| 加入第三条真实条目 | 1 | 0 | 2 |
| 原样重读三条 | 0 | 0 | 3 |
| 在内存改一条正文，保留标识 | 0 | 1 | 0 |

**实测结论。** 读公开流加条件请求能支撑低频增量，三条样本的回放验证了去重与状态归类。更新分支使用人工构造的内容变化，生产源的编辑通知与轮询漏收仍需跨天验证。建议维护少量高价值仓库、官方博客及工作组流，记录源 ID、事件 ID、源发布时间、源更新时间、首次发现时间、最近观测时间和处理游标。光凭某次重抓时间无法判断发布或撤稿。哪些版本值得提醒，例如安全更新、兼容性破坏或预发布，由 Codex 起草依据并由维护者校准。 [GitHub Releases API](https://docs.github.com/en/rest/releases/releases)

### 场景 C｜发现值得关注的新方向

从 [HN Top Stories API](https://hacker-news.firebaseio.com/v0/topstories.json) 只读前 6 项，从 [Hugging Face Daily Papers JSON](https://huggingface.co/api/daily_papers) 只检查前 5 项。两次入口都无需已知项目名。

- HN item 50710269 指向 Cloudflare 的 Clairic 发布，打开厂商原文可继续找到开放权重和开发文档。由此形成可验证问题，专门的快速抽取模型对本项目公开文档的字段正确率与单位成本是否优于现有解析。当前确认有发布和文档，实际效果待测。 [HN 条目](https://news.ycombinator.com/item?id=50710269) · [Cloudflare 发布](https://blog.cloudflare.com/open-clairic/)
- HF 论文索引出现 SE-JEPA，回到 arXiv 证实该预印本存在。沿主题词查到 Do-JEPA 和 RoboJEPA，可把「潜在世界模型怎样适应新环境」作为单独观察方向。当前证据支持列入候选，是否可用及是否具有工程价值需后续复核。 [SE-JEPA](https://arxiv.org/abs/2611.39434) · [Do-JEPA](https://arxiv.org/abs/2609.37378) · [RoboJEPA](https://arxiv.org/abs/2610.10515)

**实测结论。** 从异质流取样、沿原文链接扩展，可以在关键词提出前发现两条有出处的线索。HN 与厂商发布讲的是同一事件，HF 与 arXiv 指向同一论文，交叉链接用于核对出处。两个入口偏英文且有榜单偏差。第二层可交回「主题、来源、证据、为什么现在值得看、下一项待证假设」，第一层判断与用户目标的关系、是否开新任务及预算。

## 7. 三套组合方案

以下月费用例统一按 **500 次广域查询、300 个需读取页面、20 个已知低频来源** 估算。能力优先另加 100 次 Exa auto。数字用于比较各组合的直接增量，排除已有服务、研究工时、存储、模型和不同来源的限频。来源规则优先于假设用量。

| 组合 | 连接方式与职责 | 重叠与缺口 | 部署、价格及风险 |
| --- | --- | --- | --- |
| A 轻量 | Codex → 本地 SearXNG 获取候选 → 有需要时用本地 Crawl4AI 读取。GitHub REST、原生流经 feedparser 低频取样。SQLite 归档并用 SQL 查证据。 | SearXNG 与 GitHub 搜索有仓库覆盖重叠，按原 URL 合并。缺少稳定语义补充和无流页面监测；轮询状态、队列和游标要自行维护。 | 无软件按次费，依合法可用的上游、网络及浏览器资源。部署是元搜索服务加 Python。上游限频、格式变化和长跑维护可能抵消节省。 |
| B 混合 | Codex → Brave 获得广域候选 → GitHub/专业 API 优先验证 → Crawl4AI 按需提取 → 现有 SQLite 留证。Miniflux/PostgreSQL 聚合低频流。少量 Exa 对照触发于主路候选不足或陌生主题。 | Brave 的网页覆盖和专业接口重复时按事件合并；Miniflux 轮询与同一源的 API 使用同一事件去重。待补关键无流页面、严格事件回填和国内封闭来源。 | 月 500 次 Brave 标价 $2.50，满足现行赠额条件可由月度 $5 抵扣。另需运行 Miniflux/PostgreSQL 与本地浏览器，公开流已有历史不足时用源 API 补。主要风险是中文召回、存储条款、动态网页与源稳定性。 |
| C 能力优先 | Brave 广域 + Exa 语义/学术分类，Firecrawl Cloud 按需取正文和少数动态页，Miniflux 负责原生流，changedetection.io 负责高价值无流页面，GitHub/arXiv/OpenAlex 等直连。SQLite 存证据，等混合检索验证获益再加 Meilisearch CE。 | 两个搜索供应商和 Firecrawl 搜索功能重叠，Firecrawl 只负责取页。差异监控与流的同一事件归并。无统一全网历史流及闭源平台覆盖，仍需人工判断线索新颖性。 | Brave $2.50 + Exa auto $0.70 + 基本 Firecrawl 300 credits，按公告额度可抵扣。若 300 页全部带 JSON，需要 1,500 credits，按月付 Hobby 为 $19/月。另加自托管组件和可选嵌入费用。供应商外发、账单分散、限频和依赖漂移都需更多维护。 |

## 8. 推荐及接入边界

优先验证 **B 混合方案**。在一次目标查询里用 Brave 扩展外部域名，用 GitHub 和专业源验证事实，用 Crawl4AI 补齐公开正文。同时把核心仓库与官方来源交给 Miniflux，按已知流的观测间隔持续发现。用 Exa 对照陌生主题，只有独有证据收益支撑费用时才扩大。A 可作为无商业依赖时的运行基线。C 更适合已有明确覆盖缺口、预算和证据消费量的阶段。

各工具经第二层选择，第一层使用已有任务与结果契约。未来试接时可在现有边界内携带 URL、来源与原站 ID、声明的时间类型、观测时间、提取状态和成本数据，凭据、翻页、限频及恢复仍由第二层负责。这些是试验用观测项；实际字段及归属按后续任务验收。未来 DSH 可以消费同样的来源能力，当前研究只在第三层形成选型依据。 [当前契约](../../subsystems/信息发现.md) · [架构](../../architecture.md)

## 9. 当前缺口

- **全网可信时间线。** 搜索时间窗口受索引和时间推断影响，RSS 只有窗口内的事件。发布日期、内容更新时间、索引时间与观测时间需要分别记，缺失值保留未知。历史回填优先用官方发布、日志或开放档案，必要时从水位前重读并去重。
- **中文长尾与闭源平台。** 少量中文样本只证明能找到个别公开入口。中国大陆中文长尾、行业政策、社区帖和 App 内信息需要按来源实测。缺乏合法公开入口时记录覆盖缺口。遇到认证、限频、验证码或访问拒绝，依据平台规则停止或退避。
- **跨源事件与变化归因。** URL 规范化、源 ID 与文本指纹能覆盖常见重复，转载、URL 改写、静默更新、软删除和机器翻译需要相似聚类与审阅。
- **开放探索的价值判断。** 排行、模型相似度和互链可以给线索，主题是否真正新颖、是否值得继续以及下一步的调用预算仍由第一层决策，必要时交用户确认。
- **可比较的成本收益。** 本次没有真实商业 API 账单、跨天轮询记录或中文查询评测集。报价、表格中的成本和探索收益均需用同一有标签样本验证。

## 10. 后续验证和试用计划

首个实验做 **一周、固定样本的新增证据对照**。基线用现有会话搜索、GitHub API 和原生流。获得试用授权后，在同一任务集对照 Brave 主路及 Exa 补路，并在必要页面对照 Crawl4AI 提取。首周可先用现有工具运行基线、验证源时间并收集标注。

1. **锁定样本。** 12 个固定目标查询，6 个中文、6 个英文，按精确事实、领域综述和近期事件各 4 个，人工预先标注已知正例与一次误导时间。追踪 6 个 GitHub 仓库和 4 个官方信息流至少 7 天。加 4 次从 HN/arXiv 等入口开始的探索，每次只扩展一跳，最多追 3 个新来源。
2. **约束调用。** 商业对照各不超过 40 次付费搜索，初始现金预算上限 $5。全文验证总计不超过 40 个许可公开页面，固定子样本覆盖静态、动态和中文短语。订阅以每天一次为初始窗口，按站点规则调整并使用条件请求。保留失败、跳过和日期缺失记录，让分母可解释。
3. **采集度量。** 搜索每个查询统一记前 10 条，按可回溯事件去重，量独有有效证据数、域名/语言增量、时间准确率、正文成功率、延迟和人工复核时间。持续发现另计已知事件捕获率、发现时延、重复报警与 304 率。探索另计经人工认可的新增主题与可持续来源。用第 5 节账法同时报告直接现金和含人力成本。
4. **预先定决策条件。** Brave 提升基线独有有效证据至少 20% 或填补至少 2 个预设关键缺口，且抽样时间核验率至少 90%，才作为常用主路。Exa 至少贡献 3 条已核实且 Brave 未找到的证据，且每条增量现金成本不超过 $0.25，才进入下一轮。流应捕获样本中至少 90% 可观测的已知新增事件，重放无重复报警；无事件或事件太少则延长观测，不作稳定性结论。没有通过门槛时保留基线和失败样本。
5. **按证据扩容。** 有稳定无流关键页再比较 changedetection.io 和已有轮询。有大量中文内容且 SQL/FTS5 的标注召回或延迟不达标时才比较 Meilisearch 与 Typesense。需要大规模索引、成熟检索运维或复杂分析才考虑 OpenSearch。以失败样本推动新来源或新工具进入验证。

## 11. 参考资料与来源链接

- 需求与项目边界。[专项研究原始目标](../../../dev-inputs/专项研究/goal-objective.md) · [架构](../../architecture.md) · [V0.1 验收](../../acceptance-v0.1.md)
- 搜索接口和商业账法。[Brave Web](https://api-dashboard.search.brave.com/app/documentation/web-search/query) · [Brave 价格](https://api-dashboard.search.brave.com/documentation/pricing) · [Tavily Search](https://docs.tavily.com/documentation/api-reference/endpoint/search) · [Exa Search](https://exa.ai/docs/reference/search) · [Exa 价格](https://exa.ai/pricing) · [SerpApi Google Search](https://serpapi.com/search-api) · [SearXNG 接口](https://docs.searxng.org/dev/search_api.html)
- 提取与订阅机制。[Crawl4AI 调度器](https://github.com/unclecode/crawl4ai/blob/main/crawl4ai/async_dispatcher.py) · [Firecrawl 自托管](https://github.com/firecrawl/firecrawl/blob/main/SELF_HOST.md) · [Miniflux 条目存储](https://github.com/miniflux/v2/blob/main/internal/storage/entry.go) · [Miniflux API](https://miniflux.app/docs/api.html) · [RSSHub 路由](https://docs.rsshub.app/routes/) · [changedetection.io API](https://changedetection.io/docs/api_v1/)
- 可复查的实测入口。[GitHub Agents SDK Releases JSON](https://api.github.com/repos/openai/openai-agents-python/releases?per_page=3) · [同一项目 Atom](https://github.com/openai/openai-agents-python/releases.atom) · [HN Top Stories](https://hacker-news.firebaseio.com/v0/topstories.json) · [Hugging Face Daily Papers JSON](https://huggingface.co/api/daily_papers) · [SQLite FTS5](https://www.sqlite.org/fts5.html)
