# uppercut-android-device

Installs an app on one Android phone and drives it there over `adb`: start it, press a button by its text, take a screenshot, read that app's log. It is made for a phone that somebody uses. It stops at a lock screen, waits while its owner has another app open, never presses or photographs anything but your app, and leaves the phone as it was.

**What has been verified:** every step on Android 16 in Google's emulator, from macOS and from Windows. It has not run on a physical phone. Notifications that cover the app, bubbles and finding a phone over Wi-Fi by its number have only been tested against a stand-in. [Try it on your phone](#try-it-on-your-phone) has the commands.

To check the APK itself first, use [uppercut-apk-release-check](https://github.com/uppercut-labs/py-kit/tree/main/packages/uppercut-apk-release-check).

## Install

```sh
pip install uppercut-android-device
```

macOS, Linux and Windows, Python 3.10 or later, and `adb` on the PATH or in `$ANDROID_HOME`.

## Use

Borrow the phone for one app, work, give it back. Each command is a program of its own, so an agent or a script can do other things in between:

```text
$ android-device borrow --package com.example.notes --serial R5XX0000000 --model SM-X100 --by "nightly check"
borrowed R5XX0000000 for com.example.notes
$ android-device install app-release.apk
installed app-release.apk
$ android-device launch
started in 412 ms; for its log: --since '12-26 22:09:33.000'
$ android-device screen
  540   260  New note
  540   460  Shopping  [com.example.notes:id/title]
  540   850  Sync  (off)
$ android-device tap "New note"
pressed New note at (540, 260)
$ android-device wait-for --part here
  540  1200  Write here
$ android-device screenshot note.png --crop 100
note.png
$ android-device crashes --since '12-26 22:09:33.000'
$ android-device give-back
the app is stopped, the screen is off
```

From Python, the `with` block gives the phone back, also after an error:

```python
from pathlib import Path
from uppercut_android_device import Target, connect

phone = connect("com.example.notes", serial="R5XX0000000", model="SM-X100")
with phone.borrow(wait_seconds=900):
    phone.install(Path("app-release.apk"))
    started = phone.launch()
    phone.tap(Target("New note"))
    phone.screenshot(Path("note.png"), crop=100)
    assert not phone.crashes(started.since)
```

| Command | Python | What it does |
| --- | --- | --- |
| `devices` | | Lists what adb is connected to |
| `borrow --package NAME` | `connect`, `borrow` | Picks the phone, checks its model, and waits up to `--wait SECONDS` while it is in use. `--allow-locked` is for work without the screen |
| `state` | `state` | Whether it is awake, locked or covered by a notification, and what is in front |
| `install APK` | `install` | Installs or updates, and keeps the app's data |
| `launch [ACTIVITY]` | `launch` | Turns the screen on, starts the app cold and waits until it is in front. `--link ADDRESS` opens an address in it, `--keep-running` does not stop it first. An activity of another app is refused |
| `stop` | `stop` | Stops the app |
| `screen` | `screen`, `find` | The texts of the app and where they are |
| `tap TEXT` | `tap`, `tap_at` | Waits up to 8 seconds for it and presses its middle. `--part`, `--id`, `--index N`, `--at X Y`, `--wait SECONDS` |
| `wait-for TEXT` | `wait_for` | Waits until it is there |
| `scroll-to TEXT` | `scroll_to` | Scrolls the app's list until it is inside it, or the list ends. `--up` |
| `swipe`, `press KEY`, `type TEXT` | `swipe`, `press`, `type_text` | A finger's path, a key such as BACK, and plain ASCII text |
| `screenshot FILE` | `screenshot` | A PNG file. `--crop ROWS` cuts the status bar off, which shows the owner's notifications |
| `logs`, `crashes` | `logs`, `crashes`, `wait_for_log` | What the app logged, over every start of it, and where it crashed or stopped responding. `--since TIME`. A log that is empty for every app fails `crashes` |
| `give-back` | `give_back` | Leaves the phone as it was. `--keep-app` does not stop the app, `--forget` only clears the note, also one that a killed `borrow` left |

| Exit status | Meaning |
| --- | --- |
| 0 | Done |
| 1 | The step failed. For `crashes`, there was one |
| 2 | Wrong use |
| 3 | The phone cannot be used now: not connected, locked, or in use by its owner or another run |

## Which phone

`--serial` takes what `adb devices` prints, an address such as `192.0.2.7:40123`, or the serial number of the phone. The number also finds the phone over Wi-Fi, where the port changes each time wireless debugging is switched on, as long as both are on one network. Without `--serial` (or `$ANDROID_SERIAL`) there must be exactly one phone in the list, ready or not; it never takes the first of several. Give `--model` for a phone on the network, so that another one at its address is refused.

`borrow` writes down the phone's own serial number, and each command after it asks the phone for that number first. Another phone that got the address meanwhile is left alone, with status 3.

## Rules it keeps

- A lock screen ends the work. It never tries to open one.
- An app that its owner has open on a lit screen, yours included, counts as in use.
- Nothing is pressed, typed or photographed unless your app is in front and no notification covers it. An app whose name only starts the same is another app.
- When a text is on the screen twice, nothing is pressed until you say which one.
- A question about a permission is answered only with `tap --permission-prompt`.
- An APK of another app is reported as a failure after it was installed, because only the phone reads what is in it.
- It never uninstalls. An update signed with another key is refused, since making room for it would erase the app's data.
- It changes no setting and does not clear the log.
- `am start` ends with 0 even when nothing started, so its words decide.
- Giving back stops the app if it did not run before, puts it in the background if it did, and turns the screen off if it was off. If the owner has picked the phone up meanwhile, the screen stays as it is.

## Limits

- A stopped app gets no push messages until somebody opens it again. That is how Android works. Give the phone back with `--keep-app` when the app must stay reachable; that presses the Home key.
- A game or a video has no texts that Android can describe. Use `tap --at` and `swipe`.
- Beside another app on a split screen, or under a small video window, a screenshot holds both.
- A screen that never stops moving cannot be described either. It asks four times and then says so.
- Screens that Android protects, such as a fingerprint question, are black in a screenshot.
- The note about the borrowed phone is a file on this computer. Two computers that share a phone need a lock of their own.
- One phone at a time, unless each has its own `--session FILE`.

## Try it on your phone

With an app of yours that can be stopped, the phone unlocked and on its home screen:

```sh
android-device borrow --package PACKAGE --serial SERIAL --model MODEL
android-device state                    # awake, not locked, the launcher in front
android-device install app.apk
android-device launch
android-device screen
android-device tap "A TEXT FROM THAT LIST"
android-device screenshot shot.png --crop 100
android-device logs
android-device give-back                # the app is gone from the screen
```

Then lock the phone and run `borrow` again: it must end with status 3 and leave the screen dark. Last, open another app and run it once more: it must name that app.

## License

MIT
