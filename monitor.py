#!/usr/bin/env python3
"""通用苹果 CMS / MacCMS provide 接口探活与目录维护；可选导出播放器订阅格式。"""


import html as html_lib
import json
import os
import re
import time
from datetime import datetime
from urllib.parse import urljoin

from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

try:
    from pypinyin import lazy_pinyin
    HAS_PINYIN = True
except ImportError:
    HAS_PINYIN = False


def generate_slug(name: str) -> str:
    """将资源站名称转换为 URL slug（拼音）"""
    if not HAS_PINYIN:
        return None
    parts = []
    for char in name:
        if '\u4e00' <= char <= '\u9fff':
            parts.extend(lazy_pinyin(char))
        else:
            parts.append(char)
    return ''.join(parts).lower()


# —— 项目标识（独立项目，非任何上游 fork 的延续产品名）——
PROJECT_NAME = "cms-monitor"
PROJECT_TITLE = "CMS 采集接口监测"
PROJECT_TAGLINE = "通用 MacCMS/Provide 接口探活 · 目录与声誉 · 可选播放器适配"

# 可选远程目录增强（默认关闭，彻底独立；需要时 export ENABLE_REMOTE_DIR=1）
REMOTE_DIR_API = os.environ.get("REMOTE_DIR_API", "https://www.ziyuanzu.com/api/v1")
REMOTE_DIR_SITE = os.environ.get("REMOTE_DIR_SITE", "https://www.ziyuanzu.com")
ENABLE_REMOTE_DIR = os.environ.get("ENABLE_REMOTE_DIR", "0").strip() in ("1", "true", "True", "yes")
EXPORT_ADAPTERS = os.environ.get("EXPORT_ADAPTERS", "1").strip() in ("1", "true", "True", "yes")
STRICT_SEARCH = os.environ.get("STRICT_SEARCH", "0").strip() in ("1", "true", "True", "yes")
REPLACE_RATIO = float(os.environ.get("REPLACE_RATIO", "0.5"))
MAX_WORKERS = int(os.environ.get("MAX_WORKERS", "12"))
QUIET = os.environ.get("QUIET", "0").strip() in ("1", "true", "True", "yes")


def log(*args, **kwargs):
    if not QUIET:
        print(*args, **kwargs)


TIMEOUT = 15
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Referer": "https://www.google.com/",
}

# 并发探测共用 Session，减少连接开销；单次失败自动短重试一次
_SESSION = None


def http_session():
    global _SESSION
    if _SESSION is None:
        s = requests.Session()
        s.headers.update(HEADERS)
        _SESSION = s
    return _SESSION


def http_get(url: str, *, timeout=TIMEOUT, headers=None, stream=False, allow_redirects=True, retries=1):
    """GET with one short retry on timeout / connection errors."""
    last_err = None
    hdrs = headers
    for attempt in range(retries + 1):
        try:
            return http_session().get(
                url,
                timeout=timeout,
                headers=hdrs,
                stream=stream,
                allow_redirects=allow_redirects,
            )
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
            last_err = e
            if attempt < retries:
                time.sleep(0.6 + attempt * 0.4)
                continue
            raise
    if last_err:
        raise last_err


