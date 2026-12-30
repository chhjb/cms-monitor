# cms-monitor

**通用** MacCMS / 苹果 CMS `provide` 接口探活与目录维护，并适配 LibreTV / MoonTV+ / TVBox。

## 覆盖与边界（调研结论）

| 品类 | 本项目做法 | 说明 |
|------|------------|------|
| 影视点播 | `provide/vod` 主路径 | 行业主流壳共同协议 |
| **短剧** | 同协议 + `tags:short` + `wd=短剧` 二次确认 | 公开生态多数仍是 CMS，不是红果私有 API |
| **直播** | M3U `liveSources`/`lives` | 接入日更校验列表（DailyIPTV / zhi35 / Collect-IPTV 等） |
| 红果/番茄等 App 私有源 | **不接入** | 需逆向/签名，和通用监测目标不符 |
| 黄果等成人 AI 短剧站 | **不接入私有 API** | 非 provide；用 FongMi Spider/专用客户端。本仓仅标 adult CMS |
| 小说/漫画/听书 | **不接入** | 非 provide/vod 主路径 |

## 订阅

| 用途 | 地址 |
|------|------|
| 通用 `endpoints.json` | https://chhjb.github.io/cms-monitor/data/endpoints.json |
| LibreTV | https://chhjb.github.io/cms-monitor/data/libretv-sources.json |
| LibreTV 净版 | https://chhjb.github.io/cms-monitor/data/libretv-sources-clean.json |
| TVBox | https://chhjb.github.io/cms-monitor/data/tvbox-sites.json |

jsDelivr：`https://cdn.jsdelivr.net/gh/chhjb/cms-monitor@main/docs/data/<文件>`

## 自主发现

catalog 记忆 · 多路上游 · 公开主机种子 · 路径变体 · 短剧搜索增强 · 直播 M3U 探活

## 本地

```bash
pip install -r requirements.txt && python monitor.py
```

## 许可

MIT
