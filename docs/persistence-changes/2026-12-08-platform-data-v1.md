---
description: "平台数据 CLI 的 SQLite 索引及 JSON 采集证据格式基线。"
kind: persistence-change
---
# 持久化变更：平台数据 CLI 版本 1

## 摘要

平台数据 CLI 建立独立的目录、调用状态及证据索引，证据保存为版本化 JSON。

## 目录

- [机器声明](#机器声明)
- [兼容性](#兼容性)
- [验证](#验证)
- [开发备注](#开发备注)

## 机器声明

```yaml persistence-change
schemaVersion: 1
id: "2026-12-08-platform-data-v1"
baseline: true
changes:
  - root: platform-data-state
    previous: null
    after: 54b26d336d656f0535fb6333125b80d4a3a441c2136cac552ef1b0ab47ce387f
    decision: version-bump
```

## 兼容性

这是首条基线。CLI 识别版本 1 的证据及索引，索引遇到高版本会报错。证据导出记录成功 JSON 响应的实际字段和类型，脱敏状态等可空字段以运行时语义为准。

## 验证

[结构样本](2026-12-08-platform-data-v1.schema.json)来自真实创建的临时 SQLite 索引和采集流程写出的 JSON 文件。用同形态的成功记录可重现结构摘要。

```powershell
python -m platform_data.schema_evidence <索引路径> <证据路径> <导出路径>
```

## 开发备注

[存储实现](../../platform-data/src/platform_data/storage.py)管理索引版本和证据写入，[模块说明](../../platform-data/README.md)描述目录位置与运行行为。
