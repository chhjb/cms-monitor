# cms-monitor

**通用**苹果 CMS / MacCMS `provide` 接口探活与目录维护。

核心不是服务某个播放器，而是维护一份 **与客户端无关的接口目录 + 健康数据**。  
LibreTV / TVBox 文件是可选适配器（`EXPORT_ADAPTERS=0` 可关闭）。

## 核心产物

| 文件 | 说明 |
|------|------|
| **`endpoints.json`** | 主输出：`name/api/detail/adult/protocol/latency_ms/success_rate` + lives |
| `endpoints-clean.json` | 过滤成人标注 |
| `latest.json` | 完整探活快照 |
| `online.json` / `offline.json` | 站点在线拆分 |
| `catalog.json` | 跨次目录记忆（上游挂了仍可再探） |
| `reputation.json` | 历史成功率 |
| `stats.json` | 汇总 |

- 主链：https://chhjb.github.io/cms-monitor/data/endpoints.json  
- 备用：https://cdn.jsdelivr.net/gh/chhjb/cms-monitor@main/docs/data/endpoints.json  
- 监控页：https://chhjb.github.io/cms-monitor/

## 架构

```text
种子 EXTRA + 社区多路上游（可失败）
  + catalog 记忆
  + 品牌镜像轻量补缺
      → 归一去重 → provide 探活 → 声誉
      → endpoints.json
      → （可选）LibreTV / TVBox
```

| 环境变量 | 默认 | 含义 |
|----------|------|------|
| `EXPORT_ADAPTERS` | `1` | 是否写 libretv/tvbox |
| `ENABLE_REMOTE_DIR` | `0` | 远程目录增强 |
| `MAX_WORKERS` | `12` | 探活并发 |
| `REPLACE_RATIO` | `0.5` | 可用数骤降时不覆盖旧 endpoints |

## 本地

```bash
pip install -r requirements.txt
python monitor.py
# 仅通用产物：
EXPORT_ADAPTERS=0 python monitor.py
```

协议参考： [MacCMS Provide API](https://maccms.club/docs/integrations/provide)

## 许可

MIT
