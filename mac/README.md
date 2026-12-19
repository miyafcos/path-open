# パスを開く (Mac 版)

Slack やメールに貼られたフォルダのパスをコピーして、キーを 1 回押すだけで Finder で開く。
途中から始まっているパス、他の人の PC のパス (Windows のパスや、別の人の Mac のパス)、
かっこや「に置きました」が付いたままの文も、実在するフォルダに当てはめて開く。
ターミナルの形 (`~/Library/Application\ Support`) や、Windows の共有サーバーのパス (`\\nas\共有\資料`・`smb://nas/共有/資料`) も扱う。

何も追加で入れなくてよい (Python や Homebrew は要らない)。macOS 11 以降 (Apple シリコン・Intel) で動くように作っている。
動作を確かめた環境: macOS 26.5.1 (Apple シリコン) だけ。ほかの版は確かめていない。

## 仕組み

- `app/PathOpen.swift`: 常駐アプリ `パスを開く.app` の本体 (bundle ID は `io.github.miyafcos.pathopen`)。メニューバーのマーク・キーの登録・画面・入れる/入れ替える/外す
- `path_open_mac.js`: パスを直して探す処理 (app の `Contents/Resources` に入る)。app が `osascript` で 1 回ずつ動かす。
  app とは標準入出力の 1 行 1 JSON でやり取りする (`--host`)。画面は JS からは出さず、`@UI {…}` の行で app に頼む

### どこから起動されたかで変わる動き

| 起動のされ方 | 動き |
| --- | --- |
| ダウンロードした場所など | 入っていなければ［入れる］、古い版が入っていれば［入れ替える］を出す。同じか新しい版が入っていれば、常駐を起動し直して設定画面を出す |
| `~/Applications/パスを開く.app` (Spotlight など) | 常駐に「設定画面を出して」と伝える。常駐していなければ始める |
| `--resident` (launchd) | 常駐してキーを待つ。`~/Library/Application Support/PathOpen/resident.lock` のロックで 1 つだけにする |
| `--selftest <フォルダ>` | 画面を出さずに、キーの登録と画面の絵を確かめる (試験用) |

### 入る場所

- app: `~/Applications/パスを開く.app` (管理者の権限が要らない場所)
- 自動起動: `~/Library/LaunchAgents/io.github.miyafcos.pathopen.plist`
- 設定と状態: `~/Library/Application Support/PathOpen/` の `settings.json` (キー)・`status.json` (常駐の状態と版の番号)・`config.json` (探す場所。無くても動く)

入れるときは、別の名前でコピーして署名を確かめてから入れ替え、新しい常駐がキーを登録したところまで確かめる。だめなら前の版に戻す。
コピーからはダウンロードの印 (`com.apple.quarantine`) を外す (同じ確認の画面を 2 度出さないため)。

## 使い方

1. 開きたいパスの文字をコピーする (Slack・メール・メモ、どこからでもよい)。
2. どのアプリの上でも、Control + Option + O を押す。
3. 1 つに決まれば、そのまま Finder で開く。候補が複数あるときは一覧が出るので、選んで「開く」を押す。
   見つからなければ、その旨の画面が出る。
   キーを押し直しても、探している最中なら 2 つ目は何もしない。一覧が出ているときは、その一覧を前に出す。

開き方のきまり。

- フォルダ: Finder でそのフォルダを開く。
- ファイル: ファイルは開かない・実行しない。Finder で、そのファイルがある場所を見せるだけ。
- アプリや書類 (フォルダの形をした物)・フォルダかどうか確かめられなかった物: ファイルと同じく、場所を見せるだけ。
  アプリへのリンク (`/Applications/Safari.app` など) も、アプリと同じに扱う。リンク先のフォルダは、リンクを解いた先を開く。

探す場所は自動で見つける。

- ホームフォルダ
- Dropbox と、その 1 階層下のフォルダ (50 個まで)。
  Dropbox の設定 (`~/.dropbox/info.json`) に書かれた場所のうち、実在して応答する物だけを使う。
  使えない場所があるとき (古い場所だけが残っているときなど) は、`~/Library/CloudStorage` の下の `Dropbox*` (同期されているフォルダだけ) と、
  ホームの直下の「Dropbox」「Dropbox (…)」「… Dropbox」という名前のフォルダを使う。
  応答しない `/Volumes` の下の場所は、Dropbox の探索でも飛ばす
