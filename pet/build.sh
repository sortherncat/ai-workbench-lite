#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
output="$root/WorkbenchPet.app"
stage=$(mktemp -d "$root/.build.XXXXXX")
app="$stage/WorkbenchPet.app"
contents="$app/Contents"

cleanup() {
    if [[ -d "$stage/previous.app" && ! -e "$output" ]]; then
        mv -- "$stage/previous.app" "$output" || true
    fi
    rm -rf -- "$stage"
}
trap cleanup EXIT

mkdir -p "$contents/MacOS" "$contents/Resources"

/usr/bin/swiftc -Osize -whole-module-optimization -Xlinker -dead_strip \
    -target "$(uname -m)-apple-macos12.0" \
    "$root/src/main.swift" -o "$contents/MacOS/WorkbenchPet"

cat > "$contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleIdentifier</key><string>com.aiworkbench.pet</string>
    <key>CFBundleExecutable</key><string>WorkbenchPet</string>
    <key>CFBundleName</key><string>WorkbenchPet</string>
    <key>CFBundleDisplayName</key><string>WorkbenchPet</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>CFBundleShortVersionString</key><string>0.1.0</string>
    <key>CFBundleVersion</key><string>1</string>
    <key>LSMinimumSystemVersion</key><string>12.0</string>
    <key>LSUIElement</key><true/>
    <key>NSHighResolutionCapable</key><true/>
    <key>NSAppTransportSecurity</key>
    <dict><key>NSAllowsLocalNetworking</key><true/></dict>
</dict>
</plist>
PLIST

if [[ -d "$root/skins" ]]; then
    cp -R -- "$root/skins" "$contents/Resources/skins"
fi

/usr/bin/plutil -lint "$contents/Info.plist" >/dev/null
/usr/bin/codesign --force --sign - "$app" >/dev/null
if [[ -e "$output" ]]; then
    mv -- "$output" "$stage/previous.app"
fi
mv -- "$app" "$output"
echo "Built $output"
