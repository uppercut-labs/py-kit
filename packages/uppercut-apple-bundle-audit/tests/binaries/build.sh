#!/usr/bin/env bash
# Builds the small real Mach-O files the tests use, on Linux: clang and ld64.lld link them, llvm-lipo joins two
# architectures, and zig's linker signs the ones with entitlements. Needs LLVM 18 and `pip install ziglang==0.16.0`.
#   bash build.sh            writes *.gz next to this file
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
sdk=$work/sdk; mkdir -p "$sdk/usr/lib"
targets='[ arm64-ios, arm64-ios-simulator, arm64_32-watchos, arm64-macos, x86_64-macos ]'

stub() { # stub FILE INSTALL-NAME SYMBOLS: what an SDK has instead of a library
  mkdir -p "$(dirname "$1")"
  printf -- '--- !tapi-tbd\ntbd-version: 4\ntargets: %s\ninstall-name: "%s"\nexports:\n  - targets: %s\n    symbols: [ %s ]\n...\n' \
    "$targets" "$2" "$targets" "$3" > "$1"
}
stub "$sdk/usr/lib/libSystem.tbd" /usr/lib/libSystem.B.dylib '_puts, dyld_stub_binder'
stub "$sdk/usr/lib/swift/libswiftCore.tbd" @rpath/libswiftCore.dylib _swift
stub "$sdk/opt/libleak.tbd" /opt/homebrew/lib/libleak.dylib _leak
for pair in AVFoundation:_capture SwiftUI:_view; do
  stub "$sdk/System/Library/Frameworks/${pair%:*}.framework/${pair%:*}.tbd" "/System/Library/Frameworks/${pair%:*}.framework/${pair%:*}" "${pair#*:}"
done
stub "$sdk/System/Library/PrivateFrameworks/SecretKit.framework/SecretKit.tbd" /System/Library/PrivateFrameworks/SecretKit.framework/SecretKit _secret

compile() { clang -target "$1" -O1 -x c -c - -o "$2"; }
link() { ld64.lld -syslibroot "$sdk" -lSystem -F"$sdk/System/Library/PrivateFrameworks" "$@"; }
keep() { gzip -9nc "$work/$1" > "$here/$1.gz"; }
rights() { printf '<?xml version="1.0" encoding="UTF-8"?>\n<plist version="1.0"><dict>%s</dict></plist>\n' "$1"; }

app='extern int capture(void); extern int kit(void); extern int swift(void); int main(void) { return capture() + kit() + swift(); }'

# The framework of the iPhone app.
compile arm64-apple-ios17.0 "$work/kit.o" <<< 'int kit(void) { return 1; }'
link -arch arm64 -platform_version ios 17.0 26.0 -dylib -install_name @rpath/ShopKit.framework/ShopKit "$work/kit.o" -o "$work/ios-kit"
keep ios-kit

# The iPhone app, for the phone and for the simulator. The simulator's entitlements are in a section of the program.
app_links=(-framework AVFoundation -rpath @executable_path/Frameworks -rpath /usr/lib/swift -L"$sdk/usr/lib/swift" -lswiftCore "$work/ios-kit")
compile arm64-apple-ios17.0 "$work/app.o" <<< "$app"
link -arch arm64 -platform_version ios 17.0 26.0 "${app_links[@]}" "$work/app.o" -o "$work/ios-app"
keep ios-app
rights '<key>com.apple.developer.associated-domains</key><array><string>applinks:example.com</string></array>' > "$work/sim.plist"
compile arm64-apple-ios17.0-simulator "$work/sim-kit.o" <<< 'int kit(void) { return 1; }'
link -arch arm64 -platform_version ios-simulator 17.0 26.0 -dylib -install_name @rpath/ShopKit.framework/ShopKit "$work/sim-kit.o" -o "$work/sim-kit"
compile arm64-apple-ios17.0-simulator "$work/sim.o" <<< "$app
__asm__(\".section __TEXT,__entitlements\\n.incbin \\\"$work/sim.plist\\\"\\n\");"
link -arch arm64 -platform_version ios-simulator 17.0 26.0 "${app_links[@]/ios-kit/sim-kit}" "$work/sim.o" -o "$work/sim-app"
keep sim-app

# A watch app, which has the 32-bit form of the file.
compile arm64_32-apple-watchos10.0 "$work/watch.o" <<< 'extern int view(void); int main(void) { return view(); }'
link -arch arm64_32 -platform_version watchos 10.0 26.0 -framework SwiftUI "$work/watch.o" -o "$work/watch-app"
keep watch-app

# Everything that can be wrong with a program: a private framework, a library and a folder of the Mac that built it, and
# a newer system than the app promises.
compile arm64-apple-ios18.4 "$work/bad.o" <<< 'extern int secret(void); extern int leak(void); const char *place = "/Users/somebody/dev/shop/main.c"; int main(void) { return secret() + leak(); }'
link -arch arm64 -platform_version ios 18.4 26.0 -framework SecretKit -L"$sdk/opt" -lleak -rpath /Users/somebody/build "$work/bad.o" -o "$work/ios-bad"
keep ios-bad

# The Mac app for both kinds of Mac, sandboxed, and a program in it without rights.
rights '<key>com.apple.security.app-sandbox</key><true/><key>com.apple.security.get-task-allow</key><true/>' > "$work/mac.plist"
printf 'int main(void) { return 0; }\n' > "$work/mac.c"
export ZIG_GLOBAL_CACHE_DIR="$work/zig" ZIG_LOCAL_CACHE_DIR="$work/zig"
for cpu in aarch64 x86_64; do
  python3 -m ziglang build-exe -target "$cpu-macos.13.0" -O ReleaseSmall -fstrip -lc --entitlements "$work/mac.plist" "$work/mac.c" -femit-bin="$work/mac-$cpu"
done
llvm-lipo-18 -create "$work/mac-aarch64" "$work/mac-x86_64" -output "$work/mac-app"
keep mac-app
compile arm64-apple-macos13.0 "$work/tool.o" < "$work/mac.c"
link -arch arm64 -platform_version macos 13.0 26.0 "$work/tool.o" -o "$work/mac-tool"
keep mac-tool
