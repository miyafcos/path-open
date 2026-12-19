"""パスを開く.app を、偽のホームで 入れる → 開く → 入れ替える → 戻す → 外す まで通しで試す (Mac で動かす)。

使い方: python3 test_app_mac.py <パスを開く.app> <作業フォルダ (絶対パス)>
本物のホーム・Finder・クリップボードには触らず、画面も出さない (PATHOPEN_TEST=1・CFFIXED_USER_HOME)。launchd には試験用の名前で載せる。
"""
import json, os, plistlib, subprocess, sys, time, unicodedata
from pathlib import Path

APP, WORK = Path(sys.argv[1]), Path(sys.argv[2])
HOME = WORK / "home"
INST = HOME / "Applications/パスを開く.app"
SUP = HOME / "Library/Application Support/PathOpen"
PLIST = HOME / "Library/LaunchAgents/io.github.miyafcos.pathopen.test.plist"
LABEL = f"gui/{os.getuid()}/io.github.miyafcos.pathopen.test"
OPENED = WORK / "opened.txt"
bad = 0


def nfc(s: object) -> str:
    """Mac のファイル名は濁点が分かれた形で返ることがあるので、そろえて比べる"""
    return unicodedata.normalize("NFC", str(s))


def check(name: str, ok: bool, got: object = "") -> None:
    global bad
    bad += not ok
    print("ok  " if ok else "NG  ", name, "" if ok else got, flush=True)


def launch(app: Path, *args: str, text: str = "") -> subprocess.CompletedProcess:
    env = dict(os.environ, PATHOPEN_TEST="1", PATH_OPEN_NOUI="1", CFFIXED_USER_HOME=str(HOME), PATH_OPEN_OPEN_BIN=str(WORK / "open.sh"), PATH_OPEN_TEXT=text, PATHOPEN_LIMIT="4")
    return subprocess.run([str(app / "Contents/MacOS/PathOpen"), *args], env=env, capture_output=True, text=True, timeout=120)


def loaded() -> bool:
    return subprocess.run(["launchctl", "print", LABEL], capture_output=True).returncode == 0


def status() -> dict:
    try:
        return json.loads((SUP / "status.json").read_text())
    except OSError:
        return {}


def logged(event: str) -> bool:
    """ログはフォルダを開いたあとに書かれるので、3 秒まで待つ"""
    for _ in range(30):
        if event in (HOME / "Library/Logs/PathOpen.log").read_text():
            return True
        time.sleep(0.1)
    return False


def alive() -> bool:
    try:
        os.kill(status().get("pid", 0) or 10**9, 0)
        return True
    except OSError:
        return False


STUCK_JS = """
(function () {  // 出力をつかんだまま残る物を 1 本起動し、1 回目だけは終わらない
  var t = $.NSTask.alloc.init; t.executableURL = $.NSURL.fileURLWithPath('/bin/sleep'); t.arguments = $(['25']); t.launchAndReturnError($());
  if (!$.NSFileManager.defaultManager.fileExistsAtPath('%s')) {
    $('').writeToFileAtomicallyEncodingError('%s', true, $.NSUTF8StringEncoding, $()); $.NSThread.sleepForTimeInterval(60);
  }
})();
"""


def variant(name: str, build: str, broken: bool = False, stuck: bool = False) -> Path:
    d = WORK / name
    d.mkdir()
    app = d / "パスを開く.app"
    subprocess.run(["ditto", str(APP), str(app)], check=True)
    pl = app / "Contents/Info.plist"
    info = plistlib.loads(pl.read_bytes())
    info["CFBundleVersion"] = build
    pl.write_bytes(plistlib.dumps(info))
    if stuck:
        js, mark = app / "Contents/Resources/path_open_mac.js", "ObjC.import('stdlib');"
        s = js.read_text(encoding="utf-8")
        assert s.count(mark) == 1
        js.write_text(s.replace(mark, mark + STUCK_JS % ((str(WORK / "stuck_once"),) * 2)), encoding="utf-8")
    if broken:  # 常駐だけがすぐ落ちる版 (入れる画面は動く)
        exe = app / "Contents/MacOS/PathOpen"
        exe.rename(exe.with_name("PathOpen.real"))
        exe.write_text('#!/bin/bash\n[ "$1" = --resident ] && exit 0\nexec -a "$0" "$(dirname "$0")/PathOpen.real" "$@"\n')
        exe.chmod(0o755)
    # 公証していない版なので、ダウンロードの印が残っていると macOS が確認画面を出して止める
    subprocess.run(["xattr", "-dr", "com.apple.quarantine", str(app)], check=True)
    subprocess.run(["codesign", "--force", "--deep", "--sign", "-", str(app)], check=True, capture_output=True)
    return app


def host(text: str, quick: bool) -> tuple[int, str]:
    """探す処理だけを、常駐と同じ渡し方で動かす。(終了値, 出た行)"""
    env = dict(os.environ, PATH_OPEN_NOUI="1", CFFIXED_USER_HOME=str(HOME), PATH_OPEN_OPEN_BIN=str(WORK / "open.sh"))
    r = subprocess.run(["osascript", "-l", "JavaScript", str(INST / "Contents/Resources/path_open_mac.js"), "--host"], env=env, capture_output=True,
                       text=True, timeout=60, input=json.dumps({"text": text, "quick": quick}) + "\n")
    return r.returncode, r.stdout.strip()


