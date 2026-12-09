#!/usr/bin/env bash
#
# Preflight for a host this repository has not run on before.
#
# WHY THIS EXISTS
# ---------------
# Every number in this repository was measured on one machine (a Ryzen 9 5950X,
# hostname GW-X570-Taichi). The hardware phase moves the work to other hosts,
# and a number carried to a host it was not measured on is not a measurement.
# This script says, for the host it runs on, what holds and what does not --
# before anything is timed there.
#
# It answers five questions and refuses to call a host ready if any is "no":
#   1. Is this a platform the timing plane is valid on (x86-64, invariant TSC)?
#   2. Is the toolchain new enough to build the repository?
#   3. Does it build, do the tests pass, does the benchmark self-calibrate?
#   4. Is the market data here, and is each file the length its manifest says?
#   5. Is the committed regression baseline from THIS host? (It usually is not,
#      and a baseline from another machine gates nothing.)
#
# It then lists the network interfaces and whether each can hardware-timestamp,
# which is information for docs/HARDWARE.md, not part of the verdict.
#
# It writes only to the build directory and to a temp directory. It changes no
# system setting and no tracked file.
#
# Usage:
#   scripts/bootstrap_host.sh              # checks 1-3 and 5, plus the NIC list
#   scripts/bootstrap_host.sh --data       # also check 4 (reads ~2.8 GB)
#   scripts/bootstrap_host.sh --no-build   # skip the build; use what is in build/
#
# BUILD_DIR, DATA_DIR and BASELINE_DIR override the defaults (build, data/raw,
# results/benchmark_history/local).
#
# Exit code is the number of checks that failed.

set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

BUILD_DIR="${BUILD_DIR:-build}"
DATA_DIR="${DATA_DIR:-data/raw}"
BASELINE_DIR="${BASELINE_DIR:-results/benchmark_history/local}"
CHECK_DATA=0
DO_BUILD=1
for arg in "$@"; do
  case "$arg" in
    --data) CHECK_DATA=1 ;;
    --no-build) DO_BUILD=0 ;;
    -h|--help) sed -n '2,36p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown argument: $arg" >&2; exit 64 ;;
  esac
done

TMP="$(mktemp -d "${TMPDIR:-/tmp}/titans_bootstrap.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT

FAILS=0
ok()   { printf '  [ ok ] %s\n' "$*"; }
bad()  { printf '  [FAIL] %s\n' "$*"; FAILS=$((FAILS + 1)); }
note() { printf '  [note] %s\n' "$*"; }
skip() { printf '  [skip] %s\n' "$*"; }

# version_ge A B  -> true when A >= B, comparing dotted versions.
version_ge() { [ "$(printf '%s\n%s\n' "$1" "$2" | sort -V | head -n1)" = "$2" ]; }

echo "Titans host preflight: $(hostname), $(date -u +%Y-%m-%dT%H:%M:%SZ)"
echo "  repo $(git rev-parse --short HEAD 2>/dev/null || echo '?')" \
     "$(git status --porcelain 2>/dev/null | grep -q . && echo '(working tree dirty)' || echo '(clean)')"

# ----------------------------------------------------------------------------
echo
echo "1. Platform"
ARCH="$(uname -m)"
if [ "$ARCH" = "x86_64" ]; then
  ok "x86-64, kernel $(uname -r)"
  FLAGS="$(grep -m1 '^flags' /proc/cpuinfo 2>/dev/null || true)"
  for f in constant_tsc nonstop_tsc rdtscp; do
    if printf '%s' "$FLAGS" | grep -qw "$f"; then ok "cpu flag $f"; else
      bad "cpu flag $f missing: bench/cycle_timer.hpp's resolution argument does not hold here"
    fi
  done
  CS="$(cat /sys/devices/system/clocksource/clocksource0/current_clocksource 2>/dev/null || echo unknown)"
  if [ "$CS" = "tsc" ]; then ok "clocksource tsc"; else
    bad "clocksource is '$CS', not tsc: the kernel has judged the TSC unstable on this host"
  fi
else
  bad "architecture is $ARCH: the timing plane (rdtsc/rdtscp) exists only on x86-64." \
      "This host can run a feed generator or an order sink; it cannot produce a latency figure with these tools."
