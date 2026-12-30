#!/usr/bin/env bash
# Build, test and measure everything with one command, on a computer without a screen or a sound card.
#
#   util/tests/full.sh [FOLDER]      the folder for the builds and the results, by default test-results/full
#
# It needs no permission and touches nothing outside of that folder. Every test starts its own display, sound server and
# settings, and removes them at the end. The result is 0 only when every limit is met. See README.md for the programs that
# it needs, and gcovr.
#
#   JOBS=4             how many tests run at the same time
#   LEAST=80           least coverage of the lines and of what a user can do, in %
#   RETRIES=1          how often a failed test is repeated. The report tells which ones needed it
#   RUN="nice -n 15"   a command that starts everything else, to be gentle with a shared computer
#   CMAKE_OPTIONS=...  more options for both builds
set -euo pipefail
root=$(cd "$(dirname "$(readlink -f "$0")")/../.." && pwd)
out=$(mkdir -p "${1:-$root/test-results/full}" && cd "${1:-$root/test-results/full}" && pwd)
jobs=${JOBS:-$(($(nproc) / 2 > 0 ? $(nproc) / 2 : 1))}
read -ra run <<< "${RUN:-}"
read -ra options <<< "${CMAKE_OPTIONS:-}"
command -v ccache > /dev/null && options+=(-DCMAKE_C_COMPILER_LAUNCHER=ccache -DCMAKE_CXX_COMPILER_LAUNCHER=ccache)

for program in cmake ninja rsync gcovr Xvfb xdotool pipewire wireplumber python3 import; do
  command -v $program > /dev/null || missing="${missing:-} $program"
done
[ -z "${missing:-}" ] || { echo "missing programs:$missing" >&2; exit 2; }

work=$(mktemp -d "$out/w.XXXX")
trap 'kill $(jobs -p) 2> /dev/null || true; wait; rm -rf "$work"' EXIT INT TERM

say() { echo "$(date +%T) $*"; }

build() { # NAME SOURCE OPTIONS...
  local name=$1 source=$2
  shift 2
  say "building the $name version"
  [ -f "$out/$name/build.ninja" ] ||
    "${run[@]}" cmake -S "$source" -B "$out/$name" -G Ninja -DBUILD_TESTING=ON "${options[@]}" "$@" > "$out/$name.log" 2>&1 &&
    "${run[@]}" cmake --build "$out/$name" --parallel "${BUILD_JOBS:-$jobs}" >> "$out/$name.log" 2>&1 ||
    { grep -m5 -A3 -i "error" "$out/$name.log" >&2; echo "the build failed, see $out/$name.log" >&2; exit 2; }
}

suite() { # NAME
  say "testing the $1 version"
  rm -rf "$out/results-$1"
  # A test that fails does not end this script. The measurement tells about it
  "${run[@]}" "$root/util/tests/integration/run.py" --binary "$out/$1/src/easyeffects" --workdir "$work" -j "$jobs" \
    --artifacts "$out/results-$1" --retries "${RETRIES:-1}" > "$out/results-$1.txt" 2>&1 || true
  tail -1 "$out/results-$1.txt"
}

# The interface of the version for coverage tells which controls were operated, so it is made from a marked copy
mkdir -p "$out/source"
rsync -rc --delete --exclude=.git --exclude=.dev --exclude="/build*" --exclude="/test-results" \
  --exclude="/src/contents/ui" "$root/" "$out/source/"
rm -rf "$work/ui" && cp -r "$root/src/contents/ui" "$work/ui"
python3 "$root/util/tests/interface_handlers.py" mark "$work/ui"
rsync -rc --delete "$work/ui/" "$out/source/src/contents/ui/"
rm -rf "$work/ui"

build normal "$root" -DCMAKE_BUILD_TYPE=RelWithDebInfo
build coverage "$out/source" -DCMAKE_BUILD_TYPE=Debug "-DCMAKE_CXX_FLAGS=--coverage -O0" -DCMAKE_EXE_LINKER_FLAGS=--coverage
find "$out/coverage" -name "*.gcda" -delete

say "unit tests"
"${run[@]}" ctest --test-dir "$out/normal" -LE integration > "$out/unit.txt" 2>&1 || unit=failed
"${run[@]}" ctest --test-dir "$out/coverage" -LE integration > /dev/null 2>&1 || true
grep "tests passed" "$out/unit.txt"

# One after the other. Together they would disturb the tests that measure time
suite normal
suite coverage

say "measuring"
(cd "$out/source" && "${run[@]}" gcovr -r . --object-directory "$out/coverage" --filter src/ --exclude ".*easyeffects_db.*" \
  --exclude-directories ".*(CompilerId|check).*" --gcov-ignore-parse-errors=all --gcov-ignore-errors=no_working_dir_found \
  --json-summary "$out/code.json" -o "$out/code.txt" "$out/coverage") > "$out/gcovr.log" 2>&1 ||
  { tail -5 "$out/gcovr.log" >&2; exit 2; }

result=0
python3 "$root/util/tests/measure.py" --results "$out/results-normal/results.json" --marked "$out/results-coverage/results.json" \
  --code "$out/code.json" ${MACHINE:+--machine "$MACHINE"} --least "${LEAST:-80}" --html "$out/report.html" --missing \
  > "$out/report.txt" || result=1
sed '/^Not tested$/,/^\(BELOW\|Everything\)/{/^\(BELOW\|Everything\)/!d}' "$out/report.txt"
[ -z "${unit:-}" ] || { echo "BELOW THE LIMIT: a unit test fails, see $out/unit.txt"; result=1; }
say "The whole report is in $out/report.html"
exit $result
