# アーキテクチャ設計

## システム概要

Apple Podcast URL を入力とし、RSSフィードからエピソード音声ファイルを取得してFTPサーバーにアップロードするシステム。

## 技術選定

| 要素 | 選択 | 理由 |
|------|------|------|
| 言語 | Python 3.11 | 標準ライブラリが充実・可読性が高い |
| RSSパース | feedparser | 安定したPythonのRSSライブラリ |
| HTTPクライアント | requests | シンプルで実績がある |
| FTP | ftplib（標準ライブラリ） | 外部依存不要 |
| スケジューラー | schedule | 軽量で直感的なAPI |
| メタデータ削除 | mutagen | MP3・AAC等の複数フォーマットに対応 |
| コンテナ | Docker + Docker Compose | 環境変数管理・ポータビリティ |

## 差分検知の設計

### 採用方式：FTPサーバー上の manifest.json

各番組ディレクトリに `manifest.json` を配置し、ダウンロード済みエピソードのGUIDを記録する。

**採用理由：**
- ローカルファイルに依存しないためDockerポータビリティを維持できる
- FTPサーバー自体が永続ストレージとして機能する
- 明示的な状態管理で可視性が高い

### manifest.json のスキーマ

```json
{
  "show_id": "1773021384",
  "show_name": "番組名",
  "last_checked": "2024-01-01T09:00:00",
  "downloaded_episodes": [
    {
      "guid": "エピソードの一意識別子（RSS の guid/id フィールド）",
      "title": "エピソードタイトル",
      "filename": "20240101_エピソードタイトル.mp3",
      "downloaded_at": "2024-01-02T10:00:00"
    }
  ]
}
```

**差分判定ロジック：**
1. FTPからmanifest.jsonを読み込む
2. `downloaded_episodes` のGUIDセットを生成
3. RSSフィードのエピソード一覧と比較
4. GUIDが存在しないエピソードを「新規」と判定

**初回実行時の挙動：**
- manifest.jsonが存在しない場合、全エピソードを新規として取得する
- 全件取得モード・差分取得モードともに同じ挙動

## モジュール構成

```
get_podcast/
├── src/
│   ├── __init__.py
│   ├── main.py              # エントリーポイント・モード切替・メイン処理
│   ├── rss_parser.py        # iTunes API・RSS解析
│   ├── ftp_client.py        # FTP操作・manifest管理
│   └── utils.py             # ファイル名生成・サニタイズ・メタデータ削除
├── config/
│   └── podcasts.txt.example # 差分取得モード用URLファイルのテンプレート
├── Dockerfile
├── docker-compose.yml
├── .env.example
├── requirements.txt
├── README.md
└── architecture.md
```

## モード判定

モードはコマンドライン引数の有無で自動判定する。`MODE` 環境変数は不要。

| 起動方法 | モード |
|---------|--------|
| `docker compose up -d`（引数なし） | **差分取得モード** |
| `docker compose run --rm podcast-downloader <URL>`（URL引数あり） | **全件取得モード** |

## URL 指定方式

### 全件取得モード

`docker compose run` 実行時にコマンドライン引数でURLを1件指定する（1番組のみ）。

```bash
docker compose run --rm podcast-downloader <Apple Podcast URL>
```

### 差分取得モード

`config/podcasts.txt` ファイルにURLを1行1件で記載する。
Dockerコンテナへは `docker-compose.yml` のボリュームマウントで渡す。

**マウント方式：ファイル単体ではなく `config` ディレクトリ単位でマウント**

`./podcasts.txt:/app/podcasts.txt:ro` のようなファイル単体マウントは、エディタ等の
アトミック保存（一時ファイルに書き込んでから元のファイル名にrenameする方式）で
ホスト側のファイルを更新すると、コンテナ側が古いinodeを参照したままになり
`No such file or directory` となる。この状態になると `_load_urls_from_file` が
`FileNotFoundError` で異常終了し、`restart: unless-stopped` によるコンテナ再起動で
マウントが張り直されるまで変更が反映されない（「再起動すれば直る」現象の原因）。
`config` ディレクトリ単位でマウントすることで、この問題を回避しコンテナ再起動なしで
ファイル変更を即座に反映できる。

**フォーマット:**
- `#` で始まる行: コメントとして無視
- 行末の `#` 以降: インラインコメントとして無視
- 空行: 無視

```
# 番組名のコメント
https://podcasts.apple.com/jp/podcast/xxx/id1234567890  # メモ
```

## 処理フロー

### 全件取得モード

```
docker compose run --rm podcast-downloader <URL>
  └─ コマンドライン引数のURL（1番組）を処理
       ├─ iTunes API → RSSフィードURL・番組名取得
       ├─ RSSフィード解析 → 全エピソード一覧
       └─ 各エピソードを順次処理（間隔: DOWNLOAD_INTERVAL 秒）
            ├─ 音声ファイルダウンロード（/tmp に一時保存）
            ├─ メタデータ削除（mutagen）
            ├─ FTPアップロード
            ├─ ローカルファイル削除
            └─ manifest.json 更新
```

