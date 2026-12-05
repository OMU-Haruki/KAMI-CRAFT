<p align="center"><img src="docs/assets/logo.png" alt="KAMI-CRAFT" width="180"></p>

# KAMI-CRAFT — ペーパークラフト作成ツール

> 「想像を超える創造を」 / *Creation beyond imagination*

3Dモデル(GLB / glTF / OBJ / STL / PLY)をアップロードするだけで、**のりしろ付きのフルカラー展開図 (PDF)** を自動で作るツールです。3Dプリンターが使えない家庭や教育現場でも、プリンターと紙とのりだけで立体を作れます。

Upload a 3D model and get a full-color papercraft template (PDF) with glue flaps, numbered edges, and mountain/valley fold lines. Japanese first, English available.

計画・設計の詳細は [PLAN.md](PLAN.md) を参照してください。

## できること / Features

- ドラッグ&ドロップでアップロード、ブラウザで3Dプレビュー (three.js)
- 同じ平面の面は1枚のまま展開 (L字の面を三角形に分けない) → のりしろ配置 → 用紙 (A4/A3/B5/Letter) へ自動レイアウト
- テクスチャ・頂点カラーを展開図にそのまま印刷 (裁ち落とし付き)
- 山折り / 谷折り / 切り取り線の描き分け、貼り合わせ番号、スケール確認用の 30 mm 目盛り
- **カラー版** と **ぬり絵版 (線画)** の2種類のPDF
- 「かんたん / ふつう / むずかしい / カスタム」から選ぶだけ。面の数はもとのモデルに合わせて自動で決まります (カスタムでは自分で指定)
- 作る前に **完成イメージ** を3Dで確認 (難しさを変えるとすぐ更新、パーツ数・ページ数の目安つき)
- 作ったあとは **組み立てのしかた** (ステップごとのガイド)。机の上で、いまのステップのパーツだけが動き、説明文と、貼り合わせる「のりしろ」の番号が出ます。展開図の同じパーツも光ります
- 円柱・円すい・円すい台・半球のような **曲面** もきれいに展開 (すじは均等でうすい線、のりしろは1辺にそろって並びます)
- 部品が別の部品を突きぬけているモデルは、紙では作れないので、重なった部分を自動で切り取って、ぴったりくっつくようにします
- 多くの展開の仕方を比べて、のりしろが全部つき、パーツ数・ページ数が少ないものを選びます
- ログイン不要・データベース不要。アップロードしたモデルは1時間後に自動削除

## 使い方 / Quick start

必要なもの: Python 3.10+ と Node.js 20+ (または Docker)。

```bash
# 1. Python (engine + API)
python -m venv .venv
.venv/Scripts/pip install -e engine -e api        # macOS/Linux: .venv/bin/pip
.venv/Scripts/python -m uvicorn kamicraft_api.main:app --port 8000

# 2. Website (別のターミナル)
cd web
npm install
npm run dev                                        # http://localhost:3000
```

Docker の場合 (1コマンド):

```bash
docker compose up --build                          # http://localhost:3000
```

> サーバー側のイメージ (`api/Dockerfile`) は検証済みです。Web 側のイメージと `docker compose` はまだ検証していません。

### コマンドラインだけで使う

```bash
.venv/Scripts/python -m kamicraft.cli samples/house.glb -o house.pdf --height 120
```

主なオプション: `--paper A4|A3|B5|Letter`, `--landscape`, `--max-faces N`, `--lineart`, `--lang ja|en`, `--up auto|x|y|z`, `--preview-json out.json`。

### サンプルモデルの再生成と、展開図のつくりおき

サンプルは毎回作り直さず、保存した結果をすぐ返します。かんたん / ふつう / むずかしい × 日本語 / English の展開図は、あらかじめ `samples/baked/` に作っておきます (エンジンを変えたら作り直します。しなくても、初めて選んだときに作って保存します)。アップロードしたモデルは保存しません。

