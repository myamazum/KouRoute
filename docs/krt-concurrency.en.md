# Investigating KRT process termination

[日本語](krt-concurrency.ja.md) · [Routing guide](pipeline.en.md) · [Development and checks](development.en.md)

## Observations

During an earlier `0.2.0+dev.all` test a KRT child exited once with code -9 (SIGKILL). No board was selected, and an isolated retry succeeded. At one point the system reported about 1.3 GB of available memory. Kernel logs and cgroup OOM counters from that run are unavailable, so the cause cannot be established.

We tested the same development revision (`f8850fc`), KiCad CLI 10.0.8, KRT 0.25.1, Linux x86_64 and Python 3.12.16 with one to three concurrent jobs in separate output directories. Total memory was about 9.73 GiB with no swap. OpenBLAS and OMP were limited to one thread, Rayon to two. Each condition was run once.

| Test board | Concurrent jobs | Total wall time (s) | Peak aggregate process-tree RSS (MiB) | Successful jobs |
|---|---:|---:|---:|---|
| Sensor | 1 | 15.1 | 386 | 1/1 |
| Sensor | 2 | 14.8 | 749 | 2/2 |
| Sensor | 3 | 16.2 | 1,172 | 3/3 |
| Four-layer demo | 1 | 39.2 | 485 | 1/1 |
| Four-layer demo | 2 | 42.7 | 962 | 2/2 |
| Four-layer demo | 3 | 42.0 | 1,401 | 3/3 |

RSS measures resident memory per process. The sum double-counts shared pages and differs from the actual private memory used by the process trees. Samples were taken about every 0.35 seconds. All conditions produced accepted boards. Three concurrent four-layer jobs reached about 1.37 GiB of aggregate RSS. A memory-starved environment such as the earlier one may therefore encounter memory pressure. The previous SIGKILL did not recur in this environment with enough available memory.

## Control and evidence

KRT subprocesses are serialized by default for the same Linux user and /tmp namespace. Each stage releases the lock when its KRT process exits. Other users, containers and direct KRT invocations are outside this control. If the launcher is killed, the child retains the open lock description until it exits.

Each candidate's `resources.json` and `stages[].resources` in `result.json` contain:

- Lock wait, execution time, exit code, signal and timeout status.
- System available memory, swap, free temporary storage and sampled peak RSS of the direct KRT process.
- When accessible, cgroup memory usage and limits, changes in cgroup and system-wide OOM counters.

A counter increase alone cannot attribute an OOM kill to this process. Unavailable counters do not prevent routing. The record distinguishes a received SIGKILL from termination of a process group by KouRoute on timeout. Lock waiting and execution each have the `--timeout` limit. A failed stage cannot be selected.

## Measurements with the control

With 0.5.0+dev.all, three sensor jobs were launched together, once with serialized KRT stages and once allowing concurrent KRT stages.

| KRT mode | Total wall time (s) | Peak aggregate RSS (MiB) | Accepted boards |
|---|---:|---:|---|
| Serialized (default) | 36.3 | 514 | 3/3 |
| Concurrent opt-in | 15.6 | 1,055 | 3/3 |

Serialization reduced the observed peak aggregate RSS by about 51% in this condition, with roughly 2.3 times the wall time. Maximum recorded lock wait was 20.59 seconds; concurrent mode had zero lock wait. The available system-wide OOM counter increased by zero in all stages, and cgroup counters were unavailable. These measurements compare memory use and time. They do not establish the cause of the earlier SIGKILL.

## Reproduce

Install psutil as an optional test dependency after [setting up the environment](pipeline.en.md). Regular KRT use does not depend on it. Avoid increasing the number of concurrent jobs on a memory-constrained computer. By default the experiment stops its own processes if a sample reports less than 1,100 MiB of available memory. This cannot prevent every sudden rise in memory usage.

```sh
python -m pip install psutil
python tests/run_krt_concurrency.py out/krt-serial --jobs 1 2 3
python tests/run_krt_concurrency.py out/krt-parallel --jobs 1 2 3 --parallel
python tests/run_krt_concurrency.py out/krt-4layer --board demo_4layer --jobs 1 2 3 --parallel
```

The output includes logs and results for each job, sampled `samples.csv` and per-condition `summary.json`. Match memory capacity, concurrency, board size, thread counts and software versions when comparing systems.