def as_number(value, default=0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def safe_url(url) -> str:
    if isinstance(url, str) and (url.startswith("https://") or url.startswith("http://")):
        return html_lib.escape(url, quote=True)
    return "#"


def format_uptime(value) -> str:
    if value is None or value == "":
        return "-"
    if isinstance(value, (int, float)):
        return f"{value:g}%"
    text = str(value).strip()
    if not text or text == "-":
        return "-"
    return text if text.endswith("%") else f"{text}%"


def classify_source(api, tags, api_type) -> tuple[str, list[str]]:
    """识别采集接口，并标出能直接拿来用的播放器。

    MacCMS 的 provide/vod JSON 是 LibreTV、MoonTVPlus、MacCMS 采集的同一类接口。
    """
    api_l = (api or "").strip().lower()
    tag_l = " ".join(str(t) for t in (tags or [])).lower()
    blob = f"{api_l} {tag_l} {(api_type or '').lower()}"
    if "libretv" in blob or "libre-tv" in blob:
        family = "libretv"
    elif "moontv" in blob:
        family = "moontvplus"
    elif "provide/vod" in api_l or "api.php" in api_l:
        family = "maccms"
    elif api_l.endswith("json.php") or "/api/json" in api_l:
        family = "json"
    else:
        family = "other"

    if "provide/vod" in api_l or family == "maccms":
        players = ["maccms", "libretv", "moontvplus"]
    elif family == "libretv":
        players = ["libretv"]
    elif family == "moontvplus":
        players = ["moontvplus"]
    else:
        players = []
    return family, players


def should_replace_sources(new_items, old_items, min_ratio=None) -> bool:
    """拒绝明显残缺的结果，避免一次故障把 endpoints 写成空名单。"""
    ratio = REPLACE_RATIO if min_ratio is None else min_ratio
    if not new_items:
        return False
    if not old_items:
        return True
    return len(new_items) >= max(1, int(len(old_items) * ratio))


def page_is_repeat(batch, seen_ids: set) -> bool:
    ids = [item.get("id") for item in batch if isinstance(item, dict) and item.get("id") is not None]
    if not ids:
        return False
    return set(ids) <= seen_ids


PLAYER_LABELS = {
    "maccms": "MacCMS",
    "libretv": "LibreTV",
    "moontvplus": "MoonTV+",
    "json": "JSON",
    "other": "其他",
}


# 内置优质/备用采集接口种子（独立维护，不依赖外部目录站）
# 仅接口探测成功的会进入订阅
EXTRA_SOURCES = [
    {"name": "量子资源", "api": "https://cj.lziapi.com/api.php/provide/vod", "link": "https://cj.lziapi.com"},
    {"name": "量子资源备用", "api": "https://cj.lzcaiji.com/api.php/provide/vod", "link": "https://cj.lzcaiji.com"},
    {"name": "非凡资源", "api": "https://cj.ffzyapi.com/api.php/provide/vod", "link": "https://cj.ffzyapi.com"},
    {"name": "非凡资源备用", "api": "https://api.ffzyapi.com/api.php/provide/vod", "link": "https://api.ffzyapi.com"},
    {"name": "非凡资源备用2", "api": "https://ffzy5.tv/api.php/provide/vod", "link": "https://ffzy5.tv"},
    {"name": "电影天堂", "api": "https://caiji.dyttzyapi.com/api.php/provide/vod", "link": "https://caiji.dyttzyapi.com"},
    {"name": "红牛资源", "api": "https://www.hongniuzy2.com/api.php/provide/vod", "link": "https://www.hongniuzy2.com"},
    {"name": "光速资源", "api": "https://api.guangsuapi.com/api.php/provide/vod", "link": "https://api.guangsuapi.com"},
    {"name": "百度资源", "api": "https://api.apibdzy.com/api.php/provide/vod", "link": "https://api.apibdzy.com"},
    {"name": "无尽资源", "api": "https://api.wujinapi.com/api.php/provide/vod", "link": "https://api.wujinapi.com"},
    {"name": "无尽资源备用", "api": "https://api.wujinapi.me/api.php/provide/vod", "link": "https://api.wujinapi.me"},
    {"name": "最大资源", "api": "https://api.zuidapi.com/api.php/provide/vod", "link": "https://api.zuidapi.com"},
    {"name": "最大资源备用", "api": "http://zuidazy.me/api.php/provide/vod", "link": "http://zuidazy.me"},
    {"name": "魔都资源", "api": "https://www.mdzyapi.com/api.php/provide/vod", "link": "https://www.mdzyapi.com"},
    {"name": "索尼资源", "api": "https://suoniapi.com/api.php/provide/vod", "link": "https://suoniapi.com"},
    {"name": "茅台资源", "api": "https://caiji.maotaizy.cc/api.php/provide/vod", "link": "https://caiji.maotaizy.cc"},
    {"name": "极速资源", "api": "https://jszyapi.com/api.php/provide/vod", "link": "https://jszyapi.com"},
    {"name": "速播资源", "api": "https://subocaiji.com/api.php/provide/vod", "link": "https://subocaiji.com"},
    {"name": "速播资源备用", "api": "https://subocj.com/api.php/provide/vod", "link": "https://subocj.com"},
    {"name": "虎牙资源", "api": "https://www.huyaapi.com/api.php/provide/vod", "link": "https://www.huyaapi.com"},
    {"name": "新浪资源", "api": "https://api.xinlangapi.com/xinlangapi.php/provide/vod", "link": "https://api.xinlangapi.com"},
    {"name": "金鹰资源", "api": "https://jyzyapi.com/provide/vod", "link": "https://jyzyapi.com"},
    {"name": "快车资源", "api": "https://caiji.kczyapi.com/api.php/provide/vod", "link": "https://caiji.kczyapi.com"},
    {"name": "天空资源", "api": "https://api.tiankongapi.com/api.php/provide/vod", "link": "https://api.tiankongapi.com"},
    {"name": "1080资源库", "api": "https://api.1080zyku.com/inc/apijson.php", "link": "https://api.1080zyku.com"},
    {"name": "艾旦资源", "api": "https://lovedan.net/api.php/provide/vod", "link": "https://lovedan.net"},
    {"name": "爱坤资源", "api": "https://ikunzyapi.com/api.php/provide/vod", "link": "https://ikunzyapi.com"},
    {"name": "卧龙资源", "api": "https://wolongzyw.com/api.php/provide/vod", "link": "https://wolongzyw.com"},
    {"name": "猫眼资源", "api": "https://api.maoyanapi.top/api.php/provide/vod", "link": "https://api.maoyanapi.top"},
    {"name": "旺旺资源", "api": "https://api.wwzy.tv/api.php/provide/vod", "link": "https://api.wwzy.tv"},
    {"name": "U酷资源", "api": "https://api.ukuapi.com/api.php/provide/vod", "link": "https://api.ukuapi.com"},
    {"name": "U酷资源备用", "api": "https://api.ukuapi88.com/api.php/provide/vod", "link": "https://api.ukuapi88.com"},
    {"name": "如意资源", "api": "https://cj.rycjapi.com/api.php/provide/vod", "link": "https://cj.rycjapi.com"},
    {"name": "飘零资源", "api": "https://p2100.net/api.php/provide/vod", "link": "https://p2100.net"},
    {"name": "豪华资源备用", "api": "https://hhzyapi.com/api.php/provide/vod", "link": "https://hhzyapi.com"},
    {"name": "暴风资源", "api": "https://bfzyapi.com/api.php/provide/vod", "link": "https://bfzyapi.com"},
    {"name": "优质资源", "api": "https://api.yzzy-api.com/inc/api_mac10.php", "link": "https://api.yzzy-api.com"},
    {"name": "金鹰资源标准", "api": "https://jyzyapi.com/api.php/provide/vod", "link": "https://jyzyapi.com"},
    {"name": "卧龙资源采集", "api": "https://collect.wolongzyw.com/api.php/provide/vod", "link": "https://collect.wolongzyw.com"},
    {"name": "樱花资源", "api": "https://m3u8.apiyhzy.com/api.php/provide/vod", "link": "https://m3u8.apiyhzy.com"},
    {"name": "360资源", "api": "https://360zy.com/api.php/provide/vod", "link": "https://360zy.com"},
    {"name": "非凡官方", "api": "https://www.ffzy.tv/api.php/provide/vod", "link": "https://www.ffzy.tv"},
    # 短剧向：多数仍走 provide/vod，靠站名/内容标签识别
    {"name": "短剧综合·暴风", "api": "https://bfzyapi.com/api.php/provide/vod", "link": "https://bfzyapi.com", "tags": ["short", "vod"]},
    {"name": "短剧综合·量子", "api": "https://cj.lziapi.com/api.php/provide/vod", "link": "https://cj.lziapi.com", "tags": ["short", "vod"]},
    {"name": "种子短剧", "api": "https://zzdj.cc/api.php/provide/vod", "link": "https://zzdj.cc", "tags": ["short"]},
    {"name": "黑木耳", "api": "https://json.heimuer.xyz/api.php/provide/vod", "link": "https://json.heimuer.xyz"},
    {"name": "华为吧", "api": "https://hw8.live/api.php/provide/vod", "link": "https://hw8.live"},
    {"name": "飞速资源", "api": "https://www.feisuzyapi.com/api.php/provide/vod", "link": "https://www.feisuzyapi.com"},
    {"name": "牛牛资源", "api": "https://api.niuniuzy.me/api.php/provide/vod", "link": "https://api.niuniuzy.me"},
    {"name": "快车资源org", "api": "https://caiji.kuaichezy.org/api.php/provide/vod", "link": "https://caiji.kuaichezy.org"},
    {"name": "母鸡资源", "api": "https://mujiziyuan00.com/api.php/provide/vod", "link": "https://mujiziyuan00.com", "tags": ["short", "vod"]},
]







# 社区公开订阅（自动发现：拉取后提取 provide/vod 接口，去重合并）
COMMUNITY_FEEDS = [
    "https://raw.githubusercontent.com/haojun19980728-prog/libretv-source-list/main/libretv-sources.json",
    "https://cdn.jsdelivr.net/gh/haojun19980728-prog/libretv-source-list@main/libretv-sources.json",
    "https://raw.githubusercontent.com/ljfbin2/tv-sources/main/sources.json",
    "https://cdn.jsdelivr.net/gh/ljfbin2/tv-sources@main/sources.json",
    "https://raw.githubusercontent.com/Y-Z-Z-BEST/libretv-sources/main/sources-1.json",
    "https://cdn.jsdelivr.net/gh/Y-Z-Z-BEST/libretv-sources@main/sources-1.json",
    "https://gist.githubusercontent.com/GitHubLang/5f7978a2402f8ec95e10529f6c2ab9eb/raw/sources.json",
    "https://cdn.jsdelivr.net/gh/xuy132/libretv-aggregate@main/dist/sources.json",
    "https://raw.githubusercontent.com/xuy132/libretv-aggregate/main/dist/sources.json",
    "https://cdn.jsdelivr.net/gh/ZhaoYunxiong/MaccmsResources@main/Site.json",
    "https://raw.githubusercontent.com/ZhaoYunxiong/MaccmsResources/main/Site.json",
    "https://cdn.jsdelivr.net/gh/waifu-project/v1@latest/yoyo.json",
    "https://cdn.jsdelivr.net/gh/cms-player/vod-source@main/source.json",
    "https://raw.githubusercontent.com/cms-player/vod-source/main/source.json",
]


# 直播源种子（LibreTV liveSources：M3U 列表）
EXTRA_LIVE = [
    {"name": "国内电视 · IPTV-org", "url": "https://iptv-org.github.io/iptv/countries/cn.m3u"},
    {"name": "港澳台及海外 · YueChan", "url": "https://raw.githubusercontent.com/YueChan/Live/main/GNTV.m3u"},
    {"name": "IPTV-org 中国大陆", "url": "https://cdn.jsdelivr.net/gh/iptv-org/iptv@master/streams/cn.m3u"},
    {"name": "IPTV-org Global", "url": "https://iptv-org.github.io/iptv/index.m3u"},
    {"name": "中国大陆 · fanmingming", "url": "https://live.fanmingming.com/tv/m3u/ipv6.m3u"},
    # 日更/校验类（社区实测较多）
    {"name": "DailyIPTV A级", "url": "https://cdn.jsdelivr.net/gh/mymsnn/DailyIPTV@main/outputs/tier_a.m3u"},
    {"name": "DailyIPTV 完整校验", "url": "https://cdn.jsdelivr.net/gh/mymsnn/DailyIPTV@main/outputs/full_validated.m3u"},
    {"name": "zhi35 IPTV", "url": "https://live.zhi35.com/iptv.m3u"},
    {"name": "Collect-IPTV 优选", "url": "https://cdn.jsdelivr.net/gh/zilong7728/Collect-IPTV@main/best_sorted.m3u"},
    {"name": "ChinaIPTV 自动更新", "url": "https://cdn.jsdelivr.net/gh/hujingguang/ChinaIPTV@main/cnTV_AutoUpdate.m3u8"},
]

# 已知品牌备用域名（轻量主动补缺，不依赖上游）
BRAND_MIRRORS = {
    "lziapi.com": ["cj.lziapi.com", "cj.lzcaiji.com"],
    "ffzyapi.com": ["cj.ffzyapi.com", "api.ffzyapi.com", "ffzy5.tv"],
    "wujinapi.com": ["api.wujinapi.com", "api.wujinapi.me"],
    "zuidapi.com": ["api.zuidapi.com"],
    "guangsuapi.com": ["api.guangsuapi.com"],
    "hongniuzy": ["www.hongniuzy2.com"],
    "jyzyapi.com": ["jyzyapi.com"],
}


def expand_brand_mirrors(pool: dict) -> int:
    """对池中已有主机，补入同品牌备用域名。"""
    added = 0
    hosts_now = set()
    for api in list(pool.keys()):
        hk = host_key(api)
        if hk:
            hosts_now.add(hk)
    candidates = []
    for api, item in list(pool.items()):
        hk = host_key(api) or ""
        for brand_key, mirrors in BRAND_MIRRORS.items():
            if brand_key not in hk and not any(m in hk for m in mirrors):
                continue
            for m in mirrors:
                if m in hosts_now:
                    continue
                new_api = normalize_api(f"https://{m}/api.php/provide/vod")
                key = new_api.lower()
                if key and key not in pool:
                    candidates.append((key, {
                        "name": f"{(item.get('name') or m)}·镜像",
                        "url": f"https://{m}",
                        "api": new_api,
                        "apiType": "provide/vod",
                        "source": "brand-mirror",
                    }))
                    hosts_now.add(m)
    for key, val in candidates:
        if key not in pool:
            pool[key] = val
            added += 1
    return added



CMS_PATH_CANDIDATES = [
    "/api.php/provide/vod",
    "/provide/vod",
    "/inc/api.php",
    "/inc/apijson.php",
    "/inc/api_mac10.php",
]

DISCOVERY_HOSTS = [
    "cj.lziapi.com", "cj.lzcaiji.com",
    "cj.ffzyapi.com", "api.ffzyapi.com", "bfzyapi.com",
    "api.wujinapi.com", "api.wujinapi.me",
    "api.guangsuapi.com", "api.apibdzy.com",
    "api.zuidapi.com", "suoniapi.com", "jszyapi.com",
    "api.tiankongapi.com", "jyzyapi.com", "ikunzyapi.com",
    "collect.wolongzyw.com", "m3u8.apiyhzy.com", "360zy.com",
    "sdzyapi.com", "subocaiji.com", "caiji.dyttzyapi.com",
    "www.hongniuzy2.com", "www.mdzyapi.com", "hhzyapi.com",
    "api.ukuapi.com", "caiji.maotaizy.cc", "api.xinlangapi.com",
]


def seed_discovery_hosts(pool: dict) -> int:
    """公开采集域名标准路径入池（自主发现底盘）。"""
    added = 0
    for host in DISCOVERY_HOSTS:
        for path in ("/api.php/provide/vod", "/provide/vod"):
            new_api = normalize_api(f"https://{host}{path}")
            key = new_api.lower()
            if key in pool:
                continue
            pool[key] = {
                "name": host.split(".")[0],
                "url": f"https://{host}",
                "api": new_api,
                "apiType": "provide/vod",
                "source": "host-discover",
            }
            added += 1
    return added


def expand_path_variants(pool: dict, limit: int = 40) -> int:
    """对池中主机补常见路径，最多 limit 条，避免 Actions 超时。"""
    added = 0
    hosts = {}
    for api, item in list(pool.items()):
        hk = host_key(api)
        if hk:
            hosts.setdefault(hk, item)
    for hk, item in hosts.items():
        if added >= limit:
            break
        for path in CMS_PATH_CANDIDATES:
            if added >= limit:
                break
            new_api = normalize_api(f"https://{hk}{path.rstrip('/')}")
            key = new_api.lower()
            if key in pool:
                continue
            pool[key] = {
                "name": item.get("name") or hk,
                "url": f"https://{hk}",
                "api": new_api,
                "apiType": "provide/vod",
                "source": "path-discover",
            }
            added += 1
    return added


def normalize_api(url: str) -> str:
    """统一采集接口 URL，便于去重（协议/www/斜杠/from/at 差异合并）。"""
    if not url:
        return ""
    u = url.strip()
    if "?" in u:
        u = u.split("?", 1)[0]
    if "#" in u:
        u = u.split("#", 1)[0]
    u = u.rstrip("/")
    low = u.lower()
    changed = True
    while changed:
        changed = False
        for suffix in (
            "/at/json", "/at/xml",
            "/from/lzm3u8", "/from/ffm3u8", "/from/hnm3u8", "/from/gsm3u8",
            "/from/jinyingm3u8", "/from/snm3u8", "/from/bjm3u8", "/from/wjm3u8",
            "/from/ukm3u8", "/from/dbm3u8", "/from/mtm3u8",
        ):
            if low.endswith(suffix):
                u = u[: -len(suffix)].rstrip("/")
                low = u.lower()
                changed = True
                break
    try:
        from urllib.parse import urlsplit, urlunsplit
        parts = urlsplit(u)
        host = (parts.hostname or "").lower()
        if host.startswith("www."):
            host = host[4:]
        netloc = host
        if parts.port and parts.port not in (80, 443):
            netloc = f"{host}:{parts.port}"
        scheme = (parts.scheme or "https").lower()
        if scheme not in ("http", "https"):
            scheme = "https"
        path = (parts.path or "").rstrip("/")
        u = urlunsplit((scheme, netloc, path, "", ""))
    except Exception:
        pass
    return u.rstrip("/")


def player_api(url: str) -> str:
    """导出给播放器的接口：provide/vod 统一尾斜杠；http 源尽量保持原样（由同主机 https 优选负责）。"""
    u = (url or "").strip()
    if not u:
        return ""
    base = u.split("?", 1)[0].rstrip("/")
    low = base.lower()
    if (
        "provide/vod" in low
        or low.endswith("api.php")
        or "/inc/api" in low
        or low.endswith("apijson.php")
        or "api_mac" in low
    ):
        return base + "/"
    return base


def host_key(url: str) -> str:

    """同站多镜像去重用的主机键。"""
    try:
        from urllib.parse import urlsplit
        h = (urlsplit(url).hostname or "").lower()
        if h.startswith("www."):
            h = h[4:]
        return h
    except Exception:
        return ""


def fetch_community_sources() -> list[dict]:
    """从公开订阅中提取 MacCMS 风格接口，返回 [{name, api, link}]。"""
    vod, _lives = fetch_community_catalog()
    return vod


def fetch_community_catalog() -> tuple[list[dict], list[dict]]:
    """拉取社区订阅：点播接口 + 直播 M3U。兼容多种上游 JSON 形态。"""
    found = {}
    lives = {}
    for feed in COMMUNITY_FEEDS:
        try:
            resp = http_get(feed, headers={"Accept": "application/json"}, timeout=12, retries=1)
            resp.raise_for_status()
            data = resp.json()
            if isinstance(data, list):
                items = data
            elif isinstance(data, dict):
                items = data.get("sources") or data.get("sites") or data.get("cms") or data.get("list") or []
            else:
                items = []
            n_items = len(items) if isinstance(items, list) else 0
            if isinstance(items, list):
                for s in items:
                    if not isinstance(s, dict):
                        continue
                    if s.get("isActive") is False or s.get("enabled") is False:
                        continue
                    raw_api = s.get("api") or s.get("url") or s.get("base") or ""
                    api = normalize_api(str(raw_api))
                    if api.startswith("http") and "provide" not in api.lower() and "/inc/" not in api.lower() and "api.php" not in api.lower():
                        from urllib.parse import urlsplit
                        p = urlsplit(api)
                        if p.path in ("", "/"):
                            api = normalize_api(f"{p.scheme}://{p.netloc}/api.php/provide/vod")
                    if not api.startswith("http"):
                        continue
                    low = api.lower()
                    if "csp_" in low or low.endswith(".js"):
                        continue
                    if not any(k in low for k in ("provide/vod", "api.php", "apijson", "/inc/api", "/inc/apijson", "mac10")):
                        if "/api" not in low and "zy" not in low:
                            continue
                    name = (s.get("name") or s.get("key") or api).strip()
                    name = re.sub(r"[【\[]\s*[黄绿红]\s*[】\]]", "", name).strip()
                    link = (s.get("detail") or s.get("link") or "").strip()
                    key = api.lower()
                    if key not in found:
                        found[key] = {"name": name, "api": api, "link": link}
            live_items = data.get("liveSources") if isinstance(data, dict) else None
            if isinstance(live_items, list):
                for s in live_items:
                    if not isinstance(s, dict):
                        continue
                    url = (s.get("url") or "").strip()
                    if not url.startswith("http"):
                        continue
                    name = (s.get("name") or url).strip()
                    key = url.split("?")[0].rstrip("/").lower()
                    if key not in lives:
                        entry = {"name": name, "url": url}
                        if s.get("epg"):
                            entry["epg"] = s["epg"]
                        lives[key] = entry
            print(f"[INFO] 社区订阅 {feed.split('/')[-1]}: 点播候选 {n_items}, 直播 {len(live_items or [])}")
        except Exception as e:
            print(f"[WARN] 社区订阅拉取失败 {feed}: {e}")
    print(f"[INFO] 社区公开源去重后 点播 {len(found)} / 直播 {len(lives)}")
    return list(found.values()), list(lives.values())


def probe_live_m3u(url: str) -> dict:
    """探测 M3U：需有清单头，频道数达标，且含 http 流地址。"""
    result = {
        "url": url or "", "is_alive": False, "response_time_ms": None,
        "error": None, "channels_est": 0, "has_http_stream": False,
    }
    if not (url or "").startswith("http"):
        result["error"] = "No URL"
        return result
    try:
        start = time.time()
        resp = http_get(url, timeout=12, stream=True, retries=1)
        chunks = []
        size = 0
        for chunk in resp.iter_content(2048):
            if not chunk:
                continue
            chunks.append(chunk)
            size += len(chunk)
            if size >= 48000:
                break
        text = b"".join(chunks).decode("utf-8", "replace")
        result["response_time_ms"] = round((time.time() - start) * 1000, 2)
        result["status_code"] = resp.status_code
        if resp.status_code >= 400:
            result["error"] = f"HTTP {resp.status_code}"
            return result
        if "#EXTM3U" not in text and "#EXTINF" not in text:
            result["error"] = "not-m3u"
            return result
        channels = text.count("#EXTINF")
        result["channels_est"] = channels
        result["has_http_stream"] = bool(re.search(r"https?://[^\s]+", text))
        if channels < 8:
            result["error"] = f"channels_too_few({channels})"
            return result
        if not result["has_http_stream"]:
            result["error"] = "no_stream_url"
            return result
        result["is_alive"] = True
    except Exception as e:
        result["error"] = str(e)[:120]
    return result
    try:
        start = time.time()
        resp = http_get(url, timeout=12, stream=True, retries=1)
        chunks = []
        size = 0
        for chunk in resp.iter_content(2048):
            if not chunk:
                continue
            chunks.append(chunk)
            size += len(chunk)
            if size >= 16000:
                break
        text = b"".join(chunks).decode("utf-8", "replace")
        result["response_time_ms"] = round((time.time() - start) * 1000, 2)
        result["status_code"] = resp.status_code
        if resp.status_code >= 400:
            result["error"] = f"HTTP {resp.status_code}"
            return result
        if "#EXTM3U" in text or "#EXTINF" in text:
            result["is_alive"] = True
            result["channels_est"] = text.count("#EXTINF")
        else:
            result["error"] = "not-m3u"
    except Exception as e:
        result["error"] = str(e)[:120]
    return result


def collect_live_sources() -> list[dict]:
    """种子 + 社区直播，探测后返回可用 liveSources。"""
    pool = {}
    for item in EXTRA_LIVE:
        url = (item.get("url") or "").strip()
        if url.startswith("http"):
            pool[url.split("?")[0].rstrip("/").lower()] = {"name": item.get("name") or url, "url": url}
    try:
        _vod, lives = fetch_community_catalog()
        for item in lives:
            url = (item.get("url") or "").strip()
            if url.startswith("http"):
                key = url.split("?")[0].rstrip("/").lower()
                if key not in pool:
                    pool[key] = item
    except Exception as e:
        print(f"[WARN] 社区直播合并失败: {e}")

    candidates = list(pool.values())
    alive = []
    log(f"[INFO] 直播候选 {len(candidates)}，并发探测…")
    workers = min(8, max(2, len(candidates) or 2))
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(probe_live_m3u, it["url"]): it for it in candidates}
        for fut in as_completed(futs):
            it = futs[fut]
            try:
                h = fut.result()
            except Exception as e:
                h = {"is_alive": False, "error": str(e)[:80], "response_time_ms": None, "channels_est": 0}
            status = "可用" if h.get("is_alive") else f"不可用({h.get('error')})"
            log(f"  [live] {it.get('name')}: {status}")
            if h.get("is_alive"):
                entry = {
                    "name": it.get("name") or it["url"],
                    "url": it["url"],
                    "latency_ms": float(h.get("response_time_ms") or 99999),
                    "channels_est": int(h.get("channels_est") or 0),
                }
                if it.get("epg"):
                    entry["epg"] = it["epg"]
                alive.append(entry)
    def _live_rank(x):
        name = (x.get("name") or "") + " " + (x.get("url") or "")
        cn = 0 if re.search(
            r"中国|国内|cn\.|zho|xykt|China|fanmingming|zhi35|港澳|GNTV|DailyIPTV|Collect-IPTV",
            name, re.I,
        ) else 1
        globalish = 1 if re.search(r"Global|index\.m3u|news\.m3u|iptv-org\.github", name, re.I) else 0
        return (cn, globalish, x.get("latency_ms") or 99999, -(x.get("channels_est") or 0))
    alive.sort(key=_live_rank)
    max_live = int(os.environ.get("MAX_LIVE", "8") or 8)
    if len(alive) > max_live:
        alive = alive[:max_live]
    log(f"[INFO] 直播可用 {len(alive)}（已排序/限量）")
    return alive



