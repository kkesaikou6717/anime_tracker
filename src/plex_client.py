"""
Plex Media Server 客户端模块
- 身份 / 媒体库列表 / 条目枚举 / 刷新
- 每日媒体库同步：拉取剧集 → 与 DB 比对 → 生成缺集清单（须用户确认后才补档）

配置：PLEX_URL / PLEX_TOKEN / PLEX_LIBRARY_NAME（环境变量或 Web 设置），
未配置 Token 时模块整体禁用（返回空结果，不阻塞主流程）。
"""

import logging
import re
from typing import Dict, List, Optional

import httpx

import config, db

logger = logging.getLogger(__name__)

DEFAULT_LIBRARY_NAME = "Anime"


def _normalize_title(title: str) -> str:
    """标题归一化：小写 + 去除非字母数字（保留中日韩字符）"""
    if not title:
        return ""
    t = title.lower().strip()
    t = re.sub(r"\[[^\]]*\]", "", t)      # 去掉 [字幕组] / [1080p] 等方括号
    t = re.sub(r"[\W_]+", "", t)           # 去掉标点 / 空格
    return t


class PlexClient:
    """Plex Media Server API 客户端"""

    def __init__(self):
        cfg = config.get_plex_config()
        self.url = (cfg.get("url") or "").rstrip("/")
        self.token = cfg.get("token") or ""
        self.library_name = cfg.get("library_name") or DEFAULT_LIBRARY_NAME
        self.enabled = bool(self.url and self.token)
        if not self.enabled:
            logger.warning("Plex 未配置（PLEX_URL / PLEX_TOKEN），Plex 相关功能禁用")

        self.headers = {
            "Accept": "application/json",
            "X-Plex-Client-Identifier": "anime-tracker-0.3.1",
            "X-Plex-Product": "Anime Tracker",
        }
        if self.token:
            self.headers["X-Plex-Token"] = self.token
        self.client = httpx.Client(base_url=self.url, headers=self.headers, timeout=15.0)

    def close(self):
        self.client.close()

    def _get(self, path: str, params: dict = None) -> Optional[Dict]:
        if not self.enabled:
            return None
        try:
            resp = self.client.get(path, params=params)
            resp.raise_for_status()
            return resp.json()
        except Exception as e:
            logger.error(f"Plex GET {path} 失败: {e}")
            return None

    def get_identity(self) -> Optional[Dict]:
        """PMS 身份信息（无需 Token）"""
        if not self.url:
            return None
        try:
            resp = self.client.get("/identity")
            resp.raise_for_status()
            return resp.json().get("MediaContainer", {})
        except Exception as e:
            logger.error(f"Plex identity 失败: {e}")
            return None

    def get_libraries(self) -> List[Dict]:
        """媒体库列表 [{key, title, type}]"""
        data = self._get("/library/sections")
        if not data:
            return []
        return [
            {"key": d.get("key"), "title": d.get("title"), "type": d.get("type")}
            for d in (data.get("MediaContainer", {}).get("Directory") or [])
        ]

    def get_library_items(self, section_id, type_filter: str = None) -> List[Dict]:
        """库内条目（type_filter: show / season / episode 等）"""
        params = {}
        if type_filter:
            params["type"] = {
                "movie": "1", "show": "2", "season": "3",
                "episode": "4", "artist": "8", "album": "9",
            }.get(type_filter, type_filter)
        data = self._get(f"/library/sections/{section_id}/all", params=params)
        if not data:
            return []
        return data.get("MediaContainer", {}).get("Metadata") or []

    def get_show_children(self, rating_key) -> List[Dict]:
        """剧集子项（季 / 集）"""
        data = self._get(f"/library/metadata/{rating_key}/children")
        if not data:
            return []
        return data.get("MediaContainer", {}).get("Metadata") or []

    def refresh(self, section_id) -> bool:
        """触发媒体库刷新（有副作用，需用户确认后调用）"""
        if not self.enabled:
            return False
        try:
            resp = self.client.post(f"/library/sections/{section_id}/refresh")
            return resp.status_code == 200
        except Exception as e:
            logger.error(f"Plex 刷新失败: {e}")
            return False

    def check_health(self) -> bool:
        return bool(self.get_identity())

    def _find_library_section(self) -> Optional[Dict]:
        """按 library_name 找媒体库（找不到则取第一个 show 类型库）"""
        libraries = self.get_libraries()
        if not libraries:
            return None
        target = self.library_name.lower()
        for lib in libraries:
            if target and target in (lib.get("title") or "").lower():
                return lib
        for lib in libraries:
            if lib.get("type") == "show":
                return lib
        return libraries[0]

    def _match_show(self, shows: List[Dict], anime: Dict) -> Optional[Dict]:
        """按 plex_key 或标题匹配 Plex 剧集"""
        plex_key = anime.get("plex_key")
        if plex_key:
            for s in shows:
                if str(s.get("ratingKey")) == str(plex_key):
                    return s
        n_cn = _normalize_title(anime.get("title_cn") or "")
        n_jp = _normalize_title(anime.get("title_jp") or "")
        for s in shows:
            n_title = _normalize_title(s.get("title") or "")
            if (n_cn and (n_cn in n_title or n_title in n_cn)) or \
               (n_jp and (n_jp in n_title or n_title in n_jp)):
                return s
        return None

    def sync_library(self) -> Dict:
        """
        每日同步：拉取媒体库剧集 → 与 DB 比对 → 生成缺集清单
        缺集清单仅用于展示 / 用户确认，不自动触发补档。
        """
        if not self.enabled:
            return {"ok": False, "error": "Plex 未配置（PLEX_URL / PLEX_TOKEN）"}

        section = self._find_library_section()
        if not section:
            return {"ok": False, "error": "未找到媒体库，请检查 PLEX_LIBRARY_NAME"}

        shows = self.get_library_items(section["key"], type_filter="show")
        tracking = db.get_tracking_list(status="ongoing")

        matched, unmatched, missing = [], [], []
        total_plex_episodes = 0

        for anime in tracking:
            show = self._match_show(shows, anime)
            if not show:
                unmatched.append({
                    "anime_id": anime["id"], "title_cn": anime.get("title_cn"),
                })
                continue

            # 记录 plex_key 供后续匹配
            if anime.get("plex_key") != str(show.get("ratingKey")):
                db.update_tracking_backfill(anime["id"], plex_key=str(show.get("ratingKey")))

            leaf_count = int(show.get("leafCount") or show.get("childCount") or 0)
            total_plex_episodes += leaf_count
            downloaded = set(db.get_downloaded_episodes(anime["id"]))
            if leaf_count > 0:
                eps_missing = [
                    e for e in range(1, leaf_count + 1) if e not in downloaded
                ]
            else:
                eps_missing = []

            matched.append({
                "anime_id": anime["id"],
                "title_cn": anime.get("title_cn"),
                "plex_key": str(show.get("ratingKey")),
                "plex_episodes": leaf_count,
                "downloaded": len(downloaded),
            })
            for ep in eps_missing:
                missing.append({
                    "anime_id": anime["id"],
                    "title_cn": anime.get("title_cn"),
                    "episode": ep,
                })

        result = {
            "ok": True,
            "library": {"key": section["key"], "title": section.get("title")},
            "shows": len(shows),
            "tracking_matched": len(matched),
            "unmatched": unmatched,
            "missing_count": len(missing),
            "missing": missing[:200],       # 缺集清单（最多 200 条展示）
            "plex_episodes": total_plex_episodes,
            "synced_at": db.now_iso(),
        }
        # 供 /api/plex/sync 与定时任务查询
        db.save_web_settings({"plex_sync_last": result})
        logger.info(
            f"Plex 同步完成: 库内 {len(shows)} 部, 匹配 {len(matched)} 部, "
            f"缺集 {len(missing)} 条, 未匹配 {len(unmatched)} 部"
        )
        return result


# 全局单例
_plex: Optional[PlexClient] = None


def get_plex() -> PlexClient:
    global _plex
    if _plex is None:
        _plex = PlexClient()
    return _plex
