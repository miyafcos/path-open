// パスを開く (Mac 版)。クリップボードの崩れたパスを直して、Finder で開く。
//
// 使い方 (osascript -l JavaScript path_open_mac.js ...):
//   (引数なし)                 クリップボードを読んで開く。候補が複数なら一覧を出す
//   --resolve "文字"           候補を JSON で出すだけ (開かない・画面も出さない)
//   --roots                    自動で見つけた探す場所と起点を JSON で出す
//   --open "文字"              クリップボードの代わりに、渡した文字で 1 回だけ開く
//   --worth "文字"             Command + C の 2 回押しのときに、パスとして扱うか (0〜2。worth を参照) を出すだけ
//   --host                     パスを開く.app から動かすときの入口。標準入力の 1 行目 {"text": "…", "quick": 2 回押しか} を開く文字にし、
//                              画面は自分で出さず「@UI {…}」の行で app に頼む (一覧の答えは {"pick": 番号} の 1 行で受け取る)
//   --golden テスト.json 作業フォルダ   共通テストを流して合否を出す (終了値 0 = 全件合格)
//   --dry-run (または環境変数 PATH_OPEN_DRY=1)
//                              開く・画面を出す操作をせず、結果の JSON を表示するだけ。
//                              クリップボードの代わりに環境変数 PATH_OPEN_TEXT の文字を使える (試験用)
//
// 直し方は Windows 版 (path_open_resolver.py) と同じ。ルールだけで、AI は使わない:
//   1. 引用符・かっこ・句読点・file:///・Dropbox の Web URL・全角の区切り・「>」「→」区切りを整える
//   2. / で始まるパスは、まずそのまま実在を確かめる
//   3. 会社の Dropbox のチームのフォルダ名 (ANCHORS) の階層があれば、その後ろをその下に当てる
//   4. 先頭を 1 階層ずつ削り、探す場所 (ROOTS) の下で実在するかを見る
//      (Windows のパス・他人の PC のパス・途中から始まるパスもここで当てる)
//   5. 実在する一番深いフォルダから、残りの階層を似た名前で補う (1 階層ずつ一覧)
//   6. 最初の階層の前・最後の階層の後ろに付いた文 (「資料は」「に置きました」) を外した形も試す
// 再帰では読まない。1 階層の一覧と存在確認だけ。呼び出し回数と時間に上限がある。
//
// 違う場所を自動で開かないための決まり (Windows 版と同じ):
//   - 数字・古い物や版の語・拡張子が違う似た名前は、似ていても自動では開かない (FUZZY_CAP)
//   - 時間切れ・応答しない場所で確かめられなかった所が 1 つでもあれば (clock.unknown)、末尾や似た名前で当てた物は
//     自動では開かない。書かれたパスそのもの・会社のフォルダの名前で当てた物 (firm) だけは、そのまま開く
//   - 書かれた親が 2 階層以上実在するのに、別の枝で同じ末尾が見つかった物・会社のパスが個人用 Dropbox の下で
//     見つかった物・別の行にも別の場所が書いてある物・名前を削って見つけた物 (削った文字に数字や「旧」がある) は、一覧にする
//
// 開くのはフォルダだけ。ファイル・アプリ・書類 (パッケージ)・確かめられなかった物は、
// open -R で場所を見せるだけで、開かない・実行しない。
//   - シンボリックリンクは解いた先で判定し、open には解いた先のパスを渡す
//     (/Applications/Safari.app のようにアプリへのリンクを開いて、アプリを起動しない)
//   - フォルダかどうか・パッケージかどうかのどちらかが確かめられなかった物、
//     Finder が開く物でないフォルダも、場所を見せるだけにする
// 応答しない共有サーバーで固まらないよう、/Volumes の下と設定 (config.json) で足した場所は、
// 先に /bin/test -d を別プロセスで短く動かして、返らなければ探す先から外す。
// キーを押し直して本体が 2 つ動かないよう、ロックファイル (~/Library/Caches/PathOpen.lock) を使う。
// ログにはクリップボードの文字を残さない (長さとハッシュの頭だけ)。

ObjC.import('Foundation');
ObjC.import('AppKit');
ObjC.import('stdlib');

var HOME = ObjC.unwrap($.NSHomeDirectory());
var FM = $.NSFileManager.defaultManager;
var LOG_PATH = HOME + '/Library/Logs/PathOpen.log';
var ERR_PATH = HOME + '/Library/Logs/PathOpen.err';   // エラーの記録 (大きければ回す)
var LOG_MAX_BYTES = 1000000;
var CONFIG_PATH = HOME + '/Library/Application Support/PathOpen/config.json';
var LOCK_PATH = HOME + '/Library/Caches/PathOpen.lock';
var VOLUMES_DIR = '/Volumes';
var PROBE_BIN = '/bin/test';
var MOUNT_BIN = '/sbin/mount';
var FIND_BIN = '/usr/bin/find';
var TITLE = 'パスを開く';

// 会社の Dropbox のチームのフォルダ名。この名前の階層があれば、その後ろをそのフォルダの下に当てる
// 下の 2 つは見本の名前。自分の会社の Dropbox に合わせて書き換える (Windows 版と同じ名前にする)
var ANCHOR_NAMES = ['サンプル・カンパニー山田\u3000太郎'];
var COMPANY_NAMES = ['サンプル・カンパニー合同会社'];   // 会社の Dropbox の名前。この階層があれば会社のパスと分かる
var ANCHORS = [];   // [名前, 場所] (起動時に探して入れる。--golden では共通テストの指定で置き換える)

var CALL_TIMEOUT = 3.0;      // 1 回の呼び出しの上限 (Windows 版と同じ。JXA は途中で打ち切れないので、時間の確認だけに使う)
var TOTAL_TIMEOUT = 10.0;    // 1 回の解決全体の上限
var FINISH_TIMEOUT = 2.0;    // 候補がフォルダかファイルかを確かめる上限
var PROBE_TIMEOUT = 1.5;     // /Volumes の下・設定で足した場所が応答するかを確かめる上限 (全部まとめて)
var LOCK_MAX_AGE = 600;      // 生きている相手でも、これより古いロックは取り直す (秒。止まったままの本体で永久に塞がらないため)
var MAX_DROPBOX_CHILDREN = 50;   // Dropbox の 1 階層下で探す場所にするフォルダの数の上限
var MAX_CALLS = 400;         // 1 回の解決で出すファイルシステム呼び出しの上限
var MAX_SUFFIX = 12;         // 先頭を削って当てるときに使う、後ろからの階層の数
var MAX_VARIANTS = 24;
var MAX_CANDIDATES = 9;
var MAX_BASES = 4;           // 似た名前で補う出発点の数
var MAX_PARTIALS = 3;
var FUZZY_MIN = 0.6;
var AUTO_OPEN_SCORE = 0.85;
var WEAK_SUFFIX_SCORE = 0.8; // 弱い場所で後ろの 2 階層だけ一致
var WEAK_SCORE = 0.7;        // 名前の前の部分だけ一致・最後の名前だけ一致
var MAX_LINES = 5;
var MAX_SCAN_LINES = 200;
var MAX_TEXT = 4000;
var MAX_TAIL = 1000;         // 上限を超える長い文では、最後のこの文字数の中の切れていない行も見る (本文の末尾に貼ったパス)
var FUZZY_CAP = 0.8;         // 数字・版の語・拡張子が違う似た名前は、ここまで (自動では開かない)
var MAX_FUZZY_NAMES = 20000; // 似た名前を比べる 1 フォルダの名前の数の上限
var UNSURE_NOTE = '応答の遅い場所があったため、確かめてから開きます';
var DEAD_MAIN = 0;            // 応答しなくて探す場所に入れられなかった Dropbox の数 (start() が入れる)
var DEAD_PATHS = [];          // 応答しない共有・ディスクを指すリンク (discover() が入れる。たどらない)
var LOG_PATHS = false;        // config.json の log_paths が true なら、開いたパスもログに残す (ふだんは残さない)
var CLOUD_RE = /dropbox|googledrive|onedrive|マイドライブ|my drive/i;
// 同期先の一番上のフォルダの名前 (「印刷Dropbox資料」のように途中に入っているだけの物は違う)
var SYNC_ROOT_RE = /^(?:(?:.*\s)?dropbox(?:\s?\(.*\))?|dropbox-.+|(?:google\s?drive|onedrive)(?:\s?-.+)?|マイドライブ|my drive|共有ドライブ|shared drives|cloudstorage)$/i;
var PERSONAL_DROPBOX = [];   // info.json で個人用 (personal) と書かれた Dropbox の場所 (start() が入れる)
var FIRM_NOW = [];           // 今の会社用 (business) の Dropbox の場所。応答しない物を含む (start() が入れる)

var ALIASES = {'my drive': 'マイドライブ', 'shared drives': '共有ドライブ'};

// ---------------------------------------------------------------- 画面に出す・ログ

function out(s) {
  $.NSFileHandle.fileHandleWithStandardOutput.writeData($(s + '\n').dataUsingEncoding($.NSUTF8StringEncoding));
}

function two(n) { return (n < 10 ? '0' : '') + n; }

function nowIso() {
  var d = new Date();
  return d.getFullYear() + '-' + two(d.getMonth() + 1) + '-' + two(d.getDate()) + 'T' +
    two(d.getHours()) + ':' + two(d.getMinutes()) + ':' + two(d.getSeconds());
}

function utf8Bytes(s) {
  var o = [];
  for (var i = 0; i < s.length; i++) {
    var c = s.charCodeAt(i);
    if (c >= 0xD800 && c <= 0xDBFF && i + 1 < s.length) {
      var d = s.charCodeAt(i + 1);
      if (d >= 0xDC00 && d <= 0xDFFF) { c = 0x10000 + ((c - 0xD800) << 10) + (d - 0xDC00); i++; } else { c = 0xFFFD; }
    } else if (c >= 0xD800 && c <= 0xDFFF) { c = 0xFFFD; }
    if (c < 0x80) o.push(c);
    else if (c < 0x800) o.push(0xC0 | (c >> 6), 0x80 | (c & 63));
    else if (c < 0x10000) o.push(0xE0 | (c >> 12), 0x80 | ((c >> 6) & 63), 0x80 | (c & 63));
    else o.push(0xF0 | (c >> 18), 0x80 | ((c >> 12) & 63), 0x80 | ((c >> 6) & 63), 0x80 | (c & 63));
  }
  return o;
}

var SHA_K = [
  0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
  0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
  0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
  0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
  0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
  0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
  0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
  0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2];

function sha256hex(str) {
  var bytes = utf8Bytes(str);
  var bitLen = bytes.length * 8;
  bytes.push(0x80);
  while (bytes.length % 64 !== 56) bytes.push(0);
  var hi = Math.floor(bitLen / 4294967296), lo = bitLen >>> 0;
  bytes.push((hi >>> 24) & 255, (hi >>> 16) & 255, (hi >>> 8) & 255, hi & 255,
             (lo >>> 24) & 255, (lo >>> 16) & 255, (lo >>> 8) & 255, lo & 255);
  var H = [0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19];
  function rotr(x, n) { return (x >>> n) | (x << (32 - n)); }
  for (var off = 0; off < bytes.length; off += 64) {
    var w = [];
    for (var t = 0; t < 16; t++) {
      w[t] = ((bytes[off + 4 * t] << 24) | (bytes[off + 4 * t + 1] << 16) | (bytes[off + 4 * t + 2] << 8) | bytes[off + 4 * t + 3]) | 0;
    }
    for (t = 16; t < 64; t++) {
      var s0 = rotr(w[t - 15], 7) ^ rotr(w[t - 15], 18) ^ (w[t - 15] >>> 3);
      var s1 = rotr(w[t - 2], 17) ^ rotr(w[t - 2], 19) ^ (w[t - 2] >>> 10);
      w[t] = (w[t - 16] + s0 + w[t - 7] + s1) | 0;
    }
    var a = H[0], b = H[1], c = H[2], d = H[3], e = H[4], f = H[5], g = H[6], h = H[7];
    for (t = 0; t < 64; t++) {
      var S1 = rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25);
      var ch = (e & f) ^ (~e & g);
      var t1 = (h + S1 + ch + SHA_K[t] + w[t]) | 0;
      var S0 = rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22);
      var maj = (a & b) ^ (a & c) ^ (b & c);
      var t2 = (S0 + maj) | 0;
      h = g; g = f; f = e; e = (d + t1) | 0; d = c; c = b; b = a; a = (t1 + t2) | 0;
    }
    H = [(H[0] + a) | 0, (H[1] + b) | 0, (H[2] + c) | 0, (H[3] + d) | 0,
         (H[4] + e) | 0, (H[5] + f) | 0, (H[6] + g) | 0, (H[7] + h) | 0];
  }
  return H.map(function (x) { return ('00000000' + (x >>> 0).toString(16)).slice(-8); }).join('');
}

// ログにはクリップボードの文字を残さない (パスワードの可能性がある)。長さとハッシュの頭だけ。
function textDigest(text) {
  return {len: Array.from(text).length, sha256: sha256hex(text).slice(0, 12)};
}

// 場所の種類 (リンクをたどらずに見る): 'file' = 普通のファイル / 'dir' = フォルダ / 'link' = リンク / 'other' = そのほか / '' = 無い・見えない
function fileKind(path) {
  try {
    var a = FM.attributesOfItemAtPathError($(path), $());
    if (!a || a.isNil()) return '';
    var t = ObjC.unwrap(a.objectForKey('NSFileType'));
    if (t === 'NSFileTypeRegular') return 'file';
    if (t === 'NSFileTypeDirectory') return 'dir';
    if (t === 'NSFileTypeSymbolicLink') return 'link';
    return 'other';
  } catch (e) { return ''; }
}

// 普通のファイルのときだけ消す (フォルダ・リンクはフォルダごと消すことになるので、渡さない)。消したら true
function removeRegularFile(path) {
  if (fileKind(path) !== 'file') return false;
  return !!FM.removeItemAtPathError($(path), $());
}

// 大きくなったログ (自分のログ・エラーの記録) を .1 に回す。古い .1 は、普通のファイルのときだけ消す。
// ログやその .1 がフォルダ・リンクのときは、何も消さず・回さず、ログに残す (ログ自体が書けないときは残せない)
var IN_ROTATE = false;
function rotateIfBig(path) {
  try {
    var kind = fileKind(path);
    if (kind === '') return;
    if (kind !== 'file') { rotateSkipped(path, kind); return; }
    var attrs = FM.attributesOfItemAtPathError($(path), $());
    var size = Number(ObjC.unwrap(attrs.objectForKey('NSFileSize')));
    if (size > LOG_MAX_BYTES) {
      var old = fileKind(path + '.1');
      if (old !== '' && old !== 'file') { rotateSkipped(path + '.1', old); return; }
      if (old === 'file') removeRegularFile(path + '.1');   // 自分の古いログ (.1) だけ
      FM.moveItemAtPathToPathError($(path), $(path + '.1'), $());
    }
  } catch (e) { /* 回せなくても動かす */ }
}

function rotateSkipped(path, kind) {
  if (IN_ROTATE) return;
  IN_ROTATE = true;
  try { log('rotate_skipped', {path: path, kind: kind, reason: '普通のファイルではないので、触らない'}); } finally { IN_ROTATE = false; }
}

function log(event, kw) {
  try {
    var row = {at: nowIso(), event: event};
    for (var k in (kw || {})) {
      // 案件名や氏名が入るパスは、config.json で log_paths を true にした Mac だけ残す
      if (!LOG_PATHS && (k === 'path' || k === 'paths' || k === 'cands' || k === 'picked')) continue;
      row[k] = kw[k];
    }
    FM.createDirectoryAtPathWithIntermediateDirectoriesAttributesError(HOME + '/Library/Logs', true, $(), $());
    rotateIfBig(LOG_PATH);
    if (!FM.fileExistsAtPath(LOG_PATH)) $('').writeToFileAtomicallyEncodingError(LOG_PATH, true, $.NSUTF8StringEncoding, $());
    var fh = $.NSFileHandle.fileHandleForWritingAtPath(LOG_PATH);
    if (!fh) return;
    // JXA では、引数の無い Objective-C のメソッドは「()」を付けずに呼ぶ
    fh.seekToEndOfFile;
    fh.writeData($(JSON.stringify(row) + '\n').dataUsingEncoding($.NSUTF8StringEncoding));
    fh.closeFile;
  } catch (e) { /* ログが書けなくても動かす */ }
}

function stdAdditions() {
  var app = Application.currentApplication();
  app.includeStandardAdditions = true;
  return app;
}

// 画面 (知らせ・一覧) を出す前に、必ずこれで前に出す。前に出せなくても画面は出す (出せなかった記録だけ残す)
function bringToFront(app) {
  try { app.activate(); } catch (e) { log('activate_failed', {err: String(e).slice(0, 200)}); }
}

// パスを開く.app から動かしているとき (--host)。標準入力から 1 行 (1 つの JSON) を読む。読めなければ空の物
var HOST = false;
function readHostLine() {
  var data = $.NSMutableData.data;
  var h = $.NSFileHandle.fileHandleWithStandardInput;
  for (;;) {
    var d = h.availableData;
    if (Number(d.length) === 0) break;   // app が終わった
    data.appendData(d);
    var s = ObjC.unwrap($.NSString.alloc.initWithDataEncoding(data, $.NSUTF8StringEncoding));
    if (typeof s === 'string' && s.indexOf('\n') >= 0) {
      try { return JSON.parse(s.split('\n')[0]) || {}; } catch (e) { break; }
    }
  }
  return {};
}

