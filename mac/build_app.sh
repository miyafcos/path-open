#!/bin/bash
# パスを開く.app を Mac の上で作る (Xcode が要る)。
#
# 使い方 (Mac で・このフォルダと同じ並びの場所から):
#   bash build_app.sh make <作業フォルダ>     app を作る (配布用の署名の前まで) → <作業フォルダ>/パスを開く.app
#   bash build_app.sh sign <作業フォルダ>     Developer ID で署名する → <作業フォルダ>/export/パスを開く.app
#                                             Xcode の Apple ID を使うので、SSH からではなく、ログインした画面の中のターミナルで動かす
#   bash build_app.sh finish <作業フォルダ>   公証 (Apple の自動検査) に出し、結果を app に付けて zip にする → <作業フォルダ>/パスを開く.zip
#
# 自分の Mac で使うだけなら make までで動く。sign と finish は、ほかの人に配るときだけ要る:
#   APPLE_TEAM_ID   Apple Developer Program のチーム ID (sign で使う)
#   ASC_DIR         公証用の App Store Connect API キーの場所 (既定は ~/.appstoreconnect)。
#                   asc.json ({"key_id": "…", "issuer_id": "…"}) と private_keys/AuthKey_<key_id>.p8 を置く
set -eu
export LANG=ja_JP.UTF-8
HERE="$(cd "$(dirname "$0")" && pwd)"
CMD="$1"; WORK="$2"
NAME="パスを開く"; TEAM="${APPLE_TEAM_ID:-}"; VERSION="2.0"
export DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer
mkdir -p "$WORK"

set_aside() {   # 前に作った物を、消さずにゴミ箱へ移す
  for x in "$@"; do if [ -e "$x" ]; then mv "$x" "$HOME/.Trash/$(basename "${x%.*}")_$(date +%y%m%d_%H%M%S)_$RANDOM.${x##*.}"; fi; done
}

make_app() {
  local app="$WORK/$NAME.app" sdk; sdk="$(xcrun --sdk macosx --show-sdk-path)"
  set_aside "$app" "$WORK/icon.iconset"
  mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources/ja.lproj" "$WORK/icon.iconset"
  for a in arm64 x86_64; do
    xcrun swiftc -swift-version 5 -O -sdk "$sdk" -target "$a-apple-macos11.0" "$HERE/app/PathOpen.swift" -o "$WORK/bin_$a"
  done
  lipo -create "$WORK/bin_arm64" "$WORK/bin_x86_64" -output "$app/Contents/MacOS/PathOpen"
  for n in 16 32 128 256 512; do
    sips -z $n $n "$HERE/app/icon_1024.png" --out "$WORK/icon.iconset/icon_${n}x${n}.png" >/dev/null
    sips -z $((n * 2)) $((n * 2)) "$HERE/app/icon_1024.png" --out "$WORK/icon.iconset/icon_${n}x${n}@2x.png" >/dev/null
  done
  iconutil -c icns "$WORK/icon.iconset" -o "$app/Contents/Resources/AppIcon.icns"
  cp "$HERE/path_open_mac.js" "$app/Contents/Resources/"
  chmod 644 "$app/Contents/Resources/path_open_mac.js"
  python3 - "$app/Contents/Info.plist" "$VERSION" <<'PY'
import datetime, plistlib, sys
why = "コピーしたパスのフォルダを探して開くために使います。「許可」を押してください。"
plistlib.dump({
    "CFBundleIdentifier": "io.github.miyafcos.pathopen", "CFBundleExecutable": "PathOpen", "CFBundleName": "パスを開く",
    "CFBundleDisplayName": "パスを開く", "CFBundlePackageType": "APPL", "CFBundleIconFile": "AppIcon", "CFBundleDevelopmentRegion": "ja",
    "CFBundleShortVersionString": sys.argv[2], "CFBundleVersion": datetime.datetime.now().strftime("%Y%m%d%H%M"),
    "LSMinimumSystemVersion": "11.0", "LSUIElement": True, "NSHighResolutionCapable": True,
    "NSDesktopFolderUsageDescription": why, "NSDocumentsFolderUsageDescription": why, "NSDownloadsFolderUsageDescription": why,
    "NSNetworkVolumesUsageDescription": why, "NSRemovableVolumesUsageDescription": why, "NSFileProviderDomainUsageDescription": why,
}, open(sys.argv[1], "wb"))
PY
  codesign --force --options runtime --sign - "$app"
  codesign --verify --strict "$app"
  echo "作った: $app ($(lipo -archs "$app/Contents/MacOS/PathOpen"))"
}

