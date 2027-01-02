PYTHON ?= python3

.PHONY: test
test:
	$(PYTHON) tests/test_reroute.py

.PHONY: integration
integration:
	$(PYTHON) tests/check_reroute_route.py
