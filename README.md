# cms-monitor

**通用** MacCMS / 苹果 CMS `provide` 接口探活与目录维护，并 **适配主流壳**：

| 壳 | 订阅文件 |
|----|----------|
| **通用程序** | `endpoints.json` |
| **LibreTV / MoonTV+** | `libretv-sources.json`（SourceList v2 + liveSources） |
| **TVBox 系** | `tvbox-sites.json`（`type:1` 直连 CMS） |

## 订阅地址

| 用途 | URL |
|------|-----|
| 通用 | https://chhjb.github.io/cms-monitor/data/endpoints.json |
| LibreTV | https://chhjb.github.io/cms-monitor/data/libretv-sources.json |
| LibreTV 净版 | https://chhjb.github.io/cms-monitor/data/libretv-sources-clean.json |
| TVBox | https://chhjb.github.io/cms-monitor/data/tvbox-sites.json |
| TVBox 净版 | https://chhjb.github.io/cms-monitor/data/tvbox-sites-clean.json |

jsDelivr 备用：把路径换成  
`https://cdn.jsdelivr.net/gh/chhjb/cms-monitor@main/docs/data/<文件名>`

监控页：https://chhjb.github.io/cms-monitor/

## 自主发现（不单靠上游）

```text
catalog 记忆
  + EXTRA 种子
  + 多路上游（LibreTV 列表 / 聚合仓 / MaccmsResources / yoyo…）
  + DISCOVERY_HOSTS 公开域名种子
  + 品牌镜像补缺
  + 常见路径变体（有上限）
      → 探活筛选 → endpoints + 壳适配
```

上游挂了：记忆 + 主机种子 + 路径发现仍继续工作。

## 环境变量

| 变量 | 默认 | 说明 |
|------|------|------|
| `EXPORT_ADAPTERS` | `1` | 写 LibreTV/TVBox；`0` 只写 endpoints |
| `MAX_WORKERS` | `12` | 探活并发 |
| `REPLACE_RATIO` | `0.5` | 可用骤降不覆盖 |
| `ENABLE_REMOTE_DIR` | `0` | 远程目录增强 |

## 本地

```bash
pip install -r requirements.txt && python monitor.py
```

## 许可

MIT
