"""
系统诊断与测试模块（对应 User Design 第 9 节 / Tech Design 第 13 节）
分类：network / filesystem / database / api / config
约束：全部只读或可回滚；探针文件自清理；写类接口仅校验路由注册
结果写入 diagnostic_log（仅保留最近一次全量结果），供 /api/diagnostic/result 查询。
"""

import json
import logging
import os
import shutil
import time
import uuid
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Callable, Dict, List, Tuple

import httpx

import config, db

logger = logging.getLogger(__name__)

TZ_SHANGHAI = timezone(timedelta(hours=8))
VERSION = "0.3.1"


def _now_iso() -> str:
    return datetime.now(TZ_SHANGHAI).isoformat()


def _measure(category: str, item: str, fn: Callable[[float], Tuple[str, str, str]],
             timeout: float) -> Dict:
    """执行单项检测并计时"""
    t0 = time.monotonic()
    try:
        status, error, advice = fn(timeout)
    except Exception as e:
        status, error, advice = "failed", str(e), None
    return {
        "category": category,
        "item": item,
        "status": status,
        "duration_ms": int((time.monotonic() - t0) * 1000),
        "error": error,
        "advice": advice,
    }


# ============================================================
# network
# ============================================================

def _net_bangumi(timeout: float):
    cfg = config.get_bangumi_config()
    base = cfg.get("api_base", "https://api.bgm.tv").rstrip("/")
    headers = {"User-Agent": cfg.get("user_agent", "AnimeTracker/0.3.1")}
    if cfg.get("api_key"):
        headers["Authorization"] = f"Bearer {cfg['api_key']}"
    with httpx.Client(timeout=timeout, follow_redirects=True) as c:
        r = c.get(f"{base}/calendar", headers=headers)
    if r.status_code == 200 and isinstance(r.json(), list):
        return "ok", None, None
    if r.status_code == 401:
        return "failed", "HTTP 401（API Key 无效）", "检查 BANGUMI_API_KEY"
    return "failed", f"HTTP {r.status_code}", "确认代理规则已放行 bgm.tv 域名"


def _net_dmhy(timeout: float):
    rss_cfg = config.get_rss_config()
    template = rss_cfg.get("default_template", "")
    url = template.replace("{keyword}", "").replace("{team_id}", "0").replace("{sort_id}", "2")
    if not url:
        url = "https://share.dmhy.org/topics/rss/rss.xml?keyword=&sort_id=2&team_id=0&order=date-desc"
    with httpx.Client(timeout=timeout, follow_redirects=True) as c:
        r = c.get(url, headers={"Accept": "application/rss+xml, */*"})
    if r.status_code == 200 and b"<rss" in r.content:
        count = r.content.count(b"<item")
        if count == 0:
            return "warning", "站点可达但 RSS 暂无条目", None
        return "ok", f"{count} 条条目", None
    return "failed", f"HTTP {r.status_code}", "站点维护或网络问题"


def _net_qb_version(timeout: float):
    qb = _import_qb()
    qb._ensure_auth()
    r = qb.client.get("/api/v2/app/version", timeout=timeout)
    text = r.text.strip()
    if r.status_code == 200 and text.lower().startswith("v"):
        return "ok", text, None
    return "failed", f"HTTP {r.status_code}: {text}", \
        "qB 5.x 推荐 API Key（QB_API_KEY，Bearer 认证）；密码登录连续失败会封禁 IP"


def _net_qb_torrents(timeout: float):
    qb = _import_qb()
    qb._ensure_auth()
    r = qb.client.get("/api/v2/torrents/info", timeout=timeout)
    if r.status_code == 200:
        try:
            data = r.json()
            return "ok", f"{len(data)} 个种子", None if isinstance(data, list) else "响应结构异常"
        except Exception as e:
            return "failed", f"JSON 解析失败: {e}", None
    return "failed", f"HTTP {r.status_code}", None


