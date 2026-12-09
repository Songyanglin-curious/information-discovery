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
