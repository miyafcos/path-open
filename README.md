<img src="mac/app/icon_1024.png" width="112" alt="青い四角に、黄色い開いたフォルダのアイコン">

# パスを開く (path-open)

**チャットやメールに貼られた「フォルダの場所」をコピーして、キーを 1 回押すだけで、そのフォルダが開きます。**

> Copy a messy folder path from chat or mail, press one hotkey, and the real folder opens in Explorer or Finder. Handles partial paths, paths from someone else's PC, and paths with extra text around them. Windows and macOS, rule-based, no cloud service or AI. The UI is in Japanese.

## こんなこと、ありませんか

- 貼られたパスが途中から始まっていて、どこの下なのか分からない
- 他の人の PC のパス (`C:\Users\tanaka\…`) や、Mac と Windows で違うパスが貼られている
- 「〜に置きました」まで一緒にコピーしてしまい、開けない

| コピーした文字 | 開くフォルダ (例) |
|---|---|
| `営業/見積/2026年度` | `D:\Dropbox\営業\見積\2026年度` |
| `C:\Users\tanaka\Dropbox\営業\見積\2026年度` | 同じ |
| `/Users/tanaka/Library/CloudStorage/Dropbox/営業/見積/2026年度` | 同じ |
| `資料は「営業 > 見積 > 2026年度」に置きました。` | 同じ |
| `https://www.dropbox.com/home/営業/見積/2026年度` | 同じ |

## 使い方

1. パスの文字をコピーする (前後の文ごとでよい)
2. Windows は **Ctrl + Alt + O**、Mac は **Control + Option + O** を押す
3. フォルダが開く。候補がいくつかあるときは一覧が出るので、番号のキーで選ぶ

コピーを **2 回続けて**すばやくしても開きます (Windows は **Ctrl を押したまま C を 2 回**、Mac は **Command を押したまま C を 2 回**。設定画面で切れます)。
「国語/数学」のように、パスかどうかはっきりしない文字のときは、見つかったときだけ開きます。見つからなければ何も起きません。
Windows のターミナルでは使わないでください。Ctrl + C が中断になり、動いているプログラムが止まることがあります。

キーは設定画面で変えられます。

- Windows: 画面の右下 (時計の左のほう) の「パスを開く」のアイコンをクリック。見当たらないときは「∧」の中か、デスクトップの「パスを開く の設定」
- Mac: 画面の右上の、開いたフォルダのマーク >「キーを変える・設定…」

くわしい説明: [Windows](docs/使い方_Windows.txt) / [Mac](docs/使い方_Mac.txt)

## 違うフォルダを勝手に開かないために

- 1 つに決まったときだけ、そのまま開きます
- 年度・回・版・拡張子だけが違う似た名前や、書かれた場所とは別の場所で見つかったときは、開かずに一覧を出します
- ファイルのパスのときは、ファイルは開かず、そのファイルがある場所を見せます
- 応答しないネットワークドライブは飛ばします

## プライバシー

- 決まった規則だけで、この PC から見えるフォルダの中を探します。AI もインターネット上のサービスも使いません
- ログには、コピーした文字も開いたパスも残しません。残るのは文字数と、文字から計算した SHA-256 の先頭 12 桁だけです
  (設定ファイルで `log_paths` を `true` にしたときだけ、開いたパスも残ります)

### キー入力は監視していません

コピーの 2 回押しは、次の物だけを見て判断します。ほかのキーは見ていません。コピーした文字を読むのも、2 回目が押されたあとだけです。

- Windows: 「コピーがあった」という知らせが届いてからの 0.6 秒だけ、C・X と、Ctrl・Shift・Alt・Windows キーが押されているか
- Mac: コピーの回数 (中身ではなく番号)・C と、Command などの修飾キーが押されているか。コピーの知らせが Mac には無いので、0.1 秒ごと (Command を押している間は 0.03 秒ごと) に見ます

### 初めての共有サーバーには、勝手につなぎません

Windows は、共有サーバーのパス (`\\サーバー名\…` や `file://サーバー名/…`) にフォルダがあるかを確かめるだけで、サインインの情報 (NTLM のハッシュ) をそのサーバーへ送ることがあります。
知らない人から届いたパスで送られてしまわないように、Windows 版は、次のどれかに当たる共有サーバーだけを自動で見ます。

- この PC のエクスプローラーに、開いた記録が残っている共有・ネットワークドライブにした共有
- 設定ファイルの探す場所や、ユーザーのフォルダがある共有
- 前に「OK」を押して開いたサーバー (`%LOCALAPPDATA%\PathOpen\settings.json` の `servers` に残ります。取り消すときは、そこから名前を消します)

ほかのサーバーのときは、つなぐ前に「つなぎますか？」と聞きます。「OK」を押すまで、そのサーバーにはつなぎません。知っているサーバーのときだけ「OK」を押してください。
Mac 版は、すでにつないである共有サーバーだけを見ます。

## 入れ方