def _net_tmm(timeout: float):
    from tmm_trigger import get_tmm
    tmm = get_tmm()
    r = tmm.client.post("/api/tvshow", json=[], timeout=timeout)
    if r.status_code == 200 and r.json().get("message") == "commands prepared":
        return "ok", f"HTTP {r.status_code}", None
    if r.status_code == 403:
        return "failed", "HTTP 403（API Key 错误）", "检查 TMM_API_KEY"
    return "failed", f"HTTP {r.status_code}", "确认 TMM 已启动（TMM_URL）"


def _net_serverchan(timeout: float):
    sendkey = config.get_sendkey()
    if not sendkey:
        return "warning", "未配置 SERVERCHAN_SENDKEY", "通知功能不可用（不影响主流程）"
    return "ok", "已配置（未实际发送）", "如需实测发送，调用 POST /api/notify/test"


def _net_plex_identity(timeout: float):
    from plex_client import get_plex
    plex = get_plex()
    identity = plex.get_identity()
    if not plex.enabled:
        return "warning", "Plex 未配置", "设置 PLEX_URL / PLEX_TOKEN（可选功能）"
    if not identity:
        return "failed", "身份接口不可达", "确认 PLEX_URL 与服务状态"
    return "ok", f"PMS {identity.get('version', '?')}", None


def _net_plex_sections(timeout: float):
    from plex_client import get_plex
    plex = get_plex()
    if not plex.enabled:
        return "skipped", None, "Plex 未配置"
    sections = plex.get_libraries()
    if not sections:
        return "failed", "媒体库列表为空或 Token 无效", "检查 PLEX_TOKEN"
    return "ok", f"{len(sections)} 个媒体库", None


def _import_qb():
    from qb_manager import get_qb
    return get_qb()


def run_network(timeout: float) -> List[Dict]:
    checks = [
        ("Bangumi 季度日历", _net_bangumi),
        ("动漫花园 RSS", _net_dmhy),
        ("qBittorrent 版本", _net_qb_version),
        ("qBittorrent 种子列表", _net_qb_torrents),
        ("TMM HTTP API", _net_tmm),
        ("Server酱 通知", _net_serverchan),
        ("Plex 身份接口", _net_plex_identity),
        ("Plex 媒体库列表", _net_plex_sections),
    ]
    return [_measure("network", item, fn, timeout) for item, fn in checks]


# ============================================================
# filesystem
# ============================================================

def _probe_dir(path: str) -> Tuple[bool, str]:
    """探针文件：创建 → 写入 → 读取校验 → 删除（必须清理）"""
    p = Path(path)
    try:
        p.mkdir(parents=True, exist_ok=True)
    except Exception as e:
        return False, f"目录创建失败: {e}"
    probe = p / f".anime_tracker_probe_{uuid.uuid4().hex[:8]}"
    try:
        probe.write_text("ok", encoding="utf-8")
        if probe.read_text(encoding="utf-8") != "ok":
            return False, "探针文件内容校验失败"
        return True, None
    except Exception as e:
        return False, f"探针写入失败: {e}"
    finally:
        try:
            probe.unlink(missing_ok=True)
        except Exception:
            pass


def _fs_dir(name: str, path: str):
    ok, err = _probe_dir(path)
    if ok:
        return "ok", None, None
    return "failed", err, "检查容器挂载与目录权限"


def _fs_disk_space(timeout: float):
    min_gb = config.get_disk_config().get("min_free_space_gb", 20)
    dirs = config.get_directories()
    target = dirs.get("temp") or str(db.DB_DIR)
    try:
        usage = shutil.disk_usage(target)
        free_gb = usage.free / 1024 / 1024 / 1024
    except Exception as e:
        return "failed", f"无法读取磁盘空间: {e}", None
    if free_gb >= min_gb:
        return "ok", f"剩余 {free_gb:.1f}GB（阈值 {min_gb}GB）", None
    return "warning", f"剩余 {free_gb:.1f}GB < {min_gb}GB", "磁盘空间不足，下载可能失败"


