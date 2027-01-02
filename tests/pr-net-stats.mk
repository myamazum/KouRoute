PYTHON ?= python3

.PHONY: test integration
test:
	$(PYTHON) tests/test_stats.py

integration:
	$(PYTHON) tests/check_stats_route.py
