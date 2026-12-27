#!/usr/bin/env bash
# The test for a real Mac with Xcode 16 or later, in Terminal or over ssh. It makes a small Swift package with a test that
# fails, one that fails only the first time, one that attaches a picture and one that measures, runs them with xcodebuild
# on the Mac itself, and reads the result bundle. Everything is in a temporary folder that is deleted afterwards.
set -u
here=$(cd "$(dirname "$0")/.." && pwd)
work=$(cd "$(mktemp -d "${TMPDIR:-/tmp}/xcresult-tools.XXXXXX")" && pwd -P)
trap 'rm -rf "$work"' EXIT
export PYTHONPATH=$here/src
failures=0
tools() { "${PYTHON:-/usr/bin/python3}" -m uppercut_xcresult_tools "$@"; }
is() { [ "$2" = "$3" ] || { failures=$((failures + 1)); printf 'FAILED %s\n  expected: %s\n  got:      %s\n' "$1" "$2" "$3"; }; }
has() { case $3 in *"$2"*) ;; *) is "$1" "...$2..." "$3" ;; esac; }

package=$work/Shop
mkdir -p "$package/Sources/Shop" "$package/Tests/ShopTests"
cat > "$package/Package.swift" <<'SWIFT'
// swift-tools-version: 5.9
import PackageDescription
let package = Package(
    name: "Shop", platforms: [.macOS(.v13)], products: [.library(name: "Shop", targets: ["Shop"])],
    targets: [.target(name: "Shop"), .testTarget(name: "ShopTests", dependencies: ["Shop"])])
SWIFT
echo 'public let total = 3' > "$package/Sources/Shop/Shop.swift"
sed "s|@WORK@|$work|" > "$package/Tests/ShopTests/CartTests.swift" <<'SWIFT'
import XCTest
final class CartTests: XCTestCase {
    func testPay() { XCTAssertEqual(1, 2, "the total is missing") }
    func testFlaky() {
        let tried = "@WORK@/tried"
        defer { _ = FileManager.default.createFile(atPath: tried, contents: nil) }
        XCTAssertTrue(FileManager.default.fileExists(atPath: tried), "not the first time")
    }
    func testShot() {
        let png = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
        let shot = XCTAttachment(data: Data(base64Encoded: png)!, uniformTypeIdentifier: "public.png")
        shot.name = "cart"
        shot.lifetime = .keepAlways
        add(shot)
    }
    func testSpeed() { measure(metrics: [XCTClockMetric()]) { usleep(1000) } }
}
SWIFT

echo '== run the tests (the first build takes a minute)'
bundle=$work/run.xcresult
(cd "$package" && xcodebuild test -scheme Shop -destination platform=macOS -derivedDataPath "$work/derived" \
  -retry-tests-on-failure -test-iterations 2 -resultBundlePath "$bundle") > "$work/xcodebuild.log" 2>&1
[ -d "$bundle" ] || { tail -n 30 "$work/xcodebuild.log"; echo 'xcodebuild wrote no result bundle'; exit 1; }

echo '== tests'
said=$(tools tests "$bundle" 2>&1)
is 'a failed test gives exit 1' 1 $?
has 'the failed test' 'FAIL ShopTests/CartTests/testPay()' "$said"
has 'with its place and message' 'CartTests.swift:3: ' "$said"
has 'the message' 'the total is missing' "$said"
has 'the one that needed a second try' 'RETRIED ShopTests/CartTests/testFlaky(): CartTests.swift:7: ' "$said"
has 'the count' '4 tests, 1 failed, 3 passed' "$said"
has 'a test that did not run is noticed' 'ShopTests/CartTests/testPya did not run' \
  "$(tools tests "$bundle" --require ShopTests/CartTests/testPya 2>&1)"

echo '== shots'
said=$(tools shots "$bundle" --out "$work/shots" --name cart 2>&1)
is 'the picture under its own name' "$work/shots/cart.png" "$said"

echo '== numbers'
printf '{"budgets": [{"test": "CartTests/testSpeed()", "unit": "s", "samples": 5, "statistic": "max", "limit": 10}]}\n' > "$work/budgets.json"
said=$(tools perf-check "$bundle" --budgets "$work/budgets.json" 2>&1)
is 'within its budget' 0 $?
has 'and says so' 'PASS CartTests/testSpeed() (max): ' "$said"
(cd "$package" && swift test) > "$work/swift-test.log" 2>&1
said=$(tools perf-record "app=$bundle" "core=$work/swift-test.log" --into "$work/baselines.json" --commit test 2>&1)
is 'both kinds of run give baselines' 0 $?
has 'one from each' 'wrote 2 baselines' "$said"

if [ "$failures" -eq 0 ]; then
  echo "all passed on macOS $(sw_vers -productVersion), $(xcodebuild -version | head -n 1)"
else
  echo '---- what xcresulttool wrote'
  for kind in tests metrics; do xcrun xcresulttool get test-results "$kind" --path "$bundle" --compact | head -c 4000; echo; done
  echo "$failures failed"
  exit 1
fi
