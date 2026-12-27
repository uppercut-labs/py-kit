#!/usr/bin/env bash
# The test for a real Mac: reads some apps and compares each answer with Apple's own tools (codesign, lipo, otool and
# security). It changes nothing. Without arguments it takes apps that come with macOS; better are builds of your own:
#   /bin/bash tests/mac.sh [path/to/Some.app or Some.ipa]...
set -u
here=$(cd "$(dirname "$0")/.." && pwd)
export PYTHONPATH=$here/src
python=${PYTHON:-/usr/bin/python3}
[ $# -gt 0 ] || set -- /System/Applications/Calculator.app /System/Applications/TextEdit.app /System/Applications/Utilities/Terminal.app
work=$(cd "$(mktemp -d "${TMPDIR:-/tmp}/apple-bundle-audit.XXXXXX")" && pwd -P)
trap 'rm -rf "$work"' EXIT
failures=0
for given in "$@"; do
  echo "== $given"
  app=$given
  case $given in
    *.ipa)
      rm -rf "$work/ipa"
      ditto -x -k "$given" "$work/ipa" && app=$(find "$work/ipa/Payload" -maxdepth 1 -name '*.app')
      ;;
  esac
  "$python" -m uppercut_apple_bundle_audit inspect "$given" > "$work/facts.json" || { failures=$((failures + 1)); continue; }
  "$python" - "$app" "$work/facts.json" <<'PY' || failures=$((failures + 1))
import json, os, platform, plistlib, re, subprocess, sys
from pathlib import Path

app, main = Path(sys.argv[1]), json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))[0]
contents = app / "Contents" if (app / "Contents").is_dir() else app
name = plistlib.loads((contents / "Info.plist").read_bytes())["CFBundleExecutable"]
program = contents / "MacOS" / name if (contents / "MacOS").is_dir() else app / name
wrong = 0


def asked(*command):
    done = subprocess.run([str(word) for word in command], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return done.stdout, done.stderr.decode("utf-8", "replace")


def same(what, apple, ours):
    global wrong
    if apple != ours:
        wrong += 1
        print(f"FAILED {what}\n  Apple's tool: {apple}\n  this package: {ours}")


parts = {part["architecture"]: part for part in main["programs"]}
same("architectures", sorted(asked("lipo", "-archs", program)[0].decode().split()), sorted(parts))
for architecture, part in parts.items():
    listed = asked("otool", "-arch", architecture, "-L", program)[0].decode().splitlines()
    libraries = sorted(line.strip().split(" (compatibility")[0] for line in listed if line.startswith("\t"))
    same(f"libraries of {architecture}", libraries, sorted(re.sub(r" \(weak\)$", "", path) for path in part["libraries"]))
rights = asked("codesign", "-d", "--entitlements", "-", "--xml", app)[0].strip(b"\0\n ")
same("entitlements", json.loads(json.dumps(plistlib.loads(rights), default=str)) if rights else {}, main["entitlements"])
said = asked("codesign", "-d", "--verbose=4", app)[1]
here = "arm64" if platform.machine() == "arm64" else "x86_64"
part = next((part for key, part in parts.items() if key.startswith(here)), next(iter(parts.values())))
signature = part["signature"]
identifier, team, flags = (re.search(pattern, said, re.MULTILINE) for pattern in (r"^Identifier=(.*)$", r"^TeamIdentifier=(.*)$", r"flags=0x[0-9a-f]+\(([^)]*)\)"))
same("signed at all", identifier is not None, signature is not None)
if identifier and signature:
    same("identifier", identifier.group(1), signature["identifier"])
    same("team", team.group(1) if team else "not set", signature["team"] or "not set")
    same("hardened runtime", "runtime" in (flags.group(1) if flags else "").split(","), signature["hardenedRuntime"])
for profile in (app / "embedded.mobileprovision", contents / "embedded.provisionprofile"):
    if profile.is_file():
        expires = plistlib.loads(asked("security", "cms", "-D", "-i", profile)[0])["ExpirationDate"]
        same("end of the profile", expires.strftime("%Y-%m-%dT%H:%M:%S"), main["profile"]["expires"][:19])
print(f"{len(parts)} architectures, {len(main['entitlements'])} entitlements: " + ("the same" if not wrong else f"{wrong} differences"))
sys.exit(1 if wrong else 0)
PY
done
echo '== the policy written from an app passes it'
"$python" -m uppercut_apple_bundle_audit policy "$1" > "$work/policy.json" &&
  "$python" -m uppercut_apple_bundle_audit check "$1" --policy "$work/policy.json" > "$work/with-policy"
"$python" -m uppercut_apple_bundle_audit check "$1" > "$work/without-policy"
cat "$work/without-policy"
cmp "$work/with-policy" "$work/without-policy" > /dev/null || { failures=$((failures + 1)); echo 'FAILED the policy found something new:'; cat "$work/with-policy"; }
if [ "$failures" -eq 0 ]; then echo "all passed on macOS $(sw_vers -productVersion)"; else echo "$failures failed"; exit 1; fi
