# Hierarchical schematic test

This synthetic two-layer board connects TP1 to TP2 on `/Loop/SIG`. Both probes
are on a child sheet in `parts/test.kicad_sch`. The symbol and footprint are
local to this project. No device or manufacturing data is implied.

KiCad 10.0.8 reports one open connection before routing, no DRC violations,
no schematic parity issues and no ERC violations on either sheet. For a
negative test, change `(label "SIG"` to `(label "OTHER"` in a copy of the
child sheet. KiCad then reports two pad/net mismatches under
`schematic_parity`, while `violations` remains empty.

Run `python tests/run_project.py NEW_DIRECTORY` from the repository root
with KiCad CLI 10 and the KiCadRoutingTools PCM archive configured as
described in [the pipeline guide](../../../docs/pipeline.ja.md).
The test works on copies. It removes a wire, disables two ERC checks, and
removes the child sheet in separate runs. It also checks the routed board
against a custom 0.40 mm minimum width. The 0.20 mm track must fail that
rule. Appending an unsupported top-level entry to the rule file must
stop processing before DRC. KiCad 10.0.8 can otherwise return zero errors
for the same track when it cannot load the complete rule file.
