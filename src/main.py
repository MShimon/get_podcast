import datetime
import logging
import os
import sys
import tempfile
import time
from typing import Any

import requests
import schedule

from . import ftp_client as ftp_module
from . import rss_parser
from . import utils

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# 環境変数が未設定の場合のデフォルト値
DEFAULT_DOWNLOAD_INTERVAL_SEC = 3
DEFAULT_FTP_BASE_DIR = '/podcast'
DEFAULT_PODCAST_URLS_FILE = '/app/config/podcasts.txt'
DEFAULT_CHECK_TIME = '09:00'

# 音声ファイルダウンロード時のHTTPタイムアウト（秒）
DOWNLOAD_TIMEOUT_SEC = 120
# 音声ファイルダウンロード時のチャンクサイズ（バイト）
DOWNLOAD_CHUNK_SIZE = 8192
# 差分モードのスケジューラーがpendingジョブを確認する間隔（秒）
SCHEDULER_POLL_INTERVAL_SEC = 60


# @brief: 環境変数からFTPClientインスタンスを生成する
# @return: client   設定済みのFTPClientインスタンス
def _create_ftp_client() -> ftp_module.FTPClient:
    return ftp_module.FTPClient(
        host=os.environ['FTP_HOST'],
        user=os.environ['FTP_USER'],
        password=os.environ['FTP_PASSWORD'],
        port=int(os.environ.get('FTP_PORT', ftp_module.FTP_DEFAULT_PORT)),
        base_dir=os.environ.get('FTP_BASE_DIR', DEFAULT_FTP_BASE_DIR),
    )


# @brief: 音声ファイルをHTTPでダウンロードして一時ファイルに保存する
# @param: audio_url   ダウンロードする音声ファイルのURL
#         filename    保存するファイル名
# @return: local_path   ダウンロードしたファイルのローカルパス
def _download_audio(audio_url: str, filename: str) -> str:
    local_path = os.path.join(tempfile.gettempdir(), filename)
    response = requests.get(audio_url, stream=True, timeout=DOWNLOAD_TIMEOUT_SEC)
    response.raise_for_status()
    with open(local_path, 'wb') as f:
        for chunk in response.iter_content(chunk_size=DOWNLOAD_CHUNK_SIZE):
            f.write(chunk)
    logger.info(f"ダウンロード完了: {filename}")
    return local_path


# @brief: エピソードをダウンロード・アップロードしローカルファイルを削除する
# @param: episode    エピソード情報の辞書
#         show_dir   FTP上の番組ディレクトリパス
#         ftp        FTPClientインスタンス
# @return: filename   アップロードしたファイル名（失敗時はNone）
def _process_episode(
    episode: dict[str, Any],
    show_dir: str,
    ftp: ftp_module.FTPClient,
) -> str | None:
    filename = utils.generate_filename(episode)
    remote_path = f"{show_dir}/{filename}"
    local_path = None
    try:
        local_path = _download_audio(episode['audio_url'], filename)
        utils.strip_metadata(local_path)
        ftp.upload_file(local_path, remote_path)
        return filename
    except Exception as e:
        # 1エピソードの処理失敗で全体を止めないよう、意図的に広く捕捉する
        logger.error(f"エピソード処理失敗 [{episode['title']}]: {e}")
        return None
    finally:
        if local_path and os.path.exists(local_path):
            os.remove(local_path)


# @brief: 初期マニフェストを生成する
# @param: show_name   番組名
#         podcast_id  iTunes ID
# @return: manifest   初期状態のマニフェスト辞書
def _create_manifest(show_name: str, podcast_id: str) -> dict[str, Any]:
    return {
        'show_id': podcast_id,
        'show_name': show_name,
        'last_checked': None,
        'downloaded_episodes': [],
    }


# @brief: マニフェストにダウンロード済みエピソードの情報を追記する
# @param: manifest   マニフェストの辞書
#         episode    エピソード情報の辞書
#         filename   アップロードしたファイル名
def _add_to_manifest(manifest: dict[str, Any], episode: dict[str, Any], filename: str) -> None:
    manifest['downloaded_episodes'].append({
        'guid': episode['guid'],
        'title': episode['title'],
        'filename': filename,
        'downloaded_at': datetime.datetime.now().isoformat(),
    })


# @brief: 指定したPodcast URLの全エピソードを順次取得してFTPにアップロードする
# @param: apple_url         Apple PodcastのURL
#         download_interval ダウンロード間隔（秒）
def _run_manual_for_url(apple_url: str, download_interval: int) -> None:
    logger.info(f"全件取得開始: {apple_url}")
    episodes, show_name, podcast_id = rss_parser.get_podcast_info(apple_url)
    total = len(episodes)
    logger.info(f"取得対象: {show_name} ({total}件)")

    ftp = _create_ftp_client()
    ftp.connect()
    try:
        show_dir = ftp.get_show_dir(show_name)
        manifest = ftp.read_manifest(show_dir) or _create_manifest(show_name, podcast_id)

        for i, episode in enumerate(episodes):
            if i > 0:
                time.sleep(download_interval)
            logger.info(f"[{i + 1}/{total}] {episode['title']}")
            filename = _process_episode(episode, show_dir, ftp)
            if filename:
                _add_to_manifest(manifest, episode, filename)
                manifest['last_checked'] = datetime.datetime.now().isoformat()
                ftp.write_manifest(show_dir, manifest)
    finally:
        ftp.disconnect()

    logger.info(f"全件取得完了: {show_name} ({total}件)")