- 会社のチームのフォルダ名 (本体の `ANCHOR_NAMES`。見本の名前が入っているので、自分の会社の名前に書き換える) は、Dropbox の 1 階層下にその名前のフォルダがあればそこに結び付ける。
  無いときに結び付けるのは、Dropbox の場所そのものの名前がチームのフォルダ名と同じとき、または `info.json` の `business` の場所のときだけ。
  個人用 (`personal`) には結び付けない
- Google ドライブ (`~/Library/CloudStorage/GoogleDrive-*` の下のマイドライブ・共有ドライブ。同期されているフォルダだけ)
- `/Volumes` の下につないだ共有サーバー・ディスク (弱い場所。応答するときだけ)

応答しない共有サーバーは、探す前に飛ばす (キーを押して固まらないようにするため)。

探す場所や、チームのフォルダの名前を足したいときは、次のファイルを作る (無くても動く)。

`~/Library/Application Support/PathOpen/config.json`

```json
{
  "roots": [
    {"path": "~/Documents/案件", "strong": true},
    "/Volumes/共有サーバー/資料"
  ],
  "anchors": [
    {"name": "チームのフォルダの名前", "path": "~/Dropbox/チームのフォルダの名前"}
  ]
}
```

- `roots`: 探す場所を足す。`"strong": true` の場所は、パスの後ろの 2 階層が合えば確認なしで開く。省略した場合は弱い場所になる。
- `anchors`: 貼られたパスの中に `name` の階層があれば、その後ろを `path` の下に当てはめる。
- 書き方が違う項目は外して、残りで動く。ファイル全体が読めないときは、設定なしで動く。外した項目と読めなかった理由は、ログに残る。

## ログ

`~/Library/Logs/PathOpen.log` に、1 回ごとの結果を 1 行ずつ残す。コピーした文字そのものは残さない (文字数と、SHA-256 の先頭 12 桁だけ)。
開いたパスも、既定では残さない。`config.json` に `"log_paths": true` と書いたときだけ残る。1MB を超えると古い分を `PathOpen.log.1` に回す。
ログの回し先 `PathOpen.log.1`・二重起動を止める `~/Library/Caches/PathOpen.lock` は、普通のファイルのときだけ消す・回す。
同じ名前のフォルダやリンクがあるときは、何も消さずに、ログ (`rotate_skipped`・`lock_not_file`) に残す (ロックはかけずに動く)。

## 開けなかったとき・動かなかったとき

- Finder で開く操作 (`open`・`open -R`) が失敗したときは、「Finder で開けませんでした。」と知らせ、ログに `open_failed` (終了値・理由) を残す。
- 120 秒たっても JS が終わらないときは止めて、「時間がかかったので、探すのを止めました。」と知らせる (一覧を出している間は数えない)。
- 知らせの画面は、閉じるまで待つ画面 (`runModal`) にしない。出したまま次のキーを押すと、結果が出なくなる。
- JS の終わりはプロセスの終わりで見る。JS が起動した物が標準出力をつかんだまま残ると、出力の終わりは来ない。
- JS の終了値: 0 = 開いた・選んだ / 4 = 見つからない・閉じた・開けなかった / 5 = JS の中のエラー。これ以外のときは、app が「うまく動きませんでした。」と知らせる。

## キーを変える・外す

メニューバーの、開いたフォルダのマーク (`menuIcon()` が描く) >「キーを変える・設定…」。キーは、2 つ以上の修飾キー (Control か Option を含む) + 英字・数字・F1〜F12。
macOS が使っている組み合わせは選べない。ほかのアプリとの重なりは、相手も排他 (`kEventHotKeyExclusive`) で登録しているときだけ分かる。
ふつうの登録をしているアプリとは黙って重なり、そのアプリの方のキーが効かなくなる (直し方は `../docs/使い方_Mac.txt` に書いてある)。
Finder で app をゴミ箱に入れても、常駐が気付いて自動起動の登録を消し、終わる (常駐していないときに捨てると、登録だけ残る)。
［この Mac から外す］で、自動起動の登録を消し、app をゴミ箱へ移す。キーの設定とログは残す。