def generate_subscription_feeds(online_list: list, timestamp: str, data_dir: str = "docs/data", live_list: list | None = None):
    """生成通用 endpoints + 可选播放器适配（LibreTV/TVBox，可忽略）。

    输出:
      - libretv-sources.json        LibreTV / MoonTV+ 完整版（名称带【黄】/【绿】标注）
      - libretv-sources-clean.json  净版（过滤成人）
      - tvbox-sites.json            TVBox 风格 sites（名称同样带标注）
      - sources-array.json          纯数组（部分壳兼容）
    """
    # 成人关键词（禁止单独「色」，避免「角色」误伤）
    adult_re = re.compile(
        r"成人|黄色|黄片|黑料|奶香|老色|色猫|色窝|大[xX]子|jkun|精品[xX]|"
        r"新极品|极品资源|黄色仓库|jipin|mdzy|madou|avzy|91porn|sezy|"
        r"无码|有码|中出|人妻|女优|里番|伦理片|情色|18禁|R18|"
        r"dvaj|snis|ssni|ipx-|midv|pornhub|xvideos|黄av|"
        r"麻豆资源|番号资源|杏吧|湿乐园|搜av",
        re.I,
    )
    adult_name_hints = {
        "新极品", "极品资源", "黄色仓库", "麻豆", "番号资源", "杏吧", "湿乐园",
        "搜av", "老色", "精品x", "精品X", "鲨鱼资源", "桃花资源", "玉兔",
        "辣椒资源", "黑料", "色猫", "黄av", "大x", "jkun", "JKUN",
        "黄果", "禁果", "野果", "奶香", "森林资源", "百花资源",
        "乐播资源", "155资源", "滴滴资源", "豆豆资源", "ckzy", "老色X",
        "大X子", "精品X资源",
    }
    # 知名综合站：站名不含成人词时强制【绿】
    clean_name_whitelist = {
        "电影天堂", "非凡", "量子", "无尽", "红牛", "紅牛", "光速", "暴风",
        "卧龙", "索尼", "最大", "虎牙", "金鹰", "U酷", "华为吧", "黑木耳",
        "樱花", "飞速", "快车", "如意", "飘零", "豪华", "新浪", "爱坤",
        "速播", "360资源", "wujin", "无尽资源", "魔都动漫", "魔都资源", "优质资源", "大地资源",
        "hongniu", "guangsu", "bfzy", "lziapi", "ffzy",
    }

    sources = []
    seen = set()

    for item in online_list:
        api = (item.get("api") or "").strip().rstrip("/")
        if not api or not api.startswith("http") or api in seen:
            continue
        # 优先用接口真正可用的
        api_h = item.get("api_health") or {}
        if api_h and not api_h.get("is_alive", False):
            continue
        seen.add(api)

        raw_name = (item.get("name") or api).strip()
        link = item.get("link") or ""
        tags_blob = " ".join(str(t) for t in (item.get("tags") or []))
        desc = str(item.get("description") or "")
        blob = f"{raw_name} {tags_blob} {desc} {api}"

        name_l = raw_name.lower()
        # 1) 站名强特征
        is_adult = any(h.lower() in name_l for h in adult_name_hints)
        if not is_adult:
            is_adult = bool(adult_re.search(raw_name))
        if not is_adult:
            # 注意：mdzyapi.com 是「魔都」综合站，不是麻豆
            is_adult = bool(re.search(
                r"madou|ma-?dou|avzy|91porn|jipin|jkun|huangse|sexzy|(?<![a-z])sezy(?![a-z])",
                api.lower(),
            ))
        # 2) 列表抽样：需命中比例够高（综合站夹带几部不算黄）
        if not is_adult and api_h.get("content_adult"):
            is_adult = True
        if not is_adult:
            samples = list(api_h.get("sample_titles") or [])
            if samples:
                hits = sum(1 for t in samples if adult_re.search(t) or CONTENT_ADULT_RE.search(t))
                if hits >= 3 and hits / max(1, len(samples)) >= 0.35:
                    is_adult = True
        # 3) 绿名单：知名综合站强制绿（站名无成人词时）
        if is_adult and not any(h.lower() in name_l for h in adult_name_hints):
            if any(w.lower() in name_l for w in clean_name_whitelist):
                if not adult_re.search(raw_name):
                    is_adult = False

        # 名称后自动标注：【黄】成人 / 【绿】综合
        # 去掉已有标注避免重复
        display = re.sub(r"[【\[]\s*[黄绿红]\s*[】\]]", "", raw_name).strip()
        if is_adult:
            display = f"{display}【黄】"
        else:
            display = f"{display}【绿】"

        # 延迟用于排序（越小越好）
        latency = None
        if isinstance(api_h.get("response_time_ms"), (int, float)):
            latency = float(api_h["response_time_ms"])
        rating = item.get("rating")
        try:
            rating_f = float(rating) if rating not in (None, "", "-") else 0.0
        except (TypeError, ValueError):
            rating_f = 0.0

        success_rate = float(item.get("_success_rate") or 0.0)

        samples = list(api_h.get("sample_titles") or [])
        tags = infer_content_tags(name=raw_name, samples=samples, api=api, content_short=bool(api_h.get("content_short")))
        if api_h.get("content_short") and "short" not in tags:
            tags.insert(0, "short")
        if is_adult and "adult" not in tags:
            tags.append("adult")

        sources.append({
            "name": display,
            "url": api,
            "detail": link,
            "isAdult": is_adult,
            "tags": tags,
            "_latency": latency if latency is not None else 99999.0,
            "_rating": rating_f,
            "_success_rate": success_rate,
            "_searchable": api_h.get("searchable"),
        })

    # 同主机只留延迟最低的一条（减少金鹰/光速多镜像刷屏）
    by_host = {}
    for s in sources:
        hk = host_key(s.get("url") or "") or (s.get("url") or "").lower()
        prev = by_host.get(hk)
        if prev is None or s["_latency"] < prev["_latency"]:
            by_host[hk] = s
    sources = list(by_host.values())

    # 排序：绿优先 → 历史成功率降序 → 延迟升序 → 评分降序
    sources.sort(key=lambda s: (1 if s["isAdult"] else 0, 0 if s.get("_searchable") else 1, -s["_success_rate"], s["_latency"], -s["_rating"]))
    # 同主机优先 https，丢掉 http 镜像，减少壳子混用失败
    preferred = {}
    for s in sources:
        from urllib.parse import urlsplit
        try:
            h = (urlsplit(s.get("url") or "").hostname or "").lower()
        except Exception:
            h = s.get("url") or ""
        if h.startswith("www."):
            h = h[4:]
        prev = preferred.get(h)
        if not prev:
            preferred[h] = s
            continue
        prev_https = (prev.get("url") or "").startswith("https://")
        cur_https = (s.get("url") or "").startswith("https://")
        if cur_https and not prev_https:
            preferred[h] = s
        elif cur_https == prev_https and (s.get("_latency") or 99999) < (prev.get("_latency") or 99999):
            preferred[h] = s
    sources = list(preferred.values())
    sources.sort(key=lambda s: (1 if s["isAdult"] else 0, 0 if s.get("_searchable") else 1, -s["_success_rate"], s["_latency"], -s["_rating"]))

    if STRICT_SEARCH:
        # 仅保留实测可搜索的接口（社区「能搜到结果」标准）
        sources = [s for s in sources if s.get("_searchable") is True]


    os.makedirs(data_dir, exist_ok=True)

    def _write(filename, obj, count_key=None):
        path = os.path.join(data_dir, filename)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
            f.write("\n")
        if isinstance(obj, list):
            n = len(obj)
        elif count_key and isinstance(obj, dict):
            n = len(obj.get(count_key) or [])
        elif isinstance(obj, dict):
            n = len(obj.get("sources") or obj.get("sites") or [])
        else:
            n = 0
        print(f"[INFO] 已生成订阅: {filename} ({n} 条)")

    live_list = live_list or []
    export_adapters = EXPORT_ADAPTERS

    def _clean_name(n: str, fallback: str = "") -> str:
        n = re.sub(r"^[\U0001F300-\U0001FAFF\u2600-\u27BF]+\s*", "", (n or "").strip())
        n = re.sub(r"[【\[]\s*[黄绿红]\s*[】\]]", "", n).strip()
        return n or fallback

    def _for_libretv(src_list):
        """LibreTV/MoonTV+：url 统一尾斜杠；去掉易干扰扩展字段。"""
        out = []
        for s in src_list:
            api = player_api(s.get("url") or "")
            out.append({
                "name": _clean_name(s.get("name"), api),
                "url": api,
                "detail": s.get("detail") or "",
                "isAdult": bool(s.get("isAdult")),
            })
        return out

    clean = [s for s in sources if not s["isAdult"]]
    live_slim = [{"name": x.get("name"), "url": x.get("url")} for x in (live_list or [])]
    # 默认点播包不塞 liveSources，避免部分壳整包识别成直播
    include_live_in_vod = os.environ.get("LIVE_IN_VOD", "0").strip() in ("1", "true", "True", "yes")

    if export_adapters:
        lib_full = {
            "name": "在线可用源",
            "version": 2,
            "updated": timestamp,
            "sources": _for_libretv(sources),
        }
        lib_clean = {
            "name": "净版可用源",
            "version": 2,
            "updated": timestamp,
            "sources": _for_libretv(clean),
        }
        if include_live_in_vod and live_slim:
            lib_full["liveSources"] = live_slim
            lib_clean["liveSources"] = live_slim
        _write("libretv-sources.json", lib_full)
        _write("libretv-sources-clean.json", lib_clean)
        _write("libretv-vod.json", {
            "name": "点播源（无直播）",
            "version": 2,
            "updated": timestamp,
            "sources": _for_libretv(sources),
        })
        _write("libretv-vod-clean.json", {
            "name": "点播净版（无直播）",
            "version": 2,
            "updated": timestamp,
            "sources": _for_libretv(clean),
        })

    def to_tvbox(src_list, prefix="zy"):
        return [
            {
                "key": f"{prefix}_{i+1}",
                "name": _clean_name(s["name"], s.get("url") or ""),
                "type": 1,
                "api": player_api(s["url"]),
                "searchable": 1,
                "quickSearch": 1,
                "filterable": 1,
            }
            for i, s in enumerate(src_list)
        ]

    if export_adapters:
        _write("tvbox-sites.json", {
            "sites": to_tvbox(sources),
            "lives": [],
            "parses": [],
            "flags": [],
            "ijk": [],
            "ads": [],
        }, count_key="sites")
        _write("tvbox-sites-clean.json", {
            "sites": to_tvbox(clean, prefix="zyc"),
            "lives": [],
            "parses": [],
            "flags": [],
            "ijk": [],
            "ads": [],
        }, count_key="sites")
        if live_slim:
            _write("tvbox-lives.json", {
                "lives": [{"name": x["name"], "url": x["url"], "type": 0} for x in live_slim],
            }, count_key="lives")

    _write("sources-array.json", [
        {
            "name": _clean_name(s["name"], s.get("url") or ""),
            "url": player_api(s["url"]),
            "api": player_api(s["url"]),
        }
        for s in sources
    ])

    # —— 通用核心产物（不绑定任何播放器）——
    endpoints = []
    for s in sources:
        clean_name = re.sub(r"[【\[]\s*[黄绿红]\s*[】\]]", "", s.get("name") or "").strip() or s.get("name")
        sr = float(s.get("_success_rate") or 0)
        if sr > 0:
            rating_show = round(1.0 + min(1.0, sr) * 4.0, 2)
        else:
            rating_show = s.get("_rating") or 0
        ep_name = re.sub(r"^[\U0001F300-\U0001FAFF\u2600-\u27BF]+\s*", "", clean_name or "").strip() or clean_name
        endpoints.append({
            "name": ep_name,
            "api": player_api(s.get("url") or ""),
            "detail": s.get("detail") or "",
            "adult": bool(s.get("isAdult")),
            "tags": list(s.get("tags") or ["vod"]),
            "protocol": "maccms-provide",
            "latency_ms": s.get("_latency"),
            "success_rate": s.get("_success_rate"),
            "searchable": s.get("_searchable"),
            "rating": rating_show,
        })
    core_doc = {
        "schema": "cms-monitor.endpoints.v1.2",
        "kind": "vod",
        "updated": timestamp,
        "project": PROJECT_NAME,
        "count": len(endpoints),
        "endpoints": endpoints,
    }
    _write("endpoints.json", core_doc)
    # 按标签切片，方便壳子只订短剧/成人/净版
    short_eps = [e for e in endpoints if "short" in (e.get("tags") or [])]
    adult_eps = [e for e in endpoints if e.get("adult")]
    clean_eps = [e for e in endpoints if not e.get("adult")]
    _write("endpoints-short.json", {
        "schema": "cms-monitor.endpoints.v1.1",
        "kind": "short",
        "updatedAt": timestamp,
        "count": len(short_eps),
        "endpoints": short_eps,
        "lives": [],
    })
    _write("endpoints-adult.json", {
        "schema": "cms-monitor.endpoints.v1.1",
        "kind": "adult",
        "updatedAt": timestamp,
        "count": len(adult_eps),
        "endpoints": adult_eps,
        "lives": [],
    })
    _write("endpoints-clean.json", {
        "schema": "cms-monitor.endpoints.v1.1",
        "kind": "clean",
        "updatedAt": timestamp,
        "count": len(clean_eps),
        "endpoints": clean_eps,
        "lives": [],
    })

    searchable_eps = [e for e in endpoints if e.get("searchable") is True]
    _write("endpoints-searchable.json", {
        "schema": "cms-monitor.endpoints.v1.1",
        "kind": "searchable",
        "updatedAt": timestamp,
        "count": len(searchable_eps),
        "endpoints": searchable_eps,
        "lives": [],
    })
    # 独立直播清单（对齐社区 live.json 习惯）
    _write("live.json", {
        "name": "直播源",
        "updated": timestamp,
        "total": len(live_list or []),
        "liveSources": list(live_list or []),
    })

    # 清理排序用内部字段（endpoints 已拷贝数值）
    for s in sources:
        s.pop("_latency", None)
        s.pop("_rating", None)
        s.pop("_success_rate", None)
        # tags 仅 endpoints 需要；纯数组订阅保持壳兼容
        s.pop("tags", None)

    # 订阅元信息（便于面板/Agent 展示）
    _write("subscription-meta.json", {
        "timestamp": timestamp,
        "total": len(sources),
        "clean": len(clean),
        "adult": len(sources) - len(clean),
        "live": len(live_list),
        "tags": {
            "short": sum(1 for e in endpoints if "short" in (e.get("tags") or [])),
            "anime": sum(1 for e in endpoints if "anime" in (e.get("tags") or [])),
            "adult": sum(1 for e in endpoints if e.get("adult")),
            "vod": sum(1 for e in endpoints if "vod" in (e.get("tags") or [])),
        },
        "feeds": {
            "endpoints": "data/endpoints.json",
            "endpoints_clean": "data/endpoints-clean.json",
            "endpoints_short": "data/endpoints-short.json",
            "endpoints_adult": "data/endpoints-adult.json",
            "endpoints_searchable": "data/endpoints-searchable.json",
            "live": "data/live.json",
            "array": "data/sources-array.json",
            "libretv": "data/libretv-sources.json",
            "libretv_vod": "data/libretv-vod.json",
            "libretv_clean": "data/libretv-sources-clean.json",
            "tvbox": "data/tvbox-sites.json",
            "tvbox_clean": "data/tvbox-sites-clean.json",
            "tvbox_lives": "data/tvbox-lives.json",
        },
        "note": "core=endpoints.*; libretv/tvbox are optional adapters",
    })



