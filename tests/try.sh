#!/bin/sh
# Try KouRoute with the KiCad on this computer: build, self-tests, both demo boards, then one of them with its small parts placed anew.
# usage: sh tests/try.sh        (KICAD_CLI=/path/to/kicad-cli picks a certain KiCad, PYTHON=... a certain Python)
cd "$(dirname "$0")/.." || exit 1
PYTHON=${PYTHON:-python3}
"$PYTHON" -c 'import numpy' 2>/dev/null || { echo "NG: numpy is missing. See the README: python3 -m venv venv && venv/bin/pip install numpy"; exit 1; }
make PYTHON="$PYTHON" all test || { echo "NG: build or self-test failed"; exit 1; }
out=$(mktemp -d) || exit 1
bad=0
for n in demo_2layer demo_4layer; do
  if "$PYTHON" kouroute route examples/$n.kicad_pcb -c examples/$n.json -o "$out/$n.kicad_pcb" > "$out/$n.log" 2>&1; then
    "$PYTHON" tests/test_stats.py "$out/$n.kicad_pcb" || bad=1
  else
    bad=1
  fi
  echo "--- $n"; head -n 1 "$out/$n.log"; tail -n 4 "$out/$n.log"
done
n=demo_4layer_placed
{ "$PYTHON" kouroute place examples/demo_4layer.kicad_pcb -c examples/demo_4layer.json -o "$out/$n.kicad_pcb" &&
  "$PYTHON" kouroute route "$out/$n.kicad_pcb" -c examples/demo_4layer.json -o "$out/${n}_routed.kicad_pcb"; } > "$out/$n.log" 2>&1 || bad=1
echo "--- $n"; tail -n 4 "$out/$n.log"
echo "--- files: $out"
if [ $bad = 0 ]; then echo "OK: the demo boards are fully routed"; else echo "NG: see the .log files in the folder above"; fi
exit $bad
