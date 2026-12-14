import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import scheduler
from tmm_trigger import TMMTrigger


class TMMTest(unittest.TestCase):
    def test_scoped_batch(self):
        cfg = {"anime_root": "/media/Anime", "api_key": "test"}
        with patch("config.get_tmm_config", return_value=cfg), patch(
            "config.get_directories", return_value={"anime": "/archive"}
        ):
            tmm = TMMTrigger()
            self.addCleanup(tmm.close)
            with patch.object(tmm.client, "post") as post:
                post.return_value = httpx.Response(500)
                self.assertFalse(tmm.check_health())
                post.assert_called_once_with("/api/tvshow", json=[], timeout=5.0)
                post.return_value = httpx.Response(
                    200, json={"message": "commands prepared"},
                    request=httpx.Request("POST", "http://localhost/api/tvshow"),
                )
                self.assertTrue(tmm.check_health())
                self.assertFalse(tmm.trigger_full_scrape("/archive")["success"])
                self.assertTrue(tmm.trigger_full_scrape("/archive/Show")["submitted"])
                self.assertEqual(post.call_args.kwargs["json"], [
                    {"action": "update", "scope": {"name": "path", "args": ["/media/Anime/Show"]}},
                    {"action": "scrape", "scope": {"name": "new"}},
                    {"action": "rename", "scope": {"name": "new"}},
                ])

    def test_copy_then_confirm(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "ep.mkv"
            src.write_bytes(b"test fixture")
            root = Path(tmp) / "archive"
            folder = Path(scheduler._copy_to_anime(str(src), "Show", str(root)))
            self.assertEqual((folder / src.name).read_bytes(), src.read_bytes())
            record = dict(id=1, title_cn="Show", episode=2, file_path=str(src))
            notifier = Mock()
            with patch("db.get_pending_scrape", return_value=[record]), patch("db.update_download_status") as update:
                for ep in [1, 2]:
                    (folder / "ep.nfo").write_text(
                        f"<episodedetails><episode>{ep}</episode><title>Test</title></episodedetails>"
                    )
                    scheduler._confirm_scrapes(root, notifier)
                    self.assertEqual(update.call_count, ep - 1)
                update.assert_called_once_with(download_id=1, scraped=True)
                notifier.notify_scrape_complete.assert_called_once()
