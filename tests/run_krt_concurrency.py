"""Optional Linux concurrency experiment; requires psutil (not used by KouRoute)."""
import argparse
import csv
import json
from pathlib import Path
import os
import subprocess
import sys
import time

import psutil

ROOT = Path(__file__).resolve().parents[1]
MIB = 1024 ** 2


def memory():
    return psutil.virtual_memory().available


def tree_memory(proc):
    try:
        children = [proc, *proc.children(recursive=True)]
    except psutil.Error:
        return 0, 0
    rss = 0
    for p in children:
        try:
            rss += p.memory_info().rss
        except psutil.Error:
            pass
    return rss, len(children)


def stop_owned(jobs):
    # Pause only our benchmark workers to prevent starting additional stages
    # while collecting descendants, including KRT's separate process group.
    descendants = []
    for child, proc, _ in jobs:
        if child.poll() is None:
            try:
                proc.suspend()
                descendants.extend(proc.children(recursive=True))
            except psutil.Error:
                pass
    for p in reversed(descendants):
        try:
            p.kill()
        except psutil.Error:
            pass
    for child, proc, _ in jobs:
        if child.poll() is None:
            try:
                proc.kill()
            except psutil.Error:
                pass
        child.wait()


def run(repo, output, count, board, parallel, minimum_mib, timeout):
    output.mkdir(parents=True, exist_ok=False)
    jobs = []
    env = dict(os.environ, KOUROUTE_KRT_PARALLEL="1" if parallel else "0")
    start, initial = time.monotonic(), memory()
    peaks, aggregate, minimum = [0] * count, 0, initial
    guard = None
    with (output / "samples.csv").open("w") as f:
        writer = csv.writer(f)
        writer.writerow(["elapsed_s", "available_bytes", "aggregate_tree_rss_bytes",
                         *[f"job_{i}_rss_bytes" for i in range(count)], "processes"])
        try:
            if initial < minimum_mib * MIB:
                raise ValueError("available memory below the experiment guard before launch")
            for i in range(count):
                log = (output / f"job{i}.log").open("w")
                config = repo / "examples" / "pipeline" / (board + ".json")
                directory = config.parent if board == "drone_sensor" else config.parent.parent
                pcb = directory / (board + ".kicad_pcb")
                try:
                    child = subprocess.Popen([sys.executable, "-m", "kouroute", "pipeline",
                                             str(pcb), "-c", str(config), "--out-dir", str(output / f"j{i}")],
                                             cwd=repo, env=env, stdout=log, stderr=subprocess.STDOUT,
                                             start_new_session=True)
                except BaseException:
                    log.close()
                    raise
                jobs.append((child, psutil.Process(child.pid), log))
            while any(child.poll() is None for child, _, _ in jobs):
                vals = [tree_memory(proc) if child.poll() is None else (0, 0) for child, proc, _ in jobs]
                rss = [x[0] for x in vals]
                available = memory()
                peaks = [max(a, b) for a, b in zip(peaks, rss)]
                aggregate = max(aggregate, sum(rss))
                minimum = min(minimum, available)
                elapsed = time.monotonic() - start
                writer.writerow([round(elapsed, 3), available, sum(rss), *rss, sum(x[1] for x in vals)])
                f.flush()
                if available < minimum_mib * MIB or elapsed > timeout:
                    guard = "available_memory" if available < minimum_mib * MIB else "time_limit"
                    break
                time.sleep(0.35)
        finally:
            if any(child.poll() is None for child, _, _ in jobs):
                stop_owned(jobs)
            for _, _, log in jobs:
                log.close()
    reports = []
    for i, (child, _, _) in enumerate(jobs):
        result = output / f"j{i}" / "result.json"
        data = json.loads(result.read_text()) if result.exists() else {}
        reports.append({"exit": child.returncode, "status": data.get("status"), "selected": data.get("selected"),
                        "stages": [[s["name"], s.get("exit"), s.get("resources")] for s in data.get("stages", [])]})
    result = dict(board=board, jobs=count, parallel_opt_in=parallel, elapsed_s=round(time.monotonic()-start, 1),
                  initial_available=initial, min_available=minimum, peak_aggregate_rss=aggregate,
                  peak_per_job_rss=peaks, guard=guard, reports=reports)
    (output / "summary.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({**result, "reports": [{"exit": r["exit"], "status": r["status"]} for r in reports]}), flush=True)
    return guard is None and all(r["exit"] == 0 for r in reports)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("out", type=Path, help="a new output directory")
    p.add_argument("--repo", type=Path, default=ROOT)
    p.add_argument("--board", choices=("drone_sensor", "demo_2layer", "demo_4layer"), default="drone_sensor")
    p.add_argument("--jobs", type=int, nargs="+", default=[1, 2, 3])
    p.add_argument("--parallel", action="store_true", help="opt in to overlapping KRT processes")
    p.add_argument("--min-available-mib", type=int, default=1100)
    p.add_argument("--timeout", type=int, default=800, help="limit for each experiment in seconds")
    a = p.parse_args()
    if min(a.jobs) < 1 or min(a.min_available_mib, a.timeout) < 1 or a.out.exists():
        p.error("positive limits and a new output directory are required")
    if sys.platform != "linux":
        p.error("Linux is required")
    a.out.mkdir(parents=True)
    for count in a.jobs:
        if not run(a.repo.resolve(), a.out.resolve() / str(count), count, a.board,
                   a.parallel, a.min_available_mib, a.timeout):
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