sign_app() {
  [ -n "$TEAM" ] || { echo "環境変数 APPLE_TEAM_ID にチーム ID を入れる" >&2; return 1; }
  local app="$WORK/$NAME.app" arc="$WORK/PathOpen.xcarchive" out="$WORK/export"
  set_aside "$arc"; [ ! -e "$out" ] || mv "$out" "$HOME/.Trash/export_$(date +%y%m%d_%H%M%S)_$RANDOM"
  mkdir -p "$arc/Products/Applications"
  ditto "$app" "$arc/Products/Applications/$NAME.app"
  python3 - "$app/Contents/Info.plist" "$arc/Info.plist" "$WORK/export_options.plist" "$TEAM" <<'PY'
import datetime, plistlib, sys
src, info, opt, team = sys.argv[1:]
i = plistlib.load(open(src, "rb"))
plistlib.dump({"ApplicationProperties": {
    "ApplicationPath": "Applications/パスを開く.app", "Architectures": ["arm64", "x86_64"], "SigningIdentity": "", "Team": team,
    **{k: i[k] for k in ("CFBundleIdentifier", "CFBundleShortVersionString", "CFBundleVersion")}},
    "ArchiveVersion": 2, "CreationDate": datetime.datetime.now(), "Name": "PathOpen", "SchemeName": "PathOpen"}, open(info, "wb"))
plistlib.dump({"method": "developer-id", "teamID": team, "signingStyle": "automatic", "destination": "export"}, open(opt, "wb"))
PY
  xcodebuild -exportArchive -archivePath "$arc" -exportPath "$out" -exportOptionsPlist "$WORK/export_options.plist" -allowProvisioningUpdates
}

finish_app() {
  local app="$WORK/export/$NAME.app" asc="${ASC_DIR:-$HOME/.appstoreconnect}" key issuer
  key="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["key_id"])' "$asc/asc.json")"
  issuer="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["issuer_id"])' "$asc/asc.json")"
  codesign --verify --deep --strict "$app"
  codesign -dvv "$app" 2>&1 | grep -q "Authority=Developer ID Application" || { echo "Developer ID の署名ではない" >&2; exit 1; }
  cmp "$HERE/path_open_mac.js" "$app/Contents/Resources/path_open_mac.js"
  set_aside "$WORK/notary.zip" "$WORK/$NAME.zip"
  ditto -c -k --keepParent "$app" "$WORK/notary.zip"
  xcrun notarytool submit "$WORK/notary.zip" --key "$asc/private_keys/AuthKey_$key.p8" --key-id "$key" --issuer "$issuer" --wait --timeout 30m --output-format json > "$WORK/notary.json"
  python3 - "$WORK/notary.json" <<'PY'
import json, sys
r = json.load(open(sys.argv[1]))
print("公証:", r.get("status"), r.get("id"))
sys.exit(0 if r.get("status") == "Accepted" else 1)
PY
  xcrun stapler staple -q "$app"
  xcrun stapler validate -q "$app"
  spctl --assess --type execute -vv "$app" 2>&1
  ditto -c -k --keepParent "$app" "$WORK/$NAME.zip"
  shasum -a 256 "$WORK/$NAME.zip"
}

case "$CMD" in
  make) make_app ;;
  sign) { echo "SIGN start $(date '+%F %T')"; rc=0; ( set -e; sign_app ) || rc=$?; echo "SIGN exit=$rc $(date '+%F %T')"; } > "$WORK/sign.log" 2>&1
        tail -n 2 "$WORK/sign.log"; exit "$rc" ;;
  finish) finish_app ;;
  *) echo "make / sign / finish のどれかを付ける" >&2; exit 2 ;;
esac
