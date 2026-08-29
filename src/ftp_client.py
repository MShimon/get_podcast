import ftplib
import io
import json
import logging
import os
from typing import Any

logger = logging.getLogger(__name__)

# FTPデフォルトポート番号
FTP_DEFAULT_PORT = 21
# FTP接続時のタイムアウト（秒）
FTP_CONNECT_TIMEOUT_SEC = 30


class FTPClient:
    # @brief: FTPClientインスタンスを初期化する
    # @param: host       FTPサーバーホスト名
    #         user       FTPユーザー名
    #         password   FTPパスワード
    #         port       FTPポート番号
    #         base_dir   FTP保存先ベースディレクトリ
    def __init__(
        self,
        host: str,
        user: str,
        password: str,
        port: int = FTP_DEFAULT_PORT,
        base_dir: str = '/podcast',
    ) -> None:
        self.host = host
        self.user = user
        self.password = password
        self.port = port
        self.base_dir = base_dir.rstrip('/')
        self.ftp: ftplib.FTP | None = None

    # @brief: FTPサーバーに接続する
    def connect(self) -> None:
        self.ftp = ftplib.FTP()
        self.ftp.connect(self.host, self.port, timeout=FTP_CONNECT_TIMEOUT_SEC)
        self.ftp.login(self.user, self.password)
        try:
            self.ftp.sendcmd('OPTS UTF8 ON')
        except ftplib.error_perm:
            pass
        logger.info(f"FTP接続完了: {self.host}")

    # @brief: FTPサーバーから切断する
    def disconnect(self) -> None:
        if self.ftp:
            try:
                self.ftp.quit()
            except Exception:
                self.ftp.close()
            finally:
                self.ftp = None
        logger.info("FTP切断完了")

    # @brief: リモートディレクトリを再帰的に作成する（既存の場合はスキップ）
    # @param: remote_dir   作成するディレクトリの絶対パス
    def ensure_dir(self, remote_dir: str) -> None:
        parts = remote_dir.strip('/').split('/')
        current = ''
        for part in parts:
            if not part:
                continue
            current += '/' + part
            try:
                self.ftp.mkd(current)
                logger.debug(f"ディレクトリ作成: {current}")
            except ftplib.error_perm:
                pass

    # @brief: ローカルファイルをFTPサーバーにアップロードする
    # @param: local_path    アップロードするローカルファイルのパス
    #         remote_path   アップロード先のリモートパス
    def upload_file(self, local_path: str, remote_path: str) -> None:
        remote_dir = os.path.dirname(remote_path)
        self.ensure_dir(remote_dir)
        with open(local_path, 'rb') as f:
            self.ftp.storbinary(f'STOR {remote_path}', f)
        logger.info(f"アップロード完了: {remote_path}")

    # @brief: FTPサーバーからmanifest.jsonを読み込む
    # @param: show_dir   番組のリモートディレクトリパス
    # @return: manifest   マニフェストの辞書（存在しない場合はNone）
    def read_manifest(self, show_dir: str) -> dict[str, Any] | None:
        manifest_path = f"{show_dir}/manifest.json"
        try:
            buffer = io.BytesIO()
            self.ftp.retrbinary(f'RETR {manifest_path}', buffer.write)
            return json.loads(buffer.getvalue().decode('utf-8'))
        except ftplib.error_perm:
            return None

    # @brief: FTPサーバーにmanifest.jsonを書き込む
    # @param: show_dir   番組のリモートディレクトリパス
    #         manifest   書き込むマニフェストの辞書
    def write_manifest(self, show_dir: str, manifest: dict[str, Any]) -> None:
        manifest_path = f"{show_dir}/manifest.json"
        self.ensure_dir(show_dir)
        content = json.dumps(manifest, ensure_ascii=False, indent=2).encode('utf-8')
        self.ftp.storbinary(f'STOR {manifest_path}', io.BytesIO(content))
        logger.debug(f"マニフェスト更新: {manifest_path}")

    # @brief: 番組名からリモートディレクトリのパスを生成する
    # @param: show_name   番組名
    # @return: dir_path   リモートディレクトリの絶対パス
    def get_show_dir(self, show_name: str) -> str:
        from .utils import sanitize_filename
        return f"{self.base_dir}/{sanitize_filename(show_name)}"
