CC ?= cc
CFLAGS ?= -O2
PYTHON ?= python3

all: pfr kpl

pfr: src/pfr.c
	$(CC) -std=c99 $(CFLAGS) -o $@ $< -lm

kpl: src/kpl.c
	$(CC) -std=c99 $(CFLAGS) -o $@ $< -lm

test: pfr kpl
	$(PYTHON) tests/test_board.py
	$(PYTHON) tests/test_pfr.py
	$(PYTHON) tests/test_place.py
	$(PYTHON) tests/test_spokes.py
	$(PYTHON) tests/test_pairs.py

clean:
	rm -f pfr kpl

.PHONY: all test clean
