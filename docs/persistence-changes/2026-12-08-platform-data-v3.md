---
description: "记录采集批次领取凭证及中断恢复的 SQLite 版本 3。"
kind: persistence-change
---
# 持久化变更：平台数据 CLI 版本 3

## 摘要

批次请求增加领取凭证和期限。领取过期且没有已提交结果时，查询返回待核查的中断状态。

## 目录

- [机器声明](#机器声明)
- [兼容性](#兼容性)
- [验证](#验证)
- [开发备注](#开发备注)

## 机器声明

```yaml persistence-change
schemaVersion: 1
id: "2026-12-08-platform-data-v3"
baseline: false
changes:
  - root: platform-data-state
    previous: "2026-12-08-platform-data-v2"
    after: 5debcd98a60546830fd8d4eb57a13174d2f2453ca02124f1fdde0ff8a66bc43f
    decision: version-bump
```

## 兼容性

打开旧索引会新增领取表。已有证据、完成状态和待执行请求保留。旧版留下的运行状态没有领取凭证，读取时显示中断。这类请求由操作者核查后选择重试或跳过。

## 验证

从实际创建的版本 3 索引和现有采集证据，通过 `platform_data.schema_evidence` 导出[结构样本](2026-12-08-platform-data-v3.schema.json)。[回归测试](../../platform-data/tests/test_cli.py)覆盖旧索引升级、中断后继续执行其他任务和明确重试。

## 开发备注

[存储实现](../../platform-data/src/platform_data/storage.py)负责同一事务提交证据索引和批次结果。
