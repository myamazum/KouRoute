PYTHON ?= python3

.PHONY: test
test:
	$(PYTHON) tests/test_reference.py
	$(PYTHON) tests/test_return_path.py
