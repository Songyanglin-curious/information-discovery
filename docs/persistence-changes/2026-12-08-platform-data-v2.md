---
description: "平台数据 CLI 新增批次任务与平台冷却期限的 SQLite 结构。"
kind: persistence-change
---
# 持久化变更：平台数据 CLI 版本 2

## 摘要

平台数据索引新增批次、请求项和平台限流冷却期限。

## 目录

- [机器声明](#机器声明)
- [兼容性](#兼容性)
- [验证](#验证)
- [开发备注](#开发备注)

## 机器声明

```yaml persistence-change
schemaVersion: 1
id: "2026-12-08-platform-data-v2"
baseline: false
changes:
  - root: platform-data-state
    previous: "2026-12-08-platform-data-v1"
    after: ccb59b47691485f197eb22485ab32e7d62f664d0ddebce9b402c5f25b14acf3f
    decision: version-bump
```

## 兼容性

打开版本 1 索引时创建新表并更新版本。已有目录、证据索引和访问状态保留。证据 JSON 仍为版本 1，实际请求字段及目录证据位于可选字段中。

## 验证

使用现行采集流程写入索引和响应文件，再由 `python -m platform_data.schema_evidence` 输出[实际结构](2026-12-08-platform-data-v2.schema.json)及 SHA-256。回归测试使用版本 1 基线核对迁移。

## 开发备注

[索引初始化](../../platform-data/src/platform_data/storage.py)维护数据库版本。
