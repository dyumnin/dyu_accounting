#!/usr/bin/env bash
set -euo pipefail

SCRATCH=/tmp/claude-1000/-prj-dyumnin-projects-accounting-beancount-scripts/a094e62d-27a1-4567-bda1-6f564829d560/scratchpad
PY="$SCRATCH/invoice_number.py"
WORK="$SCRATCH/testwork"
rm -rf "$WORK"
mkdir -p "$WORK/custA" "$WORK/custB"

CY=$(date +%Y)
echo "=== Real current year (for reference): $CY ==="

hr() { echo "----------------------------------------------------------------"; }

### CHECK 1: first-ever run, with and without --incr, on two fresh files
hr
echo "CHECK 1: first-ever run initializes to <year>/01 regardless of --incr"
F1="$WORK/counter1_noincr.txt"
F2="$WORK/counter2_incr.txt"
OUT1=$(python3 "$PY" --counter-file "$F1")
OUT2=$(python3 "$PY" --counter-file "$F2" --incr)
echo "no counter file + no --incr  -> stdout: $OUT1 ; file contents: $(cat "$F1")"
echo "no counter file + --incr     -> stdout: $OUT2 ; file contents: $(cat "$F2")"
if [ "$OUT1" = "${CY}/01" ] && [ "$OUT2" = "${CY}/01" ]; then
  echo "CHECK 1: PASS"
else
  echo "CHECK 1: FAIL"
fi

### CHECK 2: second run without --incr reuses value unchanged, file untouched
hr
echo "CHECK 2: second run without --incr reuses value, file unchanged on disk"
F3="$WORK/counter3.txt"
FIRST=$(python3 "$PY" --counter-file "$F3")
BEFORE_BYTES=$(md5sum "$F3")
BEFORE_MTIME=$(stat -c %Y "$F3")
sleep 1
SECOND=$(python3 "$PY" --counter-file "$F3")
AFTER_BYTES=$(md5sum "$F3")
AFTER_MTIME=$(stat -c %Y "$F3")
echo "first call result: $FIRST"
echo "second call (no --incr) result: $SECOND"
echo "file bytes md5 before: $BEFORE_BYTES"
echo "file bytes md5 after:  $AFTER_BYTES"
echo "file mtime before: $BEFORE_MTIME  after: $AFTER_MTIME"
if [ "$FIRST" = "$SECOND" ] && [ "$BEFORE_BYTES" = "$AFTER_BYTES" ] && [ "$BEFORE_MTIME" = "$AFTER_MTIME" ]; then
  echo "CHECK 2: PASS"
else
  echo "CHECK 2: FAIL"
fi

### CHECK 3: run with --incr advances by exactly one, file updated
hr
echo "CHECK 3: --incr advances /NN by one and updates the file on disk"
F4="$WORK/counter4.txt"
V1=$(python3 "$PY" --counter-file "$F4")          # inits to CY/01
BEFORE4=$(cat "$F4")
V2=$(python3 "$PY" --counter-file "$F4" --incr)   # should become CY/02
AFTER4=$(cat "$F4")
echo "initial value: $V1 (file: $BEFORE4)"
echo "after --incr:  $V2 (file: $AFTER4)"
EXPECT="${CY}/02"
if [ "$V2" = "$EXPECT" ] && [ "$AFTER4" = "$EXPECT" ] && [ "$BEFORE4" != "$AFTER4" ]; then
  echo "CHECK 3: PASS"
else
  echo "CHECK 3: FAIL (expected $EXPECT)"
fi

### CHECK 4: subsequent run without --incr after the above reuses NEW value
hr
echo "CHECK 4: run without --incr after a --incr run reuses the NEW (last-issued) value"
V3=$(python3 "$PY" --counter-file "$F4")
echo "no-incr call after incr -> $V3 (expected same as previous incr result: $V2)"
if [ "$V3" = "$V2" ]; then
  echo "CHECK 4: PASS"
else
  echo "CHECK 4: FAIL"
fi

### CHECK 5: --number explicit override wins, does not touch counter file
hr
echo "CHECK 5: --number 2026/99 wins outright and never touches the counter file"
F5="$WORK/counter5.txt"
# case a: file does not exist yet
R5A=$(python3 "$PY" --counter-file "$F5" --number 2026/99)
EXISTS_AFTER=$([ -e "$F5" ] && echo yes || echo no)
echo "with no prior file: result=$R5A ; counter file exists after call? $EXISTS_AFTER"
# case b: file exists from a prior normal call; confirm untouched by --number call
F6="$WORK/counter6.txt"
python3 "$PY" --counter-file "$F6" >/dev/null   # creates CY/01
BEFORE6=$(cat "$F6")
BEFORE6_MTIME=$(stat -c %Y "$F6")
sleep 1
R5B=$(python3 "$PY" --counter-file "$F6" --number 2026/99)
AFTER6=$(cat "$F6")
AFTER6_MTIME=$(stat -c %Y "$F6")
echo "with prior file: result=$R5B ; file contents before=$BEFORE6 after=$AFTER6 ; mtime before=$BEFORE6_MTIME after=$AFTER6_MTIME"
if [ "$R5A" = "2026/99" ] && [ "$EXISTS_AFTER" = "no" ] && [ "$R5B" = "2026/99" ] && [ "$BEFORE6" = "$AFTER6" ] && [ "$BEFORE6_MTIME" = "$AFTER6_MTIME" ]; then
  echo "CHECK 5: PASS"
