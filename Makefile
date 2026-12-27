CC ?= cc
CFLAGS ?= -O2
PYTHON ?= python3

pfr: src/pfr.c
	$(CC) -std=c99 $(CFLAGS) -o $@ $< -lm

test: pfr
	$(PYTHON) tests/test_board.py
	$(PYTHON) tests/test_pfr.py
	$(PYTHON) tests/test_stats.py

clean:
	rm -f pfr

.PHONY: test clean
