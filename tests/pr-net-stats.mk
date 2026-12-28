PYTHON ?= python3

.PHONY: test
test:
	$(PYTHON) tests/test_stats.py

.PHONY: integration
integration:
	$(PYTHON) tests/check_width_route.py