def sources_cache_path() -> str:
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs", "data", "sources.json")


def load_local_sources() -> list[dict]:
    local_file = sources_cache_path()
    if not os.path.exists(local_file):
        return []
    try:
        with open(local_file, "r", encoding="utf-8") as f:
            resources = json.load(f)
        if isinstance(resources, list):
            return resources
    except Exception as e:
        print(f"[ERROR] 读取本地 sources.json 失败: {e}")
    return []


def save_local_sources(resources: list[dict]) -> None:
    local_file = sources_cache_path()
    os.makedirs(os.path.dirname(local_file), exist_ok=True)
    tmp = local_file + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(resources, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, local_file)



def catalog_path() -> str:
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs", "data", "catalog.json")


def reputation_path() -> str:
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs", "data", "reputation.json")


def load_catalog() -> list[dict]:
    """独立目录：只保留 name/api/link/source 字段的精简列表。"""
    path = catalog_path()
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            data = data.get("sources") or []
        if isinstance(data, list):
            return [x for x in data if isinstance(x, dict) and (x.get("api") or "").startswith("http")]
    except Exception as e:
        print(f"[WARN] 读取 catalog.json 失败: {e}")
    return []


def save_catalog(entries: list[dict]) -> None:
    """写入独立目录。entries 需已按 api 去重。"""
    path = catalog_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    slim = []
    seen = set()
    for e in entries:
        api = normalize_api(e.get("api") or "")
        if not api or api.lower() in seen:
            continue
        seen.add(api.lower())
        slim.append({
            "name": (e.get("name") or api).strip(),
            "api": api,
            "link": (e.get("link") or e.get("source_url") or "").strip(),
            "source": e.get("source") or "unknown",
        })
    payload = {
        "updated": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "total": len(slim),
        "sources": slim,
    }
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)
    print(f"[INFO] 已更新独立目录 catalog.json ({len(slim)} 条)")