fi
echo "       cpu: $(grep -m1 'model name' /proc/cpuinfo 2>/dev/null | cut -d: -f2- | sed 's/^ //' || echo unknown)"
if [ -d /sys/devices/cpu_atom ]; then
  note "hybrid CPU: E-cores are $(cat /sys/devices/cpu_atom/cpus 2>/dev/null)." \
       "Pin measured threads to P-cores ($(cat /sys/devices/cpu_core/cpus 2>/dev/null)) or the numbers describe two machines."
fi
ISOL="$(cat /sys/devices/system/cpu/isolated 2>/dev/null || true)"
note "isolated cpus: ${ISOL:-none}   governor: $(cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor 2>/dev/null || echo unknown)"

# ----------------------------------------------------------------------------
echo
echo "2. Toolchain"
if command -v g++ >/dev/null 2>&1; then
  V="$(g++ -dumpfullversion 2>/dev/null || g++ -dumpversion)"
  if version_ge "$V" 13; then ok "g++ $V"; else bad "g++ $V is older than 13"; fi
elif command -v clang++ >/dev/null 2>&1; then
  V="$(clang++ -dumpversion)"
  if version_ge "$V" 16; then ok "clang++ $V"; else bad "clang++ $V is older than 16"; fi
else
  bad "no C++ compiler found (need GCC 13+ or Clang 16+)"
fi
if command -v cmake >/dev/null 2>&1; then
  V="$(cmake --version | head -n1 | awk '{print $3}')"
  if version_ge "$V" 3.20; then ok "cmake $V"; else bad "cmake $V is older than 3.20"; fi
else
  bad "cmake not found"
fi
if command -v python3 >/dev/null 2>&1; then
  V="$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
  if version_ge "$V" 3.10; then ok "python $V"; else bad "python $V is older than 3.10"; fi
else
  bad "python3 not found"
fi

# ----------------------------------------------------------------------------
echo
echo "3. Build, tests, benchmark self-calibration"
if [ "$DO_BUILD" -eq 1 ]; then
  if cmake -B "$BUILD_DIR" -DCMAKE_BUILD_TYPE=Release -DTITANS_ENABLE_CUDA=OFF >"$TMP/configure.log" 2>&1 \
     && cmake --build "$BUILD_DIR" -j"$(nproc)" >"$TMP/build.log" 2>&1; then
    ok "built into $BUILD_DIR/"
  else
    bad "build failed; last lines:"
    tail -n 15 "$TMP/build.log" 2>/dev/null || tail -n 15 "$TMP/configure.log"
  fi
else
  skip "build (--no-build)"
fi
# Release builds use -march=native, so a build/ copied from another host is not
# this host's binary even when it runs. Nothing here can detect that; say so.
[ "$DO_BUILD" -eq 0 ] && note "binaries are -march=native: a build/ copied from another machine is not valid here"

if [ -x "$BUILD_DIR/tests/titans_tests" ]; then
  if "$BUILD_DIR/tests/titans_tests" >"$TMP/tests.log" 2>&1; then
    ok "tests: $(grep -E 'Passed: *[0-9]+' "$TMP/tests.log" | tail -n1 | sed 's/^ *//')"
  else
    bad "tests failed; last lines:"; tail -n 15 "$TMP/tests.log"
  fi
else
  bad "$BUILD_DIR/tests/titans_tests not found"
fi

if [ -x "$BUILD_DIR/titans_benchmark" ]; then
  if "$BUILD_DIR/titans_benchmark" --quick --json "$TMP/bench.json" >"$TMP/bench.log" 2>&1; then
    ok "titans_benchmark --quick exits 0 (the harness resolves its own clock here)"
  else
    bad "titans_benchmark --quick failed: do not trust any timing from this host. Last lines:"
    tail -n 10 "$TMP/bench.log"
  fi
else
  bad "$BUILD_DIR/titans_benchmark not found"
fi

