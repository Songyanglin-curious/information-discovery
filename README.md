# information-discovery
信息发现系统

## 研发入口

- [项目规则](AGENTS.md)
- [项目架构](docs/architecture.md)
- [研发任务](dev-tasks/README.md)
- [检查命令](scripts/README.md)

## 本地检查

使用 Node.js 22.18 或更新版本及 pnpm 11.24.0。在仓库根目录运行：

```sh
pnpm install --frozen-lockfile
pnpm run test:docs
pnpm run test:notes
pnpm run verify-tasks
```

模板材料的许可见 [LICENSE.template](LICENSE.template)。
