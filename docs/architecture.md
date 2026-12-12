# 信息发现架构

信息发现 V0.1 聚焦招聘岗位，以可追溯的职位、页面样本和观测时序为基础。当前先验证职业与城市覆盖及持续新增发现，再依据招聘覆盖缺口决定扩展来源。三层接口各自拥有自己的输入和输出。

| 层 | 当前实现 | 交付物 |
|---|---|---|
| 目标与决策层 | Codex | 读懂用户目标，确定关键词、城市、范围和详情需求，提交任务并解读结果。 |
| 任务编排与处理层 | Codex 加本地执行器 | 根据登记选择能力，管控调用，验证、去重、保存数据并生成报告。 |
| 上层接入边界 | [upper](../upper/README.md) 包 | 阶段 A 起经 platform-data 公开 API 使用获取能力；只做来源绑定与执行追溯，不复制治理。 |
| 能力与获取层 | platform-data 与 mcp-jobs 2.0.0 | platform-data 提供来源目录、执行治理与证据；旧执行器仍走 mcp-jobs 的浏览器采集。 |

第一层只依赖[任务与结果契约](subsystems/信息发现.md)。第二层通过[来源登记](source-registry.md)和实测工具 schema 使用第三层。DSH 接手时实现同一输入输出和运行规则，复用 SQLite 与 MCP 适配器或提供行为等价的实现。

[执行模块](../discovery/README.md)提供实际 CLI，[Codex 操作说明](../workbench/Codex操作说明.md)用于 Codex 接单和排错。[验收报告](acceptance-v0.1.md)记录端到端结果。

[平台数据 CLI](../platform-data/README.md)独立安装和验证，提供平台目录、HTTP/CDP 执行和证据回放。CLI 在 Windows 上管理按平台和账号隔离的 Chrome 会话。BOSS 页面读取、搜索和测绘使用登记的专用 Chrome。Flexport 公开招聘板已经通过实时验收，招聘执行器通过 CLI 接入的设计留待下一批。

## 研发工作

[根规则](../AGENTS.md)定义同步义务。[任务](../dev-tasks/README.md)记录交付，[Agent Note](../.agents/notes/README.md)记录取舍，[检查脚本](../scripts/README.md)验证项目治理文件。
