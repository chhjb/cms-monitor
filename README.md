# cms-monitor

**通用** MacCMS / 苹果 CMS `provide` 接口探活与目录维护，并适配主流壳。

## 覆盖范围

| 品类 | 支持方式 |
|------|----------|
| 影视点播 | `provide/vod` 探活（主路径） |
| **短剧** | 内容/站名弱标签 `tags:["short"]`（综合站分类 + 抽样标题） |
| **直播** | `lives` / `liveSources`（M3U，含多路 IPTV 种子） |
| 动漫/剧集等 | 弱标签 `anime` / `tv` / `movie` / `variety` |
| 成人 | `adult` / `isAdult` + 净版订阅 |

> 短剧多数与长视频共用 CMS 接口，本项目用**标签**区分，而不是单独协议。  
> 小说/漫画/听书未纳入（非当前壳主路径）。

## 订阅

| 用途 | 地址 |
|------|------|
| **通用** | https://chhjb.github.io/cms-monitor/data/endpoints.json |
| LibreTV / MoonTV+ | https://chhjb.github.io/cms-monitor/data/libretv-sources.json |
| LibreTV 净版 | https://chhjb.github.io/cms-monitor/data/libretv-sources-clean.json |
| TVBox | https://chhjb.github.io/cms-monitor/data/tvbox-sites.json |
| TVBox 净版 | https://chhjb.github.io/cms-monitor/data/tvbox-sites-clean.json |

jsDelivr：`https://cdn.jsdelivr.net/gh/chhjb/cms-monitor@main/docs/data/<文件>`

监控页：https://chhjb.github.io/cms-monitor/

`endpoints.json` 字段含：`name, api, detail, adult, tags, protocol, latency_ms, success_rate`。

## 自主发现

种子 + 多路上游 + catalog 记忆 + 公开主机种子 + 路径变体（有上限）→ 探活筛选。

## 环境变量

`EXPORT_ADAPTERS`（默认 1）、`MAX_WORKERS`、`REPLACE_RATIO`、`ENABLE_REMOTE_DIR`

## 本地

```bash
pip install -r requirements.txt && python monitor.py
```

## 许可

MIT
