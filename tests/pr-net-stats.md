# Additional tests for net statistics

Run `make -f tests/pr-net-stats.mk test` for numbered and named KiCad nets, arcs, vias and tracks.
Run `make -f tests/pr-net-stats.mk integration` after building with `make` to compare the result JSON with two routed boards using KiCad.