## app の作り方

Xcode の入った Mac で動かす。

```
bash build_app.sh make ~/pathopen_work      → ~/pathopen_work/パスを開く.app
```

自分の Mac で使うだけなら、ここまででよい。ほかの人に配るときは、Developer ID の署名と公証を付ける
(付けないと、受け取った人の Mac で「開いていません」と出る)。

```
export APPLE_TEAM_ID=<チーム ID>
bash build_app.sh sign ~/pathopen_work      → ~/pathopen_work/export/パスを開く.app (記録は ~/pathopen_work/sign.log)
bash build_app.sh finish ~/pathopen_work    → ~/pathopen_work/パスを開く.zip
```

- 署名: Apple Developer Program への登録が要る。Xcode に入れた Apple ID を使うので、SSH からではなく、ログインした画面の中のターミナルで動かす。
  作った app の署名には、登録した名前とチーム ID が入り、受け取った人から見える
- 公証: App Store Connect の API キーで `notarytool` に出し、結果を app に付ける (`stapler`)。キーの置き方は `build_app.sh` の頭に書いてある
- 配るときは、bundle ID (`build_app.sh` と `PathOpen.swift` の `io.github.miyafcos.pathopen`) を自分の物に変える
- 版の番号 (`CFBundleVersion`) は作った日時 (12 桁)。入れ替えるかどうかは、この番号で決める
- アイコンは `../make_icon.py` が描く

テスト (Mac で動かす。本物のホームに触らず、画面も出さない):

```
python3 test_app_mac.py <パスを開く.app> <作業フォルダ (絶対パス・新しい名前)>
PATHOPEN_TEST=1 CFFIXED_USER_HOME=<偽のホーム> <app>/Contents/MacOS/PathOpen --selftest <絵を置くフォルダ>   (ログインした画面の中で)
```

公証していない版 (作り替えた物) にダウンロードの印を付けて動かすと、macOS の確認画面が出て止まる。テストでは印を外す。

## 初回に出るかもしれない画面 (どれも「パスを開く」の名前で出る・実機では未確認)

- 「“パスを開く”から“書類”フォルダ内のファイルにアクセスしようとしています」など: 許可を選ぶ。許可しないと、そのフォルダの中は探せない。
  app の `Info.plist` に入れた説明文 (何のために使うか) も一緒に出る。
- Dropbox や Google ドライブの中を読むとき・共有サーバーを読むときも、同じ形の画面が出ることがある。
- コピーした文字を読むときの確認 (macOS 26): 許可を選ぶ。システム設定 > プライバシーとセキュリティ の「ほかのアプリからペースト」で、あとから変えられる。
- 「バックグラウンド項目が追加されました」: 自動起動を登録した知らせ。そのままでよい。
- 許可しなかったときは、システム設定 > プライバシーとセキュリティ の「ファイルとフォルダ」などで、「パスを開く」の許可を入れ直す。

## 困ったとき

- 開かないとき: `~/Library/Logs/PathOpen.log` の最後の数行を見る。`not_found` は見つからなかった、`opened` は開いた、`picked` は一覧から選んだ、`cancelled` は一覧を閉じた、`error` は動作の失敗。
- どのパスをどう直すかを調べたいとき (開かずに候補だけ見る):
  `osascript -l JavaScript ~/'Applications/パスを開く.app/Contents/Resources/path_open_mac.js' --resolve '調べたい文字'`
  (一重引用符で囲むので、調べたい文字の中の `$` などは、そのまま渡る。文字の中に `'` があるときは、`'\''` に置き換える)
- ログの `busy` は、すでに動いていたので何もしなかった印。`json_error`・`config_invalid` は設定ファイルの書き方、`root_dead`・`dropbox_dead` は応答しない場所を飛ばした印 (どこかは `log_paths` を true にすると残る)、`open_failed` は Finder で開けなかった印、`rotate_skipped`・`lock_not_file` は同じ名前のフォルダやリンクがあって触らなかった印。
