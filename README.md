# cms-monitor

采集站可用性监测，并生成可导入 LibreTV / MoonTV+ / TVBox 的订阅。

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

## 说明

- Actions 每 **6 小时** 自动探测；可在 Actions 页手动运行
- 源池 = 本地种子 + 多路上游社区订阅（含 jsDelivr 镜像）
- 订阅以 **采集接口可用** 为准；同主机多镜像只保留延迟最低一条
- 可用源异常骤减时 **保留上一轮订阅**，避免写空
- 本地：`pip install -r requirements.txt && python monitor.py`

## 许可

MIT
