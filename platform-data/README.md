---
description: "安装独立平台数据 CLI，查询平台能力、目录和采集证据。"
kind: module
---
# 平台数据 CLI

## 摘要

通过 JSON 命令查询平台能力、同步目录、按操作契约获取数据和离线回放证据。读取接口或通过已打开的浏览器触发请求。Playwright 测绘由独立命令提供。

## 目录

- [能力说明](#能力说明)
- [使用方式](#使用方式)
- [行为契约](#行为契约)
- [职责边界](#职责边界)
- [内部设计](#内部设计)
- [延伸阅读](#延伸阅读)
- [已知限制与暂缓工作](#已知限制与暂缓工作)

## 能力说明

目录保存平台编码、名称和层级。操作契约独立声明可用参数，因此已获得分类树仍需另行验证搜索接口是否支持按该分类过滤。

## 使用方式

在项目根目录使用 Python 3.13 虚拟环境安装，再查询配置和本地状态。

```powershell
python -m pip install ./platform-data
platform-data platform list
platform-data capability show boss jobs.search
platform-data catalog show boss cities
platform-data diagnose boss --operation jobs.search
```

BOSS 的 `fetch` 操作当前仍暂停。专用 Chrome 的首屏搜索入口是下文的 `page search`。目录尚无本地快照时，`snapshot` 为 `null`。Flexport 的 Greenhouse 公开招聘板已完成职位列表、详情、办公室和部门的实时验证。

在 Windows 安装 Chrome 后，可用以下命令打开 BOSS 专用 Chrome。出现登录窗口后，在平台页面中完成登录，再运行验证命令。

```powershell
platform-data session login boss
platform-data session verify boss
platform-data session hide boss
platform-data session status boss
```

`session login` 首次启动时直接打开官方登录页。再次执行时，优先切回该账号已有的登录标签页，只恢复该标签页所在窗口。

`session show` 恢复窗口并请求激活前台，`foreground` 报告实际结果。`session close` 关闭专用 Chrome 并保留 Profile，`session open` 使用同一 Profile 重新打开，`session list` 列出已登记的会话。会话命令使用 `--account` 选择账号，默认为 `default`。Windows Profile 保存在 `%LOCALAPPDATA%/platform-data/sessions/<平台>/<账号>/chrome-profile`。

适配器声明同源 `verify_url` 后，`session open` 会打开该验证页。已有 Profile 上一次验证为 `READY` 时，受管采集可以后台重开 Chrome，并在执行前重新核验会话。

### 验证离线执行契约

[应用层执行服务](src/platform_data/execution.py)独立于 CLI。契约修订暂为 `0.1`，不承诺兼容性。测试端用 [RecruitmentFixture](src/platform_data/fixture_execution.py) 绑定本地模拟招聘板；`describe()` 可先查参数与无目录能力，`execute(request)` 返回执行 ID，`inspect(execution_id)` 只需同一状态目录，不需再次提供夹具。职位字段和标题条件由夹具绑定解释，不是核心记录字段。可在仓库根用已有 Python 3.13 运行测试（不需要 Chrome）：

```powershell
$env:PYTHONPATH = (Join-Path $PWD 'platform-data/src')
python -B -X utf8 -m unittest discover -s platform-data/tests -p test_execution.py -v
```

`completed` 意味着整个夹具窗口和摘要已提交；样本处置另分空、全拒收、部分接受和全接受。严格请求不允许用更宽样本时，返回 `not_executed`，不读夹具。读入或解析失败返回 `failed`，未知观测数不写成零。非法请求会在登记前报错。

执行 ID 与现有证据索引 ID 相同。如果进程在读完夹具后、提交摘要前退出，可通过 `Store.list(source)` 找到该执行，再用 `inspect` 查询 `incomplete` 并用 `Store.show(execution_id)` 读取同一工件中已经写入的证据。完整状态和证据在同一文件中原子发布；模拟输出标为 `provider_raw`、出处为 `synthetic`，不是源站原始证据。此路径检测进程中断，不自动续跑，不承诺断电或文件外部损坏的恢复。

### 通过应用层读取 Flexport 招聘板

把 [FlexportHTTP](src/platform_data/flexport_execution.py) 交给 [ExecutionService](src/platform_data/execution.py)，对来源 `greenhouse-flexport` 调用 `execute(request)`；请求使用版本 `0.1`，并指定 `request_id`、`source`、`capability` 和按需的 `parameters`。`describe(capability)` 只读能力声明；`inspect(execution_id)` 仅打开同一状态目录，不重新发请求。

| 能力 | 参数和采样范围 |
|---|---|
| `jobs.list` | 无目录依赖，读招聘板一次返回的完整列表窗口；不做远端搜索或分页。 |
| `offices`、`departments` | 匿名获取并校验完整目录窗口。获取成功后可用 `FlexportHTTP.get_catalog(store, name)` 读取本地快照及证据 ID，不触发请求。 |
| `offices.jobs` | `office` 接受已缓存办公室目录中的唯一名称、路径或编码。返回的是该办公室关联岗位，不按工作地筛选。 |
| `jobs.detail` | `id` 为来源内的正整数职位 ID；响应 ID 不符时保留拒收观测。 |

列表的可选 `title_contains` 是本地标题包含硬条件，不会发给 Greenhouse；调用方未显式给出 `allow_scope_widening: true` 时，执行返回 `not_executed`。办公室名称转编码保持同一语义，同时记录所用快照。真实调用沿用同一状态目录的 60 秒最小间隔、租约、暂停和 429 冷却；每项能力只发一个 GET，不自动重试。

应用层把业务字段转换前的来源响应记为 `origin_raw`，规范观测记为 `normalized`；脱敏、非 JSON 省略和传输失败通过采集工件追溯。执行显示 `incomplete` 时可以查询已登记的原始响应，但不自动补执行或续行。

### 通过应用层调用 boss-agent-cli

[BOSS 绑定](src/platform_data/boss_cli_execution.py)把已安装的 boss-agent-cli 作为外部 Provider，经同一个 `execute(request)` 和 `inspect(execution_id)` 调用。工具版本固定为 `4.0.0`，启动前用 `--version` 核对；不安装、不升级，也不读工具内部数据。

| 能力 | 参数与语义 |
|---|---|
| `jobs.search` | 关键词、城市、薪资、经验、学历、行业、规模、阶段、职位类型和页码。工具按薪资区间重叠筛选；严格下限用 `salary_min_k` 在本地复核，且必须同时给 `allow_approximate_salary`。 |
| `jobs.detail` | 以 `security_id` 取详情，可带 `lid`、`job_id`。参数以连字符开头时放在 `--` 之后，工具不会把它解析成选项。 |
| `cities` | 保存工具内置的 44 个城市名称；没有编码和层级，不代表全国覆盖。 |
| `industries` | 从 `boss schema` 的 `--industry` 选项取候选值，是工具内置映射，不是平台官方完整目录。 |
| `tool.status` | 只读本地登录态，不请求平台。 |

七键信封按真实结构解析：`ok`、`schema_version`、`command`、`data`、`pagination`、`error`、`hints`。完整 stdout 保存为 `provider_raw`，规范观测为 `normalized` 并指回原响应路径；stderr 作为独立诊断保存并脱敏凭据取值。退出码非零、`ok` 为假、正文非法 JSON、空输出和超时分别对应 `failed`、`parse_failed`、`empty_output`、`timeout`，都不冒充确认空样本。

`pagination.has_more` 为 `false` 才算窗口完整；工具报告未知时标为不完整。`title_contains` 是本地硬条件，不发送给工具。命令参数、数据目录、CDP 地址和浏览器来源记录在证据里，CDP 地址只记是否配置。

BOSS 来源当前配置为暂停（`access.paused`）。绑定在启动前检查该状态并返回 `not_executed`/`access_restricted`，不自动清除暂停，也不降级到其他采集通道。

### 读取已打开的 BOSS 岗位页

使用 `session login boss` 打开专用 Chrome，在该窗口登录并手动打开职位结果页。

```powershell
platform-data page read boss
platform-data page read boss --query 机械设备工程师 --city 101010100 > boss-jobs.json
```

命令核对已登记的 Chrome 进程和调试端口归属，再读取已加载职位的 ID、标题、公司、地点、标签和当前选中详情。`--query` 和 `--city` 按标签页地址匹配关键词和城市编码。存在多个匹配标签页时，收窄条件或只保留一个匹配页。两个 `page` 子命令均支持 `--account` 和 `--session-root`。`--devtools-port-file` 仅用于核对对应受管 Profile 的端点文件路径。

输出的 `source` 为 `browser_page`。链接只保留地址和路径。工资字形使用私用区编码时，`salary` 为 `null`，`salary_status` 为 `font_encoded`。页面读取无需 MCP，并且只读取已渲染的内容。用户继续在网页上搜索、翻页或切换详情后，可再次运行命令。`fetch boss jobs.search` 继续受现有访问策略约束。

### 自动搜索 BOSS 岗位

在 BOSS 专用 Chrome 登录后，从终端启动搜索。

```powershell
platform-data page search boss --query 机械设计工程师 --city 101010100 --pages 1 > boss-jobs.json
```

命令在专用 Profile 的临时窗口导航一次。遇到登录、验证或跳出指定搜索范围时，CLI 关闭调试连接并通过标准错误提示。请在原标签页完成官方验证，恢复指定关键词和城市，再在运行命令的终端按回车。CLI 会重新核验专用进程和原标签页。若标签页仍在验证或搜索范围不符，CLI 会断开并再次等待。按 `Ctrl+C` 可取消，交接过的窗口会保留。HTTP 401、403 和 429 按访问策略终止当前采集。

恢复后优先读取重新连接后观察到的匹配列表响应，输出 `source: browser_response`。如果响应已经在断开期间结束，可读取已渲染的首屏，输出 `source: browser_page`，其薪资和字段遵循页面读取契约。需要续页时仍经过请求间隔和页码核验。近期同关键词和同城市的网络响应优先从 SQLite 证据索引复用，`--refresh` 发起新观测并检查平台暂停、冷却和限频。`--pages 2` 会在连接浏览器前报告现有能力上限。

## 公开接口

[api 模块](src/platform_data/api.py)是给其他程序用的入口，不需要了解 HTTP、CDP 或外部 CLI 的细节。

```python
from contextlib import closing
from platform_data import api

store = api.open_store("运行目录/state")
with closing(store.db):
    api.sources()                                  # 来源、Provider 类型与声明
    api.describe("greenhouse-flexport", "jobs.list")
    api.access(store, "greenhouse-flexport")       # 静态暂停、运行态暂停、冷却、占用
    api.session(store, "boss")                     # 统一会话状态
    result = api.execute(store, {                  # 目标请求
        "version": "0.1", "request_id": "r1",
        "source": "greenhouse-flexport", "capability": "jobs.list", "parameters": {},
    })
    api.inspect(store, result["execution_id"])     # 任何进程都能复核
```

`os.environ` 与配置文件不参与选源：来源、参数和预算都在请求与调用参数里。状态目录由调用方决定，两个目录之间不共享证据、访问记录或会话。

## 执行治理

[治理模块](src/platform_data/governance.py)把会话、访问控制、限频预约和预算收成一套决策，执行服务在调用 Provider 之前按 **会话 → 访问控制 → 预算 → 调用槽** 的顺序检查。任何一个不满足都不启动外部进程、不发 HTTP 请求，并登记一条 `not_executed` 执行和原因码。

| 能力 | 契约 |
|---|---|
| 会话 | 状态取 `NOT_REQUIRED`、`READY`、`AUTH_REQUIRED`、`EXPIRED`、`UNAVAILABLE`、`UNKNOWN`；动作取 `status`、`login`、`show`、`hide`、`close`、`verify`，Provider 只声明自己支持的动作，未声明时明确拒绝。匿名来源返回 `NOT_REQUIRED`，不建虚假会话。 |
| 访问控制 | 静态配置暂停与运行态暂停分开报告，429 冷却与调用占用各自独立。`pause_source` 记录原因和类型，`resume_source` 解除运行态暂停；`security` 类暂停必须显式授权才能解除，不会自动清除。每次暂停和解除都写成 `access-control:*` 证据。 |
| 限频 | 调用槽由执行服务统一预约，Provider 不再各自占用；同一 `rate_group` 共享间隔、冷却和占用，不同组互不影响。原因码为 `rate_limit`、`cooldown`、`busy`、`paused_runtime`。 |
| 预算 | `Budget(max_requests, max_seconds, max_pages)`，只对声明分页的能力检查页数。已发出并被记录的请求计入消耗（含失败），被阻断的调用不计。用量写入执行摘要，批次跨进程按快照续计。 |
| 批次 | [批次模块](src/platform_data/batch_execution.py)把一个来源的多条 `Request` 组织成批次，登记为证据工件，逐项保存 `execution_id`；支持创建、查询、执行、暂停和恢复。同一批次用文件锁互斥，中断后已完成项不重跑，部分成功单独标记。 |

治理不接管认证实现：BOSS 的专用 Chrome、扫码与凭据仍由工具自己管理，platform-data 只查询状态；HTTP 公开来源保持匿名。

**预算的时间语义**：`max_seconds` 是**单次运行**的时间上限，按 `monotonic` 计时，跨进程恢复会重新计时；执行结果以 `time_budget_scope: "per_run"` 标注。请求数与页数按批次快照累计，跨进程不会重新获得名额。

## 行为契约

- 命令标准输出为版本化 JSON。失败返回非零退出码，诊断写到标准错误。
- `catalog sync` 获取指定目录。编码重复、字段类型错误或父子关系无效时保留失败证据和上次有效快照。`catalog tree` 查询层级，`catalog diff --before <证据标识>` 与历史证据对比。
- `catalog sync <平台> --all` 按限频逐个同步已验证目录。遇到失败后保留成功结果和失败证据，返回部分完成状态。
- `fetch` 从 JSON 文件或标准输入读参数。操作声明目录引用时，可用已缓存的名称、原始编码，或以斜线分隔的完整目录路径，例如 `工程/开发`。
- `fetch --verify` 可对已发现的操作或参数执行一次试采，照常检查访问状态、限频和目录，证据标记为试采。验证状态由维护者核对证据后更新。
- `batch create <清单>` 保存独立的请求项。用 `batch run <标识> --max-requests <次数> --wait-seconds <秒数>` 按平台间隔继续未完成项；等待预算默认为零，已完成项会跳过。
- 清单的每项可用 `parameters` 写固定参数，并用 `vary` 为城市、分类或页码提供候选数组。CLI 为每种组合创建独立请求并报告待执行、成功或失败数量。
- 进程中断后，领取过期且无已提交结果的任务显示为 `interrupted`。核查后用 `batch resolve <标识> <序号> --retry` 或 `--skip` 明确处置。
- `--adapter <配置文件>` 加载额外的 JSON 适配器。平台标识重复时拒绝加载。
- `capability coverage <平台> <操作>` 显示目录和参数状态，并逐条列出带证据标识的历史结果，包括空列表、访问受限和解析失败。
- `capability audit <平台>` 检查已声明可用项引用的证据是否存在、属于同一操作及适配器版本。参数出现在请求中时只报告存在，配置了可核验的响应对照才判为确认。
- `evidence export --output <文件>` 导出证据，`replay <文件> --fixture` 离线运行同一解析规则。
- `evidence list` 可按操作、带时区的采集时间和原站参数枚举证据。时间范围左闭右开。`replay --current-adapter` 可用当前规则重读原始响应，原证据继续保留旧规则。
- `--state-dir` 指定独立 SQLite 索引和 JSON 证据目录。未指定时使用用户主目录下的 `.platform-data`。已知凭证字段会脱敏，非 JSON 正文只记录省略原因。
- `--cdp-endpoint` 连接本地浏览器。适配器可以声明导航动作、CSS 或 XPath 点击、响应地址和参数。403 会暂停平台。429 按服务端 `Retry-After` 冷却，无有效值时默认至少 120 秒。
- 公开 HTTP 操作匿名执行。需要登录的操作使用同账号的受管 Chrome，通过 CDP 执行，或使用适配器在 HTTPS 操作中明确声明的 `session_cookies`。缺少本地会话且未尝试重开浏览器时保留上次请求时间。受管请求收到 401 时记录 `auth_required`，相关批次项可在登录后续跑。普通请求收到 401 时暂停平台。
- 可选登录的 HTTP 操作优先尝试受管会话。适配器显式声明 `allow_anonymous` 时，缺少登录上下文可转为匿名 HTTP。已经收到受管接口的拒绝响应时，按其状态处理。
- `session status` 分别报告 `browser`、`auth` 和 `operation_access`。登录证据不足时返回 `UNKNOWN`。平台暂停与限流仍约束已登录的会话。
- 受管 CDP 的导航操作使用临时后台标签页，采集结束释放该页面。点击契约使用已打开的匹配页面。
- 对使用 HTTP 200 返回访问限制的平台，适配器可声明 `access_signals`，按 JSON 字段路径和已核验的值识别限制并持久暂停。
- 共用服务额度和访问状态的适配器可设置同一个 `access.rate_group`，并使用相同的 `minimum_interval`。在同一状态目录内，该组共享调用槽、冷却和暂停。

## 职责边界

此模块负责平台目录、接口请求和证据。招聘任务、跨平台去重、业务 SQLite 和报告归属 [信息发现执行器](../discovery/README.md)。

## 内部设计

<details>
<summary>实现细节</summary>

安装可选项 `lab` 后可运行 `platform-data-lab`，按 JSON 测绘配方读取浏览器响应并输出回放样本。

已知页面和触发动作时，可先用 `platform-data-lab --discover` 列出响应候选。默认观察同源 XHR 和 Fetch，配方可用 `response_origins` 声明允许观察的其他来源。确认候选后，再用目标响应规则生成样本。

`--discover --observe-seconds 90` 只监听现有标签页，由操作者在这一时段内手动导航或执行页面操作。被动观察记录去掉查询参数的请求地址、方法和状态，以及页面文档响应状态。

BOSS 测绘使用已登记的专用 Chrome，可用 `--account` 和 `--session-root` 选择会话。其他平台通过 `--cdp-endpoint` 指定本地端点。

已确定目标响应时，带匹配规则运行 `--observe-seconds 90` 可等待同源响应，生成脱敏后的 JSON 回放样本。

[示例适配器](examples/demo-adapter.json)演示 HTTP 城市目录与 CDP 岗位搜索的契约。样例使用保留域名，其状态只用于示例。以下查询读取适配器声明和离线样本，不会访问站点。

```powershell
platform-data --adapter platform-data/examples/demo-adapter.json capability show demo jobs.search
platform-data replay platform-data/examples/demo-search.fixture.json --fixture
```

新平台先分别核对目录和操作。在能正常访问的平台页面，用测绘配方记录 `page`、可选 `selector`、`response` 和 `response_path`。列表响应走 POST 时，可在 `response.json` 用字段路径匹配已知参数。核对样本里的原始编码与响应字段，再将对应规则写进适配器。如果判断平台支持某个筛选参数，用有区分度的目录值对照验证，提供请求证据后再登记为可用。按同一方式核验城市、岗位分类、行业、其他筛选项、列表分页及详情。

| 入口 | 职责 |
|---|---|
| [适配器样例](src/platform_data/adapters/boss.json) | 声明平台、访问状态、目录、操作和参数 |
| [执行与解析](src/platform_data/acquire.py) | 解析参数、选择传输、转换响应并关联证据 |
| [状态存储](src/platform_data/storage.py) | 持久化调用状态、证据索引和目录快照 |
| [会话管理](src/platform_data/session/commands.py) | 管理独立 Chrome、人工登录及验证 |
| [页面读取](src/platform_data/browser_page.py) | 连接已登记的专用 Chrome，读取当前 BOSS 职位页 |
| [浏览器搜索](src/platform_data/browser_search.py) | 限频执行 BOSS 搜索，保存响应证据与部分结果 |
| [搜索页控制](src/platform_data/boss_search_page.py) | 监听跳转、交接给用户并恢复读取 |
| [测绘命令](src/platform_data/lab.py) | 捕获已匹配的网络响应和生成回放样本 |

</details>

## 延伸阅读

- [项目架构](../docs/architecture.md)说明独立 CLI 与现有招聘执行链的关系。
- [招聘调用约束](../docs/subsystems/信息发现.md#调用约束与恢复)说明真实来源试采的频率和恢复条件。
- [研发任务](../dev-tasks/archive/delivered/2026-12-08-独立平台数据获取CLI.md)记录交付和验证。
- [验收矩阵](验收.md)记录契约测试、真实证据和能力缺口。

## 已知限制与暂缓工作

- BOSS `fetch` 仍暂停。断开连接和回车恢复通过了本地 Chrome 验收，原站行为等待复测。原站续页、目录与详情尚待验收。[验收记录](验收.md#会话管理)
- 生产招聘执行器仍从已有连接器取数，业务切换等待首个平台的真实证据。