def load_reputation() -> dict:
    path = reputation_path()
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def update_reputation(resources: list[dict], rep: dict) -> dict:
    """根据本次探测结果更新成功率。key = 规范化 api。"""
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for r in resources:
        api = normalize_api(r.get("api") or "")
        if not api:
            continue
        key = api.lower()
        entry = rep.get(key) or {
            "api": api,
            "name": r.get("name") or api,
            "success": 0,
            "fail": 0,
            "last_ok": None,
            "last_fail": None,
            "last_latency_ms": None,
        }
        entry["name"] = r.get("name") or entry.get("name") or api
        alive = (r.get("api_health") or {}).get("is_alive", False)
        lat = (r.get("api_health") or {}).get("response_time_ms")
        if alive:
            entry["success"] = int(entry.get("success") or 0) + 1
            entry["last_ok"] = now
            if isinstance(lat, (int, float)):
                entry["last_latency_ms"] = lat
        else:
            entry["fail"] = int(entry.get("fail") or 0) + 1
            entry["last_fail"] = now
        total = entry["success"] + entry["fail"]
        entry["success_rate"] = round(entry["success"] / total, 4) if total else 0.0
        rep[key] = entry
    drop_keys = [
        k for k, v in list(rep.items())
        if isinstance(v, dict)
        and int(v.get("success") or 0) == 0
        and int(v.get("fail") or 0) >= 5
    ]
    for k in drop_keys:
        rep.pop(k, None)
    path = reputation_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)
    print(f"[INFO] 已更新声誉库 reputation.json ({len(rep)} 条, 剪死键 {len(drop_keys)})")
    return rep


def should_keep_in_pool(api: str, rep: dict, *, max_fail_no_success: int = 3) -> bool:
    """连续失败且从未成功过的接口不再进探测池，避免 404 变体拖垮可用率。"""
    key = normalize_api(api or "").lower()
    if not key:
        return False
    entry = rep.get(key) or {}
    success = int(entry.get("success") or 0)
    fail = int(entry.get("fail") or 0)
    if success == 0 and fail >= max_fail_no_success:
        return False
    if success > 0 and fail >= max(8, success * 6):
        return False
    return True


def prune_catalog_entries(entries: list[dict], rep: dict) -> list[dict]:
    """写回 catalog 时丢掉长期无效条目。"""
    kept = []
    for e in entries:
        if should_keep_in_pool(e.get("api") or "", rep, max_fail_no_success=3):
            kept.append(e)
    return kept


def build_independent_pool() -> list[dict]:

    """构建独立资源池：catalog + EXTRA + community +（可选远程目录）。"""
    pool: dict[str, dict] = {}

    def upsert(name, api, link="", source="unknown", **extra):
        api = normalize_api(api)
        if not api.startswith("http"):
            return
        key = api.lower()
        if key in pool:
            if name and (not pool[key].get("name") or pool[key]["name"] == pool[key].get("api")):
                pool[key]["name"] = name
            return
        family, players = classify_source(api, extra.get("tags"), extra.get("apiType") or extra.get("api_type"))
        pool[key] = {
            "name": name or api,
            "url": link or "",
            "api": api,
            "apiType": extra.get("apiType") or extra.get("api_type") or "provide/vod",
            "tags": list(extra.get("tags") or []) + ([source] if source else []),
            "description": extra.get("description") or source,
            "status": extra.get("status") or "未知",
            "uptime": extra.get("uptime") or "-",
            "totalResources": extra.get("totalResources") or extra.get("resource_count") or "-",
            "rating": extra.get("rating") or 0,
            "speed": extra.get("speed") or "unknown",
            "responseTime": extra.get("responseTime") or "-",
            "todayUpdates": extra.get("todayUpdates") or 0,
            "id": extra.get("id") or f"{source}_{len(pool)}",
            "_source": source,
        }

    rep = load_reputation()
    skipped = 0

    # 1) 本地独立目录（过滤长期失败条目）
    for e in load_catalog():
        if not should_keep_in_pool(e.get("api") or "", rep):
            skipped += 1
            continue
        upsert(e.get("name"), e.get("api"), e.get("link") or "", source=e.get("source") or "catalog")

    # 2) 内置优质种子（始终保留）
    for e in EXTRA_SOURCES:
        upsert(e.get("name"), e.get("api"), e.get("link") or "", source="extra")

    # 3) 社区公开订阅自动发现
    for e in fetch_community_sources():
        if not should_keep_in_pool(e.get("api") or "", rep, max_fail_no_success=4):
            skipped += 1
            continue
        upsert(e.get("name"), e.get("api"), e.get("link") or "", source="community")

    # 4) 可选远程目录（默认关闭，保证完全独立）
    if not ENABLE_REMOTE_DIR:
        print("[INFO] 远程目录增强已关闭（ENABLE_REMOTE_DIR=0），本地目录+种子+社区")
    else:
        try:
            remote = fetch_all_from_api()
            print(f"[INFO] 远程目录增强 {len(remote)} 条")
            for r in remote:
                if not isinstance(r, dict):
                    continue
                upsert(
                    r.get("name"),
                    r.get("api"),
                    r.get("url") or "",
                    source="remote",
                    apiType=r.get("apiType"),
                    tags=r.get("tags") or [],
                    description=r.get("description") or "",
                    status=r.get("status") or "未知",
                    uptime=r.get("uptime"),
                    totalResources=r.get("totalResources"),
                    rating=r.get("rating") or 0,
                    speed=r.get("speed"),
                    responseTime=r.get("responseTime"),
                    todayUpdates=r.get("todayUpdates") or 0,
                    id=r.get("id"),
                )
            try:
                save_local_sources(remote)
            except Exception:
                pass
        except Exception as e:
            print(f"[WARN] 远程目录不可用，继续独立源: {e}")
            for r in load_local_sources():
                if isinstance(r, dict):
                    upsert(
                        r.get("name"),
                        r.get("api"),
                        r.get("url") or r.get("link") or "",
                        source="cache",
                        apiType=r.get("apiType"),
                        tags=r.get("tags") or [],
                        rating=r.get("rating") or 0,
                    )

    # 自主发现：主机种子 → 品牌镜像 → 路径变体（有上限）
    try:
        n_host = seed_discovery_hosts(pool)
        if n_host:
            print(f"[INFO] 主机种子补入 {n_host} 个")
    except Exception as e:
        print(f"[WARN] 主机发现失败: {e}")
    try:
        n_mirror = expand_brand_mirrors(pool)
        if n_mirror:
            print(f"[INFO] 品牌镜像补入 {n_mirror} 个")
    except Exception as e:
        print(f"[WARN] 品牌镜像扩展失败: {e}")
    try:
        n_path = expand_path_variants(pool, limit=40)
        if n_path:
            print(f"[INFO] 路径变体补入 {n_path} 个（探活筛选）")
    except Exception as e:
        print(f"[WARN] 路径发现失败: {e}")

    items = list(pool.values())
    by_src = {}
    for it in items:
        s = it.get("source") or "unknown"
        by_src[s] = by_src.get(s, 0) + 1
    print(f"[INFO] 独立资源池合计 {len(items)} 个接口 | 来源分布 {by_src}")
    if by_src.get("community", 0) == 0 and by_src.get("extra", 0) == 0:
        print("[WARN] 上游/种子几乎为空，主要依赖 catalog 记忆")
    return items



def fetch_all_from_api() -> list[dict]:
    """分页拉全量资源站。limit=100 在目录变大后会截断，所以跟着 hasNext 翻页。"""
    all_items = []
    page = 1
    limit = 100
    seen_ids = set()
    while page <= 20:
        resp = requests.get(
            f"{REMOTE_DIR_API}/sources",
            params={"limit": limit, "page": page},
            headers={**HEADERS, "Accept": "application/json"},
            timeout=TIMEOUT,
        )
        resp.raise_for_status()
        data = resp.json()
        if not data.get("success"):
            raise RuntimeError(f"API success=false page={page}")
        batch = data.get("data") or []
        if not isinstance(batch, list):
            raise RuntimeError("API data 不是列表")
        if not batch or page_is_repeat(batch, seen_ids):
            break
        all_items.extend(batch)
        for item in batch:
            if isinstance(item, dict) and item.get("id") is not None:
                seen_ids.add(item.get("id"))
        pagination = data.get("pagination") or {}
        print(
            f"[INFO] API 第 {page} 页: {len(batch)} 条, total={pagination.get('total')}"
        )
        if not pagination.get("hasNext"):
            break
        page += 1
    return all_items






def check_site_health(url: str) -> dict:
    """检测单个资源站的健康状态"""
    result = {
        "url": url,
        "status_code": None,
        "response_time_ms": None,
        "is_alive": False,
        "error": None,
    }
    try:
        start = time.time()
        resp = http_get(url, timeout=TIMEOUT, allow_redirects=True, retries=1)
        elapsed = (time.time() - start) * 1000
        result["status_code"] = resp.status_code
        result["response_time_ms"] = round(elapsed, 2)
        # 403/401 视为在线（服务器有响应，只是拒绝了请求，可能是 WAF/Cloudflare 拦截）
        result["is_alive"] = resp.status_code < 400 or resp.status_code in (401, 403)
        if resp.status_code in (401, 403):
            result["error"] = f"HTTP {resp.status_code} (在线但受限)"
    except requests.exceptions.Timeout:
        result["error"] = "Timeout"
    except requests.exceptions.ConnectionError:
        result["error"] = "Connection Error"
    except Exception as e:
        result["error"] = str(e)

    return result


def api_probe_url(api: str) -> str:
    api = (api or "").strip()
    if not api:
        return ""
    if "provide/vod" in api.lower() and "ac=" not in api.lower():
        sep = "&" if "?" in api else "?"
        return f"{api}{sep}ac=list&pg=1"
    return api


def response_looks_like_catalog(text: str) -> bool:
    sample = (text or "")[:2000].lower()
    if not sample.strip():
        return False
    markers = ('"list"', "<rss", "<video", "<list", '"code"', "vod_id", "vodid")
    return any(marker in sample for marker in markers)


