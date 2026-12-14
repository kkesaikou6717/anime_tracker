"""
TMM (TinyMediaManager) HTTP API 触发模块
- 触发 TMM 刮削（update → scrape → rename）
- 仅走 HTTP API，不 SSH/docker exec

TMM HTTP API 文档: https://www.tinymediamanager.org/docs/http-api
"""

import logging
from pathlib import Path
from typing import Optional, Dict

import httpx

import config

logger = logging.getLogger(__name__)


class TMMTrigger:
    """TMM HTTP API 客户端"""

    def __init__(self):
        cfg = config.get_tmm_config()
        self.api_url = cfg.get("api_url", "http://localhost:7878").rstrip("/")
        self.api_key = cfg.get("api_key", "")

        if not self.api_key:
            logger.warning("TMM API Key 未配置！请设置 TMM_API_KEY 环境变量")

        self.headers = {
            "api-key": self.api_key,
        }
        self.client = httpx.Client(
            base_url=self.api_url,
            headers=self.headers,
            timeout=60.0,
        )

    def close(self):
        self.client.close()

    def trigger_full_scrape(self, archive_dir: str) -> Dict:
        """Submit one scoped batch. Acceptance is not completion."""
        try:
            root = Path(config.get_directories()["anime"]).resolve()
            relative = Path(archive_dir).resolve().relative_to(root)
            if len(relative.parts) != 1:
                raise ValueError("Expected one show directory under the archive root")
            media_root = Path(config.get_tmm_config().get("anime_root") or root)
            if not media_root.is_absolute():
                raise ValueError("TMM anime_root must be absolute")
            target = str(media_root / relative)
            commands = [
                {"action": "update", "scope": {"name": "path", "args": [target]}},
                {"action": "scrape", "scope": {"name": "new"}},
                {"action": "rename", "scope": {"name": "new"}},
            ]
            response = self.client.post("/api/tvshow", json=commands)
            response.raise_for_status()
            if response.json().get("message") != "commands prepared":
                raise ValueError("Unexpected TMM acknowledgement")
            return {"success": True, "submitted": True, "error": None}
        except (httpx.HTTPError, ValueError, KeyError, AttributeError) as exc:
            logger.error("TMM submission failed: %s", exc)
            return {"success": False, "submitted": False, "error": str(exc)}

    def check_health(self) -> bool:
        """An empty batch checks authentication without queuing media actions."""
        try:
            response = self.client.post("/api/tvshow", json=[], timeout=5.0)
            return response.status_code == 200 and response.json().get("message") == "commands prepared"
        except (httpx.HTTPError, ValueError, AttributeError):
            return False


# 全局单例
_tmm: Optional[TMMTrigger] = None


def get_tmm() -> TMMTrigger:
    global _tmm
    if _tmm is None:
        _tmm = TMMTrigger()
    return _tmm