```bash
.venv/Scripts/python scripts/bake_samples.py        # 足りないものだけ
.venv/Scripts/python scripts/bake_samples.py --force
```


```bash
.venv/Scripts/python -m kamicraft.samples samples
```

組み立てガイドのテスト用データを作り直すとき (Python 側の `evaluate_steps` と Web 側の動きを比べるデータ):

```bash
.venv/Scripts/python scripts/make_guide_fixture.py
```

## 公開 / Hosting (Render, free)

`render.yaml` が2つのサービスを定義しています: Web サイト (静的サイト `kami-craft-web`) と API (`kami-craft-api`)。
Render のダッシュボードで **New → Blueprint** からこのリポジトリを選びます。名前が使用済みでアドレスが変わった場合は、
`render.yaml` の2つの URL を直して push してください。無料の API は15分使われないと休止し、次のアクセスで約1分かけて
起動します。エンジン (`engine/kamicraft`) を変更したら `scripts/bake_samples.py` を実行してから push します。

## 構成 / Layout

| フォルダ | 内容 |
|---|---|
| `engine/` | 展開エンジン `kamicraft` (読み込み→修復→簡略化→展開→のりしろ→配置→PDF) とCLI、テスト |
| `api/` | FastAPI。ジョブはプロセスで実行し、進捗と結果はフォルダ内のファイルに保存 (DB不要) |
| `web/` | Next.js (日本語優先 / English)。アップロード、3Dプレビュー、設定、展開図プレビュー |
| `samples/` | サンプルモデル 28 種 (きほんの形・まるい形・たてもの・のりもの・どうぶつ・いろいろなもの)。`samples/baked/` は、あらかじめ作っておいた展開図 |
| `docs/` | ロゴなどの資料 |

## テスト / Tests

```bash
cd engine && ../.venv/Scripts/python -m pytest      # 幾何学的な不変条件 (辺の長さ、重なりなし、のりしろ)
cd api    && ../.venv/Scripts/python -m pytest      # API の一連の流れ
cd web    && npm test && npm run lint && npx tsc --noEmit
```

## 環境変数 / Configuration

| 変数 | 既定値 | 説明 |
|---|---|---|
| `KAMICRAFT_DATA` | `.data/jobs` | ジョブの一時フォルダ |
| `KAMICRAFT_TTL_SECONDS` | `3600` | この秒数が過ぎたジョブを削除 |
| `KAMICRAFT_MAX_UPLOAD_MB` | `50` | アップロード上限 |
| `KAMICRAFT_SAMPLE_CACHE_MB` | `500` | サンプルの展開図を初めて作ったときの保存場所の上限 (古いものから消えます) |
| `KAMICRAFT_JOB_TIMEOUT` | `120` | 1ジョブの制限時間 (秒) |
| `KAMICRAFT_CORS_ORIGINS` | `http://localhost:3000,...` | 許可するWebサイトのオリジン |
| `NEXT_PUBLIC_API_URL` | `http://localhost:8000` | (web) ブラウザから見たAPIのURL |

## 既知の制限 / Known limitations

- 面の多いモデルは、選んだ難しさの面数まで自動で減らします (上限 2000 面)。減らすとテクスチャ画像は「面ごとの単色」になります。
- 展開の探索は時間制限つき (既定 4 秒) です。複雑なモデルでは最善とは限りません。
- 球のような二重に曲がった面 (半球のドームなど) は、面を細かくするほどパーツ数が増えます。円柱・円すいのような一方向だけ曲がる面は、きれいに展開できます。
- 曲面の面を減らす「きれいな間引き」は、中心軸まわりに回転した形 (円柱・円すい・ボウルなど) だけが対象です。それ以外の形は従来の間引きになります。
- PDF の日本語文字は埋め込みではなく、PDF標準の日本語フォント (HeiseiKakuGo) を参照します。
- ZIP は展開図を作れますが、ブラウザでのプレビューはできません。
- 「M…使用頻度に合わせた4つのモデル」の意味はまだ未定です (難しさ 3 段階+カスタムとは別の話として保留)。