# ----------------------------------------------------------------------------
echo
echo "4. Market data"
N_MAN="$(ls "$DATA_DIR"/*.manifest 2>/dev/null | wc -l)"
N_CSV="$(ls "$DATA_DIR"/*.csv 2>/dev/null | wc -l)"
echo "       $N_MAN manifests tracked, $N_CSV CSV files present"
if [ "$CHECK_DATA" -eq 1 ]; then
  if [ "$N_CSV" -lt "$N_MAN" ]; then
    bad "$((N_MAN - N_CSV)) day(s) missing. Fetch with:" \
        "python3 python/data/fetch_binance.py --symbol BTCUSDT --dates 2024-01-08:2024-02-04"
  fi
  SHORT=0
  for m in "$DATA_DIR"/*.manifest; do
    csv="${m%.manifest}.csv"
    [ -f "$csv" ] || continue
    want="$(grep '^rows=' "$m" | cut -d= -f2)"
    have="$(wc -l < "$csv")"
    if [ "$want" != "$have" ]; then
      bad "$(basename "$csv"): $have rows, manifest says $want"
      SHORT=$((SHORT + 1))
    fi
  done
  [ "$N_CSV" -gt 0 ] && [ "$SHORT" -eq 0 ] && ok "every CSV present has its manifest's row count"
  # The manifest's SHA256 is of the downloaded ZIP, which is deleted after
  # extraction, so a row count is all that can be checked without refetching.
  note "row counts only: the manifest hash is of the archive, and fetch_binance.py checks it at download"
else
  skip "row-count check (pass --data; reads every CSV)"
fi

# ----------------------------------------------------------------------------
echo
echo "5. Regression baseline"
BASE="$BASELINE_DIR"
if ls "$BASE"/*.json >/dev/null 2>&1; then
  BASE_CPU="$(python3 - "$BASE" <<'PY' 2>/dev/null
import glob, json, sys
f = sorted(glob.glob(sys.argv[1] + "/*.json"))[0]
print(json.load(open(f))["machine"].get("cpu_model", "unknown"))
PY
)"
  HERE_CPU="$(grep -m1 'model name' /proc/cpuinfo 2>/dev/null | cut -d: -f2- | sed 's/^ //')"
  if [ -n "$BASE_CPU" ] && [ "$BASE_CPU" = "$HERE_CPU" ]; then
    ok "$BASE was recorded on this CPU model ($BASE_CPU)"
  else
    bad "$BASE was recorded on '$BASE_CPU'; this host is '$HERE_CPU'." \
        "titans_regression against it compares two machines. Build this host's own series:" \
        "scripts/bench_series.sh results/benchmark_history/$(hostname) 30"
  fi
else
  bad "$BASE holds no series"
fi

# ----------------------------------------------------------------------------
echo
echo "Network interfaces (information for docs/HARDWARE.md, not part of the verdict)"
for dev in /sys/class/net/*; do
  ifc="$(basename "$dev")"
  [ -e "$dev/device" ] || continue          # physical devices only
  drv="$(basename "$(readlink -f "$dev/device/driver" 2>/dev/null)" 2>/dev/null)"
  speed="$(cat "$dev/speed" 2>/dev/null || echo '?')"
  hw="no"
  if command -v ethtool >/dev/null 2>&1; then
    T="$(ethtool -T "$ifc" 2>/dev/null)"
    if printf '%s' "$T" | grep -q 'hardware-transmit' && printf '%s' "$T" | grep -q 'hardware-receive'; then
      hw="tx+rx"
    fi
  else
    hw="unknown (no ethtool)"
  fi
  printf '  %-14s driver %-10s link %-6s Mb/s  hardware timestamps: %s\n' "$ifc" "${drv:-?}" "$speed" "$hw"
done
if command -v lspci >/dev/null 2>&1; then
  lspci 2>/dev/null | grep -iE 'mellanox|xilinx' | sed 's/^/  pci: /' || true
fi

# ----------------------------------------------------------------------------
echo
if [ "$FAILS" -eq 0 ]; then
  echo "VERDICT: ready. Timings taken on this host are this host's; none of the"
  echo "         committed figures in README.md or docs/ describe it."
else
  echo "VERDICT: NOT ready, $FAILS check(s) failed. Fix those before timing anything here."
fi
exit "$FAILS"
