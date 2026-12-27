# uppercut-xcresult-tools

Reads an Xcode result bundle (`.xcresult`) and answers three questions with an exit code: did the tests pass and did they really run, where are the screenshots, and are the performance numbers inside their budgets.

## Install

```sh
pip install uppercut-xcresult-tools
```

macOS with Xcode 16 or later, Python 3.9 or later, which includes the Mac's own `/usr/bin/python3`. No other packages.

## Use

```console
$ xcodebuild test -scheme Shop -destination id=$UDID -resultBundlePath run.xcresult
$ xcresult-tools tests run.xcresult --require ShopUITests/CartTests/testPay
FAIL ShopUITests/CartTests/testPay() (3.5s)
     CartTests.swift:42: XCTAssertTrue failed - the total is missing
RETRIED ShopUITests/CartTests/testScroll(): CartTests.swift:77: the list did not move
3 tests, 1 failed, 2 passed
xcresult-tools: 1 of 3 tests failed
$ xcresult-tools shots run.xcresult --out shots --name 'evidence-([a-z0-9-]+)'
shots/cart.png
shots/home.png
$ xcresult-tools perf-check run.xcresult --budgets budgets.json
PASS SearchUITests/testTyping() (p95): 0.02 s (limit <= 0.05)
```

| Command | What it does |
| --- | --- |
| `tests BUNDLE` | Prints each failure with its file and line, tests that needed a second try, and the count. `--json` prints every test |
| `shots BUNDLE --out DIR` | Writes each attached picture as `NAME.png`, without the number and id Xcode adds. HEIC and JPEG become PNG |
| `perf-check BUNDLE --budgets FILE` | Holds the measurements against limits |
| `perf-record SURFACE=BUNDLE... --into FILE` | Keeps the averages in a file you commit, one entry for each surface, test and metric |

| Option | What it does |
| --- | --- |
| `tests --require TARGET/CLASS/TEST` | Fails unless that test ran. `xcodebuild` says nothing about a mistyped `-only-testing:` name. Repeat it for more |
| `shots --name REGEX` | Only names that match as a whole. With a group, the file gets the group's text |
| `shots --test CLASS/TEST` | Only the pictures of one test |
| `perf-record --commit SHA` | The commit that was measured. Without it, the current one |

`BUNDLE` can also be JSON that `xcresulttool get test-results tests` or `metrics` wrote, or a folder from `xcresulttool export attachments`. Those can be read on any computer. `perf-record` also reads the log of `swift test` when its name ends in `.log`.

A budget file:

```json
{
  "budgets": [
    { "test": "SearchUITests/testTyping()", "unit": "s", "samples": 20, "statistic": "p95", "limit": 0.05 },
    { "test": "ListUITests/testScroll()", "metric": "Hitch Time Ratio", "unit": "ms/s", "samples": 5, "statistic": "mean", "limit": 10, "exclusive": true }
  ]
}
```

`statistic` is `mean`, `max` or `p95`. `metric` is needed when a test measures more than one thing. With `exclusive`, the number has to be below the limit, not equal to it.

| Exit code | Meaning |
| --- | --- |
| 0 | All is well |
| 1 | A test failed or did not run, a screenshot is missing, doubled or broken, or a number is over its budget or absent |
| 2 | Wrong use, or a file that cannot be read |
| 3 | `xcresulttool` is missing or failed |

From Python: `read_tests(path)`, `export_shots(path, out)`, `read_metrics(path)`, `read_budgets(path)` and `check_budgets(metrics, budgets)`.

## Rules it keeps

- A run where no test ran, or all were skipped, fails.
- A failure that belongs to no test, such as an app that crashed at launch, fails the run.
- The message of a retried test, or of a test with arguments, is found below each try, where Xcode puts it.
- Two screenshots with one name are an error, also when only capital letters differ, because a Mac's disk takes those for one file. Nothing is written unless the whole set is good.
- A budget whose test is gone, ran twice or measured a different number of times fails.
- A baseline file that cannot be read is left alone.

## Limits

- Run on Xcode 27. Of Xcode 16 and 26, only their JSON was read.
- Xcode 15 and older have no `get test-results`.
- It does not compare pictures. Export them here and give the folder to a picture comparison.

## License

MIT
