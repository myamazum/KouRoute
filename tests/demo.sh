#!/bin/sh
# Install KouRoute with uv as a user does, then: both demo boards, one of them with its small parts placed anew, and one with pairs.
# usage: sh tests/demo.sh        (needs uv and a KiCad; tests/try.sh does the same with make)
cd "$(dirname "$0")/.." || exit 1
out=$(mktemp -d) || exit 1
k() { uvx --from . kouroute "$@"; }
bad=0
k --version || exit 1
k demo "$out/demo2" --layers 2 || bad=1
k demo "$out/demo4" || bad=1
b=$out/demo4/demo_4layer
k place "$b.kicad_pcb" -c "$b.json" -o "$out/placed.kicad_pcb" && k route "$out/placed.kicad_pcb" -c "$b.json" || bad=1
# differential pairs and equal lengths; KiCad checks them by the rules in demo_pairs.kicad_dru
k route examples/demo_pairs.kicad_pcb -c examples/demo_pairs.json -o "$out/pairs.kicad_pcb" || bad=1
grep -q '"other_errors": 0' "$out/pairs_result.json" && ! grep -q '"ok": false' "$out/pairs_result.json" || bad=1
if [ $bad = 0 ]; then echo "OK: every board is fully routed"; else echo "NG: see above"; fi
exit $bad
