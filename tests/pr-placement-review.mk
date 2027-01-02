PYTHON ?= python3

.PHONY: test
test:
	$(PYTHON) tests/test_parts_report.py
