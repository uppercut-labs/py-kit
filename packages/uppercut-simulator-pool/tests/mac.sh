#!/usr/bin/env bash
# The test for a real Mac with Xcode and an iOS system, in Terminal or over ssh. It makes simulators called
# "Pool check ..." and deletes them again. It touches no other simulator. Needs about 10 minutes.
#   /bin/bash tests/mac.sh [folder for the pictures]
set -u
here=$(cd "$(dirname "$0")/.." && pwd)
work=$(cd "$(mktemp -d "${TMPDIR:-/tmp}/simulator-pool.XXXXXX")" && pwd -P)
pictures=${1:-$work}
export SIMULATOR_POOL_HOME=$work/pool PYTHONPATH=$here/src
pool=$work/simulator-pool
# A file and not a function, so that $! is the pool itself and kill -9 reaches it.
printf '#!/bin/sh\nexec "%s" -m uppercut_simulator_pool "$@"\n' "${PYTHON:-/usr/bin/python3}" > "$pool"
chmod +x "$pool"
name="Pool check $$" failures=0
made=()
step() { printf '== %s\n' "$*"; }
is() { [ "$2" = "$3" ] || { failures=$((failures + 1)); printf 'FAILED %s\n  expected: %s\n  got:      %s\n' "$1" "$2" "$3"; }; }
state() { xcrun simctl list devices | sed -n "s/.*($1) (\([A-Za-z ]*\)).*/\1/p"; }
leave() {
  local udid
  for udid in ${made[@]+"${made[@]}"}; do
    xcrun simctl shutdown "$udid" 2> /dev/null
    xcrun simctl delete "$udid"
  done
  rm -rf "$work"
}
trap leave EXIT
# Sets udid for a simulator of this test.
make() {
  local line
  line=$("$pool" ensure --name "$1" --device "$2" --settle 0) || exit 1
  udid=${line%% *}
  made+=("$udid")
}

step 'a picture with 9:41, in the dark, and everything put back'
make "$name" iPhone
phone=$udid
said=$("$pool" run --name "$name" --device iPhone --time 9:41 --appearance dark -- \
  sh -c 'sleep 20; xcrun simctl io "$1" screenshot "$2" > /dev/null 2>&1; xcrun simctl ui "$1" appearance' sh '{udid}' "$pictures/pool.png")
is 'the appearance while it runs' dark "$said"
is 'it is off again' Shutdown "$(state "$phone")"
is 'the picture is there' yes "$([ -s "$pictures/pool.png" ] && echo yes)"
is 'light again' light "$("$pool" run --name "$name" --device iPhone -- xcrun simctl ui '{udid}' appearance)"

step 'three jobs at once never meet'
for job in 1 2 3; do
  "$pool" run --name "$name" --device iPhone --owner "job $job" -- \
    sh -c 'mkdir "$1" || exit 9; sleep 5; rmdir "$1"' sh "$work/busy" 2> /dev/null &
  jobs[job]=$!
done
for job in 1 2 3; do wait "${jobs[$job]}"; is "job $job was alone" 0 $?; done

step 'kill -9 in the middle'
"$pool" run --name "$name" --device iPhone --appearance dark -- sh -c 'touch "$1"; exec sleep 15' sh "$work/started" &
killed=$!
while [ ! -e "$work/started" ] && kill -0 "$killed" 2> /dev/null; do sleep 1; done
kill -9 "$killed"
wait "$killed" 2> /dev/null
"$pool" run --name "$name" --device iPhone --wait 2s -- true 2> /dev/null
is 'it stays taken while the command runs' 75 $?
is 'light again for the next job' light "$("$pool" run --name "$name" --device iPhone -- xcrun simctl ui '{udid}' appearance)"
is 'and off again' Shutdown "$(state "$phone")"

step 'one that this pool did not make'
other="$name by hand"
SIMULATOR_POOL_HOME=$work/another-pool make "$other" iPhone
"$pool" run --name "$other" --device iPhone --erase -- true 2> /dev/null
is 'it is not emptied' 69 $?
"$pool" run --name "$other" --device iPhone --appearance dark -- true
is 'it is used' 0 $?
is 'and never turned off' Booted "$(state "$udid")"
is 'but light again' light "$(xcrun simctl ui "$udid" appearance)"

if xcrun simctl list runtimes | grep watchOS | grep -qv unavailable; then
  step 'a watch with its phone'
  make "$name watch" 'Apple Watch'
  "$pool" run --name "$name watch" --device 'Apple Watch' --phone "$name=iPhone" -- \
    sh -c 'xcrun simctl list pairs | grep -F "$1"; xcrun simctl list pairs | grep -F "$2"' sh '{udid}' '{phone}'
  is 'they are a pair' 0 $?
else
  echo '== no watchOS system here: the watch was not tested'
fi

if xcrun simctl list runtimes | grep tvOS | grep -qv unavailable; then
  step 'a TV in the dark'
  make "$name TV" 'Apple TV'
  "$pool" run --name "$name TV" --device 'Apple TV' --appearance dark -- sh -c 'sleep 20; xcrun simctl io "$1" screenshot "$2"' sh '{udid}' "$pictures/tv.png" > /dev/null 2>&1
  is 'the TV runs' 0 $?
  is 'and is off again' Shutdown "$(state "$udid")"
else
  echo '== no tvOS system here: the TV was not tested'
fi
[ $# -eq 0 ] || echo "look at the pictures in $pictures: 9:41 and a dark screen"
if [ "$failures" -eq 0 ]; then echo "all passed on macOS $(sw_vers -productVersion), $(xcodebuild -version | head -n 1)"; else echo "$failures failed"; exit 1; fi
