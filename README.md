# cms-monitor

**通用**苹果 CMS / MacCMS `provide` 采集接口探活与目录维护（自用）。

> 本仓库曾从「播放器订阅」方向改过；**核心目标不是**服务 LibreTV / MoonTV+ / TVBox，  
> 而是维护一份 **与客户端无关的接口目录 + 健康数据**。播放器格式只是可选适配器。

## 核心产物（通用）

| 文件 | 说明 |
|------|------|
| `docs/data/endpoints.json` | **主输出**：`{name, api, detail, adult, protocol}` 列表 + 可选 lives |
| `docs/data/endpoints-clean.json` | 过滤成人标注后的同一结构 |
| `docs/data/latest.json` | 完整探活快照（含 latency、错误等） |
| `docs/data/online.json` / `offline.json` | 按站点首页是否在线拆分 |
| `docs/data/catalog.json` | 跨次累积的接口目录（上游挂了仍可再探） |
| `docs/data/reputation.json` | 历史成功率 |
| `docs/data/stats.json` | 汇总统计 |

主订阅（推荐给任意程序消费）：

- https://chhjb.github.io/cms-monitor/data/endpoints.json  
- 备用：https://cdn.jsdelivr.net/gh/chhjb/cms-monitor@main/docs/data/endpoints.json  

监控页：https://chhjb.github.io/cms-monitor/

## 可选适配器（可不用）

若你仍要喂给特定播放器，仓库会**附带**生成（不影响核心 schema）：

| 适配 | 文件 |
|------|------|
| LibreTV SourceList | `libretv-sources*.json` |
| TVBox sites | `tvbox-sites*.json` |

## 架构（发现 × 记忆 × 探活）

```text
种子 EXTRA_SOURCES
  + 多路上游公开清单（可失败）
  + catalog 历史记忆
      → 归一去重 → provide 探活 → 声誉
      → endpoints.json（通用）
      → （可选）播放器适配 JSON
```

- **上游挂了**：仍用种子 + catalog 继续探活，不会空转成「零源」设计目标  
- **主动发现**：当前是轻量的（种子/社区/记忆），不是全网爬虫  

协议参考：[MacCMS provide API](https://maccms.club/docs/integrations/provide)（list/detail、JSON/XML）。

## 本地

```bash
pip install -r requirements.txt && python monitor.py
```

Actions 每 6 小时跑一次；也可手动 `workflow_dispatch`。

## 许可

MIT