function message(text) {
  // 試験用: PATH_OPEN_NOUI=1 のときは、画面を出さず、出すはずだった文を表示するだけ
  if (HOST) { out('@UI ' + JSON.stringify({kind: 'alert', text: text})); return; }
  if (envGet('PATH_OPEN_NOUI') === '1') { out('[画面] ' + text); return; }
  var app = stdAdditions();
  bringToFront(app);
  app.displayAlert(TITLE, {message: text, as: 'informational'});
}

function short(s, n) {
  n = n || 160;
  s = s.split(/\s+/).filter(function (x) { return x; }).join(' ');
  var a = Array.from(s);
  return a.length <= n ? s : a.slice(0, n - 1).join('') + '…';
}

function readClipboard() {
  var s = ObjC.unwrap($.NSPasteboard.generalPasteboard.stringForType($.NSPasteboardTypeString));
  return typeof s === 'string' ? s : '';
}

// macOS 26 の「ほかのアプリからペースト」の設定値 (NSPasteboard.accessBehavior)。読めなければ null。
// クリップボードの中身は読まない。空だったときのログに、番号だけ残す
function pasteAccessBehavior() {
  try {
    var v = Number($.NSPasteboard.generalPasteboard.accessBehavior);
    return isNaN(v) ? null : v;
  } catch (e) { return null; }
}

// この設定が無い macOS では空にする
var PASTE_HINT = pasteAccessBehavior() === null ? '' : '\nコピーしたのにこの画面が出るときは、「システム設定」の「プライバシーとセキュリティ」にある「ほかのアプリからペースト」で、「パスを開く」を許可してください。';

function envGet(name) {
  var v = $.NSProcessInfo.processInfo.environment.objectForKey(name);
  var s = ObjC.unwrap(v);
  return typeof s === 'string' ? s : '';
}

// ---------------------------------------------------------------- 文字の整形

