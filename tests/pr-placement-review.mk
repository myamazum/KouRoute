PYTHON ?= python3

.PHONY: test
test:
	$(PYTHON) tests/test_placement.py
	$(PYTHON) tests/test_relocate.py
