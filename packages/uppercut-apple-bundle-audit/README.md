# uppercut-apple-bundle-audit

Reads a built `.app` or `.ipa` and says what is wrong with it: a library that is only on the Mac that built it, a missing purpose text, a simulator framework in an app for the phone, an entitlement that the profile does not grant, a folder name of yours in the program. With a policy file it also holds the app to what your project decided. It reads the files themselves, so it runs on any computer and in any CI.

To build, sign and pack a Mac app, use [uppercut-mac-app-bundle](https://github.com/uppercut-labs/py-kit/tree/main/packages/uppercut-mac-app-bundle).

## Install

```sh
pip install uppercut-apple-bundle-audit
```

macOS, Linux and Windows, Python 3.9 or later, which includes the Mac's own `/usr/bin/python3`. No other packages.

## Use

```console
$ apple-bundle-audit check Shop.app --policy policy.json
.: NSMicrophoneUsageDescription has no text
.: loads /opt/homebrew/lib/libleak.dylib, which is only on the Mac that built it
.: looks for libraries in /Users/you/build, a folder of the Mac that built it
.: links the private framework SecretKit
.: Info.plist allows iOS 17.0, but the arm64 program needs 18.4
Config/debug.xcconfig: is a file that may not be in the app
Shop: has text that may not be in the app (forbiddenText 1)
.: has the purpose text NSMicrophoneUsageDescription, which the policy does not name
Shop.app: 8 problems in 4 parts
```

A line starts with the place in the app. `.` is the app itself.

| Action | What it does |
| --- | --- |
| `check APP [--policy FILE]` | Lists what is wrong |
| `policy APP` | Prints a policy that this app passes, to start from. Read it before you keep it: a mistake in the app is in it too |
| `inspect APP` | Prints everything it read as JSON |

`APP` is a `.app`, `.appex` or `.framework`, an `.ipa`, a `.zip` with one app, or an `.xcarchive`.

| Exit code | Meaning |
| --- | --- |
| 0 | Nothing is wrong |
| 1 | Something is |
| 2 | Wrong use, a wrong policy, no app, or a file that is broken or cut off |

## What it always checks

In the app and in every app, extension, service, framework, library and program inside it:

- `Info.plist` and the program are there. Every purpose text says something, and no build setting such as `$(NAME)` is left in.
- Every library comes from the system or is really in the app. A watch app, an app clip and an extension have to find theirs by their own search paths. No library, and no folder to look for libraries in, is on the building Mac.
- No private framework is linked.
- The program runs on the oldest system that `Info.plist` allows. Not checked for Mac Catalyst, where the two count differently.
- The parts are all for the device or all for the simulator, and have every architecture the app has.
- With a provisioning profile: it has not ended, and it grants what the app is signed with. On a Mac the rights that start with `com.apple.security.` need no profile.

## The policy

JSON. Every key can stay out. A key that is not known is an error, so a typing mistake never switches a check off.

```json
{
  "release": true,
  "contents": ["Frameworks/ShopKit.framework", "PlugIns/Share.appex", "Watch/Shop Watch.app"],
  "forbiddenFiles": ["*.xcconfig", ".env*"],
  "forbiddenText": ["/Users/[^/ ]+/"],
  "items": {
    ".": {
      "info": { "CFBundleIdentifier": "com.example.shop" },
      "purposes": ["NSCameraUsageDescription"],
      "privacy": {
        "apis": { "UserDefaults": ["CA92.1"], "FileTimestamp": ["C617.1", "3B52.1"] },
        "collected": { "DeviceID": { "linked": true, "tracking": false, "purposes": ["AppFunctionality"] } }
      },
      "entitlements": {},
      "architectures": ["arm64"],
      "forbiddenFrameworks": ["WebKit"]
    },
    "PlugIns/*.appex": { "minimumOS": "17.0" }
  }
}
```

| For the whole app | What it says |
| --- | --- |
| `release` | No part may be debugged (`get-task-allow`) or be built for the simulator |
| `contents` | Exactly these bundles, programs and libraries are inside |
| `forbiddenFiles`, `requiredFiles` | File names. A pattern with a `/` is for the whole path |
| `forbiddenText` | Regular expressions that no file may contain. The output has the number of the expression, not the text |
| `purposesByFramework` | `{"AVFoundation": ["NSCameraUsageDescription"]}`: whoever links it needs these texts |
| `items` | Rules for one part, or for all that match a pattern. `*` also matches `/`. A pattern that matches nothing is a problem |

| For a part | What it says |
| --- | --- |
| `info`, `infoPresent`, `infoAbsent` | Keys of `Info.plist` with their value, that have to be there, that may not be there |
| `purposes` | Exactly these purpose texts are there |
| `privacy` | What `PrivacyInfo.xcprivacy` declares, exactly: `apis` with their reasons, `collected`, `domains`, `tracking` |
| `entitlements` | Exactly these. `null` stands for any value. What signing adds by itself does not count |
| `architectures`, `minimumOS` | Such as `["arm64", "x86_64"]` and `"13.0"` |
| `frameworks`, `forbiddenFrameworks` | The system frameworks that may be linked, or may not |
| `signature`, `hardenedRuntime` | `"team"`, `"ad hoc"` or `"none"`; `true` when it has to be ready for notarizing |
| `icon` | `true`: the icon that `Info.plist` names is there and whole |

## Limits

- Its answers were compared with `lipo`, `otool` and `codesign` on apps that come with macOS 27. A signed `.ipa` from Xcode with a real provisioning profile has not been read yet; the tests put both together themselves.
- On Windows, unpacking an archive with links in it, as a zipped Mac framework has, needs the right to create links.
- It reads the signature but does not verify it. On a Mac, `codesign --verify --deep --strict` does.
- Text inside a compressed file, such as an asset catalog or a picture, is not found.
- It does not know which reasons your code needs. It compares what is declared with your policy.
- For a larger list of private words, over a whole repository or archive, use a scanner made for that.

## License

MIT
