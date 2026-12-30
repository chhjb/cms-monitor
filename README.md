# cms-monitor

采集站可用性监测，并生成可导入 LibreTV / MoonTV+ / TVBox 的订阅。

## 订阅

| 说明 | 地址 |
|------|------|
| LibreTV 完整 | https://chhjb.github.io/cms-monitor/data/libretv-sources.json |
| LibreTV 净版 | https://chhjb.github.io/cms-monitor/data/libretv-sources-clean.json |
| TVBox | https://chhjb.github.io/cms-monitor/data/tvbox-sites.json |
| TVBox 净版 | https://chhjb.github.io/cms-monitor/data/tvbox-sites-clean.json |

监控页：https://chhjb.github.io/cms-monitor/

## 说明

- GitHub Actions 每 **6 小时** 自动探测；也可在 Actions 页手动 `workflow_dispatch`
- 订阅以 **采集接口可用** 为准（站点首页在线不等于接口可播）
- 若本轮可用源异常骤减，会 **保留上一轮订阅**，避免写空
- 本地：`pip install -r requirements.txt && python monitor.py`

## 许可

MIT
