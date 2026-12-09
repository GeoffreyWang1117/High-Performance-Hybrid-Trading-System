#!/usr/bin/env bash
#
# Exercise the wire tools over loopback, and assert what they count and what
# they refuse.
#
# WHAT THIS IS FOR
# ----------------
# docs/HARDWARE.md H1-H2 need an exchange side that stamps ticks and orders, and
# accounts for every one. The cards that will supply hardware stamps are not
# installed, and CI will never have them. This runs the same binaries over `lo`
# with software stamps, where the sockets, the transmit-stamp error queue, the
# pairing and the loss accounting are all real.
#
# WHAT IT DELIBERATELY CANNOT DO
# ------------------------------
# Produce a latency. Software stamps on loopback are taken by this host's
# network stack, which here is the entire path. The tools refuse to print a
# figure from them, and the first thing this script asserts is that refusal.
# Every assertion below is about a COUNT or a REFUSAL, never about a time, so
# the script passes or fails the same way on a busy machine and a quiet one.
#
# Planted faults, each with the exact count the exchange side must report:
#   - the responder withholds every 99th order    -> loss on the way back
#   - the generator "sends" every 50th tick to nowhere -> loss on the way out
#   - hardware stamps requested on loopback       -> refusal, not a fallback
#   - a floor run requested without hardware      -> refusal
#   - a schedule the generator cannot keep        -> void, when a budget is declared
#
# Usage: scripts/wire_loopback_check.sh        (needs no root and no data)
# Exit code is the number of failed assertions.

set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

BUILD_DIR="${BUILD_DIR:-build}"
EX="$BUILD_DIR/titans_wire_exchange"
ECHO_BIN="$BUILD_DIR/titans_wire_echo"
TICK_PORT="${TICK_PORT:-47011}"
ORDER_PORT="${ORDER_PORT:-47012}"
N=20000

for b in "$EX" "$ECHO_BIN"; do
  [ -x "$b" ] || { echo "error: $b not found; build first" >&2; exit 99; }
done

TMP="$(mktemp -d "${TMPDIR:-/tmp}/titans_wire.XXXXXX")"
ECHO_PID=""
cleanup() { [ -n "$ECHO_PID" ] && kill "$ECHO_PID" 2>/dev/null; rm -rf "$TMP"; }
trap cleanup EXIT

