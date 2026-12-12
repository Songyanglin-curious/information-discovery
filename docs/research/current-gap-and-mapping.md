# platform-data 现状差距、三源校验与实施规划

存量盘点以第一阶段实施前的源码、配置和测试为准；[领域模型与能力契约](platform-data-domain-model.md)定义拟实施目标。Flexport 实时结果引用[仓内历史验收](../../platform-data/验收.md#实时来源)；boss-agent-cli 4.0.0 以任务提供的独立实测结论为依据，当前主工作树没有对应的样本和调用记录可复核；RSS 为纸面案例。本轮未执行任何真实平台请求。

## 存量实现

| 盘点项 / 源码 | 实际实现与依赖 | 限制与处置 |
|---|---|---|
| 来源契约：[job-sources.json](../../contracts/job-sources.json#L1-L36)、[discovery 读入](../../discovery/model.py#L35-L36)、[MCP 执行入口](../../discovery/workflow.py#L68-L101) | 根契约登记 MCP 服务/版本、工具名和 BOSS、猎聘、智联的主机、角色和地点字段；由上层 `discovery` 消费。独立 Python 包的入口见[项目清单](../../platform-data/pyproject.toml#L5-L19)，从[内置和附加适配器](../../platform-data/src/platform_data/registry.py#L49-L120)读平台、操作、参数、目录、认证和访问策略。`fetch` 把操作和 JSON 参数交给 [acquire](../../platform-data/src/platform_data/cli.py#L155-L176)。 | 根契约不是 platform-data 的来源登记，也没有 Flexport。复用独立能力声明及验证证据；旧登记、来源标识、MCP 或业务结构不约束 platform-data 的新契约。 |
| 参数及目录：[contracts](../../platform-data/src/platform_data/contracts.py#L4-L102)、[catalog](../../platform-data/src/platform_data/catalog.py)、[verification](../../platform-data/src/platform_data/verification.py) | 操作和参数按状态门控，普通执行只接受已验证项；试采另有入口。引用目录的参数由快照解析名称、编码或层级路径；未声明目录的参数不依赖快照。目录结构和能力声明可独立核验，能力审计可对照已保存参数和响应字段。 | 当前声明目录引用后，缺少快照连编码也不能直通。能力状态并不证明请求范围、过滤和输出合同都符合；保留现有目录管理，新增可选辅助、须解析、自由输入三种语义，不造空目录。 |
| SQLite 与证据：[Store DDL](../../platform-data/src/platform_data/storage.py#L11-L54)、[写入与查询](../../platform-data/src/platform_data/storage.py#L111-L171) | 状态目录中 `index.sqlite3` 的 `user_version=3`。`evidence(id)`、`catalog(platform,name)`、`access(platform)`、`cooldown(platform)`、`batch(id)`、`batch_item(batch_id,ordinal)`、`batch_claim(batch_id,ordinal)` 只有主键形成的索引，无显式二级索引、外键。目录快照及批次项逻辑上引用证据，领取关联同一批次项。证据正文是目录下按 ID 命名的 JSON，先原子替换文件、再提交索引/状态；按平台枚举，后续在应用层筛选。 | 文件和数据库不是单一原子提交；证据索引无通用执行、观测或拒收关系。复用证据写入与回放，不先新增一组实体表或为量级未证实的查询加索引。业务 SQLite [discovery/schema.sql](../../discovery/schema.sql) 是另一套，不能把它的岗位观测算作本层已有能力。 |
| Session/认证：[会话登记](../../platform-data/src/platform_data/session/registry.py)、[进程归属](../../platform-data/src/platform_data/session/browser.py#L13-L70)、[命令](../../platform-data/src/platform_data/session/commands.py#L22-L56)、[受管采集](../../platform-data/src/platform_data/session/acquisition.py#L13-L71) | Windows 专用 Chrome，按平台/账号隔离 Profile、状态文件和锁；核对进程及回环调试端口归属，用户在官方页面登录，可信页面判据验证登录。状态分浏览器、认证和操作访问。匿名 HTTP 不依赖 Session；受管 CDP 限可信来源，受管 HTTP 仅按配置在可信 HTTPS 使用指定 Cookie，[401 标记失效](../../platform-data/src/platform_data/session/acquisition.py#L93-L141)。 | 保留在原 Chrome Provider 内，不强制外部 CLI 接入同一 Profile、登记或 Cookie 管理。统一认证需求、会话引用、状态和受支持的动作，不统一浏览器生命周期。 |
| 访问、暂停与续跑：[访问租约](../../platform-data/src/platform_data/storage.py#L56-L109)、[访问错误](../../platform-data/src/platform_data/acquire.py#L146-L202)、[批次状态](../../platform-data/src/platform_data/batch.py#L46-L193) | 配置暂停和运行态限制独立；同一状态目录、同一 `rate_group` 共享访问记录，租约防并发且遵守最小间隔，429 持久冷却，403/限制信号可暂停；受管 401 另作需登录。批次项有提交、领取、中断、失败、跳过等状态：认证阻断项可保持待执行、其他可执行项继续；过期领取显示中断，须明确重试或跳过。 | 没有通用单请求执行状态机；批次预算统计该执行路径的尝试，不等于所有底层请求数。CLI 没有通用解除访问暂停命令；批次处置不是解除平台暂停；中断处置用平台 ID 检查租约，共享限频组不能直接依赖此检查。复用同组策略、租约和安全续跑，不搬出新调度服务。 |
| Flexport：[适配器](../../platform-data/src/platform_data/adapters/greenhouse-flexport.json#L1-L139)、[HTTP 调用](../../platform-data/src/platform_data/http.py)、[执行与解析](../../platform-data/src/platform_data/acquire.py#L69-L204) | 匿名 HTTP；声明职位列表/详情、办公室岗位、招聘板元数据与办公室/部门目录。办公室名由快照解析后进路径；详情取来源内 ID；设置 60 秒最小间隔；历史 HTTP/CDP 对照的 213 个岗位 ID 相同，不代表默认调用走 CDP。保存适配器版本、时间、已解析/传输字段、目录引用、状态和处理后的 JSON 响应，按声明路径/字段提取数据。 | 保留现有 HTTP 及适配器。普通返回是 `data` 加证据 ID，缺原始意图、统一逐条验证和处置；响应比较规则用于能力审计，不是每次运行的采纳规则。 [脱敏实现](../../platform-data/src/platform_data/redaction.py#L14-L39) 会替换已知敏感键并省略非 JSON，不能宣称保存了所有 HTTP 原始字节。 |
| BOSS 旧实现：[适配器](../../platform-data/src/platform_data/adapters/boss.json#L1-L70)、[页面读取](../../platform-data/src/platform_data/browser_page.py)、[浏览器搜索](../../platform-data/src/platform_data/browser_search.py#L121-L301)、[页面控制](../../platform-data/src/platform_data/boss_search_page.py)、[DOM 提取](../../platform-data/src/platform_data/browser_pages/boss_jobs.js) | 通用 `fetch` 受配置暂停，搜索/详情操作仍为 unknown；`page search` 是独立 BOSS 路径，正常入口仅验收一页，复用近期页面证据，检查运行态暂停与限频，依赖专用 Chrome、CDP、页面/响应形状和人工回车恢复。`page read` 读已渲染页面。 | 浏览器搜索的 `browser_response` 虽源于网络事件，落盘的 `response_body` 是 `parse_page` 后的序列化结果，不是原响应体；人工恢复的 DOM 回退直接返回页面快照。历史原站首屏成功不等于专用窗口续页通过；现行人工恢复只验证过回环场景。保留旧 Provider 路径和回归样本，不把专用 CDP、DOM、分页或交接协议纳入公共契约，也不因 CLI 实测自动解除旧访问限制。 |

两套实现目前并行：[上层 Flexport 路径](../../discovery/greenhouse.py#L62-L90)直接请求并做本地关键词筛选，不调用 platform-data；默认招聘聚合走 MCP。未来接入同一来源时明确调用和限频归属，避免双路发请求。旧 BOSS 的近期缓存按关键词、城市而非账号匹配，命中早于实时访问检查；不得据此声明新鲜或跨账号复用。[缓存实现](../../platform-data/src/platform_data/browser_search.py#L37-L59) · [入口顺序](../../platform-data/src/platform_data/browser_search.py#L280-L291)

## 实施前测试覆盖

[包内测试](../../platform-data/tests)静态计数为 7 个文件、62 个 `test_*` 定义，不代表本轮通过数或行/分支覆盖率。根 [tests](../../tests) 是上层执行器测试，不能替代子包验证。[较新的交付记录](../../dev-tasks/archive/delivered/2026-12-09-BOSS安全验证断开调试连接.md#验证结果)报告 62 项中 58 项通过、4 项跳过；[更早的系统报告](../../dev-tasks/archive/delivered/2026-12-09-平台数据系统测试.md#验证结果)的 83.6% 行覆盖率和 71.2% 分支覆盖率只适用于当时的 45 项，本轮未重跑。

| 测试入口 | 覆盖到的场景及边界 |
|---|---|
| [test_contracts.py](../../platform-data/tests/test_contracts.py#L6-L26)、[test_cli.py](../../platform-data/tests/test_cli.py#L15-L294)（1 + 11） | 目录层级分支及解析后整型约束；进程内调用 CLI 主入口，检查损坏库/旧库兼容、能力审计、目录快照、参数/时段证据查询及回放、批次预算和中断处置。 |
| [test_transports.py](../../platform-data/tests/test_transports.py#L81-L560)（18） | 回环 HTTP 和临时适配器：限频组、重定向、查询映射、超时、429/访问限制、脱敏、目录、分页/详情，其中组合批次核对 144 个实际回环请求。CDP 覆盖模拟事件和真实 Chrome 回环；真浏览器需 `PLATFORM_DATA_TEST_CHROME`，Lab 用例受可选依赖限制。不是线上可用性证明。 |
| [test_session.py](../../platform-data/tests/test_session.py#L31-L507)、[test_browser_page.py](../../platform-data/tests/test_browser_page.py#L19-L90)、[test_browser_search.py](../../platform-data/tests/test_browser_search.py#L38-L220)（13 + 3 + 13） | Profile/进程/窗口、认证失效、受管回环 HTTP(S)/CDP、会话锁与批次、页面读取不新增请求；搜索检查访问限制、部分结果、限频、错误页码及人工交接。混合夹具和真 Chrome 回环；真浏览器分支需 Windows 和指定 Chrome，TLS 用例另需 OpenSSL。不能证明旧 BOSS 原站续页或外部 CLI 适配。 |
| [test_recorded_acceptance.py](../../platform-data/tests/test_recorded_acceptance.py#L14-L79)（3） | 需 `PLATFORM_DATA_ACCEPTANCE_DIR`；用只读证据校验历史 Flexport 目录、HTTP/CDP 和批次间隔。仅复读历史文件，不触发平台请求。 |

## 三源纸面校验

Flexport 一行已由 2026-12-11 的真实执行替换，数值见[统一执行契约验收](../../platform-data/验收.md#统一执行契约验收)；BOSS 与 RSS 仍是模型示例，不是试采结果。能力/参数名描述平台语义，不预设 CLI 的真实 flags。

| 来源与能力 | Requested → Effective → Observed | 证据、验证与模型判断 |
|---|---|---|
| **Flexport** 公开 Greenhouse 招聘板；列表、按办公室取样、详情。Provider 是 HTTP 客户端，Adapter 是现有 Flexport 声明和映射。**已实测。** | 请求全部岗位、办公室目录、名称 Shanghai 的办公室岗位和职位 8009198 详情，各一次 GET → 办公室目录快照把 Shanghai 解析为 15078 后进入路径，列表同时记录源方声明的 225 条总数 → 四个窗口均完整，详情 ID 与列表一致。办公室响应证明的是办公室归属，不是岗位工作地。 | 响应正文在字段提取前登记为 `origin_raw`，规范观测为 `normalized` 并用原响应路径指回；脱敏字段和非 JSON 省略留痕。实测未出现脱敏或截断。领域模型无需为 Flexport 特例；办公室与工作地的区别由绑定声明，核心只记录窗口与选择依据。 |
| **BOSS** 职位搜索、受控翻页、按来源内标识取详情。Provider 是 boss-agent-cli 4.0.0；Adapter 负责翻译参数、解释退出/错误并映射条目。**已实测。** 2026-12-11 经授权解除静态暂停后，`cities`、`jobs.search` 和 `jobs.detail` 各执行一次并通过跨进程复核，见[外部 CLI 验收](../../platform-data/验收.md#外部-cli-验收)。 | 例：请求“Java 开发”、上海、经验和学历条件、人民币月薪整段落在 20–30K、最多两页 → 关键词自由输入；城市用已核验映射；经验/学历按已实测档位映射，若粒度不同记录偏移；CLI 薪资为**区间重叠**，仅在允许宽采样时发送并保留本地包含判断，例如返回 15–25K 则拒收 → 记录确实取得的页/条数、覆盖证据和停止原因；第二页受阻时保留首屏。 | 保存经必要脱敏的适配前工具输出为 `provider_raw`，没有源站 HTTP 原始响应；规范记录及规则指回原条目。对岗位归属、来源 ID/详情一致性、城市及硬条件逐条验；推荐若违反显式规则则拒收，例如请求指定标题必须含 Java 时，可核验的标题不含该词。仅凭 Provider 检索词与标题不同不拒收，语义相关性留给上层。无需 BOSS 特殊公共字段：使用偏移、证据分级和逐条验证。 |
| **RSS** 某技术公告发布者的原生订阅，读取频道内容。Provider 可用现成 HTTP，Adapter 使用成熟解析器。 | 指定获准使用的 feed URL（如 `https://example.org/releases.xml`）及近七天条目 → **无 Catalog**，按自由来源定位读取当前频道窗口，本地核验时间；不伪称上游按日期查询 → 记录响应窗口、条目数及可辨日期范围，缺日期独立标记。窗口没覆盖七天时不能报告该时段无发布。 | 发布者 XML 为 `origin_raw`，标题、链接、摘要、GUID/频道内标识及源端时间为 `normalized`；观测时间另记，坏条目若可定位则留拒收，整份 XML 解码失败则是执行失败。内容链接不等于已取得正文。无需招聘字段；现有 JSON 专用落盘须适配媒体类型，不必改核心模型。 |

BOSS 的独立 Profile 与人工登录归 CLI 所有；不完整城市目录只声明覆盖，未映射城市返回原因，不能退化到不限城市；无岗位分类树时不把关键词当作分类筛选。搜索出推荐不代表请求匹配，也不能据此判断平台造假或站内无结果。认证、限频、CLI 内部调用数及翻页粒度需要分别确认：可看到一次 CLI 退出不代表源站只收到一次请求。没有可执行的访问、间隔和预算保障时只允许离线适配。RSS 的条件请求若返回 304，只证明对应缓存表示未变，应引用旧证据，不当成零条新样本或新的 XML。

## 模型差距与 V0.1 范围

| 模型 | 现状标记 | V0.1 的最小处理 |
|---|---|---|
| Source | 已实现但存在耦合 | 从现有平台声明建立独立来源标识和边界；不为旧 MCP 登记预建映射或兼容层。 |
| Capability | 已实现但需要调整 | 保留独立能力/参数状态和证据；补对上层稳定的能力描述、谓词、输入输出和可观察限制。 |
| Catalog | 已实现且可复用 | 复用快照/层级/取值校验。对没有目录依赖的参数保留自由输入；把不同取值策略放在能力参数中。 |
| Request | 已实现但需要调整 | CLI 参数和批次项已存在；冻结调用方意图、允许偏移与预算，不只留解析后的参数。 |
| Batch | 已实现但需要调整 | 复用清单、领取与中断处置；补 Request/Execution 引用、累计用量及续跑规则，不承接业务编排。 |
| Sampling Scope | 尚未实现 | 现有请求字段/目录引用/分页证据可供组装；明确持久化三层范围、差异与未知，不从输入反推实际覆盖。 |
| Provider | 已实现但存在耦合 | HTTP/CDP 执行代码可保留；在内部用薄绑定隔离外部工具，固定工具/版本和可承诺的访问与成本边界，不做插件市场。 |
| Adapter | 已实现但存在耦合 | 用现有配置、映射及执行入口承载 Flexport；外部 CLI 只适配入参、会话诊断、输出和限制，不重写采集。 |
| Execution | 已实现但需要调整 | 把请求、执行标识、多步状态、预算和证据归到通用结果信封，批次引用执行而不替代执行；无法安全续行时明确失败或部分完成。 |
| Observation | 尚未实现 | 泛化的是一次观测及证据引用，不是岗位模型。不复制旧上层业务表或记录格式。 |
| Validation / Rejection | 尚未实现 | 现有结构/目录校验与能力审计不等于逐条采纳。补明确的质量和硬条件规则、版本、不符/证据不足、拒收留痕与空/失败区分；不在本层做 AI 语义判定。 |
| Evidence | 已实现但需要调整 | 复用 JSON 工件、索引、脱敏和回放；记录来源等级、采集边界、派生关系、缺失和脱敏；历史证据只有能举证来源时才分级。RSS 只验 XML 夹具时也不能标为新的实时证据。 |
| Session | 已实现且可复用 | 统一状态与动作契约，Provider 保留认证实现；匿名来源返回 `NOT_REQUIRED`，不建虚假会话。 |
| 访问控制 / 限频 / 预算 / 批次 | 已实现且可复用 | 决策顺序为会话 → 访问 → 预算 → 调用槽；调用槽由执行服务统一预约；批次登记为证据工件并逐项保存执行标识。 |

## 验收分层

| 验证对象 | 验证方式与完成凭据 | 不能据此宣称 |
|---|---|---|
| 模型验证 | 用 Flexport、BOSS、RSS 的纸面案例和离线夹具核对同一请求/结果契约：可选目录、三层范围、硬条件与逐条处置、不同媒体/来源的证据。RSS 只验证模型表示，不要求实现 Provider 或实时轮询。 | 工具已接通或平台已完成验收。 |
| Provider 集成验证 | 经过 platform-data 实际入口和所接 Adapter，验证参数映射、失败与证据。Flexport 使用回环 HTTP 验证实际传参和错误，并用授权的历史工件回放校验响应形状；BOSS 先用受控替身验证进程边界，再用锁定版本的授权脱敏输出或获准端到端结果校验真实输出契约。替身结果与真实样本分别记账。 | 合成输出证明了真实 CLI 兼容，或历史工件/回环用例证明新入口已获准线上执行。 |
| platform-data 独立验收 | 从独立发布入口走完整流程，在隔离状态目录核对能力发现、请求、执行、观测、证据、批次与受支持的单项恢复，以及访问/预算门禁；逐项记录通过、未验证和限制。未通过真实输出验证或访问准入的 Provider 保持未启用，不计入通过项。 | 旧 information-discovery 已适配，或尚未启用的来源可实时运行。 |

## 实施顺序

先跑通一条纵向切片，再用真实适配需求扩展。当前方案不实施上层接入；旧 information-discovery 在独立验收后按新契约适配。现有访问门禁从第一条传输开始保留，阶段 4 是统一和补齐，不是开始限频的时间点。

| 阶段与目标 | 涉及的现有模块 / 直接复用 | 必须新增或调整 | 依赖与完成标准 |
|---|---|---|---|
| **1. 核心契约与执行基础**：一个不依赖目录的离线闭环 | [参数契约](../../platform-data/src/platform_data/contracts.py#L63-L103)、[响应解析](../../platform-data/src/platform_data/acquire.py#L17-L35)、[本地 Store](../../platform-data/src/platform_data/storage.py#L111-L146)、[回放示例](../../platform-data/examples/demo-search.fixture.json)。复用解析、脱敏、工件读写及回放能力。 | 一个能力声明、不可变 Request、通用 Execution 结果、三层范围、逐条质量/硬条件处置、证据分级和按执行追溯。暂用夹具驱动，不要求通用插件或迁表。 | 无外部依赖。经独立应用接口提交同一能力的四组夹具（部分接受、全拒收、确认空、解析失败），分别得出预期状态；可由执行标识重读拒收及证据，整个流程不发网络请求。 |
| **2. Flexport HTTP Provider**：第一条实际传输切片（2026-12-11 已完成，见[统一执行契约验收](../../platform-data/验收.md#统一执行契约验收)） | [现有适配器](../../platform-data/src/platform_data/adapters/greenhouse-flexport.json#L61-L120)、[HTTP 请求构造和发送](../../platform-data/src/platform_data/http.py#L24-L75)、[目录](../../platform-data/src/platform_data/catalog.py)、[HTTP/历史测试](../../platform-data/tests/test_transports.py)及[历史回放断言](../../platform-data/tests/test_recorded_acceptance.py)。复用 HTTP、办公室快照和既有限频。 | 先绑定无目录的职位列表，再绑定办公室和详情；区分办公室与工作地、核对响应 ID；把 HTTP 响应与规范记录分别归为 `origin_raw` 和 `normalized`，注明脱敏与边界。 | 依赖阶段 1。用回环服务验证列表无目录可跑，办公室按快照映射并核对响应；缺必需快照或映射错误时不发请求，详情 ID 不匹配有拒收；429/访问暂停沿用已有拦截。历史样本只作离线复核，不替代新入口的原站验证。 |
| **3. boss-agent-cli 外部 Provider**：第二种真实工具边界（2026-12-11 已完成本地与真实验收） | [能力登记](../../platform-data/src/platform_data/registry.py#L49-L120)、[脱敏](../../platform-data/src/platform_data/redaction.py#L14-L39)与阶段 1 的执行/证据；旧 [BOSS 浏览器搜索](../../platform-data/src/platform_data/browser_search.py#L121-L150)仅作停止和留证的行为参考，不复用其 CDP 或 DOM 作为 CLI 认证。 | 增加薄进程调用边界、版本/输出和退出解释；映射已知城市及筛选，保留薪资谓词偏移和显式硬条件拒收；产出 `provider_raw`；标记需登录、限制或后续页失败。阶段内不启用实时调用，不改变已有访问暂停。 | 依赖阶段 1/2 收敛的信封。替身只证明参数、超时、退出、部分结果和错误处理；授权脱敏 4.0.0 样本可用于真实输出兼容核对，缺样本则明确该项未验。终止时不伪造 `origin_raw` 或缺失页。 |
| **4. Session、限频、预算、批次与续跑**：统一两条切片的操作方式（2026-12-11 已完成，见[统一执行治理](../../platform-data/验收.md#统一执行治理)） | [Session 命令](../../platform-data/src/platform_data/session/commands.py#L22-L67)、[访问租约](../../platform-data/src/platform_data/storage.py#L56-L109)、[批次领取与处置](../../platform-data/src/platform_data/batch.py#L77-L193)。复用各自登录及认证实现、SQLite 租约、冷却、批次清单与领取。 | 统一状态/动作和会话引用；单项与批次进入同一执行路径；累计预算并区分计量单位。续跑检查点、共享限频组租约校验和防重复提交按需要补齐；没有可靠页检查点时不自动续页。 | 依赖两条切片定义的绑定及错误，其中 BOSS 可先用替身。离线或回环：发起请求前已确认待登录的项不耗源站请求预算，可运行的公开项继续；冷却和预算达限时无新调用；中断后不重复已提交项，无法确认的项须人工处置；跨账号不继承会话或复用认证观测。 |
| **5. platform-data 独立验收**：不借用上层证明可用（2026-12-11 已完成，见[独立运行验收](../../platform-data/验收.md#独立运行验收)） | [子包入口声明](../../platform-data/pyproject.toml#L5-L19)、[现有 CLI 测试](../../platform-data/tests/test_cli.py)、[会话测试](../../platform-data/tests/test_session.py)、[历史验收记录](../../platform-data/验收.md)。复用独立入口与回归套件，不联调旧上层。 | 用独立包的公开入口跑端到端场景，形成带版本和证据引用的验收结果，列明每个 Provider 已验证范围和未启用原因。 | 依赖阶段 1–4 的验证。覆盖无目录列表、目录约束、质量拒收、部分接受与部分完成的区别、错误与暂停、证据重读、历史回放回归和批次续跑。只有另获授权且能控制访问/预算时才补原站复核；未满足者保持离线或禁用，不作为双来源实时验收通过。 |

## 第一阶段开发任务

本阶段已按 [离线应用层 0.1](../../platform-data/README.md#验证离线执行契约)交付；仅验证领域模型，不把 CLI 定为未来公开入口。

1. **确定最小入口与样例。** 用模拟公开招聘板的无目录列表能力和 JSON 夹具；以独立应用层定义能力发现、`execute(request)` 和 `inspect(execution_id)`，用测试进程验证，不新增 CLI 命令。不用旧 MCP 或招聘任务结构，不改变现有命令的输出含义。
2. **串起一次离线执行。** 固定一组映射和规则修订；依次记录原始请求、实际执行范围、观察到的样本。以“标题包含指定词”为硬条件：夹具模拟只返回整板列表，允许宽采样的请求保留本地评估并记录偏移；使用可定位的无效记录、不匹配标题和无法核验的字段，分别验证质量拒收、明确不符与证据不足，不加 AI 筛选。
3. **保留一份可读证据链。** 复用现有文件和证据索引能力，保存执行摘要、规范观测、处置及证据引用；夹具没有可核实来源时标其来历，不冒充源站或实时观测。先登记未完成，再保存原始证据，最后原子替换为完整摘要；另一进程能按执行标识检查未完成状态和已写入的证据。重试不覆盖历史。
4. **以入口回归收口。** 断言确认空、全拒收、部分接受、解析失败的不同结果；另测缺目录可执行、严格请求拒绝不允许的偏移、失败不被误报为空。阶段 1 不实现 BOSS 启动、在线 RSS、统一 Session 或跨进程调度。

## 待定技术决策

| 何时确定 | 决策与建议 |
|---|---|
| 后续公开前 | **对外入口与兼容承诺。** 阶段 1 用独立应用层 0.1 验证；公开入口形态和长期兼容政策留待后续，不以旧上层为设计约束。 |
| 扩展到真实 Provider 前 | **执行摘要的存储边界。** 阶段 1 沿用证据索引和工件，处理本地进程中断；更长生命周期、资源量级或断电恢复策略不由离线试验决定。 |
| 阶段 3/4 前 | **BOSS 实时准入。** 确认授权样本、可绑定的版本与会话复核方式、单次 CLI 的内部请求边界及可控的分页/限频。控制不了时保持禁用实时执行，不换算或假定内部调用量。 |
| 阶段 4 前 | **恢复粒度及预算持久边界。** 建议先保证批次项级续跑和持久累计预算；只有 Provider 提供可重用且可核验的检查点才支持页级续行。未知在途结果的人工处置与访问暂停解除须分别确定。 |

**延后：**全平台目录补齐、自动切换 Provider、通用持久工作流、索引重构、真实 RSS 轮询、新服务部署及旧 information-discovery 适配。

**当前状态（2026-12-11）：**五个阶段均已完成。platform-data 可独立安装并由外部程序通过 [公开接口](../../platform-data/src/platform_data/api.py)使用；Flexport、BOSS 与离线夹具共用同一执行契约；BOSS 保持静态暂停。旧 information-discovery 尚未迁移，迁移属于后续任务。
