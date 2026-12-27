#!/usr/bin/env bash
# The test for a real Mac, with Apple's own tools: builds a small app with two libraries and an icon, starts it,
# installs it into a scratch folder, packs it both ways and opens the packages again. Changes nothing outside
# that folder. It signs ad hoc, which needs no keychain, so it runs over ssh too. To notarize as well, which sends
# the little app to Apple and needs the desktop session:
#   IDENTITY="Developer ID Application: ..." PROFILE=<name in your keychain> bash tests/mac.sh
set -euo pipefail
cd "$(dirname "$0")/.."
python=${PYTHON:-/usr/bin/python3}
export PYTHONPATH="$PWD/src"
work=$(cd "$(mktemp -d "${TMPDIR:-/tmp}/mac-app-bundle.XXXXXX")" && pwd -P) # TMPDIR ends in a slash and is a link
mount=$work/mounted
mkdir "$mount"
trap 'hdiutil detach -quiet "$mount" 2> /dev/null || true; rm -rf "$work"' EXIT
app() { "$python" -m uppercut_mac_app_bundle "$@"; }
step() { printf '== %s\n' "$*"; }
same() { [ "$2" = "$3" ] || { printf 'FAILED %s\n  expected: %s\n  got:      %s\n' "$1" "$2" "$3" >&2; exit 1; }; }
starts() { same "$1 starts" playing "$("$1/Contents/MacOS/player")"; }

step 'a program with two libraries, as Homebrew would leave them'
lib=$work/homebrew/lib
mkdir -p "$lib"
echo 'int tone(void) { return 1; }' > "$work/tone.c"
echo 'int tone(void); int wave(void) { return tone() + 1; }' > "$work/wave.c"
printf '%s\n' '#include <stdio.h>' 'int wave(void);' 'int main(void) { puts("playing"); return wave() - 2; }' > "$work/player.c"
wide=-Wl,-headerpad_max_install_names
clang -dynamiclib $wide -install_name @rpath/libtone.1.dylib "$work/tone.c" -o "$lib/libtone.1.dylib"
clang -dynamiclib $wide -install_name "$lib/libwave.dylib" -Wl,-rpath,@loader_path "$work/wave.c" "$lib/libtone.1.dylib" \
  -o "$lib/libwave.dylib"
clang $wide -Wl,-rpath,"$lib" "$work/player.c" "$lib/libwave.dylib" -o "$work/player"
"$python" - "$work/icon.png" <<'PY'
import struct, sys, zlib
def part(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
row = b"\0" + b"".join(bytes((x // 4, 80, 200, 255)) for x in range(1024))
with open(sys.argv[1], "wb") as file:
    file.write(b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", 1024, 1024, 8, 6, 0, 0, 0)))
    file.write(part(b"IDAT", zlib.compress(row * 1024)) + part(b"IEND", b""))
PY

# What a Swift package leaves: a bundle without an Info.plist, which codesign cannot sign, and a read-only file.
mkdir "$work/Player_Player.bundle"
echo '{}' > "$work/Player_Player.bundle/words.json"
chmod 444 "$work/Player_Player.bundle/words.json"
printf '#!/bin/sh\necho updated\n' > "$work/update"

step 'build, twice'
identity=${IDENTITY:--}
build() {
  app build --name Player --id com.example.mac-app-bundle-check --version "$1" --binary "$work/player" --libraries \
    --binary "$work/update" --resource "$work/Player_Player.bundle" --icon "$work/icon.png" --identity "$identity" --out "$work/out"
}
build 1.0.0 > /dev/null
built=$(build 1.0.1)
same 'the app' "$work/out/Player.app" "$built"
mv "$work/homebrew" "$work/gone" # from here on only the copies in the app can be found
starts "$built"
app check "$built" --forbid "$work" > /dev/null

step 'an app inside the app, with two programs'
"$python" - "$built" "$work/nested" <<'PY'
import shutil, sys
from pathlib import Path
from uppercut_mac_app_bundle import Signing, sign_app
built, outer = Path(sys.argv[1]), Path(sys.argv[2]) / "Player.app"
shutil.copytree(built, outer, symlinks=True)
inner = outer / "Contents" / "Library" / "LoginItems" / "Player.app"
shutil.copytree(built, inner, symlinks=True)
shutil.copyfile(inner / "Contents" / "MacOS" / "player", inner / "Contents" / "MacOS" / "zoom")
(inner / "Contents" / "MacOS" / "zoom").chmod(0o755)
sign_app(outer, Signing())
PY
app check "$work/nested/Player.app" > /dev/null
starts "$work/nested/Player.app/Contents/Library/LoginItems/Player.app"

step 'the icon, read by iconutil'
iconutil --convert iconset --output "$work/again.iconset" "$built/Contents/Resources/AppIcon.icns"
for size in 16x16 16x16@2x 32x32 32x32@2x 128x128 128x128@2x 256x256 256x256@2x 512x512 512x512@2x; do
  [ -f "$work/again.iconset/icon_$size.png" ] || same "the image of $size" there missing
done

step 'install over an earlier copy'
mkdir "$work/Applications"
app install "$built" --to "$work/Applications" > /dev/null
app install "$built" --to "$work/Applications" > /dev/null
starts "$work/Applications/Player.app"

if [ -n "${PROFILE:-}" ]; then
  step 'notarize the app'
  app notarize "$built" --profile "$PROFILE"
  spctl --assess --type execute --verbose=4 "$built"
fi

step 'zip, and unpack it as a downloaded file'
archive=$(app zip "$built" --out "$work/dist" 2> /dev/null)
(cd "$work/dist" && shasum -a 256 -c "$(basename "$archive").sha256" > /dev/null)
ditto -x -k "$archive" "$work/unzipped"
codesign --verify --deep --strict "$work/unzipped/Player.app"
starts "$work/unzipped/Player.app"

step 'names with accents'
echo 'int main(void) { return 0; }' > "$work/plain.c"
clang "$work/plain.c" -o "$work/plain"
app build --name 'Café 夏' --id com.example.mac-app-bundle-check.names --version 1.0.0 --binary "$work/plain=Café" \
  --out "$work/names" > /dev/null
app check "$work/names/Café 夏.app" > /dev/null
ditto -x -k "$(app zip "$work/names/Café 夏.app" --out "$work/names" 2> /dev/null)" "$work/names/unzipped"
codesign --verify --deep --strict "$work/names/unzipped/Café 夏.app"

step 'disk image, and open it'
image=$(app dmg "$built" --out "$work/dist" --identity "$identity" 2> /dev/null)
hdiutil attach -nobrowse -readonly -mountpoint "$mount" "$image" > /dev/null
same 'the link to Applications' /Applications "$(readlink "$mount/Applications")"
codesign --verify --deep --strict "$mount/Player.app"
starts "$mount/Player.app"

step "passed on macOS $(sw_vers -productVersion), $(uname -m), with $("$python" --version)"
