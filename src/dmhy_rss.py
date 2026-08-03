"""
DMHY RSS 拉取与解析模块（规划落地）
- 按关键词构建 RSS 链接并拉取（sort_id=2 动画分区）
- 解析条目：标题 / 详情页 / 种子 / 大小 / 时间 / 字幕组
- 按 标题 + 集数 + 分辨率 + 字幕组 匹配（RSS 为主，网页搜索兜底）

示例 RSS：
  https://dmhy.org/topics/rss/rss.xml?keyword={keyword}&sort_id=2&team_id=0&order=date-desc
"""

import logging
import re
from typing import Dict, List, Optional
from urllib.parse import quote

import httpx
from lxml import etree

import config
from dmhy_search import get_dmhy

logger = logging.getLogger(__name__)

DMHY_BASE = "https://share.dmhy.org"


class DMHYRSS:
    """动漫花园 RSS 客户端"""

    def __init__(self):
        self.template = config.get_rss_config().get("default_template", "")
        self.client = httpx.Client(
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                              "AppleWebKit/537.36 (KHTML, like Gecko) "
                              "Chrome/120.0.0.0 Safari/537.36",
                "Accept": "application/rss+xml, application/xml, text/xml;q=0.9, */*;q=0.8",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            },
            timeout=30.0,
            follow_redirects=True,
        )

    def close(self):
        self.client.close()

    def build_url(self, keyword: str = "", team_id: int = 0, sort_id: int = 2) -> str:
        """根据默认模板构建 RSS 链接"""
        if self.template:
            url = self.template.replace("{keyword}", quote(keyword or ""))
            url = url.replace("{team_id}", str(team_id))
            url = url.replace("{sort_id}", str(sort_id))
            return url
        params = {
            "keyword": keyword or "",
            "sort_id": sort_id,
            "team_id": team_id,
            "order": "date-desc",
        }
        query = "&".join(f"{k}={quote(str(v))}" for k, v in params.items())
        return f"{DMHY_BASE}/topics/rss/rss.xml?{query}"

    def fetch(self, keyword: str = "", team_id: int = 0, sort_id: int = 2) -> List[Dict]:
        """拉取并解析 RSS，返回条目列表"""
        url = self.build_url(keyword, team_id, sort_id)
        try:
            resp = self.client.get(url)
            resp.raise_for_status()
            return self.parse(resp.content)
        except Exception as e:
            logger.warning(f"RSS 拉取失败 {url}: {e}")
            return []

    def parse(self, body: bytes) -> List[Dict]:
        """解析 RSS XML → 条目 dict 列表"""
        try:
            root = etree.fromstring(body)
        except Exception as e:
            logger.error(f"RSS XML 解析失败: {e}")
            return []

        items = []
        for item in root.xpath("//item"):
            def text(tag: str) -> str:
                nodes = item.xpath(f"{tag}/text()")
                return nodes[0].strip() if nodes else ""

            title = text("title")
            if not title:
                continue
            link = text("link") or ""
            guid = text("guid") or ""
            pub_date = text("pubDate")
            creator = text("creator") or text("author")
            description = text("description")

            size = ""
            m = re.search(r"大小[：:]\s*([0-9.]+ ?[GMK]B)", description)
            if m:
                size = m.group(1)

            enclosure = ""
            enc = item.find("enclosure")
            if enc is not None:
                enclosure = enc.get("url", "")

            # 字幕组：title 开头 [XXX]
            sub_group = ""
            m = re.match(r"\[([^\]]+)\]", title)
            if m:
                sub_group = m.group(1)

            items.append({
                "title": title,
                "detail_url": link or guid,
                "torrent_url": enclosure,
                "size": size,
                "date": pub_date,
                "sub_group": sub_group or creator,
            })
        logger.debug(f"RSS 解析到 {len(items)} 条")
        return items

    def search_anime_episode(self, title_cn: str, episode: int,
                             preferred_sub_group: str = None,
                             resolution: str = "1080p",
                             team_id: int = 0) -> Optional[Dict]:
        """
        RSS 搜索特定番剧特定集数
        匹配：标题含集数 + 分辨率；字幕组优先（无则降级取第一条）
        返回与 dmhy_search 兼容的条目结构（含 magnet，通过详情页获取）
        """
        items = self.fetch(keyword=title_cn, team_id=team_id)
        if not items:
            return None

        ep_str = f"{episode:02d}"
        candidates = []
        for it in items:
            title = it.get("title", "")
            if ep_str in title or f"第{ep_str}话" in title:
                if resolution.lower() in title.lower():
                    candidates.append(it)

        if not candidates:
            # 分辨率不匹配时放宽（RSS 标题可能不含分辨率）
            candidates = [it for it in items if ep_str in it.get("title", "")]
        if not candidates:
            return None

        # 字幕组优先级排序
        def score(it):
            grp = it.get("sub_group", "")
            if preferred_sub_group and preferred_sub_group in grp:
                return 0
            if preferred_sub_group and preferred_sub_group in it.get("title", ""):
                return 1
            return 2
        candidates.sort(key=score)
        best = candidates[0]

        # 详情页获取磁力链接
        detail_url = best.get("detail_url", "")
        if detail_url:
            try:
                detail = get_dmhy().get_torrent_detail(detail_url)
                if detail:
                    best.update({k: v for k, v in detail.items() if v})
            except Exception as e:
                logger.warning(f"获取磁力失败 {detail_url}: {e}")

        best["matched_group"] = best.get("sub_group") or "未知"
        logger.info(f"RSS 匹配到: [{best.get('matched_group')}] {best.get('title')}")
        return best


# 全局单例
_rss: Optional[DMHYRSS] = None


def get_rss() -> DMHYRSS:
    global _rss
    if _rss is None:
        _rss = DMHYRSS()
    return _rss
