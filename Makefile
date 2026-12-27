CC ?= cc
CFLAGS ?= -O2
PYTHON ?= python3

pfr: src/pfr.c
	$(CC) -std=c99 $(CFLAGS) -o $@ $< -lm

test: pfr
	$(PYTHON) tests/test_reroute.py
	$(PYTHON) tests/test_board.py
	$(PYTHON) tests/test_pfr.py

clean:
	rm -f pfr

.PHONY: test clean