[Releases](https://github.com/miyafcos/path-open/releases/latest) から、できあがったアプリをダウンロードできます。管理者の権限は要りません。

### Windows (Windows 11 で確認)

1. `PathOpen.exe` をダウンロードして、ダブルクリックする
2. 「この PC に入れますか？」と出たら「はい」を押す

署名を付けていないので、「Windows によって PC が保護されました」と出ます。「詳細情報」→「実行」で進めます。

### Mac (macOS 26.5.1・Apple シリコンで確認)

1. `PathOpen-Mac.zip` をダウンロードして、ダブルクリックする
2. 出てきた「パスを開く」をダブルクリックし、「この Mac に入れますか？」と出たら「入れる」を押す

Developer ID で署名し、Apple の公証を通してあります。

## ソースから作る

### Windows

Python 3.12 と PyInstaller で `PathOpen.exe` を作ります。Git Bash で動かします。

```
python -m venv .venv
.venv/Scripts/python.exe -m pip install pyinstaller
bash build_exe.sh        → dist/PathOpen.exe
```

入れる前に試すときは、開かずに候補だけを見られます (Python だけで動きます)。

```
python -X utf8 path_open.py --resolve "営業/見積/2026年度"
```

### Mac

Xcode の入った Mac で作ります。

```
bash mac/build_app.sh make ~/pathopen_work        → ~/pathopen_work/パスを開く.app
```

仕組み・署名・公証は [mac/README.md](mac/README.md) にあります。

### 画面の右下のアイコン (Windows 11)

Windows 11 は、新しいアプリのアイコンを「∧」の中に隠します。見つけやすいように、はじめに 1 回だけ、タスクバーに直接出す設定 (`HKEY_CURRENT_USER\Control Panel\NotifyIconSettings` の、このアプリの分の `IsPromoted`) を入れます。
そのあと自分で「∧」の中へ移したら、その設定を変えません。

## 探す場所

自動で見つけます。Dropbox (とその 1 つ下のフォルダ)・Google ドライブ・ユーザーのフォルダ・内蔵のディスク (Mac はつないだ共有サーバーも) です。

ほかの場所を足すときは設定ファイルを置きます。

- Windows: [`path_open.example.json`](path_open.example.json) を `path_open.json` という名前で `PathOpen.exe` と同じフォルダに置く。もう入れた PC では `%LOCALAPPDATA%\PathOpen\` に置いて、PC を再起動する
- Mac: `~/Library/Application Support/PathOpen/config.json` (書き方は [mac/README.md](mac/README.md))

会社の Dropbox にチームのフォルダがあるときは、`anchors` に名前と場所を書くと、他の人のパスをその下に当てはめます。
大勢に配るときは、`path_open_resolver.py` と `mac/path_open_mac.js` の `ANCHOR_NAMES`・`COMPANY_NAMES` (見本の名前が入っています) を自分の会社の名前に書き換えると、設定ファイルなしで済みます。
テストと `golden_cases.json` も同じ見本の名前を使っているので、一緒に書き換えてください。

## ファイル

| ファイル | 中身 |
|---|---|
| `path_open.py` | Windows 版の本体 (常駐・キーの登録・入れる・外す) |
| `path_open_settings.py`・`path_open_pick.py`・`path_open_tray.py` | 設定画面・候補の一覧・画面の右下のアイコン |
| `path_open_double.py` | Ctrl + C の 2 回押しの見分け (Mac 版は `PathOpen.swift` の中) |
| `path_open_files.py` | 入れる・外すときのファイルの操作 |
| `path_open_parse.py`・`path_open_names.py` | 貼られた文字の整形・名前の比べ方 |
| `path_open_resolver.py`・`path_open_fs.py` | 実在するフォルダに当てはめる処理 |
| `path_open_servers.py` | 自動でつないでよい共有サーバーの見分け |
| `mac/app/PathOpen.swift`・`mac/path_open_mac.js` | Mac 版の常駐アプリ・探す処理 |
| `golden_cases.json` | Windows 版と Mac 版に共通のテストケース |

## テスト

Windows:

```
python -X utf8 -m unittest discover -p "test_path_open*.py"
python -X utf8 run_golden.py
```

Mac:

```
osascript -l JavaScript mac/path_open_mac.js --golden golden_cases.json "$(mktemp -d)"
```

テストは一時フォルダを使い、フォルダを開く操作はしません。Windows 版では、Ctrl + Alt + Shift + F11 の登録と、レジストリ (HKEY_CURRENT_USER) への試験用のキーの書き込みを一瞬だけして、元に戻します。画面の右下に試験用のアイコンは出しません。
テストに出てくる会社名・人名・フォルダ名は、すべて架空のものです。

## 確かめていないこと

- 本物のキーでの 2 回押し (Windows・Mac とも。押した時刻の並びを再現したテストと、Windows はコピーの知らせを実際に受け取るテストだけ)
- macOS 26 より前の版と、Intel の Mac での動作
- Windows 10 での動作

## ライセンス

[MIT](LICENSE)
