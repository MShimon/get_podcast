import logging
import os
import re
import time
from typing import Any

from mutagen import File as MutagenFile

logger = logging.getLogger(__name__)

# ファイル名として許容する最大バイト数（UTF-8）
FILENAME_MAX_BYTES = 200


# @brief: ファイル名として使用できない文字を除去または置換する
# @param: name   サニタイズ対象の文字列
# @return: result   サニタイズ済みの文字列
def sanitize_filename(name: str) -> str:
    name = re.sub(r'[/\\:*?"<>|]', '_', name)
    name = name.strip(' .')
    # UTF-8バイト数でFILENAME_MAX_BYTESを超える場合は切り詰める
    encoded = name.encode('utf-8')
    if len(encoded) > FILENAME_MAX_BYTES:
        truncated = encoded[:FILENAME_MAX_BYTES]
        name = truncated.decode('utf-8', errors='ignore')
    return name or 'unknown'


# @brief: 音声ファイルのメタデータを全て削除する
# @param: file_path   メタデータを削除するローカルファイルのパス
def strip_metadata(file_path: str) -> None:
    audio = MutagenFile(file_path)
    if audio is not None and audio.tags is not None:
        audio.delete()
        logger.info(f"メタデータ削除: {os.path.basename(file_path)}")
    else:
        logger.debug(f"メタデータなし（スキップ）: {os.path.basename(file_path)}")


# @brief: エピソード情報からファイル名を生成する
# @param: episode   エピソード情報の辞書（title, audio_url, published_parsed を含む）
# @return: filename   生成されたファイル名（YYYYMMDD_タイトル.拡張子 形式）
def generate_filename(episode: dict[str, Any]) -> str:
    title = episode.get('title', 'Unknown')
    sanitized_title = sanitize_filename(title)

    audio_url = episode.get('audio_url', '')
    url_path = audio_url.split('?')[0]
    ext = os.path.splitext(url_path)[1]
    if not ext:
        ext = '.mp3'

    pub_parsed = episode.get('published_parsed')
    if pub_parsed:
        date_str = time.strftime('%Y%m%d', pub_parsed)
    else:
        date_str = time.strftime('%Y%m%d')

    return f"{date_str}_{sanitized_title}{ext}"
