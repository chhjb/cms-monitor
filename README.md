# cms-monitor

采集站可用性监测，并生成可导入 LibreTV / MoonTV+ / TVBox 的订阅（点播 + 直播）。

## 订阅

| 说明 | 地址 |
|------|------|
| LibreTV 完整 | https://chhjb.github.io/cms-monitor/data/libretv-sources.json |
| LibreTV 净版 | https://chhjb.github.io/cms-monitor/data/libretv-sources-clean.json |
| TVBox | https://chhjb.github.io/cms-monitor/data/tvbox-sites.json |
| TVBox 净版 | https://chhjb.github.io/cms-monitor/data/tvbox-sites-clean.json |

**备用（jsDelivr）：**

| 说明 | 地址 |
|------|------|
| LibreTV 完整 | https://cdn.jsdelivr.net/gh/chhjb/cms-monitor@main/docs/data/libretv-sources.json |
| LibreTV 净版 | https://cdn.jsdelivr.net/gh/chhjb/cms-monitor@main/docs/data/libretv-sources-clean.json |
| TVBox | https://cdn.jsdelivr.net/gh/chhjb/cms-monitor@main/docs/data/tvbox-sites.json |

监控页：https://chhjb.github.io/cms-monitor/

## 源发现能力

| 层级 | 做法 |
|------|------|
| 本地种子 | `EXTRA_SOURCES` 常用 MacCMS 接口（含备用域名） |
| 社区订阅 | 定时拉取多份公开 LibreTV 源列表（raw + jsDelivr） |
| 直播 | `EXTRA_LIVE` + 社区 `liveSources`，M3U 轻量探测后写入 |
| 持久目录 | `catalog.json` / `reputation.json` 跨次保留、成功率排序 |
| 去重 | URL 归一 + **同主机只留最快** |
| 保护 | 点播可用数骤降时不覆盖上一轮订阅 |

说明：发现的是「接口/列表可达」，不是逐条播放深检。

## 本地

```bash
pip install -r requirements.txt && python monitor.py
```

## 许可

MIT
