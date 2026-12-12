# information-discovery 上层架构审计与迁移设计

本文是只读审计与设计交付，不含代码实施。事实等级用标记区分：【源码】已由当前源码确认；【测试】由现有测试确认；【历史】仅见交付记录或历史文档；【未验证】资料不足；【建议】新架构提案。

platform-data 的公开接口以 [api.py](../../platform-data/src/platform_data/api.py) 与[独立消费者测试](../../platform-data/tests/test_independent_consumer.py)为准，不采用早期设计文档中的设想。

## 当前系统

### 组成与入口

【源码】旧上层是一个 Python CLI：`python -m discovery <子命令>`（[__main__.py](../../discovery/__main__.py#L20-L103)），默认数据库 `data/discovery.sqlite3`。共 15 个子命令，分五组：

| 组 | 子命令 | 作用 |
|---|---|---|
| 执行 | `run`、`run-batch` | 按任务 JSON 执行一次发现；多来源顺序执行 |
| 比较 | `compare`、`compare-batch`、`series`、`coverage` | 两次或多次执行之间比较、汇总 |
| 检索 | `search-saved`、`observations`、`report` | 读历史观测、正文检索、生成报告 |
| 线索 | `source-leads`、`rss-leads`、`verify-lead`、`verify-leads` | 从外部快照/RSS 取候选，再核对官网 |
| 运维 | `tools`、`unblock` | MCP 握手检查、人工解除来源暂停 |

```mermaid
flowchart TD
    U[用户/Codex] -->|任务 JSON| CLI["python -m discovery run"]
    CLI --> WF["workflow.execute"]
    WF --> RG["rate_guard 预留与暂停"]
    WF --> REG{"registry 选择"}
    REG -->|默认| MCP["mcp_jobs.connect<br/>codex mcp get mcp-jobs-v2<br/>stdio + 工具 schema 校验"]
    REG -->|--greenhouse/--tencent/--baidu<br/>--beisen/--moka| HTTP["各模块自带 connect()<br/>urllib 直连 + 自带错误映射"]
    REG -->|--feishu-snapshot / --replay| FILE["本地样本"]
    MCP --> JOB["jobs.process_search<br/>标准化 / 地点核验 / 筛选 / 去重计数"]
    HTTP --> JOB
    FILE --> JOB
    JOB --> STORE["store: SQLite<br/>run / job_record / observation"]
    JOB --> DETAIL["jobs.apply_detail"]
    DETAIL --> STORE
    STORE --> ANA["report.analyze / snapshots / series / coverage"]
    ANA --> MD["markdown 报告"]
```

### 各子系统的实际实现

| 子系统 | 实现 | 关键事实 |
|---|---|---|
| 来源登记 | [contracts/job-sources.json](../../contracts/job-sources.json) | 登记 MCP 服务名、版本、两个工具名与三家平台；不含企业官网来源。 |
| 默认采集 | [mcp_jobs.py](../../discovery/mcp_jobs.py#L18-L55) | 用 `codex mcp get` 读注册、stdio 连接、核对服务名/版本、拉取工具 schema、按 schema 校验参数。**本机 `codex` 不在 PATH**，默认 MCP 链路当前无法启动（已用 `Get-Command codex` 核实）。 |
| 企业官网采集 | [greenhouse.py](../../discovery/greenhouse.py#L62-L90)、[tencent.py](../../discovery/tencent.py#L34-L71)、[baidu.py](../../discovery/baidu.py)、[beisen.py](../../discovery/beisen.py)、[moka.py](../../discovery/moka.py)、[hotjob.py](../../discovery/hotjob.py) | 每个模块自建 `REGISTRY`、`connect()`、`validate()`、`call()`，直连 HTTP 并自行映射状态。 |
| 人工导入 | `--replay`、`--feishu-snapshot`、[rss_leads.py](../../discovery/rss_leads.py)、[liepin_detail.py](../../discovery/liepin_detail.py) | 读本地文件或已保存 HTML，不访问网络。 |
| 编排 | [workflow.py](../../discovery/workflow.py#L57-L133) | 复用判定、来源暂停检查、单次搜索、详情预算、结果组装。 |
| 频率与暂停 | [rate_guard.py](../../discovery/rate_guard.py#L5-L71) | `LIMITS = {"search": (60, None), "detail": (15, 10)}`；进程锁、调用预留、来源暂停记录。 |
| 岗位处理 | [jobs.py](../../discovery/jobs.py#L108-L297) | 逐适配器字段映射、城市核验、筛选、详情合并。 |
| 存储 | [store.py](../../discovery/store.py)、[schema.sql](../../discovery/schema.sql) | 5 张表：`discovery_run`、`job_record`、`job_observation`、`tool_call`、`source_event`；`user_version=1`。 |
| 分析 | [report.py](../../discovery/report.py#L12-L58)、[snapshots.py](../../discovery/snapshots.py#L18-L49)、[series.py](../../discovery/series.py)、[coverage.py](../../discovery/coverage.py#L9-L50) | 单次统计、两次快照比较、多轮汇总、跨范围覆盖。 |
| 检索 | [search_saved.py](../../discovery/search_saved.py#L12-L46) | 在已保存的规范化字段上做短语检索，支持标题条件与技能别名。 |
| 测试 | [tests/test_discovery.py](../../tests/test_discovery.py) | 1111 行、1 个测试类、55 个用例、无跳过；进程内 `FakeMcp` 替换客户端，另有一个本地假 stdio 服务用例，企业官网走本地 fixture，全程不访问外部。 |

### 现有数据流的事实

【源码】搜索结果先进入 `jobs.process_search`：按来源汇总 received/accepted/rejected，逐条 `normalize_job` 决定 `accepted`、`other_city`、`unverified_city`、`missing_city`、`invalid_record`；每条观测写入 `job_observation`，带 `raw_json`、`disposition`、`normalized_json`（[store.py](../../discovery/store.py#L76-L93)）。岗位去重靠 `job_record` 的 `UNIQUE(source, url)`；同一岗位跨运行保留多条观测。

【源码】详情在列表采纳后按 `detailLimit` 选取，按 15 秒间隔、每小时 10 次执行，写回观测并把字段合并进 `latest_json`（[jobs.py](../../discovery/jobs.py#L264-L296)）。

【源码】快照比较要求两次执行共享至少一个范围、且时间有序，按来源比对 `CONTENT_FIELDS` 与日期线索，输出 `first_seen`/`previously_seen`/`changed`/`still_observed`/`not_observed`，每条结论带 `observationId`/两种 `runId`（[snapshots.py](../../discovery/snapshots.py#L106-L235)）。

### 耦合问题

| 问题 | 证据 | 后果 |
|---|---|---|
| 隐式 Provider 协议由各来源重复实现 | 8 个来源模块各自提供 `connect/validate/call`，并自行处理 HTTP 错误与状态（[tencent.py](../../discovery/tencent.py#L47-L71)） | 新增来源要重写采集、错误映射和归一化；无法与 platform-data 的能力发现、访问治理、证据分级对齐 |
| MCP 工具名与版本写进业务登记 | `registry["searchTool"]`/`detailTool` 被 workflow 直接使用（[workflow.py](../../discovery/workflow.py#L212-L263)） | 换工具或换协议就要改业务编排 |
| 平台字段散落在业务代码 | `jobs.FIELD_NAMES`、`adapter_name`、逐适配器城市拆分（[jobs.py](../../discovery/jobs.py#L108-L145)） | 岗位模型与来源细节耦合；无法说明“这个字段来自哪次执行” |
| 自建限频与暂停 | `rate_guard.LIMITS` 与 `source_event` | 与 platform-data 的调用槽/冷却/暂停重复，两套账本可能不一致 |
| 自建原始证据 | `job_observation.raw_json` | 只有“工具返回了什么”，没有执行级证据分级、请求范围与证据路径 |
| 采样范围只有检索键 | `search_key` + `publicPageUrl` | 无法区分请求范围与实际拿到范围，也无法回答覆盖缺口 |
| 决策层没有代码 | [architecture.md](../architecture.md) 写目标与决策层是 Codex | 计划写在任务 JSON 里，执行结果不回灌计划；没有探索闭环 |

## 值得保留的资产

| 资产 | 位置 | 价值 | 处置 |
|---|---|---|---|
| 逐适配器字段映射与城市核验 | [jobs.py](../../discovery/jobs.py#L108-L145) | 已覆盖 8 类来源的真实字段差异与“区/县/旗”边界；`fields` 记录每个规范字段取自哪个原始键 | 迁移为领域规范化，保留实现 |
| 链接规范化白名单 | [jobs.py](../../discovery/jobs.py#L60-L107) | 按来源 host 白名单与路径规则生成规范链接，是跨轮同一性的基础 | 保留 |
| 招聘条件筛选 | [filters.py](../../discovery/filters.py) | 薪资区间、学历层级、经验区间、标题词边界；`filter_mismatch` 与 `filter_unverified` 分开，均有测试 | 保留为业务规则 |
| 重复刊登候选 | [report.py](../../discovery/report.py#L38-L56) | 同城+公司+归一标题，跳过匿名公司 | 保留，扩展为实体归并候选 |
| 快照比较与证据引用 | [snapshots.py](../../discovery/snapshots.py#L18-L49) | 状态语义与证据标识已成型 | 重构为跨执行历史查询 |
| 多轮汇总与覆盖统计 | [series.py](../../discovery/series.py)、[coverage.py](../../discovery/coverage.py) | 已有分布、唯一岗位、调用成本口径 | 保留，接入新的范围模型 |
| 正文检索 | [search_saved.py](../../discovery/search_saved.py) | 在规范化字段上可复用 | 保留 |
| 报告渲染 | [report.py](../../discovery/report.py#L58-L160) | 已成型的 Markdown 输出 | 保留为结果交付层 |
| 历史数据与证据 | `data/discovery.sqlite3` | 真实观测与结论 | 只读迁移，不重采集 |

## 能力缺口

| 能力 | 结论 | 依据 |
|---|---|---|
| 实际采集覆盖范围 | 部分 | `coverage` 已统计 `scanned` 与 `linksNotReturned`（[coverage.py](../../discovery/coverage.py#L9-L50)），但没有请求范围与实际范围的对照 |
| 首次发现与首次发布 | 部分 | “首次”是本地首次收录；发布日期只能靠已保存详情页核对（[snapshots.py](../../discovery/snapshots.py#L67-L92)） |
| 历史岗位字段变化 | 部分 | `compare` 只比较两次执行；`job_record` 仅存 `latest_json`，没有字段级历史（[schema.sql](../../discovery/schema.sql#L12-L19)） |
| 公司维度追踪 | 部分 | 只有同城同名候选分组，没有公司实体、别名或雇主编号关联（[report.py](../../discovery/report.py#L38-L44)） |
| 从一条信息扩展线索 | 部分 | `source-leads`/`verify-lead` 面向固定外部快照，需人工指定（[__main__.py](../../discovery/__main__.py#L74-L94)） |
| 根据结果调整计划 | 未实现 | 任务 JSON 一次固定，执行结果不生成新任务（[workflow.py](../../discovery/workflow.py#L57-L133)） |
| 持续发现机制 | 未实现 | 入口中无 cron/schedule/loop，多轮靠人工重复执行；文档明确“定时复测已暂停”（[验收记录](../acceptance-v0.1.md)） |

## 数据职责边界

平台字段映射不能交给上层重复实现，招聘业务模型也不能塞进获取层。分界依据是**当前各 Provider 的 normalized 实际字段**：

| Provider | normalized 记录的实际字段 | 依据 |
|---|---|---|
| fixture | `id`、`title` | [fixture_execution.py](../../platform-data/src/platform_data/fixture_execution.py#L18-L36) |
| Flexport | `id`、`title`、`location`、`absolute_url`、`content`、`company_name` | [flexport_execution.py](../../platform-data/src/platform_data/flexport_execution.py#L13-L25) |
| BOSS | `job_id`、`title`、`company`、`salary`、`city`、`district`、`experience`、`education`、`industry`、`scale`、`stage`、`skills`、`welfare`、`security_id`、`employment_type`、`days_per_week`、`least_month`、`job_labels`、`job_url` | [boss_cli_execution.py](../../platform-data/src/platform_data/boss_cli_execution.py#L92-L101) |

【源码】三个 Provider 的字段集合互不相同，说明 `normalized` 的语义是**“该 Provider 解码后能稳定提供的字段”**，不是通用岗位模型：fixture 只有标识与标题，Flexport 是 Greenhouse 的字段名，BOSS 才有薪资、城市、学历等招聘语义。platform-data 的 `describe()` 目前只声明参数与限制，**不声明输出字段**（[execution.py](../../platform-data/src/platform_data/execution.py) 的 `describe` 路径）。

因此职责划分是：

| 归属 | 内容 | 理由 |
|---|---|---|
| platform-data | 传输、解码、结构校验、逐条判定、执行与证据；`normalized` 是该 Provider 的稳定字段集 | 这些是“拿到什么”，与业务无关 |
| 上层（配置化映射） | 将各 Provider 字段映射到招聘模型（Job/Company/Observation） | 招聘语义只在上层；**每个来源映射写一次，按 Provider 声明与实测样本核对**，不是每次调用临时猜字段 |
| 上层（业务规则） | 薪资/学历/经验/标题语义、去重、公司归并、变化判定 | 属于领域判断 |

【建议】为避免上层反向工程字段名，后续给 `describe()` 增加可选的 `output_fields` 声明（字段名与类型，不含语义）。这是对 platform-data 的最小增补，不改变既有契约，**本轮不实施**，列入 A 阶段之后的候选。

## 治理职责

| 能力 | 唯一负责方 | 依据 |
|---|---|---|
| Session、Access Control、Rate Limit、Budget、Provider 执行、Evidence 保存 | platform-data | 五阶段实现与[独立验收](../../platform-data/验收.md#独立运行验收) |
| 调查计划、业务层预算策略、价值判断 | 上层 | 本轮设计范围 |

【源码】执行服务在启动 Provider 前完成会话 → 访问 → 预算 → 调用槽的决策，阻断时返回 `not_executed` 与原因码（[execution.py](../../platform-data/src/platform_data/execution.py#L76-L131)、[governance.py](../../platform-data/src/platform_data/governance.py)）。

**禁止**：上层直接读取 `adapters/*.json`、直接调用 `store.access_status`，或据此自行决定是否放行；上层自建限频与重试节奏；上层直接构造 Provider；上层复制一份调用账本。`api.access()` 只用于展示与计划修订，**放行与否始终由 platform-data 在执行时判定**。上层只把 `not_executed` 的原因码当作输入来修订计划。

## 新旧职责映射

| 现有能力 | 当前所在位置 | 新架构归属 | 处置 | 理由 |
|---|---|---|---|---|
| MCP 数据获取 | [mcp_jobs.py](../../discovery/mcp_jobs.py) + `contracts/job-sources.json` | platform-data（外部 CLI Provider 或未来 MCP Provider） | 淘汰旧调用路径 | 工具名与握手属于能力层；业务层不应知道 MCP |
| HTTP 数据获取 | 8 个来源模块自带 `fetch` | platform-data | 迁移 | 已有 HTTP 适配器与证据、限频、暂停 |
| 平台参数与目录 | `jobs.FIELD_NAMES`、各来源硬编码城市/区域 | platform-data（Capability + Catalog） | 迁移 | 目录应有来源、版本与完整性 |
| 岗位标准化 | [jobs.py](../../discovery/jobs.py#L108-L145) `normalize_job` | 业务处理层（领域规范化） | 保留并调整 | 业务字段语义不能进能力层 |
| 招聘条件筛选 | [filters.py](../../discovery/filters.py) | 业务处理层（硬条件验证） | 保留 | 与领域语义绑定 |
| 岗位去重 | `job_record` 唯一键 + `duplicateCandidates` | 业务数据层 + 分析层 | 保留并调整 | 需要实体标识而非仅链接 |
| 公司关联 | [report.py](../../discovery/report.py#L38-L56) | 业务分析层（Company 实体） | 重构 | 现在只是展示分组，没有实体 |
| 历史快照 | `discovery_run`/`job_observation` | 业务数据层 | 保留并调整 | 加入执行引用与范围 |
| 变化发现 | [snapshots.py](../../discovery/snapshots.py) | 业务分析层 + 决策层输入 | 评估重构 | 状态机可留，触发与解读交给 AI |
| 搜索计划 | 任务 JSON + Codex 人工 | 决策层（计划对象） | 重新设计 | 需要可迭代、可解释、可回滚 |
| 搜索执行 | [workflow.py](../../discovery/workflow.py) | 编排层（执行会话） | 重新设计 | 改为调用 platform-data 统一接口 |
| 频率与暂停 | [rate_guard.py](../../discovery/rate_guard.py) | platform-data | 淘汰 | 已由统一治理提供且有多进程验证 |
| 报告 | [report.py](../../discovery/report.py#L58-L160) | 结果交付层 | 保留并调整 | 渲染可留，输入改为调查结论 |
| 线索核对 | `source_leads`/`lead_verification` | 分析层（线索） | 暂缓 | 依赖固定外部快照，待确定通用来源 |
| 本地回放 | `ReplayTools` | 测试与回归 | 保留 | 离线验证基础 |

## 目标架构

```mermaid
flowchart TD
    subgraph L1["目标与决策层（AI）"]
        GOAL["目标理解 Goal"]
        PLAN["调查计划 Plan 每轮"]
        JUDGE["价值判断与收敛 Finding / Uncertainty / Stop"]
    end
    subgraph L2["任务编排与处理层"]
        ORCH["调查循环 Investigation / Round"]
        HANDLE["执行会话 SourceHandle"]
        NORM["招聘字段映射与硬条件验证"]
        DOM["业务数据 Job / Company / Observation / Change / Finding"]
    end
    subgraph L3["能力与获取层 platform-data"]
        PD["api.sources / describe / catalogs / execute / inspect / batch"]
    end
    GOAL --> PLAN --> ORCH
    ORCH -->|Request| HANDLE -->|公开 API| PD
    PD -->|Execution 与 Evidence 引用| HANDLE --> ORCH
    ORCH --> NORM --> DOM --> JUDGE
    JUDGE -->|缺口或新线索| PLAN
    DOM --> REPORT["调查结论报告"]
```

| 层 | 职责 | 不负责 |
|---|---|---|
| 决策层（AI） | 理解目标、选择来源与能力、制定与修订计划、判断价值与不确定性、决定是否继续 | 拼接请求细节、解析原始响应、管理限频 |
| 编排层 | 把计划拆成 Request、调用能力层、管理整体预算与进度、字段映射、写业务数据、汇总报告 | 决定调查方向、解释来源原始字段 |
| 能力层（platform-data） | 能力发现、目录、执行、证据、会话/访问/限频/预算 | 业务实体、去重、报告 |

【建议】决策层以“计划对象 + 决策记录”形式落地，而不是让 AI 直接调用工具：AI 产出 `Plan`，编排层执行后回传 `Round`（含覆盖缺口、被拒原因、证据摘要），AI 基于它产出下一轮计划。这样 AI 的判断可审计，也不会把探索过程藏进黑箱。

## 执行会话与 Gateway 决策

【源码】当前公开 API 的形态决定了“直接调用”并不顺手：

| 事实 | 依据 | 影响 |
|---|---|---|
| `execute` 每次按来源重新构造绑定 | [api.py](../../platform-data/src/platform_data/api.py) 的 `open_service` | BOSS 每次重新执行 `--version`；fixture 每次要重新传 `path` |
| 来源构造参数必须每次透传 | `execute(..., **options)` | 漏传 `data_dir`、`cdp_url` 或 `path` 即失败 |
| `Store` 生命周期由调用方管理 | `open_store` 返回 `Store` | 上层要负责关闭连接，容易泄漏 |
| 没有“已绑定来源”的句柄 | 公开 API 一览 | 无法把“用哪个来源、什么配置”表达为对象 |

【建议】**取消独立 Gateway 模块，改为一个最小的执行会话对象**（暂名 `SourceHandle`）：

| 做 | 不做 |
|---|---|
| 持有 `Store`、来源名与构造参数，唯一负责关闭连接 | 不重新判断暂停、冷却、限频或预算 |
| 提供 `execute`、`inspect`、`describe`、`access`、`session`、`catalogs` | 不转译请求契约，不包装或重写错误码 |
| 原样上抛 `not_executed` 与原因码 | 不维护上层自己的访问状态机 |
| 一次构造、多次调用 | 不做 API 版本适配（固定依赖版本即可） |

保留它的理由只有三条：来源配置只写一次、`Store` 生命周期有唯一所有者、上层代码不出现 `ExecutionService` 这类内部符号。它不改变契约，也不复制治理。若实现时发现它退化为纯转发，应当直接删掉，改用模块级函数。

接入方式本身仍按上一轮结论：**进程内 Python API**。CLI、MCP、HTTP 三种方式在这一轮没有新增证据支持，仍然只为跨语言、远程调用或独立部署准备；当前没有这类使用方。

## AI 自主探索闭环

```mermaid
flowchart TD
    A["用户目标"] --> B["目标解析<br/>主题 / 实体 / 范围 / 条件 / 时间 / 预算 / 交付"]
    B --> C["能力发现<br/>sources + describe + access"]
    C --> D["制定计划<br/>选择来源·能力·参数·顺序"]
    D --> E["编排执行<br/>Request → platform-data.execute"]
    E --> F{"结果与证据分析"}
    F -->|覆盖不足| G["扩展范围<br/>加城市/加来源/换参数"]
    F -->|发现新线索| H["派生调查<br/>公司·相似岗位·相关主题"]
    F -->|命中条件| I["记录 Finding"]
    F -->|证据不足| J["标注不确定并请求补证"]
    G --> D
    H --> D
    J --> D
    I --> K{"预算与收敛判断"}
    K -->|未达标且预算允许| D
    K -->|达标或预算耗尽| L["输出调查结论"]
```

【建议】闭环必须有明确停止条件，否则会无限扩张：

| 停止条件 | 判据 |
|---|---|
| 覆盖达标 | 计划中的来源与范围都已执行，且覆盖缺口已解释 |
| 边际收益低 | 连续 N 轮无新 Finding、无新线索、覆盖率提升低于阈值 |
| 预算耗尽 | 请求数/时长/轮数达到目标预算 |
| 证据不足 | 关键结论缺证据且无法在本预算内补齐 |
| 访问受限 | platform-data 返回暂停、冷却或认证阻断 |

每次循环产出可复核的记录：本轮目标、发出请求、实际范围、采纳/拒收计数、新线索、结论变化。

## 业务数据与证据关系

```mermaid
flowchart LR
    subgraph PD["platform-data：获取事实"]
        REQ["Request 原始意图"]
        EXE["Execution 执行摘要"]
        RAW["provider_raw / origin_raw"]
        NOR["normalized 该 Provider 字段集"]
        REJ["Rejection 拒收观测"]
        REQ --> EXE
        EXE --> RAW
        EXE --> NOR
        EXE --> REJ
    end
    subgraph UD["information-discovery：业务数据"]
        OBS["Job Observation"]
        JOB["Job"]
        COM["Company"]
        CHG["Change Event"]
        FND["Finding"]
        OBS --> JOB
        JOB --> COM
        OBS --> CHG
        CHG --> FND
    end
    EXE -. "execution_id" .-> OBS
    REJ -. "原因码与证据引用" .-> CHG
    NOR -. "字段映射" .-> OBS
```

| 概念 | 归属 | 关系 |
|---|---|---|
| Request / Execution / 原始证据 / normalized / Rejection | platform-data | 只存获取事实；上层用 `execution_id` 与证据引用关联 |
| Job Observation | 上层 | 一次观测的业务结论，**必须**记录 `execution_id`；失效或缺失即视为不可追溯 |
| Job / Company / Change Event / Finding | 上层 | 业务实体与结论，引用 Observation 而非原始响应 |

【源码】`inspect(execution_id)` 返回状态、请求意图、三层范围、观测、判定与证据引用；`artifact_path` 可直接定位到 `response_body`（[execution.py](../../platform-data/src/platform_data/execution.py) 的 `inspect` 分支）。

**约束**：上层不读 platform-data 的 SQLite；不复制 `provider_raw` 全文；Observation 只保存 `execution_id`、证据引用与业务字段。需要复核时按 `inspect` 回读。

## Investigation / Plan / Round / Request / Execution

```mermaid
flowchart TD
    INV["Investigation 一次调查<br/>目标·预算·状态"] --> P0["Plan 第 0 轮<br/>来源·能力·参数·顺序"]
    P0 --> V{"编排层校验<br/>能力存在·参数合法·范围可解释"}
    V -->|通过| R0["Round 0<br/>Request 列表 + 预算"]
    V -->|拒绝| P0b["回退给 AI：不可执行的计划与原因"]
    R0 --> X0["Execution 引用<br/>来自 platform-data"]
    X0 --> A0["分析：采纳/拒收/覆盖缺口/新线索"]
    A0 --> F0["Finding / Uncertainty"]
    A0 --> N1["Plan 第 1 轮"]
    N1 --> R1["Round 1"]
    R1 --> X1["Execution 引用"]
    X1 --> S{"停止判断"}
    S -->|继续| N1
    S -->|停止| END["Investigation 结论 + 停止原因"]
```

| 概念 | 是否独立建模 | 理由 |
|---|---|---|
| Investigation | 是 | 跨轮次的生命周期与最终结论，需要唯一标识 |
| Plan | 随 Round 保存 | 一轮计划只对该轮有意义，独立建表没有增益 |
| Round | 是 | 记录“这一轮决定了什么、执行了什么、得到什么” |
| Request | 内嵌在 Round | platform-data 已保存原始请求；上层只存引用与业务意图 |
| Execution | 只存引用 | 执行事实与证据归 platform-data，不复制 |
| Finding | 是 | 结论要能被引用、被推翻、被后续调查复用 |

六步协作【建议】：

1. **AI 产生计划**：读取 `sources/describe/access/session/catalogs` 的结果，产出 `Plan`（来源、能力、参数、依赖顺序、本轮预算、期望覆盖）。
2. **编排层校验计划**：只校验可执行性——能力是否存在、参数是否符合声明、依赖顺序是否成立、范围是否可解释、预算是否在允许范围；**不评估调查价值**。
3. **生成 Request**：把计划项翻译成 platform-data 请求，写入 Round，并记录原始意图与允许偏移。
4. **关联 Execution**：执行后把 `execution_id`、状态、原因码写回 Round；`not_executed` 的原因码原样保留，供 AI 修订计划。
5. **分析并生成下一轮**：由固定规则产出覆盖缺口、被拒原因、新线索候选，AI 据此产出下一轮 `Plan`。
6. **记录停止原因与结论**：`Investigation` 结束时写入停止条件（覆盖达标/收益低/预算耗尽/证据不足/访问受限）与结论，结论必须引用 Finding 与 Execution。

【源码】`not_executed` 的原因码已标准化为 `paused_static`、`paused_runtime`、`cooldown`、`busy`、`rate_limit`、`auth_required`、`budget_*`、`invalid_parameters` 等（[governance.py](../../platform-data/src/platform_data/governance.py)、[execution.py](../../platform-data/src/platform_data/execution.py)）。上层应只读这些码来修订计划，不自行推断访问状态。

## 分阶段迁移

| 阶段 | 目标 | 修改范围 | 依赖 | 交付物 | 验收 | 不做 |
|---|---|---|---|---|---|---|
| **A 接入边界** | 只证明“上层经公开接口使用能力层”成立 | 新增执行会话对象与其测试 | platform-data 公开 API | 会话对象 + 边界测试 | 见下节 | 迁移业务、AI 决策、真实采集 |
| **B 招聘垂直闭环**（方案见[阶段 B 设计](phase-b-recruitment-vertical-slice.md)） | 单来源跑通目标→计划→执行→映射→入库→报告 | 新增 `upper/domain`、`upper/run`，复用 `filters`/`normalize` | A | 一条真实闭环 + 离线回放 | 真实来源跑通；BOSS 暂停时返回明确阻断 | 多来源、持续发现 |
| **C 业务分析迁移** | 去重、公司关联、历史查询、变化发现 | 迁移 `snapshots/series/coverage/duplicate`，引入 Company/Change Event | B | 历史查询与变化报告 | 旧历史可查，结论可追到 Observation 与 Execution | 自动归并 |
| **D AI 自主探索** | 计划可迭代、线索可扩展 | 新增 `upper/plan`、决策记录、轮次编排 | B、C | 探索闭环与停止条件 | 能自主扩展 2 轮以上，每轮有缺口与结论变化 | 无人值守 |
| **E 持续发现** | 周期复检与变化提醒 | 新增调度入口（本轮不做） | D、C | 周期任务与差异报告 | 按计划复检并只报变化 | 分布式调度 |

依赖是严格串行的：C 依赖 B 产生的业务数据，D 依赖 C 的查询能力，E 依赖 D 的计划能力。**A 与 B 必须分别验收**，不允许合并成一次替换旧执行器的重构。

## 阶段 A 实施范围

| 项 | 内容 |
|---|---|
| 是否需要 Gateway | 不需要独立 Gateway；只做上述**执行会话对象**，若实现后退化为纯转发则删除 |
| 最小调用方式 | `SourceHandle(store_path, source, **options)` → `describe/access/session` → `execute(request, budget)` → `inspect(execution_id)` |
| Fixture 执行与 inspect | 用 `fixture` 来源执行一次，得到 `execution_id` 与观测 |
| 独立进程追溯 | 另一进程只凭状态目录与 `execution_id` 复核执行、观测与证据路径 |
| 暂停状态下不启动 Provider | 用 BOSS 的**静态暂停**验证：先确保会话可用（注入 `doctor` 返回 READY 的替身或配置好可执行文件与数据目录），再断言返回 `not_executed`/`paused_static`，且不发出任何平台请求 |
| 不导入 Provider 内部 | 测试断言上层模块不出现 `boss_cli_execution`、`flexport_execution`、`acquire` 等符号 |
| 不读内部数据库 | 测试断言上层不出现 `sqlite3` 直连 platform-data 目录、不出现 `platform-data/index.sqlite3` |

**暂停测试的要点**：断言的是 platform-data 自己返回 `not_executed`，不是上层提前判断暂停。上层不得读取 `adapters/boss.json`，也不得调用 `access_status` 来做阻断决定；`access()` 仅用于展示与计划修订。

【源码】决策顺序是会话 → 访问控制，所以“未登录/工具不可用”会先于“暂停”给出 `auth_required`：用默认配置调用 BOSS 时实际返回的是 `auth_required`（`doctor` 找不到可执行文件），而不是 `paused_static`。要验证暂停门禁，必须让会话先就绪；两条路径都发生在业务命令之前，都不发平台请求。

阶段 A **不迁移**旧招聘业务、不修改历史数据、不实现 AI 决策、不接入真实采集。

## 第一项开发任务

**建立执行会话对象并证明接入边界成立。**

| 项 | 内容 |
|---|---|
| 目标 | 新增最小的执行会话对象，封装 `platform_data.api`；用测试锁死“经公开接口、不碰内部” |
| 范围 | 只新增会话对象与其测试；不迁移 `workflow`、不改旧数据库、不接真实平台 |
| 依赖 | platform-data 现有公开 API；fixture 来源；BOSS 的静态暂停状态 |
| 验收 | fixture 执行 + 跨进程 inspect 通过；会话就绪且来源暂停时返回 `not_executed`/`paused_static` 且未发出业务调用；断言不导入 Provider、不直连内部库 |
| 不做 | 计划生成、HTTP 接入、报告 |

## 阶段 A 实施记录

【源码】阶段 A 已按批准范围实施，只新增上层接入边界，未修改 platform-data 逻辑、未迁移数据库、未执行真实采集。

| 交付物 | 位置 |
|---|---|
| 执行会话对象与上下文管理器 | [upper/handle.py](../../upper/handle.py) |
| 模块说明与调用方式 | [upper/README.md](../../upper/README.md) |
| 依赖声明 | [requirements.txt](../../requirements.txt) 增加 `-e ./platform-data` |
| 接入边界测试（含受控 CLI 替身） | [tests/test_upper_contract.py](../../tests/test_upper_contract.py)、[tests/upper_boss_stub.py](../../tests/upper_boss_stub.py) |

| 编号 | 验收项 | 结果 |
|---|---|---|
| A-01 | 公开 API 接入 | 通过：只经 `platform_data.api` 构造，不出现 Provider 符号 |
| A-02 | 能力发现 | 通过：`describe` 返回能力、模式、契约版本与目录要求 |
| A-03 | Fixture 执行 | 通过：`completed`，计数 `observed=2/accepted=1/rejected=1` |
| A-04 | Execution 追溯 | 通过：`execution_id` 稳定且可重复读取 |
| A-05 | 跨进程查询 | 通过：原进程结束、关闭连接后，新进程按标识复核 |
| A-06 | Evidence 关联 | 通过：`provider_raw`/`normalized` 引用与 `derived_from` 可解析；上层不解释内部路径 |
| A-07 | 存储隔离 | 通过：源码扫描不含 `sqlite3`、`index.sqlite3`、`artifact_path` |
| A-08 | 治理隔离 | 通过：不出现 `reserve`、`access_status`、`minimum_interval` |
| A-09 | 暂停门禁 | 通过：Session=READY 且来源静态暂停时返回 `not_executed`/`paused_static`，业务调用为 0 |
| A-10 | Provider 隔离 | 通过：不含 `boss_cli_execution`、`flexport_execution`、`fixture_execution`、`platform_data.acquire` |
| A-11 | 错误保留 | 通过：`not_executed` 与原因码原样返回，未转译 |
| A-12 | 业务隔离 | 通过：未引入 Job/Company 模型或既有业务表 |

根套件 `python -m unittest discover -s tests` 运行 62 项全部通过（55 项旧上层 + 7 项接入边界）。文档、任务与 Note 门禁均通过。

### 核对中确认的接口缺口

| 缺口 | 事实 | 本阶段处理 |
|---|---|---|
| 无独立证据内容读取接口 | `inspect` 只返回 `evidence_id`、`kind`、`artifact_path`、`derived_from`；读取正文需经 `platform-data` 的存储句柄 | 上层只保存与校验引用，不读取正文，也不解释 `artifact_path`；登记为后续评估项 |
| 观测路径的根随 Provider 不同 | 夹具为 `["jobs", i]`，BOSS 为 `["data", i]` | 上层不得假定统一根；需要正文时按 `inspect` 的引用转介 |
| 公开工厂每次重建绑定 | `api.session` 与 `api.execute` 都按来源重新构造，构造参数必须每次透传 | 由执行会话对象保存配置并在每次调用复用 |

## 未解决问题与风险

| 问题 | 影响 | 现状与下一步 |
|---|---|---|
| `describe()` 不声明输出字段 | 上层映射可能退化为反向工程 | 【源码】确认缺失；建议后续增加 `output_fields`，本轮不改 platform-data |
| 当前可真实执行来源只有 Flexport | B 阶段只能覆盖 HTTP 一类 | 【源码】BOSS `paused: true`，且 `boss` 可执行文件不在 PATH，会话探测即 UNAVAILABLE；【源码】本机 `codex` 不在 PATH，默认 MCP 链路不可启动 |
| 旧历史数据与新证据模型并存 | 迁移期两套记录 | 【建议】只读保留，逐条回填 `execution_id` |
| AI 计划如何审计 | 结论需可复核 | 【建议】Plan/Round 落库，禁止只留自然语言 |
| 探索成本与收敛 | 可能无限扩张 | 【建议】显式预算与停止条件 |
| 公司实体归并 | 跨来源同名不同公司 | 【未验证】需真实样本评估 |
| platform-data 无 MCP Provider | 旧 MCP 来源无法直接接入 | 【源码】`api.SOURCES` 只有 http / external-cli / fixture |
| 迁移期双写 | 新旧链路可能重复采集 | 【建议】按来源灰度，同一来源同时只允许一条链路 |
| 无独立证据读取接口 | 上层只能拿到引用，读正文需依赖存储句柄 | 【源码】已登记为接口缺口；阶段 B 需要正文时再评估是否在 platform-data 增加只读访问器 |
| 观测路径根不统一 | 跨 Provider 回溯需要分支 | 【源码】夹具 `["jobs", i]`、BOSS `["data", i]`；上层不得假定统一根 |

**阻断项**：不存在阻断设计的事实缺口；B 阶段若限定真实来源，当前只有 Flexport 可用。