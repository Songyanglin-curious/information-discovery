# Codex 操作说明

最近验证：2026-12-01 / Windows PowerShell（离线回放与查询）

## 从用户目标开始

1. 从自然语言明确需要发现的内容。把「了解上海 Java 开发岗位」整理为关键词 `Java`、城市 `上海`、首页，并按用户需求决定详情数量。[示例任务](../examples/上海-Java-任务.json)展示完整输入。缺少城市且无法从对话确定时向用户确认。
2. 读取[来源登记](../docs/source-registry.md)。正常工作只用本仓库的执行入口发起采集，由入口检查本地频率、读取已注册 MCP、发现真实 schema 并调用搜索或详情。直接调用 MCP 会绕过项目频率记录。
3. 根据报告核对来源状态、实际地点、字段和样本限制。详情预算只指定数量，执行器优先主要来源和缺公司名的记录。需要追溯时按执行标识读 JSON 结果和 SQLite 观测。把采纳与排除情况交代给用户。

实时手动触发使用以下命令。将任务文件换为本次目标整理出的 JSON。通过[离线回放](../docs/cookbook/招聘离线回放.md)可以先验证契约与数据库。

```powershell
.venv/Scripts/python.exe -X utf8 -m discovery run examples/上海-Java-任务.json
```

要找上海月薪范围与 20–30 千元有交集、学历要求最高为本科、接受四年经验的 Java 岗位，在该任务的 `request` 中加入以下字段。报告会分别列出条件不符与缺少可核验证据的卡片数量。判断口径见[按招聘条件筛选](../docs/subsystems/信息发现.md#按招聘条件筛选)。

```json
"filters": {"monthlySalaryK": {"min": 20, "max": 30}, "maxRequiredEducation": "本科", "experienceYears": 4}
```

如果只收录标题明确写出产品经理的岗位，在 `filters` 中加入 `"titleAny": ["产品经理", "Product Manager"]`。匹配任一短语即可满足标题条件，同时仍需满足其余筛选条件。

## 用公开列表验证增量

选择一个有正式招聘列表的城市并填写 `publicPages`。每个平台取一个官方页面，[北京公开列表任务](../examples/北京-公开列表-任务.json)示范三个只读样本。先建立基线，按[调用约束](../docs/subsystems/信息发现.md#调用约束与恢复)留出额度及时间，再做复测。

```powershell
.venv/Scripts/python.exe -X utf8 -m discovery run examples/北京-公开列表-任务.json
.venv/Scripts/python.exe -X utf8 -m discovery run examples/北京-公开列表-任务.json --refresh
.venv/Scripts/python.exe -X utf8 -m discovery compare <基线执行标识> <复测执行标识>
```

用报告中的两个执行标识替换占位符。遇到来源限制，先按官方要求处理。其余未暂停来源可以用只含该来源原页面的任务复测，比较会按共同范围逐源核对。参照[快照状态](../docs/subsystems/信息发现.md#招聘快照比较)解读首次见到、已见过、字段变化及单页未覆盖。

多轮试采结束后，按[招聘试采汇总](../docs/cookbook/招聘试采汇总.md)生成跨轮样本报告。

需要验证猎聘连接器改动时，按[猎聘候选试采](../docs/cookbook/猎聘候选试采.md)使用显式候选入口。

## 追溯一项证据

从 JSON 报告读出执行标识和某个字段的 `observationId`。下面用离线回放库查询，实时库可省略 `--db`。加 `--raw` 才展示原始响应。

```powershell
$runId = '填入报告中的执行标识'
$observationId = 7
.venv/Scripts/python.exe -X utf8 -m discovery --db data/demo.sqlite3 observations $runId --id $observationId --raw
```

## 受限时怎么处理

先查[调用约束与恢复](../docs/subsystems/信息发现.md#调用约束与恢复)。需要登录时，由用户在官方页面操作。人工核实来源恢复后，用 `python -m discovery unblock <来源> --reason <核实依据>` 解除本地暂停。排查 MCP 时先运行 `python -m discovery tools`，该命令只做握手和工具发现。