def run_filesystem(timeout: float) -> List[Dict]:
    dirs = config.get_directories()
    items = [
        ("临时下载目录 (temp)", dirs.get("temp", "/volume1/Temp")),
        ("最终存储目录 (anime)", dirs.get("anime", "/volume1/Video/已归档/Anime")),
        ("数据目录 (data)", str(db.DB_DIR)),
        ("日志目录 (logs)", str(db.DB_DIR / "logs")),
    ]
    results = []
    for item, path in items:
        results.append(_measure("filesystem", item, lambda t, p=path: _fs_dir(p, p), timeout))
    results.append(_measure("filesystem", "磁盘剩余空间", _fs_disk_space, timeout))
    return results


# ============================================================
# database
# ============================================================

def _db_tables(timeout: float):
    conn = db.get_connection()
    try:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
        names = {r["name"] for r in rows}
    finally:
        conn.close()
    expected = {"anime_tracking", "download_history", "sub_group_fallback_log",
                "settings", "diagnostic_log"}
    missing = expected - names
    if missing:
        return "failed", f"缺少表: {sorted(missing)}", "重新执行 db.init_db()"
    return "ok", "5 张表齐全", None


def _db_constraints(timeout: float):
    conn = db.get_connection()
    try:
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='download_history'"
        ).fetchone()
    finally:
        conn.close()
    sql = (row["sql"] or "") if row else ""
    if "UNIQUE(anime_id, episode)" in sql:
        return "ok", None, None
    return "failed", "download_history 缺少 UNIQUE(anime_id, episode)", None


def _db_integrity(timeout: float):
    conn = db.get_connection()
    try:
        row = conn.execute("PRAGMA integrity_check").fetchone()
    finally:
        conn.close()
    if row and row[0] == "ok":
        return "ok", None, None
    return "failed", f"integrity_check: {row[0] if row else '未知'}", "数据库损坏，需重建或恢复备份"


def _db_consistency(timeout: float):
    conn = db.get_connection()
    try:
        orphan = conn.execute("""
            SELECT COUNT(*) c FROM download_history dh
            LEFT JOIN anime_tracking at ON dh.anime_id = at.id
            WHERE at.id IS NULL
        """).fetchone()["c"]
        bad_status = conn.execute("""
            SELECT COUNT(*) c FROM download_history
            WHERE status NOT IN ('pending','downloading','completed')
        """).fetchone()["c"]
    finally:
        conn.close()
    if orphan or bad_status:
        return "failed", f"孤儿记录 {orphan} 条, 非法状态 {bad_status} 条", "清理异常数据"
    return "ok", None, None


def _db_read_write(timeout: float):
    key = f"probe_{uuid.uuid4().hex[:8]}"
    conn = db.get_connection()
    try:
        conn.execute("BEGIN")
        conn.execute("INSERT INTO settings (key, value) VALUES (?, ?)", (key, "1"))
        conn.execute("ROLLBACK")
        row = conn.execute("SELECT 1 FROM settings WHERE key = ?", (key,)).fetchone()
    finally:
        conn.close()
    if row:
        return "failed", "事务回滚后探针记录仍存在", None
    return "ok", None, None


def run_database(timeout: float) -> List[Dict]:
    checks = [
        ("表结构", _db_tables),
        ("索引与约束", _db_constraints),
        ("完整性校验", _db_integrity),
        ("数据一致性", _db_consistency),
        ("读写可用性", _db_read_write),
    ]
    return [_measure("database", item, fn, timeout) for item, fn in checks]


# ============================================================
# api（内部 REST API 自测）
# ============================================================

def _api_get(path: str, timeout: float):
    base = os.getenv("ANIME_TRACKER_API", "http://localhost:8765").rstrip("/")
    with httpx.Client(timeout=timeout, follow_redirects=True) as c:
        r = c.get(f"{base}{path}")
    if r.status_code == 200:
        try:
            r.json()
            return "ok", None, None
        except Exception as e:
            return "failed", f"JSON 解析失败: {e}", None
    return "failed", f"HTTP {r.status_code}", "确认服务已启动（docker compose ps）"


def _api_routes(timeout: float):
    import api_server
    paths = {r.path for r in api_server.app.routes}
    expected = ["/api/download", "/api/archive/trigger", "/api/diagnostic/run",
                "/api/config", "/api/plex/libraries", "/api/tracking/{id}/backfill"]
    missing = [p for p in expected if p not in paths]
    if missing:
        return "failed", f"缺少路由: {missing}", "检查 api_server.py 是否已更新"
    return "ok", f"共 {len(paths)} 条路由", None


