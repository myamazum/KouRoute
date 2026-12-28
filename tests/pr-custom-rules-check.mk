PYTHON ?= python3

.PHONY: test
test:
	$(PYTHON) tests/test_custom_rules.py