var SEP_CHARS_RE = /[\\\/￥＼／]/;
// パスの部分は改行で切る。画面に出る形の URL は名前の空白がそのまま入るので、空白では切らない
// (後ろに続く文は、最後の階層の後ろを削る形 (tailCuts) で外れる)
var DROPBOX_RE = /https?:\/\/(?:www\.)?dropbox\.com\/home(\/[^\r\n?#]*)?(\?[^\r\n#]*)?/i;
var GT_RE_G = /\s*[>＞›»]\s*/g;   // 「業務関係 > 数学」の区切り。名前の中によくある「→」は入れない
var NAME_TAIL_RE = /[_＿]|[（(]\s*(?:旧|新|控|old|copy|コピー)/i;   // 文ではなく、名前の続きと分かる文字
var PERCENT_RE = /%[0-9a-f]{2}/i;   // URL の書き方の文字 (「100%完了」の % は違う)
var URL_RE = /[a-z][a-z0-9+.-]*:\/\//i;
var QUOTED_RE = /[「『“"`]([^「」『』“”"`\n]{3,})[」』”"`]/g;
var ARROW_RE = /\s*(?:→|⇒|>|＞|›|»)\s*/;
var ARROW_RE_G = /\s*(?:→|⇒|>|＞|›|»)\s*/g;
var ARROW_LINE_RE = /[^\s→⇒>＞›»]\s*(?:→|⇒|>|＞|›|»)\s*[^\s→⇒>＞›»]/;   // 両側に文字がある矢印
// 矢印の後ろが別の絶対パスの始まり (「X:\旧 → X:\新」は 2 つのパス)
var ARROW_ABS_RE = /\s*(?:→|⇒|>|＞|›|»)\s*(?=[「『"]?(?:[A-Za-z]:[\\\/¥￥＼／]|\\\\|\/Users\/|\/Volumes\/|~\/|[a-z]{3,5}:\/\/))/i;
// 箇条書きの番号 (「1. 」「(1) 」「【1】」「A. 」) と、頭の記号 (「▼」「※」「#」)
var LIST_MARK_RE = /^(?:[(（\[【]?\d{1,3}[.)．）\]】](?!\d)|[(（\[【][A-Za-zＡ-Ｚ][)）\]】]|[A-Za-zＡ-Ｚ][.．)）]|[①-⑳]|[^\p{L}\p{N}_\s「『（(【\[<＜{%~.]+)\s*/u;
var DRIVE_HEAD_RE = /^[A-Za-z]:[\\\/¥￥＼／]/;
var QUOTES = '"\'`“”‘’';
var PAIR_LIST = [['(', ')'], ['（', '）'], ['[', ']'], ['【', '】'], ['「', '」'], ['『', '』'], ['<', '>'], ['＜', '＞'], ['{', '}']];
var PAIRS = {};
var CLOSERS = {};
PAIR_LIST.forEach(function (p) { PAIRS[p[0]] = p[1]; CLOSERS[p[1]] = p[0]; });
var TRAIL_PUNCT = '。、，．,.;；:：!！?？';
var LEAD_BULLETS = '-*・>→▶●■◆ \t\u3000';
var PARTICLES = 'はのにをがでへもと';
var HEAD_CUT_MARKS = ' \u3000:：、。)）」』】]>＞→' + PARTICLES;
var TAIL_CUT_MARKS = ' \u3000:：、。' + PARTICLES;
var SENTENCE_MARKS = 'はにをがでへも、。:：';   // ここで名前につながっていれば、名前の一部ではなく文

// 区切りは内部で「/」にそろえる。ASCII 側は名前の中の全角「／」を残す
var ASCII_SEPS = {'\\': '/', '¥': '/'};
var WIDE_SEPS = {'\\': '/', '¥': '/', '／': '/', '＼': '/', '￥': '/'};

function translate(s, table) {
  var o = '';
  for (var i = 0; i < s.length; i++) {
    var ch = s[i];
    o += Object.prototype.hasOwnProperty.call(table, ch) ? table[ch] : ch;
  }
  return o;
}

function lstripSet(s, set) {
  var i = 0;
  while (i < s.length && set.indexOf(s[i]) >= 0) i++;
  return s.slice(i);
}
function rstripSet(s, set) {
  var j = s.length;
  while (j > 0 && set.indexOf(s[j - 1]) >= 0) j--;
  return s.slice(0, j);
}
function stripSet(s, set) { return rstripSet(lstripSet(s, set), set); }
function count(s, sub) { return s.split(sub).length - 1; }

function uniq(a) {
  var seen = {}, o = [];
  a.forEach(function (x) { if (!Object.prototype.hasOwnProperty.call(seen, x)) { seen[x] = 1; o.push(x); } });
  return o;
}

function balanced(s) {
  var stack = [];
  for (var i = 0; i < s.length; i++) {
    var ch = s[i];
    if (Object.prototype.hasOwnProperty.call(PAIRS, ch)) stack.push(ch);
    else if (Object.prototype.hasOwnProperty.call(CLOSERS, ch)) {
      if (!stack.length || stack[stack.length - 1] !== CLOSERS[ch]) return false;
      stack.pop();
    }
  }
  return stack.length === 0;
}

function stripWrappers(s) {
  var prev = null;
  while (s !== prev) {
    prev = s;
    s = stripSet(s, ' \t\u3000');
    s = stripSet(s, QUOTES);
    s = lstripSet(s, LEAD_BULLETS);
    s = rstripSet(s, TRAIL_PUNCT);
    // 全体を囲むかっこ (中の対応が取れているときだけ)
    if (s.length >= 2 && Object.prototype.hasOwnProperty.call(PAIRS, s[0]) &&
        s.slice(-PAIRS[s[0]].length) === PAIRS[s[0]] && balanced(s.slice(1, -1))) {
      s = s.slice(1, -1);
      continue;
    }
    for (var k = 0; k < PAIR_LIST.length; k++) {
      var op = PAIR_LIST[k][0], cl = PAIR_LIST[k][1];
      if (s.indexOf(op) === 0 && count(s, op) > count(s, cl)) s = s.slice(op.length);
      if (s.length >= cl.length && s.slice(-cl.length) === cl && count(s, cl) > count(s, op)) s = s.slice(0, -cl.length);
    }
  }
  return s;
}

function unquote(s) {
  return s.replace(/(?:%[0-9A-Fa-f]{2})+/g, function (m) {
    try { return decodeURIComponent(m); } catch (e) { return m; }
  });
}

// 「A:\」の前が英字でない所を探す (先読みの後ろ向き検索を使わない)
function driveIndex(s) {
  var re = /([A-Za-z]):[\\\/¥￥＼／]/g, m;
  while ((m = re.exec(s)) !== null) {
    if (m.index === 0 || !/[A-Za-z]/.test(s[m.index - 1])) return m.index;
  }
  return -1;
}

function fileUrlMatch(s) {
  var re = /file:(\/{2,})/gi, m;
  while ((m = re.exec(s)) !== null) {
    if (m.index === 0 || !/[A-Za-z]/.test(s[m.index - 1])) return {start: m.index, end: m.index + m[0].length, slashes: m[1].length};
  }
  return null;
}

// 1 行からパスらしい部分を切り出す。パスにならない URL は null。
function cutLine(line) {
  line = line.trim();
  if (!line) return null;
  var fu = fileUrlMatch(line);
  if (fu) {
    var rest = unquote(line.slice(fu.end)), slashes = fu.slashes;
    if (slashes === 2 && /^localhost[\\\/]/i.test(rest)) {   // 手元の場所 (file:/// と同じ)
      rest = rest.slice('localhost'.length).replace(/^[\\\/]+/, ''); slashes = 3;
    } else if (slashes === 3 && rest.indexOf('\\\\') !== 0) {   // 区切りが重なっていても、共有の名前 (\\…) にしない
      rest = rest.replace(/^[\\\/]+/, '');
    }
    if (DRIVE_HEAD_RE.test(rest) || rest.indexOf('\\\\') === 0) {
      /* file:///C:/… と file:///\\server\… はそのまま */
    } else if (slashes === 2 || (slashes >= 4 && !/^(?:users|volumes)\//i.test(rest))) {
      rest = '\\\\' + rest;   // file://server/share・file:////server/share (Windows の共有の書き方)
    } else {
      rest = '/' + rest;   // file:///Users/… は、この Mac のパス。共有の名前にしない (知らない相手へつながないため)
    }
    return stripWrappers(rest);
  }
  var sm = /(?:^|[^A-Za-z])(?:smb|cifs):\/\/(\S+)/i.exec(line);   // smb://server/share/… も UNC と同じに扱う
  if (sm) {
    var hostRest = unquote(sm[1]).replace(/^\/+/, '');
    var slash = hostRest.indexOf('/');
    var host = slash < 0 ? hostRest : hostRest.slice(0, slash);
    host = host.slice(host.lastIndexOf('@') + 1);   // ユーザー名・パスワードの部分は捨てる
    return stripWrappers('\\\\' + host + (slash < 0 ? '' : hostRest.slice(slash)));
  }
  var di = driveIndex(line);
  if (di >= 0) return stripWrappers(line.slice(di));
  if (URL_RE.test(line)) return null;
  var i = line.indexOf('\\\\');
  if (i >= 0) return stripWrappers(line.slice(i));
  var marks = ['/Users/', '/Volumes/', '~/'];
  for (var k = 0; k < marks.length; k++) {
    i = line.indexOf(marks[k]);
    if (i >= 0) return stripWrappers(line.slice(i));
  }
  return stripWrappers(line);
}

// {drive: 取り除いた Windows のドライブ・UNC の頭, abs: / で始まる Mac のパスか, comps: 階層,
//  share: UNC のときの共有名 (無ければ空)}
function split(s, table) {
  s = translate(s, table).replace(/\u0000/g, '');
  if (s === '~' || s.indexOf('~/') === 0) s = HOME + s.slice(1);
  var drive = '', abs = false, share = '', rest;
  if (s.indexOf('//') === 0) {               // \\server\share\… (Windows の UNC)
    var parts = s.slice(2).split('/').filter(function (x) { return x; });
    if (parts.length >= 2) { drive = '//' + parts[0] + '/' + parts[1]; share = parts[1]; rest = parts.slice(2); } else { rest = parts; }
  } else {
    var m = /^([A-Za-z]):/.exec(s);
    if (m) { drive = m[1].toUpperCase() + ':'; s = s.slice(2); } else if (s.charAt(0) === '/') { abs = true; }
    rest = s.split('/');
  }
  var comps = [];
  rest.forEach(function (c0) {
    var c = stripSet(c0, ' \t\u3000');
    if (c === '' || c === '.') return;
    if (c === '..') { if (comps.length) comps.pop(); return; }
    comps.push(c);
  });
  // src: 何行目 (と何番目の引用) から作ったか / pathlike: 区切り・ドライブ・URL のある行から作ったか /
  // dropped: 名前の前後から削った文字 (助詞でつながる文は入れない) /
  // literal: 「→」「>」を区切りに読み替える前の、書かれたままの形 / url: Dropbox の URL から作った /
  // more: 後ろから削った文字が、別の物の名前の続き (「問題集の解答」の「の解答」) / cut: 前後の文を外した形
  // (parseVariants・cutVariants が入れる)。src は "行:"、引用なら "行:q0"、矢印の左右なら "行:s0"
  return {drive: drive, abs: abs, comps: comps, share: share, src: '', pathlike: true, dropped: '', literal: false, url: false, more: false, cut: false};
}

function copyOf(p, over) {
  var o = {};
  for (var k in p) o[k] = p[k];
  for (var k2 in over) o[k2] = over[k2];
  return o;
}

// My Drive → マイドライブ のように読み替えた形 (元の形のあとに試す。英語表示の Mac では元の形が実在する)
function aliased(p) {
  var changed = false;
  var comps = p.comps.map(function (c) {
    var k = c.toLowerCase();
    if (!Object.prototype.hasOwnProperty.call(ALIASES, k)) return c;
    changed = true;
    return ALIASES[k];
  });
  return changed ? copyOf(p, {comps: comps}) : null;
}

// UNC (\\server\共有\資料) の共有名を残した形 (共有/資料)。マウントした共有の名前や、フォルダの名前に当てる
function withShare(p) {
  if (!p.drive || !p.share) return null;
  return copyOf(p, {drive: '', abs: false, comps: [p.share].concat(p.comps), share: ''});
}

// ターミナルで貼る形 (Application\ Support・My\ Folder\ \(2024\)) の「\」を外した形
// 「/」か「~/」で始まる行は、シェルの特別な文字の前の「\」をすべて外す。
// ほかの行 (相対パス) は、「\」+ 空白が入っているときだけ (Windows のパスの「\(」を壊さないため)
var SHELL_ESC_RE = /\\([ \t()\[\]{}'"&;#!$`*?<>|~^,=%@])/g;
function shellUnescaped(s) {
  var unixLike = s.charAt(0) === '/' || s.indexOf('~/') === 0;
  if (!unixLike && (DRIVE_HEAD_RE.test(s) || s.indexOf('\\\\') === 0 || !/\\[ \t]/.test(s))) return null;
  var u = s.replace(SHELL_ESC_RE, '$1');
  return u !== s ? u : null;
}

// 「場所：業務関係/数学」の「場所：」を外した形 (区切りの前にあるときだけ)
function labelStripped(s) {
  var m = /^([^\\\/／＼￥:：]{1,12})[:：]\s*(.+)$/.exec(s);
  if (m && !/^[A-Za-z]$/.test(m[1])) return m[2];
  return null;
}

// 最初の階層の前に付いた文字 (「資料は」「1. 」「場所 」) を外した形と、外した文字。
// 探す場所の直下にある名前 (known) になる物を先に、あとは長い順に、3 つまで。
// 箇条書きの番号と、助詞・コロンでつながる文は、名前の一部ではないので外した文字を空にする
function headCuts(name, known) {
  var got = [], seen = {};
  function push(x, d) {
    if (Object.prototype.hasOwnProperty.call(seen, x)) return;
    seen[x] = 1;
    if (Array.from(x).length >= 2 && x !== name) got.push([x, d]);
  }
  var m = LIST_MARK_RE.exec(name);
  if (m) push(stripSet(name.slice(m[0].length), ' \u3000'), '');
  for (var i = 0; i < name.length; i++) {
    if (HEAD_CUT_MARKS.indexOf(name[i]) < 0) continue;
    var cut = stripSet(name.slice(0, i + 1), ' \u3000');
    var last = cut.slice(-1);
    var plain = !stripSet(cut, '>＞→・-* \u3000') || (SENTENCE_MARKS + '」』').indexOf(last) >= 0;   // 「進行中（旧） >」は残す
    plain = plain && !ARROW_LINE_RE.test(cut);   // 「業務関係 > 数学、記録ノート」の左は、別のパス
    push(stripSet(name.slice(i + 1), ' \u3000'), plain ? '' : cut);
  }
  function isKnown(x) { return known && Object.prototype.hasOwnProperty.call(known, nameKey(x)) ? 1 : 0; }
  return got.map(function (x, i) { return {x: x, i: i, k: isKnown(x[0])}; })
    .sort(function (a, b) { return b.k - a.k || b.x[0].length - a.x[0].length || a.i - b.i; }).map(function (t) { return t.x; }).slice(0, 3);
}

// 最後の階層の後ろに付いた文 (「に置きました」) を外した形。名前の中より文の中に切れ目が多いので、短い方から 4 つと
// 長い方から 2 つまでを、長い順に返す (longest を渡すと、長い方からその数だけ)
function tailCuts(name, longest) {
  var out = [];
  for (var i = 0; i < name.length; i++) {
    if (TAIL_CUT_MARKS.indexOf(name[i]) >= 0 && i >= 2) out.push(stripSet(name.slice(0, i), ' \u3000'));
  }
  out = uniq(out).filter(function (x) { return Array.from(x).length >= 2 && x !== name; });
  out.sort(function (a, b) { return b.length - a.length; });
  if (longest) return out.slice(0, longest);
  return out.length <= 6 ? out : out.slice(0, 2).concat(out.slice(-4));
}

// 名前の後ろから削った文字。「…に置きました」のように助詞でつながる文なら空。
// 「。_v9」や、「先方に送付_v2」の「に送付_v2」のように、名前の続きで版が付く物は残す
function afterName(cut) {
  var f = stripSet(cut, ' \u3000').charAt(0);
  return f && SENTENCE_MARKS.indexOf(f) >= 0 && !(droppedMatters(cut) && ('、。:：'.indexOf(f) >= 0 || NAME_TAIL_RE.test(cut))) ? '' : cut;
}

function cutVariants(p, known) {
  if (!p.comps.length) return [];
  var first = p.comps[0], last = p.comps[p.comps.length - 1];
  var heads = (p.drive || p.abs) ? [] : headCuts(first, known);
  var tails = tailCuts(last);
  var out = [];
  // tail: 最後の階層の後ろを削った形のとき、残した名前 / head: 最初の階層の前から削った文字
  function mk(comps, tail, head) {
    var cut = tail ? afterName(last.slice(tail.length)) : '';
    return copyOf(p, {comps: comps, dropped: [head || '', cut, p.dropped].filter(function (x) { return x; }).join(' '),
                      more: p.more || anotherFollows(cut), cut: true});
  }
  if (p.comps.length === 1) {   // 区切りの無い 1 行は、長い方からだけ (「数学の資料は 共有資料 に置きました」で「数学」を開かない)
    return heads.map(function (h) { return mk([h[0]], '', h[1]); }).concat(tailCuts(last, 3).map(function (x) { return mk([x], x); }));
  }
  var mid = p.comps.slice(1, -1);
  heads.forEach(function (h) { out.push(mk([h[0]].concat(mid, [last]), '', h[1])); });
  tails.forEach(function (t) { out.push(mk([first].concat(mid, [t]), t)); });
  heads.forEach(function (h) { tails.forEach(function (t) { out.push(mk([h[0]].concat(mid, [t]), t, h[1])); }); });
  return out;
}

function form(text, sub, more) { return copyOf({form: text, q: sub || '', dropped: '', literal: false, url: false, more: false, cut: false}, more || {}); }

// % で書かれた URL の終わりまで。生の空白で終わり、全角の空白は、その先に % が無いときだけ終わりとみなす
// (前の方の名前だけが、% にならずに入っていることがある)
function urlPart(s) {
  s = s.split(/[ \t]/)[0];
  var m = /^.*%[0-9a-f]{2}[^\u3000]*/i.exec(s);
  return m ? m[0] : s;
}

// Dropbox の URL から作る形。画面に出る形の URL は名前の空白がそのまま入るので、全部を先に、空白で切った形をあとに試す。
// % で書かれた URL に生の空白は入らないので、そこで終わり
function dropboxForms(m, sub) {
  var raw = m[1] || '', query = m[2] || '';
  if (PERCENT_RE.test(raw) && urlPart(raw) !== raw) { raw = urlPart(raw); query = ''; }
  var path = stripSet(unquote(raw), '/ \u3000');
  var got = /[?&]preview=([^&]*)/i.exec(query);   // ほかの値の % に左右されないよう、この値だけを読む
  var preview = got ? got[1].trim() : '';
  if (PERCENT_RE.test(preview)) preview = urlPart(preview);
  if (!/[ \t]/.test(preview)) preview = preview.replace(/\+/g, ' ');   // 生の空白が無ければ URL の書き方で、「+」は空白のこと
  preview = unquote(preview).trim();
  if (!path && !preview) return [];
  var head = preview ? path + '/' : '', tail = preview || path;
  var cuts = [], re = /\s+/g, x;
  while ((x = re.exec(tail)) !== null) cuts.push(x.index);
  return [form(stripSet(head + tail, '/'), sub, {url: true})].concat(cuts.slice(-4).reverse().map(function (i) {
    return form(stripSet(head + tail.slice(0, i), '/'), sub, {url: true, dropped: afterName(tail.slice(i)), more: anotherFollows(tail.slice(i)), cut: true});
  }));
}

// 引用を見ずに、1 つのまとまりから作る形
function plainForms(ln, sub) {
  var m = DROPBOX_RE.exec(ln);
  if (m) return dropboxForms(m, sub);
  var s = cutLine(ln), out = [];
  if (!s) return out;
  var unesc = shellUnescaped(s);
  if (unesc) out.push(form(unesc, sub));   // ターミナル形式のエスケープを外した形を先に試す
  if (ARROW_LINE_RE.test(s)) {
    // 「業務関係 > 数学」のほか「X:\業務関係 > 数学\13_…」(区切りと「>」が混ざった物) も区切りとして読み、元の形より先に試す
    // (元の形だと「数学 > 13_…」の前だけが似た名前で当たるため)。「業務関係/数学 → 業務関係/英語」のような
    // 2 つのパスのこともあるので、矢印の左右も別のパスとして試す (片方だけでは、自動で開く理由にしない)
    out.push(form(s.replace(ARROW_RE_G, '/'), sub));
    var halves = s.split(ARROW_RE_G).filter(function (h) { return SEP_CHARS_RE.test(h); });
    if (halves.length > 1 && !sub) halves.forEach(function (h, k) {
      out.push(form(h, 's' + k, {dropped: ' > ' + halves.filter(function (_x, i) { return i !== k; }).join(' > ')}));
    });
    out.push(form(s, sub, {literal: true}));
    // 「業務関係 > 甲社様→乙社」は、「→」を名前の一部とも読む
    if (/[>＞›»]/.test(s) && /[→⇒]/.test(s)) out.push(form(s.replace(GT_RE_G, '/'), sub, {literal: true}));
  } else {
    out.push(form(s, sub));
  }
  var lab = labelStripped(s);
  if (lab) out.push(form(lab, sub));
  return out;
}

// 1 行から試す形を作る。{form: 形, q: 出どころ, …} の並びで、出どころは引用なら 'q0'・'q1'…、矢印の左右なら 's0'・'s1'…、行全体なら ''
function formsOfLine(ln) {
  var forms = [];
  var re = new RegExp(QUOTED_RE.source, 'g'), m, k = 0;
  // 「…」や `…` の中に区切り (か矢印) があれば、その中身を先に試す
  while ((m = re.exec(ln)) !== null) {
    if (SEP_CHARS_RE.test(m[1]) || ARROW_LINE_RE.test(m[1])) forms = forms.concat(plainForms(m[1], 'q' + k));
    k++;
  }
  var outside = ln.replace(new RegExp(QUOTED_RE.source, 'g'), '');
  if (forms.length && !SEP_CHARS_RE.test(outside) && !ARROW_LINE_RE.test(outside)) return forms;   // 「…」の外にはパスが無い。行全体を 1 つのパスとして読むと、別の場所に当たることがある
  var parts = ln.split(ARROW_ABS_RE).filter(function (x) { return SEP_CHARS_RE.test(x); });
  if (parts.length > 1) {   // 「X:\旧 → X:\新」
    parts.forEach(function (x, i) { forms = forms.concat(plainForms(x, 's' + i)); });
    return forms;
  }
  return forms.concat(plainForms(ln, ''));
}

function lineRank(ln) {
  if (driveIndex(ln) >= 0 || ln.indexOf('\\\\') >= 0 || DROPBOX_RE.test(ln) || fileUrlMatch(ln)) return 0;
  if (SEP_CHARS_RE.test(ln) || ARROW_LINE_RE.test(ln)) return 1;
  return 2;
}

// クリップボードの文字から、試す順に分解したパスを返す (元の形がすべて先・削った形があと)。
// known: 探す場所の直下にある名前 (nameKey)。前に付いた文を外すときに、どこで切るかの手がかりにする
function parseVariants(text, known) {
  text = text.replace(/\r\n/g, '\n').replace(/\r/g, '\n');
  var lines = text.split('\n').slice(0, MAX_SCAN_LINES);
  var cps = Array.from(text);   // 文字数は Python 版と同じく、サロゲートペアを 1 文字と数える
  if (cps.length > MAX_TEXT) {
    // 上限で切った最後の行は途中で切れたパスかもしれない (親を完全な指定として開かないよう、捨てる)。
    // その代わり、本文の最後の切れていない行 (MAX_TAIL 文字の中) も見る
    var cut = cps.lastIndexOf('\n', MAX_TEXT - 1);
    var head = cut > 0 ? cps.slice(0, cut).join('') : '';
    var start = Math.max(cps.length - MAX_TAIL, cut + 1);   // 前の部分と重ねない (同じ行が行数の上限を使わないように)
    if (start > 0 && cps[start - 1] !== '\n') { var nl = cps.indexOf('\n', start); start = nl < 0 ? cps.length : nl + 1; }
    var tail = cps.slice(start).join('');
    lines = (head ? head.split('\n') : []).slice(0, MAX_SCAN_LINES).concat(tail ? tail.split('\n') : []);
  }
  // i は空の行も数えた行の番号 (別々の行のパスを見分ける src に使う)
  var numbered = [];
  lines.forEach(function (x, i) {
    var ln = x.trim();
    if (ln) numbered.push({ln: ln.normalize('NFC'), i: i});
  });
  numbered = numbered.map(function (t) { return {ln: t.ln, i: t.i, r: lineRank(t.ln)}; })
    .sort(function (a, b) { return a.r - b.r || a.i - b.i; })   // パスらしい行を前へ (同じ順位は元の順)
    .slice(0, MAX_LINES);
  var out = [], seen = {};
  function add(p) {
    var key = p.drive.toLowerCase() + (p.abs ? '/' : '') + '\u0000' + p.comps.map(function (c) { return c.toLowerCase(); }).join('\u0001');
    if ((p.drive || p.comps.length) && !Object.prototype.hasOwnProperty.call(seen, key)) {
      seen[key] = 1;
      out.push(p);
    }
  }
  numbered.forEach(function (t) {
    formsOfLine(t.ln).forEach(function (fq) {
      [ASCII_SEPS, WIDE_SEPS].forEach(function (table) {
        var p = split(fq.form, table);
        p.src = t.i + ':' + fq.q;
        p.pathlike = !!fq.q || t.r <= 1;
        p.dropped = fq.dropped; p.literal = fq.literal; p.url = fq.url; p.more = fq.more; p.cut = fq.cut;
        [p, aliased(p)].forEach(function (x) {
          if (!x) return;
          add(x);
          var ws = withShare(x);
          if (ws) add(ws);
        });
      });
    });
  });
  out.slice().forEach(function (p) { cutVariants(p, known).forEach(add); });
  return out.slice(0, MAX_VARIANTS);
}

// はっきりパスと分かる書き方: ドライブ (「A:￥1,000」は金額)・共有サーバー (数式の「1\\2\\3」は違う)・file: や Dropbox の URL・Mac のパス。
// Windows 版 (path_open_double.py の SURE_RE) と同じにする
var SURE_RE = new RegExp([
  '(?:^|[^A-Za-z])[A-Za-z]:(?:[\\\\/＼／](?![A-Za-z]+\\{)|[¥￥](?![0-9０-９]{1,3}[,，][0-9０-９]{3}|[0-9０-９]+(?:円|[\\s、。)）」』/／]|$)))',
  '(?:^|[^A-Za-z0-9\\\\{}&$)\\]])(?:\\\\\\\\|¥¥|￥￥)(?:wsl\\$|(?![0-9]+[\\\\¥￥])[A-Za-z0-9\u3041-\u30ff\u3005\u4e00-\u9fff][A-Za-z0-9\u3041-\u30ff\u3005\u4e00-\u9fff._-]+)[\\\\¥￥](?![^\\\\¥￥\\n]*[{}])[^\\s\\\\¥￥]',
  '(?:^|[^A-Za-z])(?:file|smb|cifs)://',
  'https?://(?:www\\.)?dropbox\\.com/home',
  '(?:^|[^A-Za-z0-9._~/\\\\-])(?:/(?:Users|Volumes)/|~/)\\S'].join('|'), 'im');

// 2 回コピーされた文字を、パスとして扱ってよいか。0: 何もしない・1: パスかもしれない (「国語/数学」も「数学/13_進行マップ」も入る。
// 書かれた階層が 2 つ以上見つかったときだけ出す)・2: はっきりパスと分かる書き方 (見つからないときも知らせる)。
// Windows 版の path_open_double.py の worth と同じ (共通テスト golden_cases.json の worth)。Mac だけは、「/Applications」のような 1 階層の絶対パスも 1 にする
var QUICK_MAX_TEXT = 1000;   // これより長い文は、文書をコピーしただけとみなす (キーを押せば開ける)
function worth(text) {
  if (Array.from(text).length > QUICK_MAX_TEXT) return 0;
  var forms = parseVariants(text).filter(function (p) { return p.pathlike && !p.cut; });
  if (forms.length && SURE_RE.test(text)) return 2;
  return forms.some(function (p) {
    return (p.comps.length >= 2 || p.abs) && p.comps.some(function (c) { return !/^[0-9０-９]+$/.test(c); });   // 「2026/12/19」は日付
  }) ? 1 : 0;
}

// ---------------------------------------------------------------- ファイルシステム

function stat(path) {   // 0 = 無い / 1 = ファイル / 2 = フォルダ
  var r = Ref();
  var ok = FM.fileExistsAtPathIsDirectory($(path), r);
  if (!ok) return 0;
  return r[0] ? 2 : 1;
}

function listdir(path) {
  var a = FM.contentsOfDirectoryAtPathError($(path), $());
  if (!a) return null;
  var names = ObjC.deepUnwrap(a);
  return Array.isArray(names) ? names : null;
}

function isPackage(path) {
  return !!$.NSWorkspace.sharedWorkspace.isFilePackageAtPath($(path));
}

// シンボリックリンクをすべて解いた先のパス (解けなければ元のまま)
function realPath(path) {
  var u = $.NSURL.fileURLWithPath($(path)).URLByResolvingSymlinksInPath;
  var r = u ? ObjC.unwrap(u.path) : null;
  return typeof r === 'string' && r ? r : path;
}

// パッケージか (アプリ・書類など)。isFilePackageAtPath と、URL の IsPackage のどちらかが真なら真
function isPackageDeep(path) {
  if (isPackage(path)) return true;
  var r = Ref();
  var ok = $.NSURL.fileURLWithPath($(path)).getResourceValueForKeyError(r, $.NSURLIsPackageKey, $());
  return !!(ok && ObjC.unwrap(r[0]));
}

// その場所を既定で開くアプリが Finder か (違う・分からないときは false)
function openedByFinder(path) {
  var h = $.NSWorkspace.sharedWorkspace.URLForApplicationToOpenURL($.NSURL.fileURLWithPath($(path)));
  if (!h || h.isNil()) return false;
  var hp = ObjC.unwrap(h.path);
  if (hp === '/System/Library/CoreServices/Finder.app') return true;
  var b = $.NSBundle.bundleWithURL(h);
  return !!(b && !b.isNil() && ObjC.unwrap(b.bundleIdentifier) === 'com.apple.finder');
}

function sleepSec(s) { $.NSThread.sleepForTimeInterval(s); }

// 別プロセスで /bin/test -d <場所> を動かし、timeout 秒のうちに返ったかを見る。
// JXA は呼び出しを途中で止められないので、応答しない共有サーバーは別プロセスにして、返らなければ terminate する。
// 戻り値: {場所: 'dir' (フォルダ) | 'no' (フォルダでない・無い) | 'dead' (応答しない・動かせない)}
function probeDirs(paths, timeout) {
  var res = {}, tasks = [];
  uniq(paths).forEach(function (p) {
    var t = null;
    try {
      t = $.NSTask.alloc.init;
      t.executableURL = $.NSURL.fileURLWithPath(PROBE_BIN);
      t.arguments = $(['-d', p]);
      t.standardOutput = t.standardError = $.NSFileHandle.fileHandleWithNullDevice;   // 止められずに残っても、呼んだ側の出力をつかんだままにしない
      if (!t.launchAndReturnError($())) { res[p] = 'dead'; return; }
    } catch (e) { res[p] = 'dead'; return; }
    tasks.push([p, t]);
  });
  var end = Date.now() + (timeout === undefined ? PROBE_TIMEOUT : timeout) * 1000;
  while (Date.now() < end && tasks.some(function (x) { return x[1].isRunning; })) sleepSec(0.01);
  tasks.forEach(function (x) {
    var p = x[0], t = x[1];
    if (t.isRunning) {
      try { t.terminate; } catch (e) { /* 止められなくても待たない */ }
      res[p] = 'dead';
    } else {
      res[p] = Number(t.terminationStatus) === 0 ? 'dir' : 'no';
    }
  });
  return res;
}

// 別プロセスを動かして、sec 秒のうちに終わったときの出力を返す (終わらない・失敗は null)。
// 注: 出力は終わってからまとめて読むので、64 KB を超えると終わらず null になる (フォルダ名 500 個くらいまで)。足りなくなったら一時ファイルへ出す
function runOut(bin, args, sec) {
  try {
    var t = $.NSTask.alloc.init, pipe = $.NSPipe.pipe;
    t.executableURL = $.NSURL.fileURLWithPath(bin);
    t.arguments = $(args);
    t.standardOutput = pipe;
    t.standardError = $.NSFileHandle.fileHandleWithNullDevice;
    if (!t.launchAndReturnError($())) return null;
    var end = Date.now() + sec * 1000;
    while (Date.now() < end && t.isRunning) sleepSec(0.01);
    if (t.isRunning) { t.terminate; return null; }
    if (Number(t.terminationStatus) !== 0) return null;
    var s = ObjC.unwrap($.NSString.alloc.initWithDataEncoding(pipe.fileHandleForReading.readDataToEndOfFile, $.NSUTF8StringEncoding));
    return typeof s === 'string' ? s : null;
  } catch (e) { return null; }
}

// つながっている共有: [{host, share, at: つながっている場所}]。「//利用者@サーバー/共有 on /Volumes/共有 (smbfs, …)」を読む
var MOUNTS = null;
function mounts() {
  if (MOUNTS) return MOUNTS;
  MOUNTS = [];
  (runOut(MOUNT_BIN, [], PROBE_TIMEOUT) || '').split('\n').forEach(function (ln) {
    var m = /^\/\/([^\/]+)\/(.+?) on (\/.+) \([^()]*\)$/.exec(ln);
    if (m) MOUNTS.push({host: unquote(m[1].slice(m[1].lastIndexOf('@') + 1)), share: unquote(m[2]), at: m[3]});
  });
  return MOUNTS;
}

// 2 つのサーバー名が同じ物を指すか (「nas」「NAS.local」「nas._smb._tcp.local」は同じ。番地 (192.168.…) は全体で比べる)
function sameHost(a, b) {
  function head(h) {
    h = nameKey(h).replace(/:\d+$/, '');
    return /^[\d.]+$/.test(h) || h.indexOf(':') >= 0 ? h : h.split('.')[0];
  }
  return !!a && !!b && head(a) === head(b);
}

// /Volumes/<名前> の下は、その共有・ディスクが応答するかを 1 回だけ確かめる (応答しなければ触らない)
var VOLUME_STATE = {};
function blockedPath(path) {
  if (DEAD_PATHS.some(function (d) { return under(path, d); })) return true;
  var pre = VOLUMES_DIR + '/';
  if (path.indexOf(pre) !== 0) return false;
  var vol = pre + path.slice(pre.length).split('/')[0];
  if (!Object.prototype.hasOwnProperty.call(VOLUME_STATE, vol)) {
    VOLUME_STATE[vol] = probeDirs([vol])[vol];
    if (VOLUME_STATE[vol] === 'dead') log('volume_dead', {path: vol});
  }
  return VOLUME_STATE[vol] === 'dead';
}

function Clock(total) {
  this.deadline = Date.now() + total * 1000;
  this.calls = 0;
  this.index = null;   // 探す場所ごとの直下の名前の表 (rootIndex が作る)
  // 時間切れ・呼び出しの上限・応答しない場所 (blockedPath) で呼ばなかった数 = あるか無いかが分からなかった数。
  // 1 以上なら、書かれたパスそのもの・会社のフォルダの名前で当てた物 (firm) 以外は自動で開かない (unsure)
  this.unknown = 0;
  this.memo = {};           // 1 回の解決の中で、同じ所を 2 回見ない (呼び出し → 答え)
  this.truncated = false;   // 名前が多すぎて、途中までしか比べていないフォルダがあった
}
Clock.prototype.left = function () { return Math.min(CALL_TIMEOUT, (this.deadline - Date.now()) / 1000); };
Clock.prototype.take = function (k) {
  k = k === undefined ? 1 : k;
  var n = Math.max(0, Math.min(k, MAX_CALLS - this.calls));
  this.calls += n;
  return n;
};
Clock.prototype.over = function () { return this.deadline <= Date.now(); };

// 時間切れ・呼び出しの上限・応答しない共有・例外のときは dflt を返す。
// dflt には「分からないとき、どちらに倒すか」を渡す (false にすると「無い」「パッケージでない」と答えたことになる)
function call(clock, fn, path, dflt) {
  if (clock.left() <= 0 || blockedPath(path) || !clock.take()) { clock.unknown++; return dflt; }
  try { return fn(path); } catch (e) { return dflt; }
}
function once(clock, kind, fn, path, dflt) {
  var key = kind + path;
  if (Object.prototype.hasOwnProperty.call(clock.memo, key)) return clock.memo[key];
  var before = clock.unknown, got = call(clock, fn, path, dflt);
  if (clock.unknown === before) clock.memo[key] = got;   // 分からなかった答えは残さない
  return got;
}
function cStat(clock, path) { return once(clock, 's', stat, path, 0); }
function cExists(clock, path) { return cStat(clock, path) > 0; }
function cIsDir(clock, path) { return cStat(clock, path) === 2; }
function cList(clock, path) { return once(clock, 'l', listdir, path, null); }

function manyExists(clock, paths) {
  var out = {};
  paths.forEach(function (p) { out[p] = false; });
  var all = uniq(paths);
  var todo = all.filter(function (p) { return !blockedPath(p); });
  clock.unknown += all.length - todo.length;   // 応答しない場所は呼ばない (分からない)
  if (clock.left() <= 0 || !todo.length) { clock.unknown += todo.length; return out; }
  var taken = clock.take(todo.length);
  clock.unknown += todo.length - taken;        // 呼び出しの上限で呼ばなかった分
  todo = todo.slice(0, taken);
  for (var i = 0; i < todo.length; i++) {
    if (clock.over()) { clock.unknown += todo.length - i; break; }
    try { out[todo[i]] = stat(todo[i]) > 0; } catch (e) { /* 無いことにする */ }
  }
  return out;
}

function nameKey(s) { return s.normalize('NFC').toLowerCase(); }

// 探す場所ごとに 1 回だけ直下を一覧し、名前 (NFC・小文字) → 実際の名前 の表を作る。
// 1 回の解決の中で使い回すので、探す場所が多くても呼び出しは 1 か所 1 回で済む。
// 一覧が取れなかった場所は null (その場所だけ存在確認に戻す)。
function rootIndex(clock, roots) {
  if (clock.index) return clock.index;
  var idx = {};
  roots.forEach(function (r) {
    if (Object.prototype.hasOwnProperty.call(idx, r[0])) return;
    var names = cList(clock, r[0]);
    if (!names) { idx[r[0]] = null; return; }
    var table = {};
    names.forEach(function (n) { var k = nameKey(n); if (!Object.prototype.hasOwnProperty.call(table, k)) table[k] = n; });
    idx[r[0]] = table;
  });
  clock.index = idx;
  return idx;
}

// 探す場所の直下にある名前 (nameKey) の集まり
function topNames(clock, roots) {
  var idx = rootIndex(clock, roots), out = {};
  Object.keys(idx).forEach(function (r) { if (idx[r]) Object.keys(idx[r]).forEach(function (k) { out[k] = 1; }); });
  return out;
}

// 「探す場所\u0000名前」→ 直下に実在する実際の名前。表で照合し、表が無い場所だけ存在確認をする
function firstHits(clock, roots, names) {
  var idx = rootIndex(clock, roots);
  var out = {}, ask = [];
  roots.forEach(function (r) {
    var table = idx[r[0]];
    names.forEach(function (nm) {
      if (table === null || table === undefined) ask.push([r[0], nm]);
      else if (Object.prototype.hasOwnProperty.call(table, nameKey(nm))) out[r[0] + '\u0000' + nm] = table[nameKey(nm)];
    });
  });
  var got = manyExists(clock, ask.map(function (a) { return join(a[0], [a[1]]); }));
  ask.forEach(function (a) { if (got[join(a[0], [a[1]])]) out[a[0] + '\u0000' + a[1]] = a[1]; });
  return out;
}

function join(base, comps) {
  if (!comps.length) return base;
  return base.replace(/\/+$/, '') + '/' + comps.join('/');
}

// ---------------------------------------------------------------- 似た名前

// 比べるための形。メールなどで化けやすい字 (〜と～・―とー・髙と高・3ヶ月と3か月) もそろえる
var SAME_CHARS = {'〜': '~', '髙': '高', '﨑': '崎', '×': 'x'};
function norm(s) {
  return s.normalize('NFKC').toLowerCase().replace(/[〜髙﨑×]/g, function (c) { return SAME_CHARS[c]; })
    .replace(/([ァ-ヶー])[‐‑‒–—―−]/g, '$1ー').replace(/[‐‑‒–—―−]/g, '-').replace(/(\d)[ヶケヵカ箇](?=[月所年国])/g, '$1か').replace(/[\s_\-・.,、。()（）\[\]【】「」]/g, '');
}

// Python の difflib.SequenceMatcher(None, a, b) と同じ計算 (a・b は文字の配列)。
// {ratio: 似ている度合い, replaced: 「問題」と「解答」のように別の語に替わっている所があるか}
function seqRatio(a, b) {
  var b2j = {}, j;
  for (j = 0; j < b.length; j++) {
    var key = 'k' + b[j];
    (b2j[key] = b2j[key] || []).push(j);
  }
  if (b.length >= 200) {   // 長い名前では、よく出る文字を外す (difflib の autojunk と同じ)
    var ntest = Math.floor(b.length / 100) + 1;
    Object.keys(b2j).forEach(function (k) { if (b2j[k].length > ntest) delete b2j[k]; });
  }
  function longest(alo, ahi, blo, bhi) {
    var besti = alo, bestj = blo, bestsize = 0, j2len = {};
    for (var i = alo; i < ahi; i++) {
      var newj2len = {};
      var js = b2j['k' + a[i]] || [];
      for (var q = 0; q < js.length; q++) {
        var jj = js[q];
        if (jj < blo) continue;
        if (jj >= bhi) break;
        var k = (j2len[jj - 1] || 0) + 1;
        newj2len[jj] = k;
        if (k > bestsize) { besti = i - k + 1; bestj = jj - k + 1; bestsize = k; }
      }
      j2len = newj2len;
    }
    // 人気の文字を外したときだけ、前後に伸ばす (外していなければ最初から最長)
    while (besti > alo && bestj > blo && a[besti - 1] === b[bestj - 1]) { besti--; bestj--; bestsize++; }
    while (besti + bestsize < ahi && bestj + bestsize < bhi && a[besti + bestsize] === b[bestj + bestsize]) bestsize++;
    return [besti, bestj, bestsize];
  }
  var matched = 0, blocks = [], queue = [[0, a.length, 0, b.length]];
  while (queue.length) {
    var q0 = queue.pop();
    var m = longest(q0[0], q0[1], q0[2], q0[3]);
    var i = m[0], jj2 = m[1], k = m[2];
    if (k) {
      matched += k;
      blocks.push([i, jj2, k]);
      if (q0[0] < i && q0[2] < jj2) queue.push([q0[0], i, q0[2], jj2]);
      if (i + k < q0[1] && jj2 + k < q0[3]) queue.push([i + k, q0[1], jj2 + k, q0[3]]);
    }
  }
  var total = a.length + b.length, ai = 0, bi = 0;
  var replaced = blocks.sort(function (x, y) { return x[0] - y[0]; }).concat([[a.length, b.length, 0]]).some(function (t) {
    var gap = t[0] > ai && t[1] > bi;
    ai = t[0] + t[2]; bi = t[1] + t[2];
    return gap;
  });
  return {ratio: total ? 2 * matched / total : 1, replaced: replaced};
}

var DIGITS_RE_SRC = '\\d+';
// 古い物・別の版を表す語 (NFKC・小文字にしたあと)。片方にだけあれば別のフォルダかもしれない
var VERSION_RE_SRC = '旧|old|コピー|copy|控え|バックアップ|backup|bak|最終|final|版|[a-z]*ver(?:sion)?[\\s._]*(?:\\d|[a-z](?![a-z]))|v\\d' +
  '|修正[前後済]?|改訂[前後]?|改定|訂正|差し?替え?|確定|[初再三念]校|初稿|draft|下書き|\\(新\\)|(?:^|[\\s_(\\-])新(?![しき規])';
var DIGITS_G = new RegExp(DIGITS_RE_SRC, 'g');      // String.match は g 付きのとき毎回先頭から探す
var VERSION_G = new RegExp(VERSION_RE_SRC, 'g');
var EXT_RE = /\.(?=[a-z0-9]*[a-z])[a-z0-9]{1,5}$/;
var DROPPED_EXT_RE = /\.(?=[a-z0-9]*[a-z])[a-z0-9]{1,5}(?![a-z0-9])/;

// 版を表す語の並び。「server a」のように、ほかの語の終わりの「ver」は入れない
function versionWords(s) {
  return (s.match(VERSION_G) || []).filter(function (w) { return !/^[a-z]+ver/.test(w); });
}

// 名前の後ろに続く別の物 (「問題集」の後ろの「の解答」「と解答」「 解答」)。「の中」「の件」などは場所を言う文
var KIND_SRC = '(?:解答|解説|問題|表紙|原稿|図版|素材|資料|台本|動画|音声|校正|見本)(?![はをがのもなあ])|案(?![件内])';
var MORE_RE = new RegExp('^[\\s。]*(?:の(?!中|下|直下|配下|方|ほう|所|ところ|とこ|場所|件|通り|とおり|フォルダ|階層|担当|先生|者|皆|分|ため|ご|お)' +
  '|と(?=[一-龥ァ-ヶa-z])(?![思言])|' + KIND_SRC + ')');
function anotherFollows(cut) { return MORE_RE.test(foldKey(cut)); }

// 「A案」「原稿 B」のように 1 文字だけの英字 (「Xドライブ」は場所を言う文)
function singleLetters(s) { return (s.replace(/(^|[^a-z])[a-z]ドライブ/g, '$1').match(/[a-z]+/g) || []).filter(function (w) { return w.length === 1; }).sort(); }

function foldKey(s) { return s.normalize('NFKC').toLowerCase(); }

// 数字の並びを数の並びにする (先頭の 0 だけ違う物は同じ。桁が多くても丸めない)
function digitRuns(s) {
  return (s.match(DIGITS_G) || []).map(function (x) { return x.replace(/^0+(?=\d)/, ''); });
}

function sameList(x, y) {
  if (x.length !== y.length) return false;
  for (var i = 0; i < x.length; i++) if (x[i] !== y[i]) return false;
  return true;
}

// 年度・月・回・版の数字、古い物を表す語、拡張子が違うか (似ていても別の物なので自動では開かない)
function differsInKind(want, name) {
  var a = foldKey(want), b = foldKey(name);
  if (!sameList(digitRuns(a), digitRuns(b))) return true;
  var ea = EXT_RE.exec(a), eb = EXT_RE.exec(b);
  if ((ea ? ea[0] : '') !== (eb ? eb[0] : '')) return true;
  if (norm(want) === norm(name)) return false;   // 記号と空白だけの違い (「ver A」と「ver_A」・「Ⅱ・B・C」と「ⅡB・C」)
  function words(x) { return versionWords(x).map(function (w) { return w.replace(/[\s._(\-]/g, ''); }).sort(); }
  if (!sameList(words(a), words(b))) return true;
  var la = singleLetters(a), lb = singleLetters(b);
  return la.length > 0 && (lb.length > 0 ? !sameList(la, lb) : addedLetter(want));
}

// 書かれた名前にだけある 1 文字の英字のうち、「資料 B」「資料B」のように種類を表す物があるか (「数学x」は打ち間違いとみる)
function addedLetter(name) {
  var s = name.normalize('NFKC'), re = /[A-Za-z]+/g, m;
  while ((m = re.exec(s)) !== null) {
    if (m[0].length !== 1 || s.slice(m.index + 1, m.index + 5) === 'ドライブ') continue;
    if (m.index === 0 || /[A-Z]/.test(m[0]) || /[\s_(\-]/.test(s.charAt(m.index - 1))) return true;
  }
  return false;
}

function similarity(want, name) {
  var a = norm(want), b = norm(name);
  if (!a || !b) return 0.0;
  var cap = differsInKind(want, name) ? FUZZY_CAP : 1.0;
  if (a === b) return cap;   // 記号を除くと同じ。「第1-2回」と「第12回」のように数字の並びが違う物は cap まで
  var da = /^\d+/.exec(a), db = /^\d+/.exec(b);
  var penalty = (da && db && da[0] !== db[0]) ? 0.5 : 1.0;
  var short_ = a, long_ = b;
  if (b.length < a.length) { short_ = b; long_ = a; }
  if (long_.indexOf(short_) === 0 && Array.from(short_).length >= 2) {
    if (short_ === b && MORE_RE.test(a.slice(b.length))) cap = Math.min(cap, FUZZY_CAP);   // 「問題集の解答」「問題集 解答」と「問題集」
    var ratio = Array.from(short_).length / Array.from(long_).length;
    if (short_ === b && ratio < 0.6) return Math.min(WEAK_SCORE * penalty, cap);   // 実在の名前の方がずっと短い: 別のフォルダかもしれない
    return Math.min((0.85 + 0.1 * ratio) * penalty, cap);
  }
  var aa = Array.from(a), bb = Array.from(b);
  if (2 * Math.min(aa.length, bb.length) / (aa.length + bb.length) < FUZZY_MIN) return 0.0;   // 長さだけで FUZZY_MIN に届かない (比べるまでもない)
  var m = seqRatio(aa, bb);
  return Math.min(m.ratio * penalty, m.replaced ? Math.min(cap, FUZZY_CAP) : cap);
}

// names を want と比べて点の高い順に並べる。名前がとても多いフォルダでも持ち時間を越えないよう、
// MAX_FUZZY_NAMES までにし、256 件ごとに期限を見る (打ち切ったら「分からない」に数える)
function bestNames(clock, want, names) {
  var scored = [];
  if (names.length > MAX_FUZZY_NAMES) {   // 多すぎるときは、幅・濁点・記号だけの違いを先に全部の名前から拾う
    var key = norm(want), same = [], all = true;
    for (var s0 = 0; s0 < names.length; s0++) {
      if (s0 % 1024 === 1023 && Date.now() > clock.deadline) { all = false; break; }
      if (norm(names[s0]) === key) same.push([similarity(want, names[s0]), names[s0]]);
    }
    if (!same.length || !all) { clock.unknown++; clock.truncated = true; }
    if (same.length) return same.sort(function (x, y) { return y[0] - x[0]; });
  }
  var n = Math.min(names.length, MAX_FUZZY_NAMES);
  for (var k = 0; k < n; k++) {
    if (k % 256 === 255 && Date.now() > clock.deadline) { clock.unknown++; break; }
    scored.push([similarity(want, names[k]), names[k]]);
  }
  return scored.sort(function (x, y) { return y[0] - x[0] || (x[1] < y[1] ? 1 : (x[1] > y[1] ? -1 : 0)); });
}

function cand(path, kind, depth, score, note) {
  // firm: 書かれたパスそのもの・会社のフォルダの名前からの当て方で見つけた (時間切れがあっても確か)
  // src: 文字のどこから作ったか / full: 書かれた階層が、個人用でない強い場所で全部そろった
  // cautious: 当たったが、指定の親と違う・個人用などの理由で自動では開かない
  return {path: path, kind: kind, is_file: false, is_dir: false, is_pkg: false,
          score: score === undefined ? 1.0 : score, note: note || '', depth: depth || 0, firm: false, cautious: false,
          src: '', full: false};
}

function firmCand(c) { c.firm = true; return c; }

function addNote(c, note) { c.note = c.note ? c.note + ' / ' + note : note; }

// 自動では開かず、一覧で確かめてもらう
function hold(c, note) {
  c.score = Math.min(c.score, FUZZY_CAP);
  c.cautious = true;
  addNote(c, note);
}

function under(path, base) {
  var a = path.normalize('NFC').toLowerCase().replace(/\/+$/, ''), b = base.normalize('NFC').toLowerCase().replace(/\/+$/, '');
  return a === b || a.indexOf(b + '/') === 0;
}

// 同じ所を指す候補か。同じ行から作った形どうしなら親子も同じとみなす (別の行・別の引用の親子は、別々に書かれた物)
function dup(a, b) {
  if (under(a.path, b.path) && under(b.path, a.path)) return true;
  var sa = a.src.split(':'), sb = b.src.split(':');
  var separate = sa[0] !== sb[0] || (sa[1] && sb[1] && sa[1] !== sb[1]);
  return !separate && (under(a.path, b.path) || under(b.path, a.path));
}

// base の下を rest の名前で 1 階層ずつ補う。幅 3 のビームで探す
function fuzzyDescend(clock, base, rest, depthDone) {
  var beam = [[base, 1.0]];
  for (var i = 0; i < rest.length; i++) {
    var want = rest[i], nxt = [];
    for (var bi = 0; bi < beam.length; bi++) {
      var cur = beam[bi][0], sc = beam[bi][1];
      var names = cList(clock, cur);
      if (!names || !names.length) continue;
      var scored = bestNames(clock, want, names);
      if (!scored.length || scored[0][0] < FUZZY_MIN) continue;
      var best = scored[0][0];
      var floor = best >= 0.999 ? 0.999 : Math.max(FUZZY_MIN, best - 0.15);
      scored.slice(0, 3).forEach(function (sn) {
        if (sn[0] >= floor) nxt.push([join(cur, [sn[1]]), sc * sn[0]]);
      });
    }
    if (!nxt.length) {
      if (i === 0 && depthDone === 0) return [];
      var left = rest.slice(i).join('/');
      return beam.map(function (b) {
        return cand(b[0], 'partial', depthDone + i, b[1] * 0.5, '途中まで。見つからない残り: ' + left);
      });
    }
    nxt.sort(function (x, y) { return y[1] - x[1]; });
    beam = nxt.slice(0, 3);
  }
  return beam.map(function (b) { return cand(b[0], 'fuzzy', depthDone + rest.length, b[1], '名前を少し補った'); });
}

// ---------------------------------------------------------------- 解決

function resolveParsed(p, roots, clock) {
  var comps = p.comps, n = comps.length;
  var bases = [];   // [一致した深さ, 実在する所, 残り]
  var onShare = [];   // 書かれた共有 (サーバーも同じ) がつながっている場所

  // 1) / で始まるパスがそのまま実在する
  if (p.abs) {
    var unknown0 = clock.unknown;
    var full = '/' + comps.join('/');
    if (cExists(clock, full)) return [firmCand(cand(full, 'exact', n))];
    for (var k0 = n - 1; k0 >= 0; k0--) {   // 実在する一番深い親
      var anc = k0 === 0 ? '/' : '/' + comps.slice(0, k0).join('/');
      if (cIsDir(clock, anc)) { bases.push([k0, anc, comps.slice(k0)]); break; }
    }
    // 書かれた /Volumes の共有が、この Mac で応答しないのは「ここでは使えない場所」。探す場所での当て直しに任せる
    if (blockedPath(full)) clock.unknown = unknown0;
  }

  // 共有 (\\\\server\\共有・smb://) が分かっていて、その共有がつながっていれば、そこを先に見る。
  // 共有の名前が同じでもサーバーが違う (か、確かめられない) ときは、一覧にする
  if (p.share) {
    var host = p.drive.slice(2).split('/')[0];
    var sameName = mounts().filter(function (m) { return nameKey(m.share) === nameKey(p.share); });
    onShare = sameName.filter(function (m) { return sameHost(m.host, host); }).map(function (m) { return m.at; });
    for (var oi = 0; oi < onShare.length; oi++) {
      if (cExists(clock, join(onShare[oi], comps))) return [firmCand(cand(join(onShare[oi], comps), 'exact', n + 1))];
      for (var ks = n - 1; ks >= 0; ks--) {   // その共有の中で実在する一番深い親
        var up = join(onShare[oi], comps.slice(0, ks));
        if (cIsDir(clock, up)) { bases.push([ks + 1, up, comps.slice(ks)]); break; }
      }
    }
    var others = onShare.length ? [] : uniq(sameName.map(function (m) { return m.at; }).concat([VOLUMES_DIR + '/' + p.share]))
      .map(function (at) { return join(at, comps); }).filter(function (x) { return cExists(clock, x); });
    if (others.length) {
      return others.map(function (x) {
        var c = cand(x, 'mapped', n + 1);
        hold(c, 'つながっている共有のサーバーが、書かれた「' + host + '」と同じか確かめられない');
        return c;
      });
    }
  }
  if (!n) return [];   // 「Q:/」だけ

  // 書かれた親が実在し、その先だけが無い所。別の枝で同じ末尾が見つかっても、そちらは自動では開かない
  // (年度違い・別の案件・移転前の控えのことがあるため)。/Users/…/Library・CloudStorage は Mac のパスの決まった階層なので入れない
  // 「~/… Dropbox/…」のホームも、書かれた案件の親ではない
  var held = bases.filter(function (b) {
    return b[0] >= 2 && !/\/(?:library|cloudstorage)$/i.test(b[1]) && !(under(HOME, b[1]) && b[2].length && (synced(b[2][0]) || b[2][0].toLowerCase() === 'library'));
  })
    .map(function (b) { return [b[0], b[1]]; });

  // 2a) チームのフォルダ名の階層があれば、その後ろをそのフォルダの下に当てる
  for (var j = n - 1; j >= 0; j--) {
    var spots = ANCHORS.filter(function (a) { return norm(comps[j]) === norm(a[0]); }).map(function (a) { return a[1]; });
    var fulls = uniq(spots.map(function (a) { return join(a, comps.slice(j + 1)); })).filter(function (x) { return cExists(clock, x); });
    if (fulls.length) return fulls.map(function (x) { return firmCand(cand(x, 'mapped', n - j)); });
    spots.forEach(function (a) {
      var k = 0;
      while (j + 1 + k < n && cExists(clock, join(a, comps.slice(j + 1, j + 2 + k)))) k++;
      var b = join(a, comps.slice(j + 1, j + 1 + k));
      if (k) bases.push([k + 1, b, comps.slice(j + 1 + k)]);
      held.push([k + 1, b]);
    });
  }

  // 2) 先頭を削って探す場所の下に当てる (後ろから MAX_SUFFIX 階層まで。深いパスは全体も一度試す)
  var lo = Math.max(0, n - MAX_SUFFIX);
  var starts = [];
  for (var s0 = lo; s0 < n; s0++) if (n - s0 >= 2) starts.push(s0);
  if (!starts.length && n === 1) starts = [0];
  if (lo > 0) {   // とても深いパス: 全体と、Dropbox などの階層のすぐ後ろからも試す
    starts.push(0);
    for (var c0 = 0; c0 < lo; c0++) if (CLOUD_RE.test(comps[c0])) starts.push(c0 + 1);
    starts = uniq(starts).sort(function (x, y) { return x - y; });
  }
  // 探す場所ごとの直下の一覧 (1 か所 1 回) で最初の階層を照合し、合った場所だけ存在確認を続ける
  var first = firstHits(clock, roots, uniq(starts.map(function (i) { return comps[i]; })));
  var nearby = [];      // 途中まで同じ階層がある、ほかの探す場所 (held より弱い手がかり)
  // 書かれた階層を省かずに、強い場所で全部そろった (他人の PC の Dropbox の場所までは、省いたうちに入れない)。「業務関係」などの
  // 子の場所で当たったときは、その上の一番上の場所に同じ名前で始まる階層が無いときだけ (あれば、書かれたのはそちら)
  var whole = false, found = [], partly = [];
  var top = clock.top || (clock.top = topRoots(roots));
  function isLead(i) { return i === 0 || syncRoot(comps[i - 1]) || (i === 2 && comps[0].toLowerCase() === 'users'); }
  var hits = {};
  for (var si = 0; si < starts.length; si++) {
    var i = starts[si];
    for (var ri = 0; ri < roots.length; ri++) {
      var r = roots[ri][0], strong = roots[ri][1];
      var actual = first[r + '\u0000' + comps[i]];
      if (actual === undefined) continue;
      var tail = [actual].concat(comps.slice(i + 1));   // 最初の階層は実際の名前で (大文字小文字・NFD の違いをそろえる)
      var k = 1;
      while (i + k < n && cExists(clock, join(r, tail.slice(0, k + 1)))) k++;
      if (i + k === n) {
        if (isLead(i) && strong) found.push(r);
        var weak = i > 0 && n - i === 2 && !strong;
        var single = n === 1 && !strong;   // 名前 1 つだけがホームなどの弱い場所に当たった (別の物かもしれない)
        (hits[i] = hits[i] || []).push(cand(join(r, tail), 'mapped', n - i,
          weak ? WEAK_SUFFIX_SCORE : single ? WEAK_SCORE : 1.0,
          weak ? '後ろの 2 階層だけ一致' : single ? '名前 1 つだけ一致' : ''));
        if (i && !knownHead(comps.slice(0, i)) && otherName(comps.slice(0, i), lastName(r))) hold(hits[i][hits[i].length - 1], '書かれた「' + comps[i - 1] + '」とは名前が違う');
      } else {
        bases.push([k, join(r, tail.slice(0, k)), tail.slice(k)]);
        if (strong && (k >= 2 || (isLead(i) && top[r]))) nearby.push([k, join(r, tail.slice(0, k))]);
        if (strong && isLead(i) && top[r]) partly.push(r);
      }
    }
    if (hits[i]) {
      whole = found.some(function (x) { return top[x] || !partly.some(function (t) { return under(x, t); }); });
      break;
    }
  }
  var hitKeys = Object.keys(hits).map(Number);
  if (hitKeys.length) {
    var at = Math.min.apply(null, hitKeys), gotHits = hits[at];
    if (uniq(gotHits.map(function (c) { return nameKey(c.path); })).length > 1) {   // 弱い場所の物も、隠さずに並べる
      gotHits.forEach(function (c) { hold(c, '同じ名前の場所がほかにもある'); });
    }
    if (p.share) {   // 共有の直下の名前 1 つだけ・別の共有の中。書かれた共有の物ではないかもしれない
      gotHits.forEach(function (c) {
        if (n === 1 || (under(c.path, VOLUMES_DIR) && !onShare.some(function (s) { return under(c.path, s); }))) hold(c, '書かれた共有とは別の場所で見つかった');
      });
    }
    return caution(gotHits, held, nearby, whole, comps);
  }

  // 3) 実在する一番深い所から、残りを似た名前で補う
  var cands = [];
  if (n >= 2 || p.drive || p.abs) {
    // 深い順に MAX_BASES か所まで。そのままのパスの親 (/Users など) は
    // 意味の無い階層で深くなることがあるので、深さでは絞らない
    bases.sort(function (x, y) { return y[0] - x[0]; });
    var seen = {}, nseen = 0;
    for (var bi = 0; bi < bases.length; bi++) {
      var bkey = bases[bi][1].toLowerCase();
      if (seen[bkey]) continue;
      seen[bkey] = 1; nseen++;
      cands = cands.concat(fuzzyDescend(clock, bases[bi][1], bases[bi][2], bases[bi][0]));
      if (nseen >= MAX_BASES) break;
    }
  }

  // 4) 何も補えなければ、最後の名前だけを強い場所の直下で探す (自動では開かない)
  if (n >= 2 && !cands.some(function (c) { return c.kind !== 'partial'; })) {
    var strongPairs = roots.filter(function (x) { return x[1]; });
    var got = firstHits(clock, strongPairs, [comps[n - 1]]);
    strongPairs.forEach(function (x) {
      var actualLast = got[x[0] + '\u0000' + comps[n - 1]];
      if (actualLast !== undefined) cands.push(cand(join(x[0], [actualLast]), 'mapped', 1, WEAK_SCORE, '最後の名前だけ一致'));
    });
  }
  // 似た名前で見つけた物も、書かれた親と違う枝・個人用なら自動では開かない
  var good = cands.filter(function (c) { return c.kind !== 'partial' && c.score >= AUTO_OPEN_SCORE; });
  return good.length ? caution(good, held, nearby, false, comps, cands) : cands;
}

function lastName(path) { return path.replace(/\/+$/, '').split('/').pop(); }

function syncRoot(name) { return SYNC_ROOT_RE.test(name.normalize('NFKC')); }

// 同期先の一番上のフォルダの名前か (会社の Dropbox・チームのフォルダも)
function synced(name) { return fromFirm([name]) || syncRoot(name); }

// 探す場所のうち、ほかの強い場所の中にある子 (業務関係 など) を除いた物。会社のチームのフォルダは一番上とみなす
function topRoots(roots) {
  var strong = roots.filter(function (r) { return r[1]; }).map(function (r) { return [r[0], nameKey(r[0]).replace(/\/+$/, '')]; });
  var spots = ANCHORS.map(function (a) { return nameKey(a[1]).replace(/\/+$/, ''); }), out = {};
  strong.forEach(function (r) {
    if (spots.indexOf(r[1]) >= 0 || !strong.some(function (q) { return q[1] !== r[1] && r[1].indexOf(q[1] + '/') === 0; })) out[r[0]] = true;
  });
  return out;
}

// 書かれた階層 (skipped の最後) を省いて、すぐ下から先が real の中で見つかったとき、その 2 つが「似ているが違う名前」か。
// 「2026 提出資料/国語」で「提出資料」の中の「国語」を自動で開かないため。文や記号が前に付いただけなら違わない
function otherName(skipped, real) {
  var written = skipped[skipped.length - 1];
  if (onlyTextBefore(written, real) || onlyTextBefore(skipped.slice(-2).join('/'), real)) return false;   // 「12/18 業務関係」は日付
  var a = norm(written), b = norm(real);
  if (!b || a === b || fromFirm([written, real]) || syncRoot(written) || syncRoot(real)) return false;
  return (b.length >= 2 && a.indexOf(b) >= 0) || (a.length >= 2 && b.indexOf(a) >= 0) || nearNames(written, real);
}

// 会社の Dropbox の名前の付いた場所だが、今の会社用 (FIRM_NOW) の中ではないか (移転前の控え)
function oldFirm(path) {
  var now = FIRM_NOW.map(function (d) {
    var parent = d.replace(/\/+$/, '').split('/').slice(0, -1).join('/');
    return fromFirm([lastName(parent)]) ? parent : d;
  });
  var teams = ANCHOR_NAMES.map(norm);   // Google ドライブの「会社名_総務」などは、Dropbox の控えではない
  var named = path.split('/').some(function (c) { return fromFirm([c]) && (norm(c).indexOf('dropbox') >= 0 || teams.indexOf(norm(c)) >= 0); });
  if (!now.length || !named || now.some(function (d) { return under(path, d); })) return false;
  var real = blockedPath(path) ? path : realPath(path);   // ホームの「… Dropbox」が CloudStorage へのリンクのときは、解いた先で比べる
  return !now.some(function (d) { return under(real, blockedPath(d) ? d : realPath(d)); });
}

// 会社の Dropbox のパスとして書かれているか (この Mac に会社の Dropbox があるかどうかとは関係なく決める)
function fromFirm(comps) {
  var teams = ANCHORS.map(function (a) { return norm(a[0]); }).concat(ANCHOR_NAMES.map(norm));
  return comps.some(function (c) {
    return teams.indexOf(norm(c)) >= 0 || COMPANY_NAMES.some(function (x) { return norm(c).indexOf(norm(x)) >= 0; });
  });
}

// 当たった候補のうち、書かれた親と違う枝の物・会社のパスなのに個人用の Dropbox の物を、自動では開かない。
// 書かれた階層が全部そろった物 (whole) は、ほかの場所に同じ親があるだけでは止めない (個人用の物は止める)
function caution(hits, held, nearby, whole, comps, all) {
  var out = all || hits.slice();
  var mine = hits.filter(function (c) { return PERSONAL_DROPBOX.some(function (d) { return under(c.path, d); }); });
  var parents = held.concat(mine.length || !whole ? nearby : []);
  if (whole) hits.forEach(function (c) { c.full = mine.indexOf(c) < 0 && c.score >= AUTO_OPEN_SCORE; });
  // ホームの中の無い場所を書いたときは、ホームの中の Dropbox で見つかっても、書かれた場所とは別
  var apart = parents.filter(function (h) { return under(HOME, h[1]) || !hits.some(function (c) { return under(c.path, h[1]); }); });
  if (apart.length) {
    hits.forEach(function (c) { hold(c, '書かれた場所とは別の場所で見つかった'); });
    apart.sort(function (x, y) { return y[0] - x[0] || (x[1] < y[1] ? 1 : (x[1] > y[1] ? -1 : 0)); });
    var w = cand(apart[0][1], 'mapped', apart[0][0], 0.6, '書かれた場所 (ここから先が見つからない)');
    w.cautious = true;
    out.push(w);
  }
  if (mine.length && fromFirm(comps)) mine.forEach(function (c) { hold(c, '個人用の Dropbox'); });
  return out;
}

// どの探し方で見つけた物にも当てる、自動で開いてよいかの確かめ。書かれた内容と合わない物は一覧に回す。
// firm: もとの文字のどこかに会社の Dropbox の名前がある (名前を外した形で個人用に当たっても、会社の物ではない)
function tag(got, p, firm) {
  var off = (p.dropped || '').trim();
  got.forEach(function (c) {
    c.src = p.src;
    // 文字を外したうえに、名前も少し違う物は、2 つの推測が重なっているので一覧に回す
    if (p.more || dropsKind(p) || (off && c.kind === 'fuzzy' && c.score < 0.999)) hold(c, '「' + off + '」を外して見つけた');
    else if (p.cut && c.kind === 'fuzzy' && c.score < 0.999) c.score = Math.min(c.score, FUZZY_CAP);   // 文を外したときも同じ。あとの形でぴったり当たれば、そちらを開く
    if (c.kind === 'exact' || c.kind === 'partial') return;
    if (firm && !c.cautious && PERSONAL_DROPBOX.some(function (d) { return under(c.path, d); })) hold(c, '個人用の Dropbox');
    if (oldFirm(c.path)) hold(c, '今の会社用の Dropbox とは別の場所');
    var skipped = p.comps.slice(0, Math.max(0, p.comps.length - c.depth));
    // 上の階層を省いたうえに、名前も少し違う。あとの形でぴったり当たれば、そちらを開く
    if (c.kind === 'fuzzy' && !knownHead(skipped)) c.score = Math.min(c.score, FUZZY_CAP);
    // URL は先頭からの完全な指定。途中からの一致は、後ろの文のことがある
    if (p.url && !skipped.every(function (x) { return fromFirm([x]) || syncRoot(x); })) hold(c, 'URL の指す場所とは違うかもしれない');
  });
  return got;
}

// 省いた上の階層が、他人の PC の同期先までの部分か (/Users/(名前)/… Dropbox など。案件の階層は省いていない)
function knownHead(skipped) {
  var n = skipped.length;
  return !n || synced(skipped[n - 1]) ||
    (n >= 2 && skipped[n - 2].toLowerCase() === 'cloudstorage') || (n === 2 && skipped[0].toLowerCase() === 'users') ||
    nameKey('/' + skipped.join('/')) === nameKey(HOME);
}

// src の v が、whole (行全体) を矢印で分けた片方か。引用の外の別のパスのことがあるので、引用の中 (q…) とは比べない
function halfOf(v, whole) {
  var a = v.split(':'), b = whole.split(':');
  return a[0] === b[0] && (a[1] || '').charAt(0) === 's' && !b[1];
}

// 別の行 (や別の引用) にある、別の場所を指すパス。「旧: …」「新: …」をまとめてコピーしたときに、
// 先の行だけを開かないため。各行の形を元の形から順に、当たるまで 4 つまで試す。確かめが要る候補も並べる。
// 末端が見つからない行は、途中までの場所を並べる (新しい方がまだ無いときに、古い方だけを開かないため)
function fromOtherLines(p, variants, roots, clock, sure, firm) {
  var bySrc = {}, order = [];
  var allRead = sure.every(function (c) { return asWritten(p, c); });   // 行全体を、階層を省かずに読めた (矢印は区切り。左右は別のパスではない)
  variants.forEach(function (v) {
    if (v.src !== p.src && v.pathlike && !(allRead && halfOf(v.src, p.src))) {
      if (!Object.prototype.hasOwnProperty.call(bySrc, v.src)) { bySrc[v.src] = []; order.push(v.src); }
      bySrc[v.src].push(v);
    }
  });
  var extra = [];
  for (var oi = 0; oi < order.length; oi++) {
    var forms = bySrc[order[oi]].slice(0, 4), part = [], found = false;
    for (var fi = 0; fi < forms.length && !found; fi++) {
      if (clock.over()) return extra;
      var all = tag(resolveParsed(forms[fi], roots, clock), forms[fi], firm);
      part = part.concat(all.filter(function (c) { return c.kind === 'partial' && c.depth >= 2; }));
      var got = all.filter(function (c) {
        return c.kind === 'fuzzy' || (c.kind !== 'partial' && (c.score >= AUTO_OPEN_SCORE || c.cautious || c.depth >= 2));
      });
      if (got.length) {
        var known = sure.concat(extra);
        var fresh = got.filter(function (c) { return !known.some(function (s) { return dup(c, s); }); });
        extra = extra.concat(fresh);
        found = fresh.length > 0 || got.some(function (c) { return c.score >= AUTO_OPEN_SCORE; });   // 似た名前で同じ所に当たっただけなら、次の形も見る
      }
    }
    var deep = found ? null : part.reduce(function (m, c) { return !m || c.depth > m.depth ? c : m; }, null);
    if (deep && !sure.concat(extra).some(function (s) { return nameKey(s.path) === nameKey(deep.path); })) {
      deep.kind = 'mapped'; deep.score = 0.6;
      extra.push(deep);
    }
  }
  return extra;
}

// 書かれた階層を省かず (他人の PC の同期先までは除く)、名前も補わずに当たったか
function asWritten(p, c) {
  return (c.kind === 'exact' || c.kind === 'mapped') && c.score >= AUTO_OPEN_SCORE &&
    (c.kind === 'exact' || knownHead(p.comps.slice(0, Math.max(0, p.comps.length - c.depth))));
}

// 「資料は A/B/C に置きました」が、A を省いた B/C で当たったとき、前後の文を外した A/B/C でも当たるかを見る。
// 当たればそちらを採り、確かめの要る物なら pool に足して一覧にする。戻り値: [形, 候補]
function fuller(p, sure, roots, clock, firm, pool) {
  if (p.url || sure.every(function (c) { return asWritten(p, c); })) return [p, sure];
  function deepest(a) { return Math.max.apply(null, a.map(function (c) { return c.depth; })); }
  var depth = deepest(sure), forms = cutVariants(p, topNames(clock, roots));
  var known = sure.map(function (c) { return nameKey(c.path); });
  for (var i = 0; i < forms.length; i++) {
    var v = forms[i];
    var got = tag(resolveParsed(v, roots, clock), v, firm).filter(function (c) { return c.kind !== 'partial' && c.depth >= depth; });
    var now = got.filter(function (c) { return asWritten(v, c) && !c.cautious; });
    // 名前が似ているだけの候補は、後ろの文 (「です。」など) を外してぴったり合った物に絞る
    var same = !v.dropped.trim() && now.every(function (c) { return known.indexOf(nameKey(c.path)) >= 0; });
    if (now.length && (deepest(now) > depth || same)) return [v, now];
    got.forEach(function (c) {
      if (c.depth > depth) { hold(c, '前後の文を外して見つけた'); pool.push(c); }
    });
  }
  return [p, sure];
}

// 「成果物→案」を 2 階層に読んだ場所と、その文字のままの名前の場所が両方あれば、両方を並べる
function arrowNames(p, variants, roots, clock, sure) {
  if (p.literal && sure.some(function (c) { return c.kind === 'exact'; })) return [];   // 手元の絶対パスの、書かれたとおりの場所
  var got = [];
  variants.forEach(function (v) {
    if (v.literal === p.literal || v.src !== p.src || v.dropped || p.dropped) return;
    got = got.concat(resolveParsed(v, roots, clock).filter(function (c) { return asWritten(v, c); }));
  });
  return got.filter(function (c) { return !sure.some(function (s) { return nameKey(c.path) === nameKey(s.path); }); });
}

// 文の中の時刻・日付 (「10:05」「12/18」) と、箇条書きの番号。「:」「/」は名前に使えないので、年度や回とは違う
var TIME_RE_G = /(^|\D)\d{1,2}[:\/]\d{1,2}(?:[:\/]\d{1,2})?(?!\d)/g;
var MARK_RE = /^(?:[(\[【]?\d{1,3}[)\].】]|[(\[【][a-z][)\]】]|[a-z][.)])(?!\d)/;

// written が、実在の名前 real の前に文や記号が付いただけの物か (「数学の資料は 業務関係」「▼業務関係」「(1) 業務関係」)。
// 年度や「旧」が付いた物と、区切り無しでつながる物 (「新業務関係」) は違う
function onlyTextBefore(written, real) {
  var a = foldKey(written), b = foldKey(real);
  var head = b && a.slice(-b.length) === b ? a.slice(0, -b.length) : '';
  if (!head || !/(?:[^\p{L}\p{N}]|[はのにをがでへもと])$/u.test(head)) return false;
  return !droppedMatters(head.trim().replace(MARK_RE, ''));
}

// 似ているが違う名前か。先頭の数字だけが違う物 (「2025年第2回」と「2026年第2回」・「2025」と「2026」) も入れる
function nearNames(a, b) {
  var x = norm(a).replace(/^\d+/, ''), y = norm(b).replace(/^\d+/, '');
  return similarity(a, b) >= FUZZY_MIN || (!x && !y) || similarity(x, y) >= FUZZY_MIN;
}

// 名前から削った文字に、年度・回・版の数字、「B」のような 1 文字の英字、古い物・版を表す語、拡張子、パスの区切りがあるか
// (「13_進行マップ （旧）」の「（旧）」や「2026 提出資料」の「2026」を外して、別の物を自動で開かないため)
function dropsKind(p) { return droppedMatters(p.dropped || ''); }
function droppedMatters(text) {
  var d = foldKey(text).replace(TIME_RE_G, '$1')
    .replace(/<([^<>]*)>/g, '$1').replace(/(?:dropbox|ドロップボックス)\s*[>→⇒›»]/g, '');   // 「＜保存先＞」「Dropbox > 」は、省いた階層ではない
  return !!d && (d.match(DIGITS_G) !== null || singleLetters(d).length > 0 || versionWords(d).length > 0 ||
    DROPPED_EXT_RE.test(d) || /[\/\\>→⇒›»]/.test(d));
}

// 時間切れや応答しない場所で、あるか無いかが分からなかった所があれば、末尾や似た名前で当てた候補は
// 自動では開かない (書かれたパスそのもの・会社のフォルダの名前で当てた物 (firm) は確かなので、そのまま。
// Dropbox の場所が応答しないだけなら、書かれた階層が全部そろった物 (full) もそのまま。ただし、会社の Dropbox と
// 分かる書き方 (named) では、今の会社用の Dropbox の中の物だけ。ほかのサービスの控えかもしれないときは一覧にする)
function unsure(cands, clock, named) {
  if (clock.truncated) cands.forEach(function (c) { addNote(c, '名前が多く、途中までしか調べていない'); });
  if (clock.unknown || DEAD_MAIN) {
    cands.forEach(function (c) {
      var ok = c.full && (!named || FIRM_NOW.concat(ANCHORS.map(function (a) { return a[1]; })).some(function (d) { return under(c.path, d); }));   // 会社用の一番上から全部そろった
      if (!c.firm && (clock.unknown || !ok) && c.score >= AUTO_OPEN_SCORE) { c.score = FUZZY_CAP; addNote(c, UNSURE_NOTE); }
    });
  }
  return cands;
}

function finish(cands) {
  if (cands.some(function (c) { return c.kind !== 'partial'; })) {
    cands = cands.filter(function (c) { return c.kind !== 'partial'; });
  } else {   // 途中までしか無ければ、深い順に MAX_PARTIALS 件
    cands = cands.slice().sort(function (a, b) { return b.depth - a.depth; }).slice(0, MAX_PARTIALS);
  }
  var order = {exact: 0, mapped: 1, fuzzy: 2, partial: 3};
  var uq = {}, outs = [];
  cands.map(function (c, i) { return {c: c, i: i}; })
    .sort(function (a, b) { return (b.c.score - a.c.score) || (order[a.c.kind] - order[b.c.kind]) || (a.i - b.i); })
    .forEach(function (x) {
      var key = x.c.path.normalize('NFC').toLowerCase();
      if (!Object.prototype.hasOwnProperty.call(uq, key)) { uq[key] = 1; outs.push(x.c); }
    });
  outs = outs.slice(0, MAX_CANDIDATES);
  var clock = new Clock(FINISH_TIMEOUT);   // 解決とは別の持ち時間で、フォルダかファイルかを確かめる
  var UNKNOWN = {};                        // 確かめられなかった (時間切れ・呼び出しの上限・例外)
  outs.forEach(function (c) {
    var st = call(clock, stat, c.path, 0);
    c.is_dir = st === 2;
    c.is_file = st === 1;
    c.open_path = c.path;
    c.is_pkg = false;
    c.finder = false;
    if (c.is_dir) {
      // アプリ・書類 (.app など) は実体がフォルダ。開くと実行されるので、ファイルと同じに扱う。
      // シンボリックリンクは stat ではリンク先をたどるが、isFilePackageAtPath はたどらない。
      // /Applications/Safari.app のようにアプリへのリンクがあるので、リンクを解いた先で判定する。
      var real = call(clock, realPath, c.path, UNKNOWN);
      var pkg = real === UNKNOWN ? UNKNOWN : call(clock, isPackageDeep, real, UNKNOWN);
      // 分からないときは、開かない側 (パッケージ・Finder が開く物でない) に倒す
      c.is_pkg = pkg === UNKNOWN ? true : !!pkg;
      if (real !== UNKNOWN) c.open_path = real;
      var fnd = (real === UNKNOWN || pkg === UNKNOWN || pkg) ? UNKNOWN : call(clock, openedByFinder, real, UNKNOWN);
      c.finder = fnd === UNKNOWN ? false : !!fnd;
      if (pkg === UNKNOWN) c.note = (c.note ? c.note + '。' : '') + 'アプリかどうかを確かめられなかった';
    }
    c.score = Math.floor(c.score * 1000 + 1e-6) / 1000;   // 切り上げない (0.8497 を 0.85 にして自動で開かない)
  });
  return outs;
}

function resolve(text, roots, total) {
  if (!parseVariants(text).length) return [];
  var clock = new Clock(total === undefined ? TOTAL_TIMEOUT : total);
  var variants = parseVariants(text, topNames(clock, roots));
  var pool = [];
  var firm = variants.some(function (v) { return fromFirm(v.comps); });
  var named = firm || variants.some(function (v) { return v.url; });   // 会社の Dropbox と分かる書き方
  // 「→」の入った名前 (「甲社様→乙社」) は、書かれたままの形が実在すれば、区切りに読み替えない
  var asis = variants.filter(function (v) {
    return v.literal && !v.dropped && resolveParsed(v, roots, clock).some(function (c) { return asWritten(v, c); });
  });
  variants = asis.concat(variants.filter(function (v) { return asis.indexOf(v) < 0; }));
  for (var i = 0; i < variants.length; i++) {
    var p = variants[i];
    var got = tag(resolveParsed(p, roots, clock), p, firm);
    got.forEach(function (c) {   // 同じ行の先の形で、自動で開かない理由があった場所は、文を外した形でも上の階層を省いているなら開かない
      var old = pool.filter(function (h) { return h.cautious && h.src === c.src && nameKey(h.path) === nameKey(c.path); })[0];
      if (old && c.score >= AUTO_OPEN_SCORE && !asWritten(p, c)) hold(c, old.note);
    });
    var sure = got.filter(function (c) { return c.kind !== 'partial' && c.score >= AUTO_OPEN_SCORE; });
    if (sure.length) {
      var full = fuller(p, sure, roots, clock, firm, pool);
      p = full[0]; sure = full[1];
      if (!p.pathlike && variants.some(function (v) { return v.pathlike; })) {   // 「担当/期限」の下の行の「数学」など
        sure.forEach(function (c) { hold(c, 'パスらしい行は、ほかにある'); });
      }
      var extra = fromOtherLines(p, variants, roots, clock, sure, firm);
      extra.forEach(function (c) { hold(c, '別の行にも別の場所が書いてある'); });
      if (extra.length) sure.forEach(function (c) { hold(c, '別の行にも別の場所が書いてある'); });
      var arrow = arrowNames(p, variants, roots, clock, sure);
      if (arrow.length) arrow.concat(sure).forEach(function (c) { hold(c, '矢印の入った名前の場所もある'); });
      extra = extra.concat(arrow);
      // 先に試した (元の形に近い) 形で、自動で開かない理由のある候補が出ていれば、それも並べる
      var held = pool.filter(function (c) { return c.cautious && !sure.some(function (s) { return dup(c, s); }); });
      if (!p.dropped.trim() && sure.every(function (c) { return asWritten(p, c); })) {
        // 「資料は A/B/C」の A を省いて見つけた B/C は、文を外した A/B/C がぴったり当たれば並べない
        var most = Math.max.apply(null, sure.map(function (c) { return c.depth; }));
        held = held.filter(function (c) { return c.src !== p.src || c.depth >= most; });
      }
      if (held.length) sure.forEach(function (c) { hold(c, 'ほかにも候補がある'); });
      return unsure(finish(sure.concat(extra, held)), clock, named);
    }
    pool = pool.concat(got);
    if (clock.over()) break;
  }
  // 矢印の左だけの場所より、全体を読んで途中まで当たった場所の方が深ければ、左だけの方は出さない
  pool = pool.filter(function (c) {
    return !pool.some(function (d) { return halfOf(c.src, d.src) && nameKey(d.path) !== nameKey(c.path) && under(d.path, c.path); });
  });
  return unsure(finish(pool), clock, named);
}

function shouldAutoOpen(cands) {
  if (cands.length !== 1) return false;
  return cands[0].kind !== 'partial' && cands[0].score >= AUTO_OPEN_SCORE;
}

// ---------------------------------------------------------------- 探す場所を自動で見つける

function resolvedKey(p) {
  var r = ObjC.unwrap($(p).stringByResolvingSymlinksInPath);
  return (typeof r === 'string' ? r : p).normalize('NFC').toLowerCase();
}

// シンボリックリンクか (リンク先をたどらずに見る)
function isSymlink(path) {
  var a = FM.attributesOfItemAtPathError($(path), $());
  return !!a && !a.isNil() && ObjC.unwrap(a.objectForKey('NSFileType')) === 'NSFileTypeSymbolicLink';
}

// シンボリックリンクなら 1 段だけ解いた先 (先には触らない)。リンクでなければ元のまま
function linkTarget(path) {
  var t = FM.destinationOfSymbolicLinkAtPathError($(path), $());
  var r = t && !t.isNil() ? ObjC.unwrap(t) : '';
  if (typeof r !== 'string' || !r) return path;
  return r.charAt(0) === '/' ? r : ObjC.unwrap($(path.slice(0, path.lastIndexOf('/') + 1) + r).stringByStandardizingPath);
}

// 名前が「.」で始まらないフォルダ (アプリ・書類・リンクを除く) の名前。名前順で limit 個まで。
// 読めない・応答しないときは [] にし、DEAD_MAIN に数える (会社用のフォルダを見落としたまま、ほかの場所に決めないため。
// 個人用 (personal) は数えない)
function childDirs(path, limit, personal) {
  if (linkTarget(path).indexOf(VOLUMES_DIR + '/') === 0) {   // 外付け・共有は、途中で止まることがあるので別プロセスで
    var got = runOut(FIND_BIN, [path + '/', '-mindepth', '1', '-maxdepth', '1', '-type', 'd', '-not', '-name', '.*', '-print0'], PROBE_TIMEOUT);
    if (got === null) { if (!personal) DEAD_MAIN++; return []; }
    return got.split('\u0000').filter(function (x) { return x; }).map(lastName)
      .filter(function (n) { return !isPackage(path + '/' + n); }).sort().slice(0, limit);
  }
  var listed = listdir(path);
  if (!listed && !personal) DEAD_MAIN++;
  var names = (listed || []).filter(function (n) { return n.charAt(0) !== '.'; }).sort();
  var out = [];
  for (var i = 0; i < names.length && out.length < limit; i++) {
    var p = path + '/' + names[i];
    if (isSymlink(p)) continue;   // リンク先が止まっていると巻き込まれる
    if (stat(p) === 2 && !isPackage(p)) out.push(names[i]);
  }
  return out;
}

// 同期の印 (拡張属性 com.apple.file-provider-domain-id) が付いたフォルダか。
// ~/Library/CloudStorage には、同期が外れた古いフォルダが残ることがある (印が無い)
function hasDomainId(path) {
  var a = FM.attributesOfItemAtPathError($(path), $());
  if (!a || a.isNil()) return false;
  var ext = a.objectForKey('NSFileExtendedAttributes');
  if (!ext || ext.isNil()) return false;
  var v = ext.objectForKey('com.apple.file-provider-domain-id');
  return !!v && !v.isNil();
}

// JSON を読む。ファイルが無いのは普通なので null (記録しない)。読めない・形が壊れているときは、ログに残して null
function readJson(path, what) {
  if (!FM.fileExistsAtPath($(path))) return null;
  try {
    var s = $.NSString.stringWithContentsOfFileEncodingError($(path), $.NSUTF8StringEncoding, $());
    var t = ObjC.unwrap(s);
    if (typeof t !== 'string') { log('json_unreadable', {what: what, file: path}); return null; }
    return JSON.parse(t.replace(/^\uFEFF/, ''));
  } catch (e) {
    log('json_error', {what: what, file: path, err: String(e).slice(0, 200)});
    return null;
  }
}

function expandHome(p) {
  return (p === '~' || p.indexOf('~/') === 0) ? HOME + p.slice(1) : p;
}

// config.json を読んで、形の合う項目だけ取り出す。形の違う項目は外してログに残し、残りで進める
// 戻り値: {roots: [{path, strong}], anchors: [{name, path}]}
function loadConfig() {
  var out = {roots: [], anchors: []};
  var cfg = readJson(CONFIG_PATH, 'config');
  if (cfg === null) return out;
  LOG_PATHS = cfg.log_paths === true;
  if (typeof cfg !== 'object' || Array.isArray(cfg)) {
    log('config_invalid', {reason: '全体が { } の形ではない'});
    return out;
  }
  function items(key, each) {
    if (cfg[key] === undefined) return;
    if (!Array.isArray(cfg[key])) { log('config_invalid', {key: key, reason: '[ ] の形ではない'}); return; }
    cfg[key].forEach(function (x, i) {
      var ok = false;
      try { ok = each(x); } catch (e) { ok = false; }
      if (!ok) log('config_invalid', {key: key, index: i, reason: '項目の形が違うので外した'});
    });
  }
  items('roots', function (r) {
    var path = typeof r === 'string' ? r : (r && typeof r === 'object' && typeof r.path === 'string' ? r.path : '');
    if (!path.trim()) return false;
    out.roots.push({path: expandHome(path.trim()), strong: !!(r && typeof r === 'object' && r.strong)});
    return true;
  });
  items('anchors', function (a) {
    if (!a || typeof a !== 'object' || typeof a.name !== 'string' || typeof a.path !== 'string') return false;
    if (!a.name.trim() || !a.path.trim()) return false;
    out.anchors.push({name: a.name, path: expandHome(a.path.trim())});
    return true;
  });
  return out;
}

// 戻り値: {roots: [[場所, 強い当たりか]], anchors: [[名前, 場所]], dropbox: [...], google: [...], dead: [...]}
function discover() {
  var strong = [], weak = [], seen = {}, dead = [];
  function add(list, path, isStrong, known) {   // known: フォルダだと確かめ済み
    if (!known && stat(path) !== 2) return;
    var key = resolvedKey(path);
    if (seen[key]) return;   // ~/Dropbox が CloudStorage への別名のときの二重登録を防ぐ
    seen[key] = 1;
    list.push([path, isStrong]);
  }
  var cfg = loadConfig();

  // /Volumes の下 (共有サーバー・外付けディスク) と設定で足した場所は、応答するかを先に別プロセスで確かめる
  var vols = (listdir(VOLUMES_DIR) || []).filter(function (n) { return n.charAt(0) !== '.'; }).sort()
    .map(function (n) { return VOLUMES_DIR + '/' + n; });
  var probed = probeDirs(cfg.roots.map(function (r) { return r.path; })
    .concat(cfg.anchors.map(function (a) { return a.path; }), vols));
  vols.forEach(function (v) { VOLUME_STATE[v] = probed[v]; });
  Object.keys(probed).forEach(function (p) { if (probed[p] === 'dead') dead.push(p); });
  if (dead.length) log('root_dead', {paths: dead});

  cfg.roots.forEach(function (r) { if (probed[r.path] === 'dir') add(r.strong ? strong : weak, r.path, r.strong, true); });
  var cfgAnchors = [];
  cfg.anchors.forEach(function (a) { if (probed[a.path] !== 'dead') cfgAnchors.push([a.name, a.path]); });

  // Dropbox・Google ドライブ。~/Library/CloudStorage の下は、同期の印がある物だけ採る
  var cs = HOME + '/Library/CloudStorage';
  var dropboxByName = [], google = [];
  (listdir(cs) || []).sort().forEach(function (n) {
    var p = cs + '/' + n;
    if (n.indexOf('Dropbox') === 0) { if (hasDomainId(p)) dropboxByName.push(p); }
    else if (n.indexOf('GoogleDrive-') === 0) { if (hasDomainId(p)) google.push(p); }
  });
  (listdir(HOME) || []).sort().forEach(function (n) {
    // 名前の形は「Dropbox」「Dropbox (名前)」「会社名 Dropbox」だけ (Windows 版と同じ)
    if (n.charAt(0) !== '.' && (n === 'Dropbox' || n.indexOf('Dropbox (') === 0 || /\sDropbox$/.test(n))) dropboxByName.push(HOME + '/' + n);
  });
  // Dropbox の設定 (info.json) に書いてある場所のうち、実在して応答する物だけを Dropbox として使う。
  // 1 つも無ければ (古い場所だけが残っているときなど)、名前で見つけた物 (CloudStorage・ホームの「… Dropbox」) を使う。
  // 応答しないと分かった /Volumes の下の場所は、ここでも触らない (もう一度調べて待たないため)
  var infoPaths = [];   // [{path, kind: 'business' | 'personal' | ''}]
  var info = readJson(HOME + '/.dropbox/info.json', 'dropbox');
  if (info && typeof info === 'object') {
    Object.keys(info).forEach(function (k) {
      if (!info[k] || typeof info[k].path !== 'string' || !info[k].path) return;
      var kind = (k === 'business' || info[k].is_team === true) ? 'business' : (k === 'personal' ? 'personal' : '');
      infoPaths.push({path: info[k].path, kind: kind});
    });
  }
  // 外付けディスク・共有の上 (リンクの先を含む) は、その場所が応答するかを別プロセスで確かめてから触る
  function dropboxUsable(d) {
    var real = blockedPath(d) ? d : linkTarget(d);   // 応答しないと分かった場所は、リンクの先も調べない
    if (real.indexOf(VOLUMES_DIR + '/') !== 0) return stat(d) === 2;
    var state = blockedPath(real) ? 'dead' : probeDirs([real])[real];
    if (state === 'dead') {
      dead.push(d);
      DEAD_PATHS.push(d);
      log('dropbox_dead', {path: d});
    }
    return state === 'dir';
  }
  var dropbox = infoPaths.filter(function (x) { return dropboxUsable(x.path); });
  DEAD_MAIN = infoPaths.filter(function (x) { return x.kind !== 'personal' && DEAD_PATHS.indexOf(x.path) >= 0; }).length;
  // info.json の会社用の場所が無くなっている・登録が無くて個人用だけが生きているときも、名前で見つけた物を足す。
  // CloudStorage に同期中の会社用があればそれだけを足す (ホームに残った移転前のコピーを、同じ扱いにしない)
  var firmInfo = infoPaths.filter(function (x) { return x.kind === 'business'; });
  var firmLost = firmInfo.length > 0 && !firmInfo.some(function (x) { return dropbox.indexOf(x) >= 0 || DEAD_PATHS.indexOf(x.path) >= 0; });
  var synced = dropboxByName.filter(function (p) { return p.indexOf(cs + '/') === 0 && fromFirm([lastName(p)]); });
  if (!dropbox.length || firmLost || (!firmInfo.length && synced.length)) {
    dropbox = dropbox.concat((dropbox.length && synced.length ? synced : dropboxByName).filter(dropboxUsable).map(function (p) {
      return {path: p, kind: synced.indexOf(p) >= 0 ? 'business' : /[(-](?:個人|personal)\)?$/i.test(p) ? 'personal' : ''};
    }));
  }
  var firmNow = uniq(dropbox.filter(function (x) { return x.kind === 'business'; })
    .concat(firmInfo.filter(function (x) { return DEAD_PATHS.indexOf(x.path) >= 0; })).map(function (x) { return x.path; }));

  // Dropbox: 本体と、その 1 階層下のフォルダ (チームのフォルダ。MAX_DROPBOX_CHILDREN まで) を強い場所にする
  var dbRoots = [];
  dropbox.forEach(function (x) {
    var d = x.path;
    var key = resolvedKey(d);
    var same = dbRoots.filter(function (y) { return y.key === key; })[0];
    if (same) { if (!same.kind) same.kind = x.kind; return; }
    dbRoots.push({path: d, key: key, kind: x.kind, children: childDirs(d, MAX_DROPBOX_CHILDREN, x.kind === 'personal')});
  });
  var anchors = cfgAnchors.slice();
  dbRoots.forEach(function (d) {
    add(strong, d.path, true, true);
    d.children.forEach(function (c) { add(strong, d.path + '/' + c, true, true); });
  });
  ANCHOR_NAMES.forEach(function (name) {
    var found = false;
    dbRoots.forEach(function (d) {
      if (d.kind === 'personal') return;   // 個人用の中の同じ名前の控えは使わない
      if (norm(d.path.replace(/\/+$/, '').split('/').pop()) === norm(name)) { anchors.push([name, d.path]); found = true; return; }
      d.children.forEach(function (c) {
        if (norm(c) !== norm(name)) return;
        var team = d.path + '/' + c;
        anchors.push([name, team]);
        found = true;
        // チームのフォルダが 1 階層下にあるときは、その下 (業務関係 など) も強い場所にする (Windows 版と同じ)
        childDirs(team, MAX_DROPBOX_CHILDREN).forEach(function (g) { add(strong, team + '/' + g, true, true); });
      });
    });
    if (!found) {
      // チームのフォルダが Dropbox の根そのものの形。結び付けてよいのは、根の名前がチームのフォルダ名と同じとき、
      // または info.json の business の場所のときだけ (個人用 personal には結び付けない。先頭の根を代わりに使わない)
      dbRoots.forEach(function (d) {
        if (d.kind === 'business') anchors.push([name, d.path]);
      });
    }
  });
  // Google ドライブ: 下のマイドライブ・共有ドライブが強い場所、GoogleDrive-* 自体が弱い場所
  var gdNames = ['マイドライブ', 'My Drive', '共有ドライブ', 'Shared drives'];
  var gWeak = [];
  google.forEach(function (g) {
    if (stat(g) !== 2) return;
    gdNames.forEach(function (name) { add(strong, g + '/' + name, true, false); });
    gWeak.push(g);
  });
  // 弱い場所: ホーム、Google ドライブの根、/Volumes の下の共有 (応答を確かめた物だけ。起動ディスクへのリンクは除く)
  add(weak, HOME, false, true);
  gWeak.forEach(function (g) { add(weak, g, false, true); });
  vols.forEach(function (v) {
    if (probed[v] === 'dir' && resolvedKey(v) !== '/') add(weak, v, false, true);
  });
  return {
    roots: strong.concat(weak),
    anchors: anchors,
    dropbox: dbRoots.map(function (d) { return d.path; }),
    firm: firmNow,
    personal: dbRoots.filter(function (d) { return d.kind === 'personal'; }).map(function (d) { return d.path; }),
    google: google,
    dead: dead
  };
}

// ---------------------------------------------------------------- 開く・選ぶ

// 試験用: 画面を出さない試験 (PATH_OPEN_NOUI=1) のときだけ、PATH_OPEN_OPEN_BIN で open の代わりの実行ファイルを指せる
function openBin() {
  return (envGet('PATH_OPEN_NOUI') === '1' && envGet('PATH_OPEN_OPEN_BIN')) || '/usr/bin/open';
}

function launchOpen(args) {
  var t = null, launched = false;
  try {
    t = $.NSTask.alloc.init;
    t.executableURL = $.NSURL.fileURLWithPath(openBin());
    t.arguments = $(args);
    launched = !!t.launchAndReturnError($());
  } catch (e) { launched = false; }
  if (launched) {
    t.waitUntilExit;
    return Number(t.terminationStatus);
  }
  // 起動できなかったときだけ、シェルを通して 1 回試す (引数は引用符で囲む)
  var q = args.map(function (x) { return "'" + x.replace(/'/g, "'\\''") + "'"; }).join(' ');
  stdAdditions().doShellScript(openBin() + ' ' + q);   // 終了値が 0 でなければ例外になる (openInFinder が受ける)
  return 0;
}

// フォルダだけ open <パス>。ファイル・アプリ・書類・確かめられなかった物は open -R で場所を見せる
// open するのは、リンクを解いた先がフォルダで、パッケージでなく、Finder が開く物だと確かめられたときだけ。
// その場合も、解いた先のパスを渡す (リンクのまま渡すと、リンク先がアプリのとき起動してしまう)
function openAction(c) {
  var openable = c.is_dir && !c.is_pkg && c.finder === true;
  return openable ? {action: 'open', args: [c.open_path || c.path]} : {action: 'reveal', args: ['-R', c.path]};
}

// 開く直前にもう一度確かめる (一覧を出している間に、同期で同じ名前のファイルやアプリに変わった・動いた物のため)
// 戻り値: 'gone' (見つからない) か 'ok' (フォルダのままでなければ、c を「場所を見せるだけ」の形に直す)
function recheck(c) {
  if (blockedPath(c.path)) return 'ok';
  if (!stat(c.path) && !isSymlink(c.path)) return 'gone';
  if (!(c.is_dir && !c.is_pkg && c.finder)) return 'ok';
  var real = realPath(c.path);
  if (stat(real) === 2 && !isPackageDeep(real) && openedByFinder(real)) c.open_path = real; else c.finder = false;
  return 'ok';
}

// 開けたら true。開けなかったら、ログに失敗と書いて短い画面で知らせ、false
function openInFinder(c) {
  var state = 'ok';
  try { state = recheck(c); } catch (e0) { c.finder = false; }
  var a = openAction(c);
  var status = -1, err = '';
  if (state === 'ok') try { status = launchOpen(a.args); } catch (e) { err = String((e && e.errorNumber) || (e && e.name) || ''); }
  if (status === 0) return true;
  log('open_failed', {path: c.path, action: a.action, status: status, err: err, gone: state === 'gone'});
  var why = state === 'gone' ? '見つかりませんでした。\n\n移動したか、名前が変わったかもしれません。パスをもう一度コピーして、キーを押すと、探し直します。'
    : 'Finder で開けませんでした。\n\nDropbox などの同期が終わっているかを確かめて、もう一度コピーして、キーを押してください。';
  try { message(why + '\n\n' + short(c.path, 200)); } catch (e2) { /* 出せなくてもよい */ }
  return false;
}

function choose(cands, raw) {
  var labels = cands.map(function (c, i) {
    var tag = (c.is_file || c.is_pkg || (c.is_dir && !c.finder)) ? '  [ファイル]' : '';
    var note = c.note ? '  (' + c.note + ')' : '';
    return (i + 1) + '. ' + c.path + tag + note;
  });
  if (HOST) {
    out('@UI ' + JSON.stringify({kind: 'choose', raw: short(raw, 160), rows: labels}));
    var pick = readHostLine().pick;
    return typeof pick === 'number' && pick >= 0 && pick < cands.length ? cands[pick] : null;
  }
  var app = stdAdditions();
  bringToFront(app);
  var r;
  try {
    r = app.chooseFromList(labels, {
      withTitle: TITLE,
      withPrompt: 'コピーした文字: ' + short(raw, 120) + '\n\nどれを開きますか？',
      defaultItems: [labels[0]],
      okButtonName: '開く',
      cancelButtonName: '閉じる',
      multipleSelectionsAllowed: false,
      emptySelectionAllowed: false
    });
  } catch (e) {
    // 「閉じる」(エラー -128) は閉じられたこと。それ以外は画面が出せなかった記録を残す
    if (String(e).indexOf('-128') < 0 && String(e).indexOf('User canceled') < 0) log('choose_failed', {err: String(e).slice(0, 200)});
    return null;
  }
  if (!r || !r.length) return null;
  var idx = labels.indexOf(r[0]);
  return idx >= 0 ? cands[idx] : null;
}

function describe(c) {
  return {path: c.path, open_path: c.open_path, kind: c.kind, is_file: c.is_file, is_dir: c.is_dir, is_pkg: c.is_pkg,
          finder: c.finder, score: c.score, note: c.note, depth: c.depth, firm: c.firm, cautious: c.cautious};
}

// dry: 開く・画面を出す操作をせず、起こす操作を JSON で表示する
// quick: Command + C の 2 回押しで呼ばれたときの worth の値。1 (パスかもしれない) なら、書かれた階層が 2 つ以上見つかったときだけ画面を出す
function handle(text, ctx, dry, quick) {
  var t0 = Date.now();
  var digest = textDigest(text);
  function report(status, extra) {
    if (!dry) return;
    var o = {dry: true, status: status};
    for (var k in (extra || {})) o[k] = extra[k];
    out(JSON.stringify(o));
  }
  if (!text.trim()) {
    var emptyMsg = 'コピーした文字がありません。\n\n開きたいパスを選んでコピーしてから、キーを押してください。' + PASTE_HINT;
    if (!dry) message(emptyMsg);
    log('empty', {dry: dry, paste_access: pasteAccessBehavior()});
    report('empty', {alert: emptyMsg});
    return 'empty';
  }
  var cands = resolve(text, ctx.roots);
  var elapsed = Math.round((Date.now() - t0) / 10) / 100;
  var paths = cands.map(function (c) { return c.path; });
  var kinds = cands.map(function (c) { return c.kind + ':' + c.score; });
  if (!cands.length) {
    log('not_found', {text: digest, elapsed: elapsed, dry: dry});
    if (!dry && quick !== 1) message('このパスは見つかりませんでした。\n\n' + short(text, 300));
    report('not_found', {alert: 'このパスは見つかりませんでした。', elapsed: elapsed});
    return 'not_found';
  }
  if (shouldAutoOpen(cands)) {
    if (dry) {
      var act = openAction(cands[0]);
      report('opened', {action: act.action, args: act.args, candidate: describe(cands[0]), elapsed: elapsed});
    } else if (!openInFinder(cands[0])) {
      return 'open_failed';   // 失敗の記録と画面は openInFinder が出した
    }
    log('opened', {text: digest, path: cands[0].path, kinds: kinds, elapsed: elapsed, dry: dry});
    return 'opened';
  }
  if (!dry && quick === 1 && !cands.some(function (c) { return c.depth >= 2 && c.kind !== 'partial'; })) {
    log('ambiguous', {text: digest, kinds: kinds, cands: paths, elapsed: elapsed});
    return 'ambiguous';
  }
  if (dry) {
    log('ambiguous', {text: digest, kinds: kinds, cands: paths, elapsed: elapsed, dry: true});
    report('ambiguous', {would_choose: cands.map(describe), elapsed: elapsed});
    return 'ambiguous';
  }
  var c = choose(cands, text);
  if (c) {
    if (!openInFinder(c)) return 'open_failed';
    log('picked', {text: digest, kinds: kinds, at_row: cands.indexOf(c), cands: paths, picked: c.path, elapsed: elapsed});
    return 'picked';
  }
  log('cancelled', {text: digest, kinds: kinds, cands: paths, elapsed: elapsed});
  return 'cancelled';
}

// ---------------------------------------------------------------- 共通テスト

function relTo(root, p) {
  var pre = root.replace(/\/+$/, '') + '/';
  return p.indexOf(pre) === 0 ? p.slice(pre.length) : p;
}

// 合否は run_golden.py の check() と同じ。不合格なら理由、合格なら null
function checkCase(c, cands, root) {
  var exp = c.expect;
  var rels = cands.map(function (x) { return relTo(root, x.path); });
  var normed = rels.map(function (r) { return r.normalize('NFC').toLowerCase(); });
  function nl(s) { return s.normalize('NFC').toLowerCase(); }
  if (exp.empty) return cands.length ? '候補なしのはずが ' + JSON.stringify(rels) : null;
  if (exp.auto !== undefined) {
    if (!shouldAutoOpen(cands)) return '自動で開かない: ' + JSON.stringify(rels);
    if (normed[0] !== nl(exp.auto)) return '開く場所が違う: ' + rels[0] + ' (期待 ' + exp.auto + ')';
    if (exp.is_file !== undefined && cands[0].is_file !== exp.is_file) return 'is_file が ' + cands[0].is_file;
    return null;
  }
  if (exp.not_auto) return !shouldAutoOpen(cands) ? null : '自動で開いてしまう: ' + JSON.stringify(rels);
  if (exp.listed) {
    if (shouldAutoOpen(cands)) return '自動で開いてしまう: ' + JSON.stringify(rels);
    var missing = exp.listed.filter(function (x) { return normed.indexOf(nl(x)) < 0; });
    if (missing.length) return '一覧に無い: ' + JSON.stringify(missing) + ' (一覧 ' + JSON.stringify(rels) + ')';
    if (exp.first_kind && cands[0].kind !== exp.first_kind) return '1 件目の種類が ' + cands[0].kind;
    return null;
  }
  return 'expect の形が分からない';
}

function golden(jsonPath, workDir) {
  var data = readJson(jsonPath, 'テスト');
  if (!data) throw new Error('テストの JSON を読めない: ' + jsonPath);
  var root = workDir.replace(/\/+$/, '');
  data.tree.dirs.forEach(function (rel) {
    FM.createDirectoryAtPathWithIntermediateDirectoriesAttributesError(root + '/' + rel, true, $(), $());
  });
  data.tree.files.forEach(function (rel) {
    $('x').writeToFileAtomicallyEncodingError(root + '/' + rel, true, $.NSUTF8StringEncoding, $());
  });
  var roots = data.roots.map(function (r) { return [root + '/' + r.path, !!r.strong]; });
  ANCHORS = data.anchors.map(function (a) { return [a.name, root + '/' + a.path]; });
  var failed = 0;
  data.cases.forEach(function (c) {
    var why = null;
    try { why = checkCase(c, resolve(c.text, roots), root); } catch (e) { why = '例外: ' + e; }
    out((why ? 'NG ' : 'ok ') + c.id + (why ? '  ' + why : ''));
    if (why) failed++;
  });
  data.worth.forEach(function (t) {
    var got = worth(t[0]);
    if (got === t[1]) return;
    out('NG worth ' + JSON.stringify(t[0]) + ' が ' + got + ' (期待 ' + t[1] + ')');
    failed++;
  });
  var total = data.cases.length + data.worth.length;
  out((total - failed) + '/' + total + ' 件合格');
  return failed ? 1 : 0;
}

// ---------------------------------------------------------------- 二重起動を止める (ロックファイル)

var MY_PID = Number($.NSProcessInfo.processInfo.processIdentifier);
var HAVE_LOCK = false;

function readLock() {
  try {
    var s = ObjC.unwrap($.NSString.stringWithContentsOfFileEncodingError($(LOCK_PATH), $.NSUTF8StringEncoding, $()));
    if (typeof s !== 'string') return null;
    var lines = s.split('\n');
    var pid = Number(lines[0]), at = Number(lines[1]);
    return {pid: isNaN(pid) ? 0 : pid, at: isNaN(at) ? 0 : at};
  } catch (e) { return null; }
}

// pid のプロセスの起動コマンド (動いていなければ空)。PID の使い回しで別のプロセスを本体と取り違えないために見る
function processCommand(pid) {
  try {
    var t = $.NSTask.alloc.init;
    t.executableURL = $.NSURL.fileURLWithPath('/bin/ps');
    t.arguments = $(['-p', String(pid), '-o', 'command=']);
    var pipe = $.NSPipe.pipe;
    t.standardOutput = pipe;
    if (!t.launchAndReturnError($())) return '';
    var data = pipe.fileHandleForReading.readDataToEndOfFile;
    t.waitUntilExit;
    var s = ObjC.unwrap($.NSString.alloc.initWithDataEncoding(data, $.NSUTF8StringEncoding));
    return typeof s === 'string' ? s.trim() : '';
  } catch (e) { return ''; }
}

function lockIsStale(info) {
  if (!info || !info.pid) return true;                                   // 中身が読めない・空
  if (info.pid === MY_PID) return false;
  if (processCommand(info.pid).indexOf('osascript') < 0) return true;    // その PID は動いていない (または別のプロセス)
  return info.at > 0 && (Date.now() / 1000 - info.at) > LOCK_MAX_AGE;    // 動いていても、古すぎれば止まったままとみなす
}

// ロックを取る。取れなければ false (すでに本体が動いている)。
// 注: 古いロックの取り直しは「消して作り直す」ので、2 つが同時に古いと見たときに両方動く窓が残る。
//           ミリ秒の窓で、起きても画面が 2 つ出るだけ。厳密にするなら flock (JXA からは呼べない) か専用の小さな実行ファイルが要る
function acquireLock() {
  try {
    FM.createDirectoryAtPathWithIntermediateDirectoriesAttributesError(HOME + '/Library/Caches', true, $(), $());
    var tmp = LOCK_PATH + '.' + MY_PID + '.tmp';
    $(MY_PID + '\n' + Math.floor(Date.now() / 1000) + '\n').writeToFileAtomicallyEncodingError(tmp, true, $.NSUTF8StringEncoding, $());
    var got = false, noLock = false;
    for (var attempt = 0; attempt < 2 && !got; attempt++) {
      // ハードリンクは、すでにあれば失敗する (作る・失敗のどちらかが 1 回で決まる)。中身は書いたあと
      got = !!FM.linkItemAtPathToPathError(tmp, LOCK_PATH, $());
      if (!got) {
        var kind = fileKind(LOCK_PATH);
        if (kind === '') { log('lock_error', {err: 'ロックを作れない'}); noLock = true; break; }   // 不具合で止めない
        if (kind !== 'file') {
          // 同じ名前のフォルダ・リンクがある。消さずに残し、ロック無しで動かす (キーが効かなくならないように)
          log('lock_not_file', {kind: kind, path: LOCK_PATH});
          noLock = true;
          break;
        }
        var info = readLock();
        if (!lockIsStale(info)) break;
        log('lock_stale', {pid: info ? info.pid : null});
        removeRegularFile(LOCK_PATH);   // 自分のロックファイル (普通のファイル) だけ
      }
    }
    removeRegularFile(tmp);
    if (noLock) { HAVE_LOCK = false; return true; }
    HAVE_LOCK = got;
    if (!got) { var h = readLock(); log('busy', {holder_pid: h ? h.pid : null}); }
    return got;
  } catch (e) {
    log('lock_error', {err: String(e).slice(0, 200)});
    return true;   // ロックの不具合で、キーが効かなくならないように動かす
  }
}

function releaseLock() {
  if (!HAVE_LOCK) return;
  HAVE_LOCK = false;
  var info = readLock();
  if (info && info.pid === MY_PID) removeRegularFile(LOCK_PATH);
}

// ---------------------------------------------------------------- 入口

function start() {
  var d = discover();
  ANCHORS = d.anchors;
  FIRM_NOW = d.firm;
  PERSONAL_DROPBOX = d.personal;   // 会社のパスが個人用の Dropbox の下で見つかっても、自動では開かない (caution)
  return d;
}

function main(argv) {
  var dry = envGet('PATH_OPEN_DRY') === '1';
  argv = argv.filter(function (a) { if (a === '--dry-run') { dry = true; return false; } return true; });
  var cmd = argv[0] || '';
  if (cmd === '--golden') {
    if (argv.length < 3) { out('使い方: --golden <golden_cases.json> <一時フォルダ>'); return 2; }
    return golden(argv[1], argv[2]);
  }
  if (cmd === '--worth') { out(String(worth(argv[1] || ''))); return 0; }
  if (cmd === '--roots') {
    var dr = start();
    out(JSON.stringify({roots: dr.roots.map(function (r) { return {path: r[0], strong: r[1]}; }),
                        anchors: dr.anchors.map(function (a) { return {name: a[0], path: a[1]}; }),
                        dropbox: dr.dropbox, personal: dr.personal, google: dr.google, dead: dr.dead}, null, 1));
    return 0;
  }
  if (cmd === '--resolve') {
    if (argv.length < 2) { out('使い方: --resolve "文字"'); return 2; }
    var t0 = Date.now();
    var ctx0 = start();
    var cands = resolve(argv[1], ctx0.roots);
    out(JSON.stringify({elapsed: Math.round((Date.now() - t0) / 10) / 100, text: textDigest(argv[1]),
                        auto_open: shouldAutoOpen(cands), candidates: cands.map(describe)}, null, 1));
    return cands.length ? 0 : 4;
  }
  // 開く操作 (クリップボード・--open): すでに本体が動いていれば、何もせず終わる (キーの押し直しで 2 つ動かさない)
  if (!acquireLock()) {
    if (dry) out(JSON.stringify({dry: true, status: 'busy'}));
    return 0;
  }
  var text, quick = 0;
  if (cmd === '--host') {
    HOST = true;
    var asked = readHostLine();
    text = String(asked.text || '');
    if (asked.quick) {
      quick = worth(text);
      if (!quick) return 4;   // パスに見えない文字を 2 回コピーしただけ。フォルダも見に行かない (許可の画面を出さない)
    }
  } else if (cmd === '--open') text = argv[1] || '';
  else if (dry && envGet('PATH_OPEN_TEXT')) text = envGet('PATH_OPEN_TEXT');
  else text = readClipboard();
  var ctx = start();
  var st = handle(text, ctx, dry, quick);
  return (st === 'opened' || st === 'picked' || dry) ? 0 : 4;
}

function errOut(s) {
  try { $.NSFileHandle.fileHandleWithStandardError.writeData($(s + '\n').dataUsingEncoding($.NSUTF8StringEncoding)); } catch (e) { /* 出せなくてもよい */ }
}

// 終了値: 0 = 開いた・選んだ (試験は常に 0) / 4 = 見つからない・閉じた・開けなかった (本体が自分で画面を出した) /
//        5 = 本体の中のエラー (本体がログと画面を出した) / それ以外 (osascript が JS を読めない・動かせない = 1 など) = 本体が起動できなかった
var EXIT_HANDLED_ERROR = 5;

function run(argv) {
  var code;
  argv = argv || [];
  rotateIfBig(ERR_PATH);
  try {
    code = main(argv);
  } catch (e) {
    log('error', {trace: String(e && e.stack ? e.stack : e).slice(-2000)});
    out('エラー: ' + e);
    errOut('エラー: ' + (e && e.stack ? e.stack : e));
    if (envGet('PATH_OPEN_DRY') !== '1' && argv.indexOf('--dry-run') < 0 && !(argv[0] || '').match(/^--(golden|roots|resolve|worth)$/)) {
      try { message('うまく動きませんでした。\n\nもう一度試してください。くり返し出るときは、渡してくれた人に伝えてください。(記録: ~/Library/Logs/PathOpen.log)'); } catch (e2) { /* 出せなくてもよい */ }
    }
    code = EXIT_HANDLED_ERROR;   // 本体が自分でエラーを記録して知らせた。app は、これと 0・4 以外のとき (動かせなかったとき) だけ「うまく動きませんでした」と出す
  }
  releaseLock();
  if (code) $.exit(code);
}
