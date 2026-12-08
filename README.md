# information-discovery

信息发现系统，当前聚焦招聘信息发现。V0.1 由 Codex 把自然语言目标转成招聘发现任务，复用现有 MCP 获取数据，并用本地 SQLite 保存证据与报告。

## 快速开始

在仓库根目录准备 Python 3.13 环境。在 Windows PowerShell 执行：

```powershell
py -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt
```

先按[离线回放](docs/cookbook/招聘离线回放.md)验证一次。实时使用时，向 Codex 提出目标，例如「帮我了解上海 Java 开发岗位的市场情况」，由 Codex 按[Codex 操作说明](workbench/Codex操作说明.md)生成任务和解释结果。实时调用依赖已配置的 mcp-jobs 2.0.0。

## 研发入口

- [项目规则](AGENTS.md)
- [架构与职责](docs/architecture.md)
- [任务、结果和数据契约](docs/subsystems/信息发现.md)
- [招聘来源登记](docs/source-registry.md)
- [研发任务](dev-tasks/README.md)
- [验收报告](docs/acceptance-v0.1.md)
- [研究与技术参考](docs/research/README.md)

## 本地检查

```powershell
.venv/Scripts/python.exe -X utf8 -m unittest discover -s tests
```

治理检查使用 Node.js 22.18 或更新版本及 pnpm 11.24.0。命令见[检查脚本说明](scripts/README.md)。模板材料的许可见 [LICENSE.template](LICENSE.template)。