FAILS=0
check() {  # check "<description>" <command...>
  local what="$1"; shift
  if "$@"; then printf '  [ ok ] %s\n' "$what"; else printf '  [FAIL] %s\n' "$what"; FAILS=$((FAILS + 1)); fi
}
# Refusal text is matched after collapsing whitespace. A message that wraps
# differently must not turn an assertion into one that can never match -- that
# is how build-and-test stayed red for eleven commits.
says() { tr -s '[:space:]' ' ' < "$1" | grep -qF "$2"; }
field() { python3 -c 'import json,sys; d=json.load(open(sys.argv[1]))
for k in sys.argv[2].split("."): d=d[k]
print(d)' "$1" "$2"; }

# run <name> "<echo args>" <exchange args...>  -> $TMP/<name>.{out,json,raw}, sets RC
run() {
  local name="$1" echo_args="$2"; shift 2
  # shellcheck disable=SC2086
  "$ECHO_BIN" --port "$TICK_PORT" --idle-exit-ms 400 $echo_args > "$TMP/$name.echo" 2>&1 &
  ECHO_PID=$!
  # Wait for the responder to say it is listening, not for a fixed time.
  for _ in $(seq 1 100); do grep -q listening "$TMP/$name.echo" 2>/dev/null && break; sleep 0.02; done
  timeout -k 2 120 "$EX" --synthetic "$N" --speed 200 \
      --dest "127.0.0.1:$TICK_PORT" --listen "$ORDER_PORT" \
      --json "$TMP/$name.json" --raw "$TMP/$name.raw" "$@" > "$TMP/$name.out" 2>&1
  RC=$?
  # The responder leaves by itself once traffic stops. When the exchange side
  # refused to start, no traffic ever came and it would wait for ever, so it is
  # given a moment and then told to go. (The first version of this script hung
  # on exactly that.)
  for _ in $(seq 1 40); do kill -0 "$ECHO_PID" 2>/dev/null || break; sleep 0.05; done
  kill "$ECHO_PID" 2>/dev/null
  wait "$ECHO_PID" 2>/dev/null; ECHO_PID=""
}

echo "Wire tools over loopback ($N synthetic ticks per run)"

# ---------------------------------------------------------------------------
echo
echo "1. A clean run pairs every tick, and prints no latency"
run clean ""
check "exit 0" test "$RC" -eq 0
check "every tick sent was paired" test "$(field "$TMP/clean.json" pairing.paired)" = "$N"
check "every departure was stamped" test "$(field "$TMP/clean.json" pairing.tx_stamped)" = "$N"
check "the stamps are declared as software" test "$(field "$TMP/clean.json" stamp_source)" = "software"
check "the output refuses a figure and says why" says "$TMP/clean.out" "NO FIGURE: the stamps are software stamps"
check "the summary carries no latency object at all" \
      python3 -c 'import json,sys; sys.exit("latency" in json.load(open(sys.argv[1])))' "$TMP/clean.json"
check "the run is declared synthetic, not market data" test "$(field "$TMP/clean.json" is_market_data)" = "False"
# The raw file is the artifact: the count in the summary must be re-derivable
# from it by something that is not the tool.
check "the pair count re-derives from the raw stamp file" python3 - "$TMP/clean.raw" "$N" <<'PY'
import csv, sys
rows = list(csv.DictReader(open(sys.argv[1])))
paired = sum(1 for r in rows
             if r["tx_ns"] and r["rx_ns"] and r["tx_source"] == r["rx_source"]
             and int(r["rx_ns"]) >= int(r["tx_ns"]))
sys.exit(0 if len(rows) == int(sys.argv[2]) and paired == int(sys.argv[2]) else 1)
PY

# ---------------------------------------------------------------------------
echo
echo "2. Loss on the way back is counted exactly, and voids the run"
# Every 99th, not every 100th. The attribution is a bound: it counts a tick as
# possibly lost on the way out when no later order reports having seen it. With
# a divisor of N the very last tick is the one withheld, nothing follows it, and
# the bound is honestly 1 rather than 0. 99 leaves the last tick answered, so
# the bound is exact and the assertion can be an equality.
run lossback "--drop-every 99"
check "exit 4 (void)" test "$RC" -eq 4
check "unanswered is exactly the $((N / 99)) withheld orders" \
      test "$(field "$TMP/lossback.json" pairing.unanswered)" = "$((N / 99))"
check "none of it is attributed to the way out" \
      test "$(field "$TMP/lossback.json" pairing.lost_outbound_at_most)" = "0"
check "the verdict says void" says "$TMP/lossback.out" "VOID:"
check "a missing order leaves an empty field in the raw file, not a zero" \
      python3 -c 'import csv,sys
r=[x for x in csv.DictReader(open(sys.argv[1])) if x["rx_ns"]==""]
sys.exit(0 if len(r)==int(sys.argv[2]) and all(x["rx_source"]=="" for x in r) else 1)' \
      "$TMP/lossback.raw" "$((N / 99))"

# ---------------------------------------------------------------------------
run lossedge "--drop-every 100"
check "when the last tick is the one withheld, the bound is 1 and not 0" \
      test "$(field "$TMP/lossedge.json" pairing.lost_outbound_at_most)" = "1"

# ---------------------------------------------------------------------------
echo
echo "3. Loss on the way out is told apart from loss on the way back"
run lossout "" --test-lose-outbound-every 50
check "exit 4 (void)" test "$RC" -eq 4
check "unanswered is exactly the $((N / 50)) unsent ticks" \
      test "$(field "$TMP/lossout.json" pairing.unanswered)" = "$((N / 50))"
check "all of it is attributed to the way out" \
      test "$(field "$TMP/lossout.json" pairing.lost_outbound_at_most)" = "$((N / 50))"

# ---------------------------------------------------------------------------
echo
echo "4. A declared tolerance lets a lossy run stand, and says so"
run tolerated "--drop-every 99" --max-unpaired 0.02
check "exit 0" test "$RC" -eq 0
check "the verdict states the loss and the tolerance" says "$TMP/tolerated.out" "inside the declared tolerance"
check "it does not claim every tick was answered" \
      bash -c '! tr -s "[:space:]" " " < "$1" | grep -qF "every tick sent got exactly one order"' _ "$TMP/tolerated.out"

# ---------------------------------------------------------------------------
echo
echo "5. Hardware stamps asked for on loopback are refused, not substituted"
run hwlo "" --hw --iface lo
check "exit 2" test "$RC" -eq 2
check "the refusal says there is no fallback" says "$TMP/hwlo.out" "Not falling back to software stamps"
check "no summary was written" test ! -e "$TMP/hwlo.json"

# ---------------------------------------------------------------------------
echo
echo "6. A floor run without hardware is refused"
run floorsw "" --floor-run
check "exit 2" test "$RC" -eq 2
check "the refusal says whose floor it would have been" says "$TMP/floorsw.out" "host's network stack"

# ---------------------------------------------------------------------------
echo
echo "7. A schedule the generator cannot keep voids the run when a budget is declared"
# 200000x asks for ticks tens of nanoseconds apart through a socket call that
# costs more than that; 1 ns of budget cannot be met on any host.
run late "" --speed 200000 --late-budget-ns 1
check "exit 4 (void)" test "$RC" -eq 4
check "the reason names the generator" says "$TMP/late.out" "the generator did not keep its schedule"
check "the same run without a budget says it was not gated" bash -c '
  tr -s "[:space:]" " " < "$1" | grep -qF "NOT GATED"' _ "$TMP/clean.out"

echo
if [ "$FAILS" -eq 0 ]; then
  echo "All assertions hold. No latency was produced, by design."
else
  echo "$FAILS assertion(s) FAILED."
fi
exit "$FAILS"