CONTENT_ADULT_RE = re.compile(
    r"色情|成人视频|成人电影|无码|有码|中出|潮吹|颜射|口交|自慰|乱伦|人妻|熟女|女优|"
    r"\bjav\b|pornhub|xvideos|91porn|麻豆传媒|探花|黑料不打烊|约炮|修车|裸聊|"
    r"射精|フェラ|中出し|セックス|エロ|"
    r"伦理片|情色片|三级片|限制级|18禁|R18|里番|"
    r"dvaj|snis|ssni|stard-|ipx-|midv|pred-|cawd|start-\d",
    re.I,
)



SHORT_RE = re.compile(r"短剧|竖屏|小短剧|short\s*drama|mini\s*drama|微短剧", re.I)
ANIME_RE = re.compile(r"动漫|动画|番剧|里番|anime|comic", re.I)
MOVIE_RE = re.compile(r"电影|剧场版|cinema|movie", re.I)
TV_RE = re.compile(r"电视剧|连续剧|美剧|韩剧|日剧|港剧", re.I)
VARIETY_RE = re.compile(r"综艺|晚会", re.I)


def infer_content_tags(*, name: str = "", samples: list | None = None, api: str = "", content_short: bool = False) -> list:
    """短剧优先用探活 content_short；站名命中也可。避免分类名误标。"""
    name_blob = name or ""
    sample_blob = " ".join(samples or [])
    tags = []
    if content_short or SHORT_RE.search(name_blob):
        tags.append("short")
    if ANIME_RE.search(name_blob) or ANIME_RE.search(sample_blob):
        tags.append("anime")
    if MOVIE_RE.search(name_blob):
        tags.append("movie")
    if TV_RE.search(name_blob):
        tags.append("tv")
    if VARIETY_RE.search(name_blob):
        tags.append("variety")
    if not tags:
        tags.append("vod")
    return tags


def extract_catalog_signals(text: str) -> dict:
    """从 list 响应里抽样标题/分类，判断是否有片、是否偏成人。"""
    sample_titles = []
    item_count = 0
    adult_hits = 0
    blob = text or ""
    # JSON 常见字段
    for key in ("vod_name", "vod_title", "title", "name"):  # 不含 type_name，避免分类名「短剧」污染
        for m in re.finditer(rf'"{key}"\s*:\s*"([^"]{{2,120}})"', blob):
            val = m.group(1)
            sample_titles.append(val)
            item_count += 1
            if CONTENT_ADULT_RE.search(val):
                adult_hits += 1
            if len(sample_titles) >= 40:
                break
        if len(sample_titles) >= 40:
            break
    # total / vod_id 辅助计数（列表很长时标题抽样有上限）
    mt = re.search(r'"total"\s*:\s*(\d+)', blob)
    if mt:
        try:
            item_count = max(item_count, int(mt.group(1)))
        except ValueError:
            pass
    if item_count < 3:
        item_count = max(item_count, len(re.findall(r'"vod_id"\s*:', blob)))

    # XML 粗提取
    if item_count < 3 and len(sample_titles) < 3:
        for m in re.finditer(r"<(?:name|title|vod_name)>([^<]{2,120})</(?:name|title|vod_name)>", blob, re.I):
            val = m.group(1).strip()
            sample_titles.append(val)
            item_count += 1
            if CONTENT_ADULT_RE.search(val):
                adult_hits += 1
            if len(sample_titles) >= 40:
                break
    joined = " ".join(sample_titles)
    # 需标题命中比例，避免综合站首页偶发一部伦理片就整站标黄
    n_titles = max(1, len(sample_titles))
    content_adult = adult_hits >= 3 and (adult_hits / n_titles) >= 0.35
    if not content_adult and adult_hits >= 5:
        content_adult = True
    short_hits = sum(1 for t in sample_titles if SHORT_RE.search(t))
    content_short = short_hits >= 3 and short_hits / max(1, len(sample_titles)) >= 0.45
    return {
        "item_count_est": item_count,
        "adult_title_hits": adult_hits,
        "content_adult": content_adult,
        "content_short": content_short,
        "sample_titles": sample_titles[:8],
    }


def probe_api(api: str) -> dict:
    """探测采集接口：能出列表 + 抽样标题判黄绿。不保证播放线路一定可播。"""
    result = {
        "url": api or "",
        "status_code": None,
        "response_time_ms": None,
        "is_alive": False,
        "error": None,
        "content_adult": False,
        "content_short": False,
        "searchable": None,
        "item_count_est": 0,
        "sample_titles": [],
    }
    target = api_probe_url(api)
    if not target.startswith(("http://", "https://")):
        result["error"] = "No API"
        return result
    resp = None
    try:
        start = time.time()
        resp = http_get(
            target,
            headers={"Accept": "application/json, application/xml, text/xml, */*"},
            timeout=12,
            allow_redirects=True,
            stream=True,
            retries=1,
        )
        elapsed = (time.time() - start) * 1000
        chunks = []
        size = 0
        for chunk in resp.iter_content(2048):
            if not chunk:
                continue
            chunks.append(chunk)
            size += len(chunk)
            if size >= 48000:  # 多读一点以便抽样标题
                break
        text = b"".join(chunks).decode("utf-8", "replace")
        result["status_code"] = resp.status_code
        result["response_time_ms"] = round(elapsed, 2)
        signals = extract_catalog_signals(text)
        result["content_adult"] = bool(signals.get("content_adult"))
        result["content_short"] = bool(signals.get("content_short"))
        result["item_count_est"] = int(signals.get("item_count_est") or 0)
        result["sample_titles"] = list(signals.get("sample_titles") or [])
        result["searchable"] = None
        if resp.status_code in (401, 403):
            result["is_alive"] = False
            result["error"] = f"HTTP {resp.status_code} (接口受限，不计入可用)"
        elif resp.status_code < 400 and response_looks_like_catalog(text):
            if result["item_count_est"] <= 0:
                result["is_alive"] = False
                result["error"] = "接口像目录但无列表条目"
            else:
                result["is_alive"] = True
        elif resp.status_code < 400:
            result["error"] = f"HTTP {resp.status_code} 但不是采集接口"
        else:
            result["error"] = f"HTTP {resp.status_code}"

        # 仅确认可用后再做短剧标签 + 可搜索性探测（借鉴社区「实测能搜」）
        if result.get("is_alive"):
            from urllib.parse import urlencode, urlsplit, urlunsplit, parse_qsl
            parts = urlsplit(target)
            base_q = dict(parse_qsl(parts.query, keep_blank_values=True))
            try:
                q = dict(base_q)
                q["ac"] = q.get("ac") or "list"
                q["wd"] = "电影"
                q["pg"] = "1"
                su = urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(q), ""))
                sr = http_get(su, timeout=6, retries=0,
                              headers={"Accept": "application/json, application/xml, text/xml, */*"})
                st = (sr.text or "")[:16000]
                if any(x in st for x in ("暂不支持搜索", "不支持搜索", "关闭搜索", "search disabled")):
                    result["searchable"] = False
                elif response_looks_like_catalog(st) and ("vod_name" in st or "list" in st or "<video>" in st.lower()):
                    result["searchable"] = True
                elif sr.status_code < 400 and len(st) > 80:
                    result["searchable"] = False
            except Exception:
                result["searchable"] = None
    except requests.exceptions.Timeout:
        result["error"] = "Timeout"
    except requests.exceptions.ConnectionError:
        result["error"] = "Connection Error"
    except Exception as e:
        result["error"] = str(e)[:180]
    finally:
        if resp is not None:
            resp.close()
    return result


def _badge(alive: bool, online_text: str, offline_text: str, error) -> str:
    if alive:
        return f'<span class="badge badge-online">{online_text}</span>'
    if error:
        return f'<span class="badge badge-offline">{offline_text}</span>'
    return '<span class="badge badge-unknown">未知</span>'


def _latency_text(health: dict) -> str:
    if not health:
        return "-"
    if health.get("is_alive") and isinstance(health.get("response_time_ms"), (int, float)):
        return f"{health['response_time_ms']}ms"
    if health.get("error"):
        return str(health["error"])
    code = health.get("status_code")
    return str(code) if code else "-"


def generate_html(data: dict, output_path: str):
    """生成可筛选的静态监控页。站点首页和采集接口分开显示。"""
    now = html_lib.escape(str(data.get("timestamp") or ""))
    resources = data.get("resources") or []
    total = len(resources)
    site_alive = sum(1 for r in resources if (r.get("health") or {}).get("is_alive"))
    api_alive = sum(1 for r in resources if (r.get("api_health") or {}).get("is_alive"))
    sub_count = len({normalize_api((r.get("api") or "")).lower() for r in resources if (r.get("api_health") or {}).get("is_alive") and (r.get("api") or "")})
    rows = []
    for idx, r in enumerate(resources, 1):
        health = r.get("health") or {}
        api_health = r.get("api_health") or {}
        site_on = bool(health.get("is_alive"))
        api_on = bool(api_health.get("is_alive"))
        name = html_lib.escape(str(r.get("name") or "未知"))
        desc = html_lib.escape(str(r.get("description") or ""))
        site_href = safe_url(r.get("link"))
        detail_href = safe_url(r.get("source_url"))
        api_href = safe_url(r.get("api"))
        players = [p for p in (r.get("players") or []) if isinstance(p, str)]
        player_html = " ".join(
            f'<span class="badge badge-player">{html_lib.escape(PLAYER_LABELS.get(p, p))}</span>'
            for p in players
        ) or '<span class="badge badge-unknown">未识别</span>'
        family = PLAYER_LABELS.get(r.get("family") or "", r.get("family") or "其他")
        blob = " ".join([
            str(r.get("name") or ""),
            str(r.get("description") or ""),
            str(r.get("api") or ""),
            str(r.get("link") or ""),
            " ".join(str(t) for t in (r.get("tags") or [])),
            " ".join(players),
            str(r.get("family") or ""),
        ]).lower()
        detail = ""
        if detail_href != "#":
            detail = f' <a class="mini" href="{detail_href}" target="_blank" rel="noopener">详情</a>'
        api_link = html_lib.escape(str(r.get("api") or "-"))
        if api_href != "#":
            api_link = f'<a class="mini" href="{api_href}" target="_blank" rel="noopener">{api_link}</a>'
        rows.append(f"""
    <tr data-site="{1 if site_on else 0}" data-api="{1 if api_on else 0}" data-players="{html_lib.escape(",".join(players), quote=True)}" data-blob="{html_lib.escape(blob, quote=True)}">
      <td>{idx}</td>
      <td><a class="resource-name" href="{site_href}" target="_blank" rel="noopener">{name}</a>{detail}<div class="resource-desc">{desc}</div></td>
      <td>{player_html}<div class="resource-desc">{html_lib.escape(str(family))}</div></td>
      <td class="resource-desc">{api_link}</td>
      <td>{_badge(site_on, "在线", "离线", health.get("error"))}</td>
      <td>{_badge(api_on, "可用", "不可用", api_health.get("error"))}</td>
      <td>{html_lib.escape(_latency_text(api_health if api_health.get("response_time_ms") or api_health.get("error") else health))}</td>
      <td>{html_lib.escape(str(r.get("rating", "-")))}</td>
      <td>{html_lib.escape(str(r.get("resource_count", "-")))}</td>
      <td>{html_lib.escape(format_uptime(r.get("uptime")))}</td>
    </tr>""")

    rate = round(api_alive / total * 100, 1) if total else 0
    page = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>采集站监测 - 采集接口可用性</title>
