CC ?= cc
CFLAGS ?= -O2
PYTHON ?= python3

all: pfr kpl

pfr: src/pfr.c
	$(CC) -std=c99 $(CFLAGS) -o $@ $< -lm

kpl: src/kpl.c
	$(CC) -std=c99 $(CFLAGS) -o $@ $< -lm

test: pfr kpl
	$(PYTHON) tests/test_doctor.py
	$(PYTHON) tests/test_output.py
	$(PYTHON) tests/test_config.py
	$(PYTHON) tests/test_custom_rules.py
	$(PYTHON) tests/test_reroute.py
	$(PYTHON) tests/test_board.py
	$(PYTHON) tests/test_pfr.py
	$(PYTHON) tests/test_stats.py
	$(PYTHON) tests/test_place.py
	$(PYTHON) tests/test_parts_report.py
	$(PYTHON) tests/test_place_output.py
	$(PYTHON) tests/test_spokes.py
	$(PYTHON) tests/test_pairs.py

clean:
	rm -f pfr kpl

.PHONY: all test clean

test-pipeline:
	$(PYTHON) tests/test_krt_process.py
	$(PYTHON) tests/test_version.py
	$(PYTHON) tests/test_flight_audit.py
	$(PYTHON) tests/test_pipeline.py
	$(PYTHON) tests/test_pareto.py
	$(PYTHON) tests/test_loop_search.py
	$(PYTHON) tests/test_joint_search.py
	$(PYTHON) tests/test_kouesc_pareto.py
	$(PYTHON) tests/test_current.py
	$(PYTHON) tests/test_constrained.py
	$(PYTHON) tests/test_return_path.py
	$(PYTHON) tests/test_reference.py
	$(PYTHON) tests/test_project.py
	$(PYTHON) tests/test_plan.py
	$(PYTHON) tests/test_workflow.py
	$(PYTHON) tests/test_placement.py
	$(PYTHON) tests/test_regression.py
	$(PYTHON) tests/test_revision.py
	$(PYTHON) tests/test_scope_issues.py
	$(PYTHON) tests/test_corridor.py
	$(PYTHON) tests/test_spans.py
	$(PYTHON) tests/test_partial.py
	$(PYTHON) tests/test_relocate.py

# A fresh directory is required; previous results are never overwritten.
OUT ?= out/verify
verify: all test-pipeline
	$(PYTHON) -m kouroute doctor --profile verify
	@$(PYTHON) -c 'from pathlib import Path; import sys; Path(sys.argv[1]).mkdir(parents=True)' "$(OUT)"
	PYTHON="$(PYTHON)" sh tests/try.sh
	$(PYTHON) tests/run_pipeline.py "$(OUT)/boards"
	$(PYTHON) tests/run_project.py "$(OUT)/project"
	$(PYTHON) tests/run_revision.py "$(OUT)/revision"
	$(PYTHON) tests/run_partial.py "$(OUT)/partial"
	$(PYTHON) tests/run_pareto_route.py "$(OUT)/pareto-route"
	@echo "PASS verify: $(OUT)"

.PHONY: test-pipeline verify

# Inspect the Git index and, optionally, commits after a known base.
.PHONY: check-release
check-release:
	$(PYTHON) tests/test_release.py
	$(PYTHON) tests/check_release.py $(if $(BASE),--since "$(BASE)")

# Runs KiCad on the entire Cartesian product. No KRT archive needed.
.PHONY: verify-joint
verify-joint:
	$(PYTHON) tests/run_joint_pareto.py "$(OUT)/joint"

# Fixed-layout, six-layer KouESC comparison. KiCad CLI 10.x required.
.PHONY: verify-kouesc
verify-kouesc: pfr
	$(PYTHON) -m examples.kouesc_hard.pareto "$(OUT)/kouesc"

# Source is an existing, verified output of verify-kouesc.
.PHONY: verify-kouesc-current
verify-kouesc-current:
	OPENBLAS_NUM_THREADS=1 $(PYTHON) -m examples.kouesc_hard.pareto.three "$(OUT)/kouesc" --out-dir "$(OUT)/current"

.PHONY: verify-kouesc-constrained
verify-kouesc-constrained:
	OPENBLAS_NUM_THREADS=1 $(PYTHON) -m examples.kouesc_hard.pareto.constrained "$(OUT)/kouesc" --out-dir "$(OUT)/constrained"