# @brief: 指定したPodcast URLの新規エピソードを検出してFTPにアップロードする
# @param: apple_url   Apple PodcastのURL
def _check_and_download_new_episodes(apple_url: str) -> None:
    logger.info(f"差分チェック開始: {apple_url}")
    try:
        episodes, show_name, podcast_id = rss_parser.get_podcast_info(apple_url)
    except Exception as e:
        # 1番組の取得失敗で他番組のチェックを止めないよう、意図的に広く捕捉する
        logger.error(f"番組情報の取得に失敗しました [{apple_url}]: {e}")
        return

    ftp = _create_ftp_client()
    ftp.connect()
    try:
        show_dir = ftp.get_show_dir(show_name)
        manifest = ftp.read_manifest(show_dir)

        if manifest is None:
            logger.info(f"初回実行: {show_name} の全エピソードを取得します")
            manifest = _create_manifest(show_name, podcast_id)
            new_episodes = episodes
        else:
            downloaded_guids = {ep['guid'] for ep in manifest['downloaded_episodes']}
            new_episodes = [ep for ep in episodes if ep['guid'] not in downloaded_guids]
            logger.info(f"新規エピソード数: {len(new_episodes)} ({show_name})")

        for episode in new_episodes:
            filename = _process_episode(episode, show_dir, ftp)
            if filename:
                _add_to_manifest(manifest, episode, filename)

        manifest['last_checked'] = datetime.datetime.now().isoformat()
        ftp.write_manifest(show_dir, manifest)
    finally:
        ftp.disconnect()


# @brief: 複数のPodcast URLに対して差分チェックを実行する
# @param: podcast_urls   Apple PodcastのURLリスト
def _run_differential_check(podcast_urls: list[str]) -> None:
    logger.info("差分チェック実行開始")
    download_interval = int(os.environ.get('DOWNLOAD_INTERVAL', DEFAULT_DOWNLOAD_INTERVAL_SEC))
    for i, url in enumerate(podcast_urls):
        if i > 0:
            time.sleep(download_interval)
        _check_and_download_new_episodes(url)
    logger.info("差分チェック実行完了")


# @brief: URLファイルからPodcast URLの一覧を読み込む
# @param: file_path   URLファイルのパス
# @return: urls   有効なURLのリスト
def _load_urls_from_file(file_path: str) -> list[str]:
    urls = []
    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith('#'):
                    continue
                if '#' in line:
                    line = line[:line.index('#')].strip()
                if line:
                    urls.append(line)
    except FileNotFoundError:
        logger.error(f"URLファイルが見つかりません: {file_path}")
        raise SystemExit(1)
    return urls


# @brief: 監視モードのメイン処理（起動時に即時実行し、以降は毎日定時に実行）
# @param: urls_file   URLファイルのパス（チェック実行のたびに読み直す）
#         check_time  1日1回のチェック時刻（HH:MM形式）
def run_differential_mode(urls_file: str, check_time: str) -> None:
    logger.info(f"差分モード開始: 毎日 {check_time} にチェックします")

    # @brief: podcasts.txtを読み直して差分チェックを1回実行する（スケジューラーから呼び出す）
    def _check() -> None:
        podcast_urls = _load_urls_from_file(urls_file)
        if not podcast_urls:
            logger.warning(f"URLファイルに有効なURLが見つかりません: {urls_file}")
            return
        _run_differential_check(podcast_urls)

    _check()

    schedule.every().day.at(check_time).do(_check)

    while True:
        schedule.run_pending()
        time.sleep(SCHEDULER_POLL_INTERVAL_SEC)


# @brief: エントリーポイント。コマンドライン引数の有無でモードを判定して実行する
def main() -> None:
    for var in ('FTP_HOST', 'FTP_USER', 'FTP_PASSWORD'):
        if not os.environ.get(var):
            logger.error(f"環境変数 {var} が設定されていません")
            raise SystemExit(1)

    if len(sys.argv) >= 2:
        # 全量取得モード: URL引数が指定された場合
        podcast_url = sys.argv[1]
        download_interval = int(os.environ.get('DOWNLOAD_INTERVAL', DEFAULT_DOWNLOAD_INTERVAL_SEC))
        _run_manual_for_url(podcast_url, download_interval)
    else:
        # 監視モード: URL引数なし → 定時チェックのたびにpodcasts.txtを読み込む
        urls_file = os.environ.get('PODCAST_URLS_FILE', DEFAULT_PODCAST_URLS_FILE)
        check_time = os.environ.get('CHECK_TIME', DEFAULT_CHECK_TIME)
        run_differential_mode(urls_file, check_time)


if __name__ == '__main__':
    main()