<meta name="description" content="监测 {total} 个影视资源站。站点在线 {site_alive}，采集接口可用 {api_alive}。更新时间：{now}">
<style>
  :root {{
    --bg: #0f172a; --surface: #1e293b; --surface2: #334155;
    --ink: #f1f5f9; --muted: #94a3b8; --accent: #38bdf8; --accent2: #818cf8;
    --success: #4ade80; --danger: #f87171; --warning: #fbbf24;
  }}
  * {{ margin:0; padding:0; box-sizing:border-box; }}
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Noto Sans SC", sans-serif; background: var(--bg); color: var(--ink); line-height: 1.6; min-height: 100vh; }}
  .container {{ max-width: 1280px; margin: 0 auto; padding: 2rem 1rem; }}
  header {{ text-align: center; padding: 2rem 1rem; border-bottom: 1px solid var(--surface2); margin-bottom: 2rem; }}
  header h1 {{ font-size: 2rem; font-weight: 800; color: var(--accent); margin-bottom: 0.5rem; }}
  header .subtitle, header .update-time {{ color: var(--muted); }}
  header a {{ color: inherit; }}
  .stats-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: 1rem; margin-bottom: 1.25rem; }}
  .stat-card {{ background: var(--surface); border-radius: 12px; padding: 1.25rem; text-align: center; border: 1px solid var(--surface2); }}
  .stat-card .number {{ font-size: 1.8rem; font-weight: 800; }}
  .stat-card .label {{ color: var(--muted); font-size: 0.85rem; }}
  .stat-card.total .number {{ color: var(--accent); }}
  .stat-card.online .number {{ color: var(--success); }}
  .stat-card.offline .number {{ color: var(--danger); }}
  .stat-card.rate .number {{ color: var(--warning); }}
  .toolbar {{ display: flex; flex-wrap: wrap; gap: 0.6rem; margin: 0.5rem 0 1rem; }}
  .toolbar input, .toolbar select {{ background: var(--surface); color: var(--ink); border: 1px solid var(--surface2); border-radius: 8px; padding: 0.55rem 0.7rem; font: inherit; }}
  .toolbar input {{ flex: 1; min-width: 180px; }}
  .shown {{ color: var(--muted); align-self: center; font-size: 0.85rem; }}
  .section-title {{ font-size: 1.2rem; font-weight: 700; margin: 0.5rem 0 0.8rem; }}
  .table-wrap {{ overflow-x: auto; border-radius: 12px; border: 1px solid var(--surface2); }}
  .resource-table {{ width: 100%; border-collapse: collapse; font-size: 0.88rem; background: var(--surface); }}
  .resource-table thead {{ background: var(--surface2); }}
  .resource-table th, .resource-table td {{ padding: 0.75rem 0.7rem; text-align: left; vertical-align: top; }}
  .resource-table th {{ font-weight: 600; color: var(--muted); font-size: 0.75rem; letter-spacing: 0.04em; }}
  .resource-table tbody tr {{ border-top: 1px solid var(--surface2); }}
  .badge {{ display: inline-block; padding: 0.15rem 0.45rem; border-radius: 4px; font-size: 0.72rem; font-weight: 600; margin: 0 0.15rem 0.15rem 0; }}
  .badge-online {{ background: rgba(74,222,128,0.15); color: var(--success); }}
  .badge-offline {{ background: rgba(248,113,113,0.15); color: var(--danger); }}
  .badge-unknown {{ background: rgba(251,191,36,0.15); color: var(--warning); }}
  .badge-player {{ background: rgba(129,140,248,0.18); color: var(--accent2); }}
  .resource-name {{ font-weight: 650; color: var(--accent); text-decoration: none; }}
  .resource-desc, .mini {{ color: var(--muted); font-size: 0.75rem; word-break: break-all; }}
  .footer {{ text-align: center; padding: 2rem 1rem; color: var(--muted); font-size: 0.85rem; }}
  .footer a {{ color: var(--accent); text-decoration: none; }}
  @media (max-width: 768px) {{
    header h1 {{ font-size: 1.45rem; }}
    .resource-table th:nth-child(4), .resource-table td:nth-child(4) {{ display: none; }}
  }}
</style>
</head>
<body>
<div class="container">
<header>
  <h1>采集站监测</h1>
  <p class="subtitle">采集接口可用性 · 兼容 MacCMS / LibreTV / MoonTV+</p>
  <p class="update-time">更新时间：{now} · 多源融合（独立目录 · 社区订阅 · 公开 API）</p>
</header>
<div class="stats-grid">
  <div class="stat-card total"><div class="number">{total}</div><div class="label">资源站</div></div>
  <div class="stat-card online"><div class="number">{site_alive}</div><div class="label">站点在线</div></div>
  <div class="stat-card offline"><div class="number">{total - site_alive}</div><div class="label">站点离线</div></div>
  <div class="stat-card online"><div class="number">{api_alive}</div><div class="label">接口可用</div></div>
  <div class="stat-card online"><div class="number">{sub_count}</div><div class="label">订阅接口(去重)</div></div>
  <div class="stat-card offline"><div class="number">{total - api_alive}</div><div class="label">本轮探测失败</div></div>
  <div class="stat-card rate"><div class="number">{rate}%</div><div class="label">本轮探测池可用率</div></div>
  <div class="stat-card" style="grid-column:1/-1;text-align:left;padding:12px 16px;font-size:13px;line-height:1.6">
    <b>推荐订阅</b>（点播与直播已拆开）<br>
    点播 LibreTV：<code>…/data/libretv-vod.json</code> ·
    通用：<code>…/data/endpoints.json</code> ·
    TVBox：<code>…/data/tvbox-sites.json</code><br>
    直播：<code>…/data/live.json</code>
  </div>

</div>
<div class="toolbar">
  <input id="q" type="search" placeholder="搜索名称、接口、标签" aria-label="搜索">
  <select id="st" aria-label="状态">
    <option value="all">全部状态</option>
    <option value="site-on">站点在线</option>
    <option value="site-off">站点离线</option>
    <option value="api-on">接口可用</option>
    <option value="api-off">接口不可用</option>
  </select>
  <select id="fam" aria-label="播放器">
    <option value="all">全部播放器</option>
    <option value="maccms">MacCMS</option>
    <option value="libretv">LibreTV</option>
    <option value="moontvplus">MoonTV+</option>
  </select>
  <span class="shown" id="shown">显示 {total} 个</span>
</div>
<h2 class="section-title">资源站</h2>
<div class="table-wrap">
<table class="resource-table">
  <thead><tr><th>#</th><th>资源站</th><th>兼容</th><th>采集接口</th><th>站点</th><th>接口</th><th>响应</th><th>评分</th><th>资源量</th><th>可用率</th></tr></thead>
  <tbody id="rows">
{"".join(rows)}
  </tbody>
</table>
</div>
<div class="footer">
  <p>独立第三方监测，不隶属任何资源站。MacCMS provide/vod 接口可用于 LibreTV / MoonTV+ / TVBox。</p>
  <p style="margin-top:0.4rem;"><a href="https://github.com/chhjb/ziyuanzhan">chhjb/ziyuanzhan</a></p>
