---
description: "记录独立 Chrome 的会话登记文件结构。"
kind: persistence-change
---
# 持久化变更：平台数据会话登记

## 摘要

按平台和账号登记 Chrome 进程身份、登录页面标识与认证状态。Chrome Profile 由 Chrome 自身管理。

## 目录

- [机器声明](#机器声明)
- [兼容性](#兼容性)
- [验证](#验证)
- [开发备注](#开发备注)

## 机器声明

```yaml persistence-change
schemaVersion: 1
id: "2026-12-09-platform-data-session"
baseline: true
changes:
  - root: platform-data-session
    previous: null
    after: 7dd79ac40d06f03c99fc6b92a04f16d4c8073e4b1ef91df08dc0664bf0e764cc
    decision: same-version
```

## 兼容性

首次登记单独的会话文件。CLI 启动 Chrome 后写入进程号和创建时间，人工登录与验证逐步补充认证状态及页面标识。已退出实例的登记可在重开同一 Profile 时更新。

## 验证

在专用 BOSS Chrome 打开官方登录页并执行验证后，用 `python -m platform_data.session.schema_evidence <session.json> <输出文件>` 从实际登记生成[字段结构](2026-12-09-platform-data-session.schema.json)。结构证据包含字段名及类型。

## 开发备注

[会话登记实现](../../platform-data/src/platform_data/session/registry.py)校验字段并原子替换文件。浏览器认证材料由独立 Chrome Profile 保存。
