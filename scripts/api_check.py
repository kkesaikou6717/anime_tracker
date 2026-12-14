#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Anime Tracker — API 可用性检测工具

检测内部 REST API（只读端点）与外部集成 API 的可用性，
用于部署后一键验证环境是否就绪、故障时快速定位问题归属
（网络 / 凭据 / 配置 / 服务未启动）。

用法示例：
    python scripts/api_check.py                     # 全量检测
    python scripts/api_check.py --category internal # 只测内部 REST API
    python scripts/api_check.py --category external # 只测外部集成
    python scripts/api_check.py --json              # JSON 输出（供脚本/前端使用）
    python scripts/api_check.py --send-notify       # 额外发送一条真实 Server酱 测试通知

配置来源（优先级从高到低）：
    1. 环境变量
    2. 项目根目录 .env 文件
    3. config/config.yaml（需已安装 PyYAML；仅读取 URL 类配置）
    4. 内置默认值

安全约束：
    - 全部为只读请求（GET / 无副作用）；Server酱 测试通知仅在 --send-notify 时发送
    - 不写入任何文件，不修改数据库
    - qBittorrent 密码登录失败不重试（避免触发 IP 封禁）

退出码：0 = 无失败项；1 = 存在失败项；2 = 参数错误
"""

import argparse
import json
import os
import re
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
TZ_SHANGHAI = timezone(timedelta(hours=8))

UA_DEFAULT = "AnimeTracker/api-check/0.3.1"
UA_BANGUMI = "AnimeTracker/0.3.1 (https://github.com/kkesaikou6717/anime_tracker)"


# ================================================================
# 配置加载
# ================================================================

def load_env_file(path: Path) -> dict:
    """读取 .env 文件（简单 KEY=VALUE 解析，支持注释与引号）"""
    env = {}
    if not path.exists():
        return env
    for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            env[key] = value
    return env


def load_yaml_config(path: Path) -> dict:
    """尝试读取 config/config.yaml（PyYAML 未安装时返回空）"""
    if not path.exists():
        return {}
    try:
        import yaml
    except ImportError:
        return {}
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception:
        return {}


def pick(*values):
    """返回第一个非空值"""
    for v in values:
        if v:
            return v
    return ""


def load_settings():
    """按优先级合并配置：环境变量 > .env > config.yaml > 默认值"""
    env_file = {}
    for candidate in (Path.cwd() / ".env", PROJECT_ROOT / ".env"):
        env_file.update(load_env_file(candidate))

    yaml_cfg = load_yaml_config(PROJECT_ROOT / "config" / "config.yaml")
    at = (yaml_cfg.get("anime_tracker") or {}) if isinstance(yaml_cfg, dict) else {}
    qb_cfg = at.get("qbittorrent") or {}
    tmm_cfg = at.get("tmm") or {}
    bgm_cfg = at.get("bangumi") or {}

    def s(name, default=""):
        return os.environ.get(name) or env_file.get(name) or default

    return {
        "at_api": s("ANIME_TRACKER_API", "http://localhost:8765").rstrip("/"),
        "qb_url": s("QB_URL", qb_cfg.get("url", "http://localhost:8085")).rstrip("/"),
        "qb_api_key": s("QB_API_KEY", ""),
        "qb_username": s("QB_USERNAME", qb_cfg.get("username", "admin")),
        "qb_password": s("QB_PASSWORD", ""),
        "plex_url": s("PLEX_URL", "http://localhost:32400").rstrip("/"),
        "plex_token": s("PLEX_TOKEN", ""),
        "bangumi_api": s("BANGUMI_API", bgm_cfg.get("api_base", "https://api.bgm.tv")).rstrip("/"),
        "bangumi_api_key": s("BANGUMI_API_KEY", ""),
        "dmhy_rss": s(
            "DMHY_RSS",
            "https://share.dmhy.org/topics/rss/rss.xml"
            "?keyword=&sort_id=2&team_id=0&order=date-desc",
        ),
        "tmm_url": s("TMM_URL", tmm_cfg.get("api_url", "http://localhost:7878")).rstrip("/"),
        "tmm_api_key": s("TMM_API_KEY", ""),
        "serverchan_sendkey": s("SERVERCHAN_SENDKEY", ""),
    }


# ================================================================
# HTTP 基础
# ================================================================

def http_request(url, method="GET", headers=None, data=None,
                 content_type=None, timeout=10.0):
    """发起 HTTP 请求，返回 (status, headers, body_bytes)
    网络不可达 / 超时 / TLS 错误统一抛出异常"""
    hdrs = {
        "User-Agent": UA_DEFAULT,
        "Accept": "application/json",
    }
    if headers:
        hdrs.update(headers)
    if content_type:
        hdrs["Content-Type"] = content_type
    req = urllib.request.Request(url, method=method, headers=hdrs, data=data)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as e:
        try:
            body = e.read()
        except Exception:
            body = b""
        return e.code, dict(e.headers), body
    except urllib.error.URLError as e:
        raise ConnectionError(f"网络错误: {e.reason}") from e
    except (socket.timeout, TimeoutError) as e:
        raise TimeoutError(f"请求超时（>{timeout:.0f}s）") from e


def parse_json(body):
    return json.loads(body.decode("utf-8", errors="replace"))


# ================================================================
# 检测项实现
# ================================================================

def run_internal_checks(settings, timeout):
    """内部 REST API（只读端点）可用性"""
    base = settings["at_api"]
    checks = [
        ("health", f"{base}/api/health",
         lambda j: j.get("status") == "ok", "status 字段应为 ok"),
        ("season/current", f"{base}/api/season/current",
         lambda j: isinstance(j.get("animes"), list), "animes 应为数组"),
        ("tracking/list", f"{base}/api/tracking/list",
         lambda j: isinstance(j.get("tracking"), list), "tracking 应为数组"),
        ("status/daily", f"{base}/api/status/daily",
         lambda j: isinstance(j.get("stats"), dict), "stats 应为对象"),
        ("status/seed", f"{base}/api/status/seed",
         lambda j: isinstance(j.get("seeding"), list), "seeding 应为数组"),
    ]

    results = []
    for item, url, validator, desc in checks:
        t0 = time.monotonic()
        status, error, advice = "ok", None, None
        try:
            code, _, body = http_request(url, timeout=timeout)
            if code != 200:
                status, error = "failed", f"HTTP {code}"
            else:
                data = parse_json(body)
                if not validator(data):
                    status, error = "failed", f"响应结构异常（{desc}）"
        except Exception as e:
            status, error = "failed", str(e)
        if status == "failed":
            advice = "检查服务是否已启动（Docker: docker compose ps）；API 地址可用 ANIME_TRACKER_API 覆盖"
        results.append({
            "category": "internal", "item": f"GET /api/{item}",
            "status": status, "duration_ms": int((time.monotonic() - t0) * 1000),
            "error": error, "advice": advice,
        })
    return results


def qb_get(settings, path, timeout):
    """qB 请求：优先 Bearer API Key，否则密码登录拿 Cookie"""
    base = settings["qb_url"]
    if settings["qb_api_key"]:
        return http_request(
            f"{base}{path}",
            headers={"Authorization": f"Bearer {settings['qb_api_key']}"},
            timeout=timeout,
        )
    if not settings["qb_password"]:
        raise ConnectionError("未配置 QB_API_KEY / QB_PASSWORD")
    # 密码登录（仅尝试一次，避免连续失败触发 IP 封禁）
    payload = urllib.parse.urlencode({
        "username": settings["qb_username"],
        "password": settings["qb_password"],
    }).encode()
    code, hdrs, body = http_request(
        f"{base}/api/v2/auth/login", method="POST", data=payload,
        content_type="application/x-www-form-urlencoded", timeout=timeout,
    )
    text = body.decode("utf-8", errors="replace").strip()
    if code == 403:
        raise ConnectionError("IP 已被 qB 临时封禁（多次登录失败），请稍后再试")
    if code != 204 and (code != 200 or text != "Ok."):
        raise ConnectionError(f"登录失败: {text}")
    m = re.search(r"SID=([^;]+)", hdrs.get("Set-Cookie", ""))
    if not m:
        raise ConnectionError("登录响应缺少 SID Cookie")
    return http_request(
        f"{base}{path}",
        headers={"Cookie": f"SID={m.group(1)}"},
        timeout=timeout,
    )


def run_external_checks(settings, timeout, send_notify):
    """外部集成 API 可用性"""
    results = []

    def add(item, status, error=None, advice=None, duration_ms=0):
        results.append({
            "category": "external", "item": item,
            "status": status, "duration_ms": duration_ms,
            "error": error, "advice": advice,
        })

    # ---------- qBittorrent ----------
    if not settings["qb_api_key"] and not settings["qb_password"]:
        add("qBittorrent 版本", "skipped",
            advice="未配置 QB_API_KEY（推荐，qB 5.x）或 QB_PASSWORD")
        add("qBittorrent 种子列表", "skipped",
            advice="同 qBittorrent 版本项，先配置凭据")
    else:
        for item, path, check in (
            ("qBittorrent 版本", "/api/v2/app/version",
             lambda code, body: code == 200 and body.decode("utf-8", "replace").strip().lower().startswith("v")),
            ("qBittorrent 种子列表", "/api/v2/torrents/info",
             lambda code, body: code == 200 and isinstance(parse_json(body), list)),
        ):
            t0 = time.monotonic()
            try:
                code, _, body = qb_get(settings, path, timeout)
                ok = check(code, body)
                status = "ok" if ok else "failed"
                error = None if ok else (f"HTTP {code}" if code != 200 else "响应结构异常")
                advice = None if ok else (
                    "qB 5.x 推荐使用 API Key（WebUI 设置 → 安全性），请求头 Authorization: Bearer <key>；"
                    "若用密码登录，连续失败 5 次会封禁 IP"
                )
            except Exception as e:
                status, error = "failed", str(e)
                advice = "确认 qB WebUI 已启用且地址正确（QB_URL）"
            add(item, status, error, advice,
                duration_ms=int((time.monotonic() - t0) * 1000))

    # ---------- Plex ----------
    t0 = time.monotonic()
    try:
        code, _, body = http_request(
            f"{settings['plex_url']}/identity", timeout=timeout)
        if code == 200 and b"MediaContainer" in body:
            add("Plex 身份接口", "ok",
                duration_ms=int((time.monotonic() - t0) * 1000))
        else:
            add("Plex 身份接口", "failed", f"HTTP {code}",
                "确认 Plex 已启动且地址正确（PLEX_URL）",
                duration_ms=int((time.monotonic() - t0) * 1000))
    except Exception as e:
        add("Plex 身份接口", "failed", str(e),
            "确认 Plex 已启动且地址正确（PLEX_URL）",
            duration_ms=int((time.monotonic() - t0) * 1000))

    if not settings["plex_token"]:
        add("Plex 媒体库列表", "skipped",
            advice="未配置 PLEX_TOKEN：Plex 设置 → 常规 → 显示高级 → Plex Token")
    else:
        t0 = time.monotonic()
        try:
            code, _, body = http_request(
                f"{settings['plex_url']}/library/sections",
                headers={"X-Plex-Token": settings["plex_token"]},
                timeout=timeout)
            if code == 200:
                add("Plex 媒体库列表", "ok",
                    duration_ms=int((time.monotonic() - t0) * 1000))
            elif code == 401:
                add("Plex 媒体库列表", "failed", "HTTP 401（Token 无效）",
                    "重新获取 PLEX_TOKEN：Plex 设置 → 常规 → 显示高级 → Plex Token",
                    duration_ms=int((time.monotonic() - t0) * 1000))
            else:
                add("Plex 媒体库列表", "failed", f"HTTP {code}",
                    duration_ms=int((time.monotonic() - t0) * 1000))
        except Exception as e:
            add("Plex 媒体库列表", "failed", str(e),
                "确认 Plex 地址（PLEX_URL）与 Token 配置",
                duration_ms=int((time.monotonic() - t0) * 1000))

    # ---------- Bangumi ----------
    t0 = time.monotonic()
    try:
        headers = {"User-Agent": UA_BANGUMI}
        if settings["bangumi_api_key"]:
            headers["Authorization"] = f"Bearer {settings['bangumi_api_key']}"
        code, _, body = http_request(
            f"{settings['bangumi_api']}/calendar", headers=headers, timeout=timeout)
        if code == 200 and isinstance(parse_json(body), list):
            add("Bangumi 季度日历", "ok",
                duration_ms=int((time.monotonic() - t0) * 1000))
        elif code == 401:
            add("Bangumi 季度日历", "failed", "HTTP 401（API Key 无效）",
                "检查 BANGUMI_API_KEY 是否有效",
                duration_ms=int((time.monotonic() - t0) * 1000))
        else:
            add("Bangumi 季度日历", "failed", f"HTTP {code}",
                duration_ms=int((time.monotonic() - t0) * 1000))
    except Exception as e:
        add("Bangumi 季度日历", "failed", str(e),
            "确认 OpenClash / 代理规则已放行 bgm.tv 域名（API 地址为 https://api.bgm.tv）",
            duration_ms=int((time.monotonic() - t0) * 1000))

    # ---------- DMHY RSS ----------
    t0 = time.monotonic()
    try:
        code, _, body = http_request(
            settings["dmhy_rss"], timeout=timeout,
            headers={"Accept": "application/rss+xml, text/xml, */*"})
        text = body.decode("utf-8", errors="replace")
        if code == 200 and "<rss" in text:
            item_count = text.count("<item")
            if item_count == 0:
                add("动漫花园 RSS", "warning",
                    "站点可达但 RSS 暂无条目", "可换 keyword 再试，或改用网页搜索兜底",
                    duration_ms=int((time.monotonic() - t0) * 1000))
            else:
                add("动漫花园 RSS", "ok", error=f"{item_count} 条条目",
                    duration_ms=int((time.monotonic() - t0) * 1000))
        else:
            add("动漫花园 RSS", "failed", f"HTTP {code}",
                "站点维护或网络问题；RSS 地址可用 DMHY_RSS 覆盖",
                duration_ms=int((time.monotonic() - t0) * 1000))
    except Exception as e:
        add("动漫花园 RSS", "failed", str(e),
            "站点维护或网络问题；RSS 地址可用 DMHY_RSS 覆盖",
            duration_ms=int((time.monotonic() - t0) * 1000))

    # ---------- TMM ----------
    if not settings["tmm_api_key"]:
        add("TMM HTTP API", "warning",
            advice="未配置 TMM_API_KEY；若 TMM 未开启鉴权可忽略，否则必填")
    else:
        t0 = time.monotonic()
        try:
            code, _, body = http_request(
                f"{settings['tmm_url']}/api/tvshow", method="POST", data=b"[]", content_type="application/json",
                headers={"api-key": settings["tmm_api_key"]},
                timeout=timeout)
            if code == 200 and json.loads(body).get("message") == "commands prepared":
                add("TMM HTTP API", "ok",
                    duration_ms=int((time.monotonic() - t0) * 1000))
            elif code == 403:
                add("TMM HTTP API", "failed", "HTTP 403（API Key 错误）",
                    "检查 TMM_API_KEY 与 TMM HTTP API 设置",
                    duration_ms=int((time.monotonic() - t0) * 1000))
            else:
                add("TMM HTTP API", "failed", f"HTTP {code}",
                    "确认 TMM 已启动且地址正确（TMM_URL，默认 http://localhost:7878）",
                    duration_ms=int((time.monotonic() - t0) * 1000))
        except Exception as e:
            add("TMM HTTP API", "failed", str(e),
                "确认 TMM 已启动且地址正确（TMM_URL，默认 http://localhost:7878）",
                duration_ms=int((time.monotonic() - t0) * 1000))

    # ---------- Server酱 ----------
    if not settings["serverchan_sendkey"]:
        add("Server酱 通知", "skipped",
            advice="未配置 SERVERCHAN_SENDKEY，通知功能不可用（不影响主流程）")
    elif not send_notify:
        add("Server酱 通知", "skipped",
            advice="已配置 SendKey；加 --send-notify 发送真实测试通知验证")
    else:
        t0 = time.monotonic()
        try:
            payload = urllib.parse.urlencode({
                "title": "🧪 Anime Tracker API 检测",
                "desp": f"检测时间: {datetime.now(TZ_SHANGHAI).isoformat()}\n工具: scripts/api_check.py",
            }).encode()
            code, _, body = http_request(
                f"https://sctapi.ftqq.com/{settings['serverchan_sendkey']}.send",
                method="POST", data=payload,
                content_type="application/x-www-form-urlencoded", timeout=timeout)
            data = parse_json(body)
            if code == 200 and data.get("code") == 0:
                add("Server酱 通知", "ok",
                    duration_ms=int((time.monotonic() - t0) * 1000))
            else:
                add("Server酱 通知", "failed",
                    f"HTTP {code}: {data.get('message') or data.get('info') or body[:100]}",
                    "检查 SERVERCHAN_SENDKEY 是否正确、是否触发限流",
                    duration_ms=int((time.monotonic() - t0) * 1000))
        except Exception as e:
            add("Server酱 通知", "failed", str(e),
                "网络问题或 SendKey 无效",
                duration_ms=int((time.monotonic() - t0) * 1000))
    return results


# ================================================================
# 报告输出
# ================================================================

def build_report(results):
    counts = {"ok": 0, "warning": 0, "failed": 0, "skipped": 0}
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    return {
        "summary": {
            "passed": counts["ok"],
            "failed": counts["failed"],
            "warning": counts["warning"],
            "skipped": counts["skipped"],
        },
        "items": results,
        "created_at": datetime.now(TZ_SHANGHAI).isoformat(),
    }


def print_report(report, json_mode):
    if json_mode:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return

    markers = {"ok": "[ OK ]", "warning": "[WARN]", "failed": "[FAIL]", "skipped": "[SKIP]"}
    print("=" * 88)
    print(f"Anime Tracker API 可用性检测  时间: {report['created_at']}")
    print("=" * 88)
    current_cat = None
    for r in report["items"]:
        if r["category"] != current_cat:
            current_cat = r["category"]
            label = {"internal": "内部 REST API", "external": "外部集成 API"}.get(current_cat, current_cat)
            print(f"\n[ {label} ]")
        line = f"  {markers.get(r['status'], ' [ ? ]')}  {r['item']:<28} {r['duration_ms']:>6} ms"
        print(line)
        if r.get("error"):
            label = "信息" if r["status"] == "ok" else "错误"
            print(f"         {label}: {r['error']}")
        if r.get("advice"):
            print(f"         建议: {r['advice']}")
    s = report["summary"]
    print("\n" + "=" * 88)
    print(f"汇总: 通过 {s['passed']} | 失败 {s['failed']} | 警告 {s['warning']} | 跳过 {s['skipped']}")
    print("=" * 88)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Anime Tracker API 可用性检测工具",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__.split("用法示例：")[1].split("配置来源")[0].strip(),
    )
    parser.add_argument("--category", choices=["all", "internal", "external"],
                        default="all", help="检测范围（默认 all）")
    parser.add_argument("--base-url", help="覆盖内部 REST API 地址（默认 http://localhost:8765）")
    parser.add_argument("--timeout", type=float, default=10.0,
                        help="单项请求超时秒数（默认 10）")
    parser.add_argument("--json", action="store_true", dest="json_mode",
                        help="以 JSON 输出报告")
    parser.add_argument("--send-notify", action="store_true",
                        help="发送一条真实 Server酱 测试通知（有副作用）")
    args = parser.parse_args(argv)

    settings = load_settings()
    if args.base_url:
        settings["at_api"] = args.base_url.rstrip("/")

    results = []
    if args.category in ("all", "internal"):
        results.extend(run_internal_checks(settings, args.timeout))
    if args.category in ("all", "external"):
        results.extend(run_external_checks(settings, args.timeout, args.send_notify))

    report = build_report(results)
    print_report(report, args.json_mode)
    return 1 if report["summary"]["failed"] else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
