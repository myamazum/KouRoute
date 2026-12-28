# Additional tests for reroute-net

From the repository root, first run the upstream tests with `make test`.
Run the additional tests with `make -f tests/pr-reroute-net.mk test PYTHON=python3`.
The PR uses its own makefile to avoid editing the upstream target.
