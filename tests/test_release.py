import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from bangumi import BangumiAPI


class CalendarTest(unittest.TestCase):
    def test_missing_images_preserve_calendar(self):
        calendar = [{"items": [
            {"id": 1, "images": None}, {"id": 2},
            {"id": 3, "images": {"large": "cover"}}, {"id": 1},
        ]}]
        with patch("config.get_bangumi_config", return_value={}):
            client = BangumiAPI()
        self.addCleanup(client.close)
        with patch.object(client, "_get", return_value=calendar):
            items = client.get_season_anime("2026-10")
        self.assertEqual([item["image"] for item in items], ["", "", "cover"])
