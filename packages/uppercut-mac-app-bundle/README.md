# uppercut-mac-app-bundle

Turns a built program into a signed Mac app, and packs it for download.

To check an app in more depth than `check` does, with a policy for its entitlements, privacy manifest and purpose texts, use [uppercut-apple-bundle-audit](https://github.com/uppercut-labs/py-kit/tree/main/packages/uppercut-apple-bundle-audit). It builds and signs nothing.

## Install

```sh
pip install uppercut-mac-app-bundle
```

macOS, Python 3.9 or later, which includes the `python3` of Apple's Command Line Tools. It needs no other package, and the Command Line Tools have every program it starts. `check --no-signature` and `build --no-sign` also work on Linux.

## Use

```console
$ mac-app-bundle build --name Player --id com.example.player --version 1.0.0 \
    --binary build/player --binary build/tool --libraries --icon icon.png --out dist
copied libband.dylib from /opt/homebrew/lib/libband.dylib
copied libtone.1.dylib from /opt/homebrew/lib/libtone.1.dylib
dist/Player.app
$ mac-app-bundle check dist/Player.app --arch arm64
dist/Player.app: nothing wrong
$ mac-app-bundle dmg dist/Player.app --out dist --add LICENSE
dist/Player-1.0.0-macos-arm64.dmg
sha256 572f666bab0c4036bfa923d5dd12aa3131674958e230464710fac084d7186cc8
```

| Command | What it does |
| --- | --- |
| `build` | Puts the app together, signs it and checks it. Prints its path, or with `--json` what is in it |
| `check APP` | Says what would stop the app on another Mac, then verifies its signature. `--no-signature` works on any system |
| `install APP [--to FOLDER]` | Copies it to `/Applications`, or replaces an earlier build of the same app there |
| `zip APP --out FOLDER` | `Name-1.0.0-macos-arm64.zip`, with a `.sha256` file beside it |
| `dmg APP --out FOLDER [--add FILE[=NAME]]` | The same as a disk image, with a link to Applications |
| `notarize APP\|DMG --profile NAME` | Sends it to Apple, waits, attaches the ticket. When Apple refuses, prints why |

| Option of `build` | What it does |
| --- | --- |
| `--binary FILE[=NAME]` | A program. The first one is what Finder starts, and may be a script |
| `--resource PATH[=NAME]` | A file or folder for `Contents/Resources` |
| `--icon FILE` | An `.icns` file, or a square PNG of at least 1024 pixels |
| `--libraries` | Copies every library that is not part of macOS, and those they need, and points the links at the copies |
| `--library-folder FOLDER` | Where to look for a library that its own search paths do not lead to |
| `--info KEY=VALUE`, `--info-file FILE` | More keys for `Info.plist`, such as `NSMicrophoneUsageDescription=...` |
| `--min-macos 13.0` | Default: the newest version that any of its files needs. A lower one is an error. In a universal file, 11.0 of the Apple chip part is not counted, because it says nothing about an Intel Mac |
| `--build-number 42` | Default: the version |
| `--identity NAME` | A signing identity. Default: an ad-hoc signature, which needs no Apple account |
| `--entitlements FILE`, `--hardened` | For the app itself. A Developer ID signature is always hardened |
| `--no-sign` | Leaves it unsigned. This is the only build that works off a Mac |

The exit status is 0 when it worked, 1 with one sentence about what is wrong, and 2 for wrong options.

To publish outside the App Store, store the credentials once with `xcrun notarytool store-credentials`, then build with your Developer ID, `notarize` the app, and `zip` or `dmg` it after that. A zip cannot carry Apple's ticket, so the app inside it has to.

From Python: `build_app(AppSpec(...), folder, Signing(...))`, `check_app`, `sign_app`, `install_app`, `pack_zip`, `pack_disk_image`, `notarize`, and `read_macho`, which reads architectures, oldest macOS, libraries and search paths on any system.

## What it holds to

- **A failed build leaves the last app alone.** The new one is put together, signed and checked beside it, then takes its place. Nothing of the old one is left in it.
- **Another app is never replaced.** The bundle ID has to be the same, for `build` and `install`.
- **Signed from the inside out**, each library before what links it, and never with `--deep`, as Apple advises. A framework or an app inside the app is signed as a whole, after the code in it. Entitlements go to the app alone, so an app inside it loses its own. A resource bundle without code, as Swift packages make them, is not signed: it is sealed with the app's files.
- **No link leads out of the app.** Search paths of the machine that built it are taken off. Two different libraries with one name are an error.
- **The icon has every size, made by Apple's `sips` and `iconutil`.** The two smallest are not PNG in there, because macOS shows those scrambled inside an app.
- `build` clears extended attributes, the quarantine mark included, from its own copy before it signs, and makes read-only files in it writable, because `codesign` and `xattr` refuse those.
- `dmg` tries again when `hdiutil` says `Resource busy`, which it does now and then on a Mac that is at work.

## Limits

- Tested on macOS 27 on Apple silicon with ad-hoc signatures. `notarize` and signing with a Developer ID have only been tested against stand-ins for Apple's tools.
- It does not compile anything, and does not copy frameworks. An app with Qt needs `macdeployqt` first.
- An ad-hoc app runs on the Mac that built it. Someone who downloads it has to allow it once under System Settings, Privacy & Security.
- Copied libraries bring their licences only when you add them. `--json` lists where each one came from.
- `dmg` uses `hdiutil`, which macOS 27 calls deprecated. It still works there, and there is no date for its end.
- Signing over ssh fails while the login keychain is locked. Run it in the desktop session.

## License

MIT