### 差分取得モード

```
起動（引数なし）
  ├─ 即時チェック実行
  └─ スケジューラー起動（毎日 CHECK_TIME に実行）
       ├─ config/podcasts.txt からURL一覧を再読み込み（チェックのたびに毎回）
       └─ URLを1件ずつ処理（2番組目以降は DOWNLOAD_INTERVAL 秒待機）
            ├─ iTunes API → RSSフィードURL・番組名取得
            ├─ FTPから manifest.json 読み込み
            ├─ 新着検出（GUIDで比較）
            └─ 新規エピソードのみ処理
                 ├─ 音声ファイルダウンロード
                 ├─ メタデータ削除（mutagen）
                 ├─ FTPアップロード
                 ├─ ローカルファイル削除
                 └─ manifest.json 更新
```

## FTP ディレクトリ構成

```
FTP_BASE_DIR/               例: /podcast
├── 番組名1/                例: /podcast/大地葉の減速希望
│   ├── 20240101_エピソードタイトル.mp3
│   ├── 20240108_エピソードタイトル.mp3
│   └── manifest.json
└── 番組名2/
    ├── ...
    └── manifest.json
```

## ファイル名生成規則

- 形式: `YYYYMMDD_タイトル.拡張子`
- 日付はRSS feedのpubDateから取得（取得できない場合は実行日）
- タイトルは以下の文字を `_` に置換: `/ \ : * ? " < > |`
- 先頭・末尾の空白とドットを除去
- 拡張子は音声URLから取得（取得できない場合は `.mp3`）

## 検討したが採用しなかった設計

### ダウンロード完全性チェック（尺・ファイルサイズの事後検証）

音声ファイルのダウンロードが途中で切れたまま「成功」扱いになる事象を防ぐため、ダウンロード後に
再生時間やファイルサイズを検証する完全性チェックの導入を検討した。

**検討のきっかけ**: 別プロジェクト（ffmpegでHLS配信をダウンロードする構成）で、ffmpegのHLS
デマルチプレクサがダウンロード中の一時的なネットワーク瞬断をストリーム終端と誤認し、途中までの
音声を正常終了（returncode 0）として書き出してしまう事象が実運用で発生していた。このケースでは
ダウンロードツール自体が「途中で切れている」ことを検知せず正常終了を返すため、事後に配信元の
本来の尺とffprobeで計測した実際の尺を比較する完全性チェックが必要だった。

**get_podcastでの検証**: get_podcastは音声ファイルを`requests`によるHTTP GETで直接ダウンロードする
構成であり、上記のffmpeg固有の問題は当てはまらない可能性が高いと考え、Docker上で実際に検証した。
`Content-Length` を実際のデータより大きく宣言しつつ接続を早期に切断する疑似サーバーを用意し、
現行の [main.py](src/main.py) の `_download_audio()` と同じ `requests.get(stream=True)` +
`iter_content()` でダウンロードさせたところ、`ChunkedEncodingError`
（`IncompleteRead(100000 bytes read, 900000 more expected)`）が確実に送出されることを確認した。
この例外は `_process_episode()` の `except Exception` で捕捉され、該当エピソードは失敗扱いとなり
manifestに記録されないため、次回の差分チェックで自動的に再取得される。

**結論**: `requests`/urllib3 が `Content-Length` との不一致を自前で検知・例外化するため、
get_podcastの現行実装は追加の完全性チェックなしで同等の安全性を既に備えていると判断し、
見送った。ffmpeg/ffprobe等の新規依存を追加してまで導入する動機がないため。

実運用で「アップロード済みなのに音声が途中で切れている」といった不具合が確認された場合は、
再検討すること（`Content-Length` とダウンロード後の実ファイルサイズを比較する軽量な方式が
第一候補。RSSの `itunes:duration` は未提供・書式不定のフィードが多いため、尺ベースの比較は
第一候補としない）。

## 環境変数一覧

| 変数名 | 必須 | 説明 | デフォルト |
|--------|------|------|------------|
| FTP_HOST | ○ | FTPサーバーホスト名 | - |
| FTP_USER | ○ | FTPユーザー名 | - |
| FTP_PASSWORD | ○ | FTPパスワード | - |
| FTP_BASE_DIR | - | FTP保存先ベースディレクトリ | /podcast |
| FTP_PORT | - | FTPポート番号 | 21 |
| DOWNLOAD_INTERVAL | - | ダウンロード間隔（秒）。全件取得モードはエピソード間、差分取得モードは番組間に適用 | 3 |
| PODCAST_URLS_FILE | - | 差分取得モードのURLファイルパス（コンテナ内） | /app/config/podcasts.txt |
| CHECK_TIME | - | 差分取得モードの確認時刻（HH:MM） | 09:00 |
