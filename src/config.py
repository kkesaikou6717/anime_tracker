"""
配置加载模块
- 加载 config.yaml
- 读取环境变量覆盖敏感信息
- 提供统一配置访问接口
"""

import os
import yaml
import logging
from pathlib import Path
from typing import Any, Dict

logger = logging.getLogger(__name__)

# 配置缓存
_config: Dict[str, Any] = {}


def load_config(config_path: str = "config/config.yaml") -> Dict[str, Any]:
    """加载配置文件 + 环境变量覆盖"""
    global _config

    path = Path(config_path)
    if not path.exists():
        # 尝试从 /app 路径加载（Docker 环境）
        path = Path("/app") / config_path

    if not path.exists():
        raise FileNotFoundError(f"Config file not found: {config_path}")

    with open(path, "r", encoding="utf-8") as f:
        _config = yaml.safe_load(f)

    # 环境变量注入敏感信息
    _apply_env_overrides()

    logger.info("配置加载完成")
    return _config


def _apply_env_overrides():
    """将环境变量覆盖到配置中"""
    at = _config.get("anime_tracker", {})

    # qBittorrent 密码
    qb_password = os.getenv("QB_PASSWORD")
    if qb_password and "qbittorrent" in at and at["qbittorrent"]:
        at["qbittorrent"]["password"] = qb_password

    # qBittorrent API Key（qB 5.x，Bearer 认证）
    qb_api_key = os.getenv("QB_API_KEY")
    if qb_api_key and "qbittorrent" in at and at["qbittorrent"]:
        at["qbittorrent"]["api_key"] = qb_api_key

    # TMM API Key
    tmm_key = os.getenv("TMM_API_KEY")
    if tmm_key and "tmm" in at and at["tmm"]:
        at["tmm"]["api_key"] = tmm_key

    # Server酱 SendKey
    sc_sendkey = os.getenv("SERVERCHAN_SENDKEY")
    if sc_sendkey and "notification" in at and at["notification"]:
        ns = at["notification"]
        if "server_chan" not in ns or ns["server_chan"] is None:
            ns["server_chan"] = {}
        ns["server_chan"]["sendkey"] = sc_sendkey

    # Plex（规划模块）
    plex_url = os.getenv("PLEX_URL")
    plex_token = os.getenv("PLEX_TOKEN")
    plex_library = os.getenv("PLEX_LIBRARY_NAME")
    if plex_url or plex_token or plex_library:
        if "plex" not in at or at["plex"] is None:
            at["plex"] = {}
        if plex_url:
            at["plex"]["url"] = plex_url
        if plex_token:
            at["plex"]["token"] = plex_token
        if plex_library:
            at["plex"]["library_name"] = plex_library

    # Bangumi API Key / 地址
    bgm_key = os.getenv("BANGUMI_API_KEY")
    bgm_base = os.getenv("BANGUMI_API")
    if (bgm_key or bgm_base) and "bangumi" in at and at["bangumi"]:
        if bgm_key:
            at["bangumi"]["api_key"] = bgm_key
        if bgm_base:
            at["bangumi"]["api_base"] = bgm_base


def get_config() -> Dict[str, Any]:
    """获取当前配置（确保已加载）"""
    if not _config:
        load_config()
    return _config


def get_tracker_config() -> Dict[str, Any]:
    """获取 anime_tracker 子配置"""
    return get_config().get("anime_tracker", {})


def get_resolution() -> str:
    """分辨率偏好（Web 设置可覆盖 yaml）"""
    base = get_tracker_config().get("resolution", "1080p")
    try:
        import db
        val = db.get_setting("resolution")
        if val:
            return val
    except Exception:
        pass
    return base


def get_sub_groups() -> list:
    base = get_tracker_config().get("sub_group_priority", [])
    try:
        import db, json
        val = db.get_setting("sub_group_priority")
        if val:
            parsed = json.loads(val)
            if isinstance(parsed, list):
                return parsed
    except Exception:
        pass
    return base


