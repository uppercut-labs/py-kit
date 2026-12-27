# uppercut-app-update-manifest

Reads the file an app downloads to learn about a new version, checks it, and decides whether to offer the update. It works for Android apps and desktop apps. Python standard library only.

Written per app, these files all say the same thing in other words: `size` or `sizeBytes`, a path or a full address, a version code or none. Their readers disagree too, about what counts as a version and which addresses are safe. Here the rule is written down once. The reader also opens five other common shapes, so a file that is already published does not have to change first.

This is the Python half: it reads and decides. The TypeScript half, [`@uppercut-labs/app-update-manifest`](https://github.com/uppercut-labs/js-kit/tree/main/packages/app-update-manifest), also has the `app-update` command, which makes, signs and checks these files. Both pass the same cases.

```sh
pip install uppercut-app-update-manifest
```

macOS, Linux and Windows, Python 3.10 or later.

## Use

The file, beside the download:

```json
{
  "format": "app-update/1",
  "app": "com.example.radio",
  "version": "1.4.0",
  "version_code": 14,
  "released": "2026-12-26T22:22:05Z",
  "notes": "Plays again after a call.",
  "files": [
    {
      "target": "android",
      "name": "radio-1.4.0.apk",
      "url": "radio-1.4.0.apk",
      "size": 8523,
      "sha256": "fbae4cf827973cc8b75042b5bb9299bdc6d27a3ea046c7bb400f9365465cfc98",
      "min_system": "26",
      "signer_sha256": "8ef79ec31de886947be28690b9c9067c0e617ebe9ffe98a2d067d68cf9116b28"
    }
  ]
}
```

In the app:

```python
from uppercut_app_update_manifest import Installed, Offer, RefusedManifest, Update, decide_update, read_update

read = read_update(text, app="com.example.radio", manifest_url="https://get.example.com/radio/update.json")
if isinstance(read, Update):
    decision = decide_update(read, Installed(version="1.3.0", version_code=13, targets=["android"], system="35"))
    if isinstance(decision, Offer) and decision.file is not None:
        print(decision.version, decision.file.url)  # 1.4.0 https://get.example.com/radio/radio-1.4.0.apk
elif isinstance(read, RefusedManifest):
    print(read.rule, read.where, read.message)
```

| Function | What it does |
| --- | --- |
| `read_update(text, *, app, manifest_url, allow=None, max_file_bytes=4 GiB)` | An `Update`, `NoUpdate` when the file has nothing for this app, or a `RefusedManifest` with the `rule` and the field. It never raises for what a file holds. `allow` lists addresses, each ending in `/`, that files may come from in place of the manifest's own host |
| `decide_update(update, installed)` | `Offer`, `AlreadyCurrent`, `SystemTooOld`, `NoFile` or `CannotCompare` |
| `is_intact(path, file)` | Whether a download has the size and the SHA-256 the manifest promised |
| `is_check_due(last_attempt_ms, now_ms, interval_ms)` | Whether it is time to ask again. A clock that was set back counts as due |
| `compare_versions`, `is_version`, `compare_systems` | The order of versions and of minimum systems |

`ValueError` is only for wrong arguments of your own, such as a `manifest_url` that is not https. The app still does the download, the limits on time and size while it runs, and the installing.

## The rule

1. The file is one JSON object of at most 256 KiB, nested at most 64 deep, with no number past what a double holds and no half of a character such as `\ud800`. `format` is `app-update/1`.
2. `app` names the app. A reader refuses a manifest for another one.
3. `version` is Semantic Versioning, `1.4.0` or `1.4.0-beta.2`, with at most nine digits in each number. A pre-release is older than its release, and `+build` does not count.
4. `version_code` is Android's own number, 1 to 2100000000. When the manifest and the installed app both have one, it alone decides which is newer.
5. `released` is a date, or a time in UTC that ends in `Z`. `channel`, `notes`, `notes_url` and `page` may be left out. The last two are https addresses in ASCII, and `page` is where a person can get the new version.
6. Each of the `files` has a `target`, a `name`, a `size` in bytes and a `sha256`. One target has one file, and the order of the files means nothing.
7. `url` is a name beside the manifest, a path on its host, or a full address. It has no query, no escapes and no `..`. It must be on the manifest's own host, or begin with an address the app itself allows. Only https counts, or plain http on the same computer (from an Android emulator, `10.0.2.2`). A file may go without one when the manifest has a `page`.
8. `min_system` is the oldest system the file runs on, as text in that system's own numbers: `26` for an Android API level, `13.0`, `10.0.19041`. In the system an app says it runs on, a part that is no number counts as 0: `6.8.0-45-generic` is 6.8.0.
9. `signer_sha256` is the SHA-256 of the certificate the file is signed with.
10. An app never offers a version older than its own.
11. Readers pass over fields they do not know, and take a digest in capitals or with colons.

Common targets are `android`, `windows-x64`, `macos-arm64`, `linux-x64-deb` and `linux-x64-tar`. An app lists the ones it can install, best first.

## Other shapes it reads

| Shape | How it looks |
| --- | --- |
| `files-map` | `{version, released, notes, download, files: {"windows-x64": {name, sha256, size}}}`. The app shows a notice and opens the page |
| `apps-map` | `{schemaVersion: 1, apps: {"com.example.radio": {versionCode, versionName, url, sha256, sizeBytes}}}`. Several apps in one file |
| `hub-release` | `{version_code, version_name, sha256, size, url, published_at}`. One app, and `url` is a path |
| `feed-release` | `{versionCode, versionName, size, sha256, notes, downloadPath}`, and optionally `appId`, `packageName`, `certSha256` and `publishedAt` |
| `product-release` | `{format: "NAME-release/1", product, channel, version, published_at, artifacts: [{target, kind, file, size, sha256}]}`. `win32-x64` with `windows-portable` becomes the target `windows-x64-portable` |

To move an app over, first release a version that reads with this package. It opens the old file. Change what the server publishes only when no installed copy still has the old reader.

## Limits

- A checksum in a manifest only proves that a download is what the manifest says, so the file is as safe as its server.
- It does not open signed envelopes (`app-update-envelope/1`). It refuses one with the rule `signed`; the TypeScript half opens them.
- `files-map` and `hub-release` do not name their app, and `feed-release` may leave it out, so a reader cannot tell that such a file is another app's.
- `signer_sha256` is passed on and not compared with the download. Android does that when it installs; on other systems nothing here does.
- A field that is there twice counts by its last value.

## License

MIT
