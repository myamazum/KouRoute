#!/bin/sh
# Install KouRoute with uv as a user does, then: both demo boards, and one of them with its small parts placed anew.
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
if [ $bad = 0 ]; then echo "OK: every board is fully routed"; else echo "NG: see above"; fi
exit $bad
