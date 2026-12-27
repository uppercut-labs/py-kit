# uppercut-apk-release-check

Checks that an Android app file (APK) is the release you meant to ship, before anyone installs it: the right package, a version newer than the last one, signed with your key and unchanged since, not debuggable, and in a form a phone accepts. It reads the file with plain Python, so it needs no Android SDK, no Java and no phone.

Its answers are compared with those of `aapt`, `apksigner` and `zipalign`, on APKs signed with RSA and elliptic curve keys, by two signers and after a key rotation.

## Install

```sh
pip install uppercut-apk-release-check
```

macOS, Linux and Windows, Python 3.10 or later, and nothing else.

## Use

Write down what stays the same from release to release, in a file you commit:

```json
{
  "package": "com.example.notes",
  "certificates": ["49:9E:E0:AD:8C:FE:91:C1:BC:1B:87:01:69:AB:DE:77:8E:9D:47:B5:DC:1E:35:79:ED:2E:51:06:62:C6:5B:9B"],
  "min_sdk": 26,
  "target_sdk": 35,
  "permissions": ["android.permission.INTERNET"],
  "abis": ["arm64-v8a"],
  "max_bytes": 60000000
}
```

Then check each APK against it, with the version code of the release before it:

```text
$ apk-release-check check app-release.apk --expect apk.json --newer-than 11 --record release.json
ok    package      com.example.notes
ok    version      12 (1.2.0), after 11
ok    signature    v2
ok    certificate  499ee0ad8cfe91c1bc1b870169abde778e9d47b5dc1e3579ed2e510662c65b9b
ok    build        release
ok    pages        native libraries: 1, for pages of 16384 bytes
ok    resources    stored as Android needs them
ok    min SDK      26
ok    target SDK   35
ok    permissions  all 1 expected
ok    processors   arm64-v8a
ok    size         18214 bytes, limit 60000000
sha256 8b4fddc8e985dbbb806332273070a8c750915a7fdc305bf404c078694f5201ab
```

The wrong APK:

```text
$ apk-release-check check app-debug.apk --expect apk.json --newer-than 11
ok    package      com.example.notes
FAIL  version      11 (1.2.0) is not newer than 11
ok    signature    v2
ok    certificate  499ee0ad8cfe91c1bc1b870169abde778e9d47b5dc1e3579ed2e510662c65b9b
FAIL  build        debuggable, so anyone with a cable can read the app's data
FAIL  pages        lib/arm64-v8a/libgame.so was linked for pages of 4096 bytes, not 16384
...
apk-release-check: do not ship app-debug.apk: 4 of 12 checks failed
```

`apk-release-check show app-release.apk` prints what an APK is, as JSON. Use it on the release your users have now to find the certificate and the permissions to write down.

| Option of `check` | Key in the file | What it checks |
| --- | --- | --- |
| `--package NAME` | `package` | The application id. Needed |
| `--certificate SHA256` | `certificates` | The SHA-256 of the release certificate, with or without colons. Needed. Name two after a key rotation |
| `--newer-than CODE` or `--first-release` | | The version code is higher than this one. One of the two is needed |
| `--min-sdk N`, `--target-sdk N` | `min_sdk`, `target_sdk` | The exact SDK levels |
| `--permission NAME`, repeated | `permissions` | The whole list of permissions, so one that a library adds is noticed |
| `--feature NAME`, repeated | `features` | These `uses-feature` names are there |
| `--abi ABI`, repeated | `abis` | The whole list of processor types it has libraries for |
| `--max-bytes N` | `max_bytes` | The size of the file |
| `--page-size N` | `page_size` | The memory page size that 64-bit libraries must load with (default 16384) |
| `--allow-debuggable` | `allow_debuggable` | For a build that is meant to be debuggable |
| `--expect FILE` | | The JSON file with the keys above. An option on the command line wins |
| `--record FILE` | | Writes the facts as JSON for your update feed, only when every check passed. An older file there is removed first, also when nothing could be checked. Naming the APK or the `--expect` file here is refused |

| Exit status | Meaning |
| --- | --- |
| 0 | Every check passed |
| 1 | At least one failed: do not ship it |
| 2 | Nothing was decided: wrong use, the file is not a complete APK, or the record could not be written |

From Python:

```python
from pathlib import Path
from uppercut_apk_release_check import Expected, check_apk, read_apk

facts = read_apk(Path("app-release.apk"))  # raises ApkUnreadable
wanted = Expected(
    "com.example.notes",
    ("499ee0ad8cfe91c1bc1b870169abde778e9d47b5dc1e3579ed2e510662c65b9b",),
    newer_than=11,
)
failed = [finding for finding in check_apk(facts, wanted) if finding.verdict == "FAIL"]
```

## Always checked

- Every v2, v3 and v3.1 signature is worked out in full: the signature against its key, the key against its certificate, and the certificate's digest of the whole file. One changed byte fails.
- One signer, and only certificates you named. A valid signature by another key is the mistake that locks every installed copy out of updates.
- The version before it must be given as a number. When your update feed does not answer, an empty value stops the check instead of passing it.
- 64-bit libraries start at a multiple of 16 KB in the file and were linked for 16 KB pages. `zipalign` looks at the first of these only.
- A library that is compressed while the manifest forbids unpacking it, and a resource table that Android 11 cannot map, both make a phone refuse the install.
- Builds marked for tests only, and single parts of a split app (the first one too), do not install by themselves.
- An app for phones below Android 9 (API 28) needs more than a v3 signature, and one for phones below Android 7 (API 24) a v1 signature as well.
- What it cannot read is never a pass.

## Limits

- It does not sign. Use `apksigner`.
- The v1 (JAR) signature is seen and not verified. That matters only for an app that still installs below Android 7 (API 24).
- The record of a key rotation is not verified. After a rotation, run `apksigner verify --print-certs` as well.
- DSA keys and the fs-verity form of signing (algorithms 0x0301 and 0x0421 to 0x0425) are not known. An APK signed only that way fails.
- A version name or a flag that the manifest keeps in the app's resources stops the check. Write it out in the manifest or the build file.
- `permissions` holds what the manifest says. `aapt` also lists what Android adds, such as reading storage when the app asks to write it.
- App bundles (`.aab`) are not APKs.

## License

MIT