def get_qb_config() -> Dict[str, Any]:
    return get_tracker_config().get("qbittorrent", {})


def get_tmm_config() -> Dict[str, Any]:
    return get_tracker_config().get("tmm", {})


def get_directories() -> Dict[str, str]:
    raw = get_tracker_config().get("directories", {})
    # 环境变量覆盖（Docker 部署时方便修改）
    env_temp = os.getenv("DOWNLOAD_TEMP_PATH")
    env_anime = os.getenv("ANIME_ARCHIVE_PATH")
    if env_temp:
        raw["temp"] = env_temp
    if env_anime:
        raw["anime"] = env_anime
    # Web 设置（DB）覆盖 yaml / 环境变量
    try:
        import db
        db_temp = db.get_setting("download.temp")
        db_anime = db.get_setting("download.anime")
        if db_temp:
            raw["temp"] = db_temp
        if db_anime:
            raw["anime"] = db_anime
    except Exception:
        pass
    return raw


def get_temp_dir() -> str:
    """获取临时下载目录"""
    return get_directories().get("temp", "/volume1/Temp")


def get_anime_dir() -> str:
    """获取最终存储目录"""
    return get_directories().get("anime", "/volume1/Video/已归档/Anime")


def get_seeding_config() -> Dict[str, Any]:
    raw = get_tracker_config().get("seeding", {})
    # 环境变量覆盖
    env_hours = os.getenv("SEEDING_MIN_HOURS")
    if env_hours:
        raw["min_seeding_time_hours"] = int(env_hours)
    env_ratio = os.getenv("SEEDING_MIN_RATIO")
    if env_ratio:
        raw["min_ratio"] = float(env_ratio)
    try:
        import db
        db_ratio = db.get_setting("seeding.min_ratio")
        db_hours = db.get_setting("seeding.min_hours")
        if db_ratio:
            raw["min_ratio"] = float(db_ratio)
        if db_hours:
            raw["min_seeding_time_hours"] = float(db_hours)
    except Exception:
        pass
    return raw


def get_schedule_config() -> Dict[str, Any]:
    return get_tracker_config().get("schedule", {})


def get_bangumi_config() -> Dict[str, Any]:
    return get_tracker_config().get("bangumi", {})


def get_plex_config() -> Dict[str, Any]:
    """Plex 连接配置（yaml / 环境变量 + Web 设置覆盖）"""
    raw = dict(get_tracker_config().get("plex", {}) or {})
    try:
        import db
        url = db.get_setting("plex.url")
        token = db.get_setting("plex.token")
        library = db.get_setting("plex.library_name")
        if url:
            raw["url"] = url
        if token:
            raw["token"] = token
        if library:
            raw["library_name"] = library
    except Exception:
        pass
    return raw


def get_rss_config() -> Dict[str, Any]:
    """RSS 配置（默认模板 + Web 设置覆盖）"""
    raw = dict(get_tracker_config().get("rss", {}) or {})
    raw.setdefault("default_template",
                   "https://dmhy.org/topics/rss/rss.xml?keyword={keyword}&sort_id=2&team_id={team_id}&order=date-desc")
    try:
        import db
        template = db.get_setting("rss.default_template")
        if template:
            raw["default_template"] = template
    except Exception:
        pass
    return raw


def get_disk_config() -> Dict[str, Any]:
    """磁盘空间检测配置"""
    raw = dict(get_tracker_config().get("disk", {}) or {})
    raw.setdefault("min_free_space_gb", 20)
    try:
        import db
        val = db.get_setting("disk.min_free_space_gb")
        if val:
            raw["min_free_space_gb"] = float(val)
    except Exception:
        pass
    return raw


def get_notification_config() -> Dict[str, Any]:
    return get_tracker_config().get("notification", {})


def get_sendkey() -> str:
    cfg = get_notification_config()
    return cfg.get("server_chan", {}).get("sendkey", "")