else
  echo "CHECK 5: FAIL"
fi

### CHECK 6: two different cwds, same global counter file, both no --incr -> identical
hr
echo "CHECK 6: cwd-independence - two different customer dirs, same global counter path"
F7="$WORK/global_counter.txt"
# Issue an initial value first (simulating prior usage) from custA
RA=$(cd "$WORK/custA" && python3 "$PY" --counter-file "$F7")
RB=$(cd "$WORK/custB" && python3 "$PY" --counter-file "$F7")
echo "run from $WORK/custA (cwd) -> $RA"
echo "run from $WORK/custB (cwd) -> $RB"
if [ "$RA" = "$RB" ]; then
  echo "CHECK 6: PASS"
else
  echo "CHECK 6: FAIL"
fi

### CHECK 7: year rollover - prior year's value + --incr resets to <current_year>/01
hr
echo "CHECK 7: year rollover resets to <year>/01 instead of incrementing stale year"
F8="$WORK/counter8.txt"
echo "2024/07" > "$F8"
echo "seeded file with stale year value: $(cat "$F8")"
# Use INVOICE_FAKE_YEAR to exercise this deterministically against a real year
# that's clearly different from 2024 (we also show the real-clock case).
R7_REAL=$(python3 "$PY" --counter-file "$F8" --incr)
echo "(real system year=$CY) result after --incr: $R7_REAL ; file now: $(cat "$F8")"
EXPECT7="${CY}/01"
PASS7=true
if [ "$R7_REAL" != "$EXPECT7" ]; then PASS7=false; fi

# Additionally demonstrate the mocked-year hook explicitly, for a year far
# from both 2024 and the real current year, to show the rule is driven by
# "stored year != current year" generally, not a coincidence of today's date.
F8B="$WORK/counter8b.txt"
echo "2024/07" > "$F8B"
R7_MOCK=$(INVOICE_FAKE_YEAR=2099 python3 "$PY" --counter-file "$F8B" --incr)
echo "(mocked current year=2099, via INVOICE_FAKE_YEAR test hook) result: $R7_MOCK ; file now: $(cat "$F8B")"
if [ "$R7_MOCK" != "2099/01" ]; then PASS7=false; fi

if $PASS7; then
  echo "CHECK 7: PASS"
else
  echo "CHECK 7: FAIL"
fi

### CHECK 8: path-scheme non-collision with Lua's per-cwd invoice.number
hr
echo "CHECK 8: global counter path scheme vs Lua's per-cwd 'invoice.number' scheme"
XDG_STYLE_GLOBAL="$HOME/.config/dyu_accounting/invoice.number"
echo "Proposed global counter path (real design, not used elsewhere in this test): $XDG_STYLE_GLOBAL"
echo "Lua STATE_FILE is a bare relative path: 'invoice.number', resolved against cwd at call time."
for CUSTDIR in "$WORK/custA" "$WORK/custB" "/some/other/customer/dir" "$HOME"; do
  LUA_PATH_RESOLVED="$CUSTDIR/invoice.number"
  if [ "$LUA_PATH_RESOLVED" = "$XDG_STYLE_GLOBAL" ]; then
    echo "COLLISION for cwd=$CUSTDIR !!"
    COLLISION=yes
  else
    echo "cwd=$CUSTDIR -> Lua resolves to $LUA_PATH_RESOLVED  (differs from global path): OK"
  fi
done
# The only way these could collide is if a customer's cwd were literally
# $HOME/.config/dyu_accounting -- structurally possible but never where the
# invoice pipeline is actually invoked from (customer invoice dirs live
# elsewhere). We confirm the general case holds and flag this edge condition
# explicitly rather than hiding it.
EDGE_CWD="$HOME/.config/dyu_accounting"
if [ "$EDGE_CWD/invoice.number" = "$XDG_STYLE_GLOBAL" ]; then
  echo "NOTE (edge case, not a failure of the general design): if someone ran"
  echo "  the Lua pipeline directly with cwd == $EDGE_CWD, the two paths WOULD"
  echo "  collide. This is a theoretical edge case, not a realistic customer cwd."
fi
if [ "${COLLISION:-no}" = "no" ]; then
  echo "CHECK 8: PASS (no collision for any realistic customer cwd)"
else
  echo "CHECK 8: FAIL"
fi

hr
echo "ALL CHECKS COMPLETE"
