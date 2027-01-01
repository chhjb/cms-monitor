# cms-monitor

通用 MacCMS / 苹果 CMS `provide` 接口探活，输出通用目录 + LibreTV / TVBox 订阅。

## 订阅

| 用途 | 地址 |
|------|------|
| 通用 | https://chhjb.github.io/cms-monitor/data/endpoints.json |
| 短剧标签 | https://chhjb.github.io/cms-monitor/data/endpoints-short.json |
| 净版 | https://chhjb.github.io/cms-monitor/data/endpoints-clean.json |
| 可搜索 | https://chhjb.github.io/cms-monitor/data/endpoints-searchable.json |
| 直播 | https://chhjb.github.io/cms-monitor/data/live.json |
| LibreTV | https://chhjb.github.io/cms-monitor/data/libretv-sources.json |
| LibreTV 净版 | https://chhjb.github.io/cms-monitor/data/libretv-sources-clean.json |
| TVBox | https://chhjb.github.io/cms-monitor/data/tvbox-sites.json |

jsDelivr：`https://cdn.jsdelivr.net/gh/chhjb/cms-monitor@main/docs/data/<文件名>`

面板：https://chhjb.github.io/cms-monitor/

## 本地运行

```bash
pip install -r requirements.txt
python monitor.py
```

环境变量（可选）：`MAX_WORKERS`、`REPLACE_RATIO`、`EXPORT_ADAPTERS=0`、`STRICT_SEARCH=1`（仅保留可搜索接口）。

## 许可

MIT

## 导入说明（重要）

- **点播推荐**：`libretv-vod.json` / `endpoints.json` / `tvbox-sites.json`（**不含直播**）
- **直播单独订**：`live.json` 或 `tvbox-lives.json`
- 以前把 `liveSources` 和点播写在同一文件，部分壳子会整包认成直播或导入后播不了
- 接口 URL 已统一为 `.../provide/vod/` 尾斜杠

| 用途 | 地址 |
|------|------|
| LibreTV 点播-only | https://chhjb.github.io/cms-monitor/data/libretv-vod.json |
| TVBox 点播 | https://chhjb.github.io/cms-monitor/data/tvbox-sites.json |
| 直播 | https://chhjb.github.io/cms-monitor/data/live.json |
