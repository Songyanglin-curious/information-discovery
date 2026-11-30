# 项目架构

项目目标是构建信息发现系统。仓库处于初始化阶段，业务入口、模块边界和业务验收方式待确定。

当前可运行的入口是本地研发检查。安装步骤和命令见[项目 README](../README.md#本地检查)。

## 共享研发工具链

- 先读[根 AGENTS](../AGENTS.md)决定修改范围与同步义务。外部约束保留在[dev-inputs](../dev-inputs/README.md)，本次目标和交付在[dev-tasks](../dev-tasks/README.md)，长期取舍和被否决的方案在 [Agent Note](../.agents/notes/README.md)。
- 写文档时按[文档标准](AGENTS.md)找归属；改动持久化结构时，查[持久化记录](persistence-changes/README.md)区分结构证据与兼容决策。
- 改代码前查[核心准则](core-guidelines/README.md)，评审特定工件时查[防御性模式](defensive-patterns/README.md)。[Cookbook](cookbook/README.md)保存可复验的操作步骤，[复盘](postmortem/README.md)保存单次事故与防止复发的措施。
- 运行检查从[工具模块](../scripts/README.md)进入；哪些文件受检查、哪些结果还需人判断，见[文档门禁](subsystems/documentation-gates.md)。这些是本地研发命令，不是项目构建、发布或部署入口。