def run_api(timeout: float) -> List[Dict]:
    checks = [
        ("GET /api/health", lambda t: _api_get("/api/health", t)),
        ("GET /api/season/current", lambda t: _api_get("/api/season/current", t)),
        ("GET /api/tracking/list", lambda t: _api_get("/api/tracking/list", t)),
        ("GET /api/status/daily", lambda t: _api_get("/api/status/daily", t)),
        ("GET /api/status/seed", lambda t: _api_get("/api/status/seed", t)),
        ("写接口路由检查", _api_routes),
    ]
    return [_measure("api", item, fn, timeout) for item, fn in checks]


# ============================================================
# config
# ============================================================

def _cfg_env(timeout: float):
    checks = []
    if not (os.getenv("QB_PASSWORD") or os.getenv("QB_API_KEY")):
        checks.append("QB_PASSWORD / QB_API_KEY 未配置")
    if not os.getenv("TMM_API_KEY"):
        checks.append("TMM_API_KEY 未配置")
    if not os.getenv("SERVERCHAN_SENDKEY"):
        checks.append("SERVERCHAN_SENDKEY 未配置")
    if checks:
        return "warning", "；".join(checks), "缺失项对应功能降级，不阻塞启动"
    return "ok", None, None


def _cfg_yaml(timeout: float):
    try:
        cfg = config.get_config()
    except Exception as e:
        return "failed", f"配置解析失败: {e}", "检查 config/config.yaml"
    at = cfg.get("anime_tracker", {}) if isinstance(cfg, dict) else {}
    if not at:
        return "failed", "anime_tracker 配置块为空", "检查 config/config.yaml"
    return "ok", "配置解析正常", None


def _cfg_jobs(timeout: float):
    from scheduler import get_scheduler
    scheduler = get_scheduler()
    try:
        job_ids = {j.id for j in scheduler.get_jobs()}
    except Exception as e:
        return "failed", f"调度器未就绪: {e}", None
    expected = {"search_new_episodes", "daily_report", "seed_check",
                "archive_check", "download_monitor"}
    missing = expected - job_ids
    if missing:
        return "warning", f"缺少任务: {sorted(missing)}", "检查 setup_scheduler 注册"
    return "ok", f"{len(job_ids)} 个任务已注册", None


def _cfg_system(timeout: float):
    return "ok", f"v{VERSION} / Asia/Shanghai / {_now_iso()}", None


def run_config(timeout: float) -> List[Dict]:
    checks = [
        ("必需环境变量", _cfg_env),
        ("主配置解析", _cfg_yaml),
        ("定时任务注册", _cfg_jobs),
        ("系统信息", _cfg_system),
    ]
    return [_measure("config", item, fn, timeout) for item, fn in checks]


# ============================================================
# 入口
# ============================================================

CATEGORIES = {
    "network": run_network,
    "filesystem": run_filesystem,
    "database": run_database,
    "api": run_api,
    "config": run_config,
}


def run_diagnostic(category: str = "all", timeout: float = 10.0) -> Dict:
    """
    执行诊断
    Args:
        category: all / network / filesystem / database / api / config
        timeout: 单项请求超时（秒）
    """
    results: List[Dict] = []
    if category == "all":
        for fn in CATEGORIES.values():
            results.extend(fn(timeout))
    elif category in CATEGORIES:
        results.extend(CATEGORIES[category](timeout))
    else:
        raise ValueError(f"未知类别: {category}")

    counts = {"ok": 0, "failed": 0, "warning": 0, "skipped": 0}
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1

    report = {
        "summary": {
            "passed": counts["ok"],
            "failed": counts["failed"],
            "warning": counts["warning"],
            "skipped": counts["skipped"],
        },
        "items": results,
        "created_at": _now_iso(),
    }
    try:
        db.save_diagnostic_result(report)
    except Exception as e:
        logger.error(f"保存诊断结果失败: {e}")
    return report


def get_last_diagnostic():
    """最近一次诊断结果"""
    return db.get_last_diagnostic()
