import logging
import re
from typing import Any

import feedparser
import requests

logger = logging.getLogger(__name__)

# iTunes APIのHTTPリクエストタイムアウト（秒）
ITUNES_API_TIMEOUT_SEC = 30


# @brief: Apple PodcastのURLからiTunes IDを抽出する
# @param: apple_url   Apple PodcastのURL
# @return: podcast_id   iTunes ID（文字列）
def extract_podcast_id(apple_url: str) -> str:
    match = re.search(r'/id(\d+)', apple_url)
    if not match:
        raise ValueError(f"Apple PodcastのURLからIDを抽出できませんでした: {apple_url}")
    return match.group(1)


# @brief: iTunes APIを使用してRSSフィードURLと番組名を取得する
# @param: podcast_id   iTunes ID
# @return: feed_url    RSSフィードのURL
#          show_name   番組名
def get_feed_info(podcast_id: str) -> tuple[str, str]:
    url = f"https://itunes.apple.com/lookup?id={podcast_id}&entity=podcast"
    response = requests.get(url, timeout=ITUNES_API_TIMEOUT_SEC)
    response.raise_for_status()
    data = response.json()

    if not data.get('results'):
        raise ValueError(f"iTunes APIでPodcastが見つかりませんでした。ID: {podcast_id}")

    result = data['results'][0]
    feed_url = result.get('feedUrl')
    show_name = result.get('collectionName', 'Unknown Show')

    if not feed_url:
        raise ValueError(f"RSSフィードURLが取得できませんでした。ID: {podcast_id}")

    return feed_url, show_name


# @brief: feedparserのエントリーから音声ファイルのURLを取得する
# @param: entry   feedparserのエントリーオブジェクト
# @return: url   音声ファイルのURL（見つからない場合はNone）
def _extract_audio_url(entry: Any) -> str | None:
    for enclosure in entry.get('enclosures', []):
        if enclosure.get('type', '').startswith('audio/'):
            return enclosure.get('href') or enclosure.get('url')

    for link in entry.get('links', []):
        if link.get('type', '').startswith('audio/'):
            return link.get('href')

    return None


# @brief: RSSフィードからエピソード一覧を取得する
# @param: feed_url   RSSフィードのURL
# @return: episodes   エピソード情報のリスト（辞書形式）
def parse_episodes(feed_url: str) -> list[dict[str, Any]]:
    feed = feedparser.parse(feed_url)

    if feed.bozo and not feed.entries:
        raise ValueError(f"RSSフィードの解析に失敗しました: {feed_url}")

    episodes = []
    for entry in feed.entries:
        audio_url = _extract_audio_url(entry)
        if not audio_url:
            logger.warning(f"音声URLが見つかりませんでした: {entry.get('title', 'Unknown')}")
            continue

        episodes.append({
            'guid': entry.get('id') or entry.get('guid') or audio_url,
            'title': entry.get('title', 'Unknown'),
            'audio_url': audio_url,
            'published': entry.get('published', ''),
            'published_parsed': entry.get('published_parsed'),
        })

    return episodes


# @brief: Apple PodcastのURLからエピソード一覧と番組情報を取得する
# @param: apple_url   Apple PodcastのURL
# @return: episodes    エピソード情報のリスト
#          show_name   番組名
#          podcast_id  iTunes ID
def get_podcast_info(apple_url: str) -> tuple[list[dict[str, Any]], str, str]:
    podcast_id = extract_podcast_id(apple_url)
    feed_url, show_name = get_feed_info(podcast_id)
    logger.info(f"番組情報取得完了: {show_name} (ID: {podcast_id})")
    episodes = parse_episodes(feed_url)
    logger.info(f"エピソード数: {len(episodes)}")
    return episodes, show_name, podcast_id
