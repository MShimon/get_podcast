# Podcast Downloader

Apple Podcast URL を指定して音声ファイルを自動取得し、FTPサーバーにアップロードするツール。

## 機能

| モード | 起動方法 | 動作 |
|--------|---------|------|
| **差分取得モード** | `docker compose up -d`（引数なし） | 常駐型コンテナとして新着エピソードを自動検知・取得（1日1回） |
| **全件取得モード** | `docker compose run --rm podcast-downloader <URL>` | 指定した1番組の全エピソードを一括取得 |

## 処理フロー

### 全件取得モード

1. Apple Podcast URL から iTunes ID を抽出
2. iTunes API で RSS フィードURL・番組名を取得
3. RSS フィードから全エピソード一覧を取得
4. 各エピソードをダウンロード（`DOWNLOAD_INTERVAL` 秒間隔で順次処理）
5. メタデータを全て削除
6. FTP サーバーの番組ディレクトリにアップロード
7. ローカルファイルを削除
8. `manifest.json` を更新

### 差分取得モード

1. 起動時に即時チェックを実行
2. 以降は毎日 `CHECK_TIME` に定時チェック
3. チェック実行のたびに `config/podcasts.txt` を再読み込み（実行中のファイル変更が次回チェックに反映される）
4. FTP 上の `manifest.json` と RSS フィードを比較して新着エピソードを検出
5. 新着エピソードのみをダウンロード・メタデータ削除・アップロード・manifest 更新
6. 複数番組の場合は番組間に `DOWNLOAD_INTERVAL` 秒の待機を挟む

## ディレクトリ構成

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

### FTP 保存先の構成

```
FTP_BASE_DIR/
├── 番組名1/
│   ├── 20240101_エピソードタイトル.mp3
│   ├── 20240108_エピソードタイトル.mp3
│   └── manifest.json
└── 番組名2/
    ├── ...
    └── manifest.json
```

## セットアップ

### 1. 設定ファイルの作成

```bash
cp .env.example .env
cp config/podcasts.txt.example config/podcasts.txt
```

`.env` を編集してFTP情報などを設定する。

### 2. 実行

**差分取得モード（常駐）:**

`config/podcasts.txt` に取得対象のURLを記載してから起動する。

```bash
docker compose up --build -d
```

**全件取得モード（全エピソード一括取得）:**

URLを引数に指定して実行する。処理が完了するまでターミナルに進捗ログが出力される。

```bash
docker compose run --rm podcast-downloader https://podcasts.apple.com/jp/podcast/xxx/id1234567890
```

**全件取得モード（バックグラウンド実行）:**

`-d` を追加するとバックグラウンドで実行される。実行後にコンテナIDが表示される。

```bash
docker compose run -d --rm podcast-downloader https://podcasts.apple.com/jp/podcast/xxx/id1234567890
# => abc123def456...（コンテナID）
```

進捗ログはコンテナIDを使って確認する。

```bash
docker logs -f <container_id>
```

### 差分取得モードのログ確認

```bash
docker compose logs -f
```

### 停止

```bash
docker compose down
```

## config/podcasts.txt の書き方（差分取得モード用・複数番組指定可）

URLを1行1件で記載する。`#` でコメントを書ける。

```
# 各番組の Apple Podcast URL を記載する
https://podcasts.apple.com/jp/podcast/xxx/id1234567890  # 番組名メモ

# 一時停止中の番組はコメントアウトする
# https://podcasts.apple.com/jp/podcast/yyy/id9999999999
```

## 環境変数

モードは起動方法（引数の有無）で自動判定するため `MODE` 変数は不要。

| 変数名 | 必須 | 説明 | デフォルト |
|--------|------|------|------------|
| FTP_HOST | ○ | FTPサーバーホスト名またはIPアドレス | - |
| FTP_USER | ○ | FTPユーザー名 | - |
| FTP_PASSWORD | ○ | FTPパスワード | - |
| FTP_BASE_DIR | - | FTP保存先ベースディレクトリ | `/podcast` |
| FTP_PORT | - | FTPポート番号 | `21` |
| DOWNLOAD_INTERVAL | - | ダウンロード間隔（秒）。全件取得モードはエピソード間、差分取得モードは番組間に適用 | `3` |
| PODCAST_URLS_FILE | - | 差分取得モードのURLファイルパス（コンテナ内） | `/app/config/podcasts.txt` |
| CHECK_TIME | - | 差分取得モードの確認時刻（HH:MM形式） | `09:00` |

## 注意事項

- FTPサーバーがUTF-8ファイル名に対応していない場合、日本語を含むファイル名が文字化けする可能性がある。
- 全件取得モードは処理完了後にコンテナが停止する。差分取得モードは常駐するため `restart: unless-stopped` が有効になっている。
- `config/podcasts.txt` はコンテナ再起動なしで変更が反映される。差分取得モードはチェック実行のたびにファイルを再読み込みするため、コンテナ稼働中に `config/podcasts.txt` を編集・保存すれば次回のチェックから反映される（`config` ディレクトリごとマウントしているため、エディタのアトミック保存にも対応している）。
