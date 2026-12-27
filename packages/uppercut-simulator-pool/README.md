# uppercut-simulator-pool

Lends each job on a Mac an iOS, watchOS or tvOS simulator of its own. It finds the simulator by name or makes it, boots it, sets the clock, appearance, text size and permissions, runs your command, and puts everything back. Two jobs that ask for the same name take turns, also when they are two agents that know nothing of each other, and also when one of them crashes.

## Install

```sh
pip install uppercut-simulator-pool
```

macOS with Xcode, Python 3.9 or later, which includes the Mac's own `/usr/bin/python3`. No other packages.

## Use

```console
$ simulator-pool run --name "Shop iPhone" --device "iPhone 17" --time 9:41 --appearance dark -- ./capture.sh
simulator-pool: waiting for Shop iPhone: Shop iPhone is with agent 1: xcodebuild test -scheme Shop, pid 4121 since 2026-12-26 21:40:07Z
```

`capture.sh` finds the simulator's id in `$SIMULATOR_UDID`. It is booted, dark and shows 9:41. Afterwards it is light and off again.

```sh
# tests on a clean simulator, with {udid} filled in
simulator-pool run --name "Shop iPhone" --device iPhone --erase -- \
  xcodebuild test -scheme Shop -destination id={udid} -resultBundlePath run.xcresult

# up to three at once: Shop iPhone, Shop iPhone 2, Shop iPhone 3
simulator-pool run --name "Shop iPhone" --device "iPhone 17" --slots 3 --wait 45m --owner "agent 2" -- ./test.sh

# a watch with the phone it is paired with, which is in $SIMULATOR_PHONE_UDID
simulator-pool run --name "Shop Watch" --device "Apple Watch" --phone "Shop iPhone=iPhone 17" -- ./watch.sh

# a new one that is deleted afterwards
simulator-pool run --name "Shop check" --device iPad --throwaway -- ./test.sh
```

| Action | What it does |
| --- | --- |
| `run ... -- COMMAND` | Waits for a simulator, sets it up, runs the command and gives the simulator back |
| `ensure ...` | Finds or makes the simulators and prints their ids. For setting up a Mac |
| `list` | Shows which simulators the pool knows, and who has them |
| `clean` | Puts right what jobs that died left behind. Every `run` does this first |

| Option | What it does |
| --- | --- |
| `--name NAME` | The simulator's name. Use one of your own: jobs that say the same name share it |
| `--device MODEL` | `"iPhone 17"`, `iPhone-17`, or a family such as `iPhone`, `iPad`, `"Apple TV"` for its first model. Name the model when it matters: Apple changes the order |
| `--runtime VERSION` | `26` or `26.4`. Without it, a new simulator gets the newest installed system that runs the model, and one that exists keeps its own |
| `--phone NAME=MODEL` | Pairs a watch with this phone. The job gets both |
| `--slots N` | How many of these there may be (default 1) |
| `--settle TIME` | How long to look for a simulator that is not listed before making one (default `60s`) |
| `--wait TIME` | Gives up after `90s`, `30m` or `2h`. Without it, waits as long as it takes |
| `--owner TEXT` | Who you are, for `list` and for those that wait |
| `--throwaway` | Makes a new one and deletes it afterwards |
| `--keep-booted` | Leaves it on, so the next job starts sooner |
| `--erase` | Empties it first. Only one that the pool made |
| `--time 9:41` | The clock in the status bar, with a full battery and full signal. iPhone and iPad |
| `--appearance dark` or `light` | iPhone, iPad and Apple TV. A TV restarts for it |
| `--text-size SIZE`, `--contrast high` or `normal` | iPhone and iPad |
| `--install APP` | Installs a built `.app`. Repeat it for more |
| `--grant BUNDLE=SERVICE,SERVICE` | Allows photos, microphone, location and so on, so that no question comes up |

| Exit code | Meaning |
| --- | --- |
| the command's own | From `run` |
| 2 | Wrong use |
| 69 | This Mac cannot give that simulator, or `simctl` failed |
| 75 | The time in `--wait` passed |
| 129, 130, 143 | It was stopped by a signal, after it put the simulator back |

From Python: `with lease(Request(Model("Shop iPhone", "iPhone 17"))) as simulator:` gives `simulator.udid`.

## Rules it keeps

- The lock is the system's own (`flock`). The command holds it too. When the pool is ended with `kill -9`, the simulator stays taken until the command has ended, and is free the moment nothing holds it.
- Each change is noted on disk before it is made, with the call that undoes it. What a dead job left is undone by the next `run` of any name, or before the simulator's next use when it is off.
- **A simulator that the pool did not make is never turned off, emptied or deleted.** When one with the name is there already, it is used and its settings are put back, but it stays on afterwards. `--erase`, and the appearance of a TV, which needs a restart, are refused on it. Delete it yourself, or give the pool a name of its own.
- One that the pool made is turned off again when it was off, and stays on when it was on.
- What a command leaves running in its process group, such as a recording, is ended before the simulator goes to the next job.
- `simctl` can leave simulators out of its list for a while. One that is missing is looked for again before a new one is made.
- Two simulators with one name, or one of another model, are refused and not touched. When the system of a simulator was removed from the Mac, it is replaced if the pool made it, and otherwise left there beside a new one.
- Systems are compared as numbers, so 26.10 is newer than 26.9.
- A job that asks for a simulator it already has gets an error, and does not wait for itself.

## Limits

- `simctl` says that a simulator has started a second or two before the home screen shows, and later on a busy Mac. A picture taken at once can show Apple's logo, so launch your app or wait first.
- A foldable iPhone has two displays, and `simctl io screenshot` then asks for `--display`.
- `--install` and `--grant` have only been tested against a stand-in for `simctl`. The rest ran on Xcode 27.
- One user account on one Mac. Scripts that call `simctl` directly do not see the locks, so give the pool names of its own.
- Turns are not in order: jobs look twice a second, and whoever looks first gets it.
- It does not limit how many simulators run at once. Put a lock with slots around it when the Mac is too small.
- Locks and notes are in `~/.local/state/simulator-pool`, or in `$SIMULATOR_POOL_HOME`. Leave them there while jobs run.

## License

MIT