</div>
</div>
<script>
(function() {{
  var q = document.getElementById('q');
  var st = document.getElementById('st');
  var fam = document.getElementById('fam');
  var rows = document.getElementById('rows');
  var shown = document.getElementById('shown');
  function apply() {{
    var query = (q.value || '').trim().toLowerCase();
    var status = st.value;
    var family = fam.value;
    var n = 0;
    rows.querySelectorAll('tr').forEach(function(tr) {{
      var ok = true;
      if (query && (tr.getAttribute('data-blob') || '').indexOf(query) === -1) ok = false;
      if (status === 'site-on' && tr.getAttribute('data-site') !== '1') ok = false;
      if (status === 'site-off' && tr.getAttribute('data-site') !== '0') ok = false;
      if (status === 'api-on' && tr.getAttribute('data-api') !== '1') ok = false;
      if (status === 'api-off' && tr.getAttribute('data-api') !== '0') ok = false;
      if (family !== 'all' && (tr.getAttribute('data-players') || '').split(',').indexOf(family) === -1) ok = false;
      tr.style.display = ok ? '' : 'none';
      if (ok) n++;
    }});
    shown.textContent = '显示 ' + n + ' 个';
  }}
  q.addEventListener('input', apply);
  st.addEventListener('change', apply);
  fam.addEventListener('change', apply);
}})();
</script>
</body>
</html>
"""
    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(page)
    print(f"[INFO] HTML generated: {output_path}")



def save_json(data: dict, output_path: str):
    """保存 JSON 数据"""
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(f"[INFO] JSON saved: {output_path}")


def main():
    print("=" * 50)
    print(f"{PROJECT_TITLE} · 通用 provide 探活")
    print(f"adapters={EXPORT_ADAPTERS} workers={MAX_WORKERS} replace_ratio={REPLACE_RATIO}")
    print("=" * 50)

    # 1. 构建独立资源池（catalog + EXTRA + 社区 + 可选远程）
    print("\n[1/4] 构建独立资源池（catalog + 种子 + 社区）...")
    api_resources = build_independent_pool()
    print(f"[INFO] 池中 {len(api_resources)} 个资源站")

    # 按 api 再去重；同 api 保留 rating/uptime 更好的
    seen = {}
    for r in api_resources:
        api = normalize_api(r.get("api") or "")
        if not api:
            continue
        key = api.lower()
        r["api"] = api
        if key not in seen:
            seen[key] = r
        else:
            existing = seen[key]
            def _pick_score(item):
                api = (item.get("api") or "")
                return (
                    as_number(item.get("rating")),
                    1 if item.get("status") == "ok" else 0,
                    1 if api.startswith("https://") else 0,
                    -len(api),
                )
            if _pick_score(r) > _pick_score(existing):
                seen[key] = r
    api_resources = list(seen.values())
    print(f"[INFO] 按接口去重后 {len(api_resources)} 个")

    # 2. 转换为统一格式
    resources = []
    for r in api_resources:
        name = r.get("name", "未知")
        slug = generate_slug(name)
        source_url = r.get("url") or r.get("link") or ""
        family, players = classify_source(r.get("api"), r.get("tags"), r.get("apiType"))
        resources.append({
            "name": name,
            "link": r.get("url", ""),
            "source_url": source_url,
            "api": r.get("api", ""),
            "api_type": r.get("apiType") or "",
            "family": family,
            "players": players,
            "description": r.get("description", ""),
            "status": r.get("status", "未知"),
            "uptime": format_uptime(r.get("uptime")),
            "resource_count": r.get("totalResources", "-"),
            "rating": r.get("rating", "-"),
            "tags": r.get("tags", []),
            "speed": r.get("speed", "-"),
            "responseTime": r.get("responseTime", "-"),
            "todayUpdates": r.get("todayUpdates", 0),
            "update_frequency": r.get("updateFrequency") or "",
            "id": r.get("id"),
            "_source_status": r.get("status", ""),
            "_source_uptime": r.get("uptime", 0),
        })

    # 3. 并发检测每个资源站的健康状态
    print("[2/4] 并发检测资源站健康状态...")
    from concurrent.futures import ThreadPoolExecutor, as_completed

    def check_one(idx_r):
        idx, r = idx_r
        link = r.get("link", "")
        source_status = r.get("_source_status", "")
        if link:
            health = check_site_health(link)
        else:
            health = {"url": "", "status_code": None, "response_time_ms": None, "is_alive": False, "error": "No URL"}
        r["health"] = health
        # 采集接口探测（订阅可用性以此为准）
        r["api_health"] = probe_api(r.get("api") or "")
        return idx, r, health

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = {executor.submit(check_one, (i, r)): i for i, r in enumerate(resources)}
        for future in as_completed(futures):
            idx, r, health = future.result()
            api_health = r.get("api_health") or {}
            status = "站点在线" if health.get("is_alive") else "站点离线"
            api_status = "接口可用" if api_health.get("is_alive") else "接口不可用"
            print(
                f"  [{idx+1}/{len(resources)}] {r.get('name', '未知')}: {status} / {api_status}"
            )

    # 4. 清理内部字段
    for r in resources:
        r.pop("_source_status", None)
        r.pop("_source_uptime", None)

    # 5. 生成数据
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    alive_count = sum(1 for r in resources if r.get("health", {}).get("is_alive", False))
    api_alive_count = sum(1 for r in resources if (r.get("api_health") or {}).get("is_alive"))
    resp_times = [r["health"]["response_time_ms"] for r in resources
                  if r.get("health", {}).get("response_time_ms")]
    api_times = [r["api_health"]["response_time_ms"] for r in resources
                 if (r.get("api_health") or {}).get("response_time_ms")]
    player_dist = {}
    for r in resources:
        labels = r.get("players") or ["unknown"]
        for label in labels:
            player_dist[label] = player_dist.get(label, 0) + 1

    data = {
        "timestamp": timestamp,
        "source": PROJECT_NAME if not ENABLE_REMOTE_DIR else REMOTE_DIR_SITE,
        "resources": resources,
        "stats": {
            "total": len(resources),
            "alive": alive_count,
            "offline": len(resources) - alive_count,
            "online_rate": round(alive_count / len(resources) * 100, 1) if resources else 0,
            "api_alive": api_alive_count,
            "api_offline": len(resources) - api_alive_count,
            "avg_response_time": round(sum(resp_times) / len(resp_times), 1) if resp_times else 0,
            "min_response_time": min(resp_times) if resp_times else 0,
            "max_response_time": max(resp_times) if resp_times else 0,
        },
    }



    # 5. 生成全部静态文件
    print("\n[3/4] 生成静态 JSON + HTML 文件...")
    generate_html(data, "docs/index.html")
    save_json(data, f"docs/data/monitor_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json")
    save_json(data, "docs/data/latest.json")

    # 生成分类 JSON（供 AI Agent / MCP 直接 fetch）
    online_list = [r for r in resources if r.get("health", {}).get("is_alive", False)]
    offline_list = [r for r in resources if not r.get("health", {}).get("is_alive", False)]

    save_json({
        "timestamp": timestamp,
        "total": len(online_list),
        "data": online_list,
    }, "docs/data/online.json")

    # 更新独立目录 + 声誉库（仅写入有 api 的项）
    try:
        catalog_entries = []
        for r in resources:
            api = normalize_api(r.get("api") or "")
            if not api:
                continue
            catalog_entries.append({
                "name": r.get("name") or api,
                "api": api,
                "link": r.get("link") or r.get("source_url") or "",
                "source": (r.get("tags") or ["merged"])[0] if r.get("tags") else "merged",
            })
        # 合并旧 catalog，并用声誉库剪掉长期无效
        old_cat = load_catalog()
        by_api = {normalize_api(x.get("api") or "").lower(): x for x in old_cat}
        for e in catalog_entries:
            by_api[normalize_api(e.get("api") or "").lower()] = e
        # 本次接口可用的强制保留
        for r in resources:
            if (r.get("api_health") or {}).get("is_alive"):
                api = normalize_api(r.get("api") or "")
                if api:
                    by_api[api.lower()] = {
                        "name": r.get("name") or api,
                        "api": api,
                        "link": r.get("link") or r.get("source_url") or "",
                        "source": "alive",
                    }
        # 先写声誉（含本轮成功/失败），再剪枝，同轮即可丢掉纯失败接口
        try:
            rep_now = load_reputation()
            update_reputation(resources, rep_now)
        except Exception as e:
            print(f"[WARN] 更新 reputation 失败: {e}")
            rep_now = load_reputation()
        pruned = prune_catalog_entries(list(by_api.values()), rep_now)
        save_catalog(pruned)
        print(f"[INFO] catalog 剪枝 {len(by_api)} → {len(pruned)}")
    except Exception as e:
        print(f"[WARN] 更新 catalog 失败: {e}")
        try:
            rep = load_reputation()
            update_reputation(resources, rep)
        except Exception as e2:
            print(f"[WARN] 更新 reputation 失败: {e2}")

    # 生成主流播放器订阅（LibreTV / MoonTV+ / TVBox）
    # 优先使用「接口可用」的列表，而不是仅站点首页在线
    playable_list = [
        r for r in resources
        if (r.get("api_health") or {}).get("is_alive", False)
    ]
    if not playable_list:
        print("[WARN] 本轮无可用接口，订阅依赖 should_replace 守卫保留旧数据")

    # 附加声誉分到 playable，供排序（成功率优先）
    try:
        rep = load_reputation()
        for r in playable_list:
            key = normalize_api(r.get("api") or "").lower()
            r["_success_rate"] = float((rep.get(key) or {}).get("success_rate") or 0)
    except Exception:
        for r in playable_list:
            r["_success_rate"] = 0.0

    # 防止偶发大面积探测失败把好用订阅冲成空/极少
    try:
        old_sub = []
        old_path = os.path.join("docs", "data", "libretv-sources.json")
        if os.path.isfile(old_path):
            with open(old_path, "r", encoding="utf-8") as f:
                old_obj = json.load(f)
            old_sub = old_obj.get("sources") or []
        live_list = []
        try:
            live_list = collect_live_sources()
        except Exception as le:
            print(f"[WARN] 直播源收集失败: {le}")
        if should_replace_sources(playable_list, old_sub):
            generate_subscription_feeds(playable_list, timestamp, data_dir="docs/data", live_list=live_list)
        else:
            print(
                f"[WARN] 跳过点播订阅写回：新可用 {len(playable_list)} 相对旧订阅 {len(old_sub)} 过少，"
                "保留上一轮点播；仍更新直播"
            )
            # 点播保留时仍刷新 liveSources（若文件存在则合并写入较复杂，直接尝试全量生成更稳）
            generate_subscription_feeds(playable_list if playable_list else old_sub, timestamp, data_dir="docs/data", live_list=live_list)
    except Exception as e:
        print(f"[WARN] 订阅写回保护异常，仍尝试生成: {e}")
        try:
            live_list = collect_live_sources()
        except Exception:
            live_list = []
        generate_subscription_feeds(playable_list, timestamp, data_dir="docs/data", live_list=live_list)

    save_json({
        "timestamp": timestamp,
        "total": len(offline_list),
        "data": offline_list,
    }, "docs/data/offline.json")

    # 统计数据
    ratings = []
    rep_for_stats = load_reputation()
    for r in resources:
        raw = r.get("rating")
        val = None
        if raw not in (None, "", "-", "未知"):
            try:
                val = float(raw)
            except (TypeError, ValueError):
                val = None
        if not val or val <= 0:
            key = normalize_api(r.get("api") or "").lower()
            sr = float((rep_for_stats.get(key) or {}).get("success_rate") or 0)
            if sr > 0:
                val = 1.0 + min(1.0, sr) * 4.0
        if val and val > 0:
            ratings.append(val)
    speed_dist = {}
    for r in resources:
        s = r.get("speed", "unknown")
        speed_dist[s] = speed_dist.get(s, 0) + 1

    save_json({
        "timestamp": timestamp,
        "overview": {
            "total": len(resources),
            "alive": alive_count,
            "offline": len(resources) - alive_count,
            "onlineRate": round(alive_count / len(resources) * 100, 1) if resources else 0,
            "apiAlive": api_alive_count,
            "apiOffline": len(resources) - api_alive_count,
            "apiOnlineRate": round(api_alive_count / len(resources) * 100, 1) if resources else 0,
            "subscriptionCount": len({normalize_api((r.get("api") or "")).lower() for r in resources if (r.get("api_health") or {}).get("is_alive")}),
            "searchableCount": sum(1 for r in resources if (r.get("api_health") or {}).get("searchable") is True),
            "note": "apiOnlineRate=本轮探测池命中率；subscriptionCount=去重可用接口",
        },
        "responseTime": {
            "avg": round(sum(resp_times) / len(resp_times), 1) if resp_times else 0,
            "min": min(resp_times) if resp_times else 0,
            "max": max(resp_times) if resp_times else 0,
            "median": sorted(resp_times)[len(resp_times) // 2] if resp_times else 0,
        },
        "apiResponseTime": {
            "avg": round(sum(api_times) / len(api_times), 1) if api_times else 0,
            "min": min(api_times) if api_times else 0,
            "max": max(api_times) if api_times else 0,
            "median": sorted(api_times)[len(api_times) // 2] if api_times else 0,
        },
        "ratingDistribution": {
            "4.5-5.0": sum(1 for r in ratings if r >= 4.5),
            "4.0-4.5": sum(1 for r in ratings if 4.0 <= r < 4.5),
            "3.5-4.0": sum(1 for r in ratings if 3.5 <= r < 4.0),
            "3.0-3.5": sum(1 for r in ratings if 3.0 <= r < 3.5),
            "below-3.0": sum(1 for r in ratings if 0 < r < 3.0),
            "unscored": max(0, len(resources) - len(ratings)),
        },
        "speedDistribution": speed_dist,
        "playerCompatibility": player_dist,
    }, "docs/data/stats.json")

    def api_latency(item):
        health = item.get("api_health") or {}
        if health.get("is_alive") and isinstance(health.get("response_time_ms"), (int, float)):
            return health["response_time_ms"]
        return None

    fastest = sorted(
        [r for r in resources if api_latency(r) is not None],
        key=api_latency,
    )[:20]
    save_json({
        "timestamp": timestamp,
        "total": len(fastest),
        "data": fastest,
    }, "docs/data/fastest.json")

    # 高评分资源站
    top_rated = sorted(
        [r for r in resources if isinstance(r.get("rating"), (int, float)) and r.get("rating", 0) > 0],
        key=lambda r: r.get("rating", 0),
        reverse=True,
    )[:20]
    save_json({
        "timestamp": timestamp,
        "total": len(top_rated),
        "data": top_rated,
    }, "docs/data/top-rated.json")

    print("\n[4/4] 完成！")
    print("=" * 50)
    print(f"监测完成: {len(resources)} 个资源站, 站点在线 {alive_count}, 接口可用 {api_alive_count}")
    print(f"静态文件:")
    print(f"  docs/index.html            - 监控面板")
    print(f"  docs/data/latest.json      - 全部数据")
    print(f"  docs/data/online.json      - 在线资源站 ({len(online_list)})")
    print(f"  docs/data/offline.json     - 离线资源站 ({len(offline_list)})")
    print(f"  docs/data/stats.json       - 统计数据")
    print(f"  docs/data/fastest.json     - 最快资源站 (Top {len(fastest)})")
    print(f"  docs/data/top-rated.json   - 高评分资源站 (Top {len(top_rated)})")
    print(f"  docs/data/libretv-sources.json       - LibreTV/MoonTV+ 订阅（含黄绿标注）")
    print(f"  docs/data/libretv-sources-clean.json - LibreTV 净版订阅")
    print(f"  docs/data/tvbox-sites.json           - TVBox 订阅")
    print(f"  docs/data/tvbox-sites-clean.json     - TVBox 净版订阅")
    print(f"  docs/data/sources-array.json         - 纯数组订阅")
    print(f"  docs/data/subscription-meta.json     - 订阅元信息")
    print(f"  docs/data/endpoints.json              - 通用 endpoints")
    print(f"  docs/data/endpoints-short.json        - 短剧标签切片")
    print(f"  docs/data/endpoints-clean.json        - 净版 endpoints")
    print(f"  docs/data/endpoints-adult.json        - 成人 endpoints")
    print("=" * 50)


if __name__ == "__main__":
    main()