def fire(wait: float = 8, name: str = "fire") -> str:
    """キーが押されたこと (name="copy" なら 2 回押しがあったこと) にして、open に渡った引数を返す"""
    OPENED.write_text("")
    subprocess.run(["osascript", "-l", "JavaScript", "-e",
                    "ObjC.import('Foundation'); $.NSDistributedNotificationCenter.defaultCenter.postNotificationNameObjectUserInfoDeliverImmediately('io.github.miyafcos.pathopen.test.%s', $(), $(), true); delay(0.3)" % name],
                   check=True, capture_output=True)
    end = time.time() + wait
    while time.time() < end and not OPENED.read_text():
        time.sleep(0.2)
    return nfc(OPENED.read_text().strip())


def main() -> int:
    for d in ("Library", "会社 Dropbox/業務関係/数学/13_進行マップ"):
        (HOME / d).mkdir(parents=True)
    (WORK / "open.sh").write_text(f'#!/bin/bash\necho "$@" >> "{OPENED}"\n')
    (WORK / "open.sh").chmod(0o755)
    b0 = plistlib.loads((APP / "Contents/Info.plist").read_bytes())["CFBundleVersion"]

    r = launch(APP, text="資料は 業務関係/数学/13_進行マップ に置きました")
    check("入れる", r.returncode == 0 and INST.exists() and "この Mac に入れますか" in r.stdout, r)
    check("常駐が動いてキーを登録した", status().get("state") == "ready" and status().get("build") == b0 and alive(), status())
    check("自動起動に載った", loaded() and nfc(plistlib.loads(PLIST.read_bytes())["ProgramArguments"][0]).startswith(nfc(INST)), PLIST.read_text())
    check("入れた app の署名が正しい", subprocess.run(["codesign", "--verify", "--strict", str(INST)]).returncode == 0)
    check("「入れました」の印を使い終えた", not (SUP / "welcome").exists())
    got = fire()
    check("キーでフォルダが開く", got.endswith("会社 Dropbox/業務関係/数学/13_進行マップ"), got)

    time.sleep(1)
    got = fire(name="copy")
    check("Command + C の 2 回押しでも開く", got.endswith("会社 Dropbox/業務関係/数学/13_進行マップ"), got)
    time.sleep(1)
    got = host("これ/それ", True), host("これ/それ", False), host("よろしくお願いします", True), host("/Users/tanaka/無い/どこにも無い", True)
    check("2 回押しは、パスか分からない文字で見つからなければ黙る", got[0] == (4, "") and "見つかりませんでした" in got[1][1], got)
    check("2 回押しは、パスでない文字では何もしない", got[2] == (4, ""), got)
    check("2 回押しでも、はっきりしたパスなら画面を頼む", got[3][1].startswith("@UI"), got)

    pid = status().get("pid")
    r = launch(APP)
    check("同じ版をもう一度開くと、入れ直さずに常駐だけ起動し直す", r.returncode == 0 and "画面" not in r.stdout and status().get("pid") != pid and alive(), r.stdout)
    pid = status().get("pid")
    r = launch(INST)
    check("入れた app を開いても常駐はそのまま", r.returncode == 0 and status().get("pid") == pid, r.stdout)
    (SUP / "settings.json").write_text('{"hotkey": "Control+Option+Shift+F7"}')

    new = variant("new", "209901010000")
    r = launch(new, text="このフォルダはどこにもない/まったく別の名前")
    check("新しい版に入れ替える", "新しい版に入れ替えますか" in r.stdout and status().get("build") == "209901010000" and alive(), r)
    check("入れ替えても、キーの設定が残る", status().get("hotkey") == "Control+Option+Shift+F7", status())
    check("見つからないパスでは開かない", fire(3) == "")
    r = launch(APP)
    check("古い版を開いても、新しい版のまま", "画面" not in r.stdout and status().get("build") == "209901010000", r.stdout)

    r = launch(variant("broken", "209912310000", broken=True))
    check("動かない版を入れると、失敗を知らせる", r.returncode == 1 and "うまくいきませんでした" in r.stdout, r)
    check("前の版に戻って動いている", status().get("build") == "209901010000" and alive() and loaded(), status())
    rest = sorted(nfc(p.name) for p in INST.parent.iterdir())
    check("作りかけの物が残っていない", rest == ["パスを開く.app"], rest)

    r = launch(INST, "--uninstall")
    time.sleep(1)
    check("外す", r.returncode == 0 and not INST.exists() and not PLIST.exists() and not loaded() and not alive(), r)
    check("外しても、キーの設定は残る", (SUP / "settings.json").exists())
    r = launch(APP, text="業務関係/数学/12_進行マップ")
    check("もう一度入れられる", status().get("state") == "ready" and alive() and status().get("hotkey") == "Control+Option+Shift+F7", r)
    got = fire()
    check("確かめが要るときは一覧を出し、選んだ物が開く", got.endswith("業務関係/数学") and logged("picked"), got)
    r = launch(variant("stuck", "209912310001", stuck=True), text="業務関係/数学/13_進行マップ")
    got = fire(3)
    check("探す処理が終わらない間は開かない", got == "", got)
    time.sleep(4)
    got = fire()
    check("時間切れで止めたあとも、次のキーで開く", got.endswith("13_進行マップ"), got)
    time.sleep(3)
    got = fire()
    check("出力をつかんだまま残る物があっても、次のキーで開く", got.endswith("13_進行マップ"), got)

    INST.rename(WORK / "すてた.app")  # 使う人が Finder でゴミ箱に入れたとき
    time.sleep(5)
    check("Finder で捨てても、常駐と自動起動の登録が残らない", not loaded() and not alive() and not PLIST.exists())
    print(f"不合格 {bad} 件")
    return 1 if bad else 0


if __name__ == "__main__":
    try:
        code = main()
    finally:
        subprocess.run(["launchctl", "bootout", LABEL], capture_output=True)
    sys.exit(code)
