"""Linux process lifecycle and resource evidence for the external KRT router."""
import contextlib
import json
import os
from pathlib import Path
import signal
import stat
import subprocess
import time


def _keys(path, suffix=""):
    try:
        result = {}
        for line in Path(path).read_text().splitlines():
            k, *v = line.split()
            if v and v[0].isdigit() and (not suffix or k.endswith(suffix)):
                result[k.rstrip(":")] = int(v[0])
        return result
    except (OSError, ValueError):
        return {}


def _cgroup():
    # The cgroup filesystem is not necessarily mounted in a container. Never
    # infer an OOM kill from a missing counter or from SIGKILL alone.
    try:
        for line in Path("/proc/self/cgroup").read_text().splitlines():
            if line.startswith("0::"):
                return Path("/sys/fs/cgroup") / line[3:].lstrip("/")
    except OSError:
        pass
    return None


def snapshot():
    mem = _keys("/proc/meminfo")
    cg = _cgroup()
    def value(name):
        if cg is None:
            return None
        try:
            raw = (cg / name).read_text().strip()
            return int(raw) if raw.isdigit() else raw if raw == "max" else None
        except OSError:
            return None

    try:
        fs = os.statvfs("/tmp")
        tmp_available = fs.f_bavail * fs.f_frsize
    except OSError:
        tmp_available = None
    return {
        "tmp_available_bytes": tmp_available,
        "cgroup_memory_current_bytes": value("memory.current"),
        "cgroup_memory_max_bytes": value("memory.max"),
        "available_kib": mem.get("MemAvailable"),
        "swap_free_kib": mem.get("SwapFree"),
        "host_oom_kill": _keys("/proc/vmstat").get("oom_kill"),
        "cgroup_memory_events": _keys(cg / "memory.events") if cg is not None else {},
    }


@contextlib.contextmanager
def _slot(timeout, parallel):
    """Serialize per UID within one Linux /tmp namespace, including cross-process calls."""
    if parallel:
        yield None
        return
    import fcntl
    uid = os.getuid()
    directory = Path("/tmp") / ("kouroute-krt-" + str(uid))
    directory.mkdir(mode=0o700, exist_ok=True)
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != uid or info.st_mode & 0o077:
        raise ValueError("KRT lock directory is not private to this user")
    flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC
    fd = os.open(directory / "router.lock", flags, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != uid or info.st_mode & 0o077 or info.st_nlink != 1:
            raise ValueError("KRT lock file is not private to this user")
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise TimeoutError("KRT lock wait timed out before launching the router")
                time.sleep(min(0.1, max(0, deadline - time.monotonic())))
        # Pass the same open description to the direct child. If the launcher
        # is killed, the lock still lives until the child exits.
        yield fd
    finally:
        os.close(fd)


def _stop_group(proc):
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    proc.wait()


def _observe(proc, timeout, evidence):
    start = time.monotonic()
    min_available = evidence["before"]["available_kib"]
    peak = None
    try:
        while True:
            a = _keys("/proc/meminfo").get("MemAvailable")
            if a is not None:
                min_available = min(min_available, a) if min_available is not None else a
            rss = _keys(Path("/proc") / str(proc.pid) / "status").get("VmHWM")
            if rss is not None:
                peak = max(peak, rss) if peak is not None else rss
            left = timeout - (time.monotonic() - start)
            try:
                return proc.wait(timeout=max(0, min(0.25, left)))
            except subprocess.TimeoutExpired:
                if left <= 0:
                    evidence["status"] = "execution_timeout"
                    raise subprocess.TimeoutExpired(proc.args, timeout)
    finally:
        evidence.update(min_available_kib=min_available, sampled_peak_router_rss_kib=peak,
                        execution_s=round(time.monotonic() - start, 3))


def run_process(args, *, cwd, log, env, timeout):
    """Keep queue time separate from execution time, retaining evidence on every outcome."""
    option = env.get("KOUROUTE_KRT_PARALLEL", "0")
    if option not in ("0", "1"):
        raise ValueError("KOUROUTE_KRT_PARALLEL must be 0 or 1")
    parallel = option == "1"
    started = time.monotonic()
    evidence = {"status": "waiting", "parallel_opt_in": parallel, "before": snapshot(),
                "wait_s": None, "execution_s": None, "returncode": None, "signal": None}
    try:
        with _slot(timeout, parallel) as fd:
            evidence["wait_s"] = round(time.monotonic() - started, 3)
            evidence["before"] = snapshot()
            evidence["status"] = "starting"
            proc = subprocess.Popen(args, cwd=cwd, stdout=log, stderr=subprocess.STDOUT,
                                    env=env, start_new_session=True,
                                    pass_fds=() if fd is None else (fd,))
            evidence["status"] = "running"
            try:
                code = _observe(proc, timeout, evidence)
                evidence["status"] = "exited"
                if code < 0:
                    try:
                        evidence["signal"] = signal.Signals(-code).name
                    except ValueError:
                        pass
                    _stop_group(proc)
                return code
            except BaseException:
                evidence["terminated_by_kouroute"] = True
                _stop_group(proc)
                raise
            finally:
                evidence["returncode"] = proc.returncode
                if proc.returncode is not None and proc.returncode < 0:
                    try:
                        evidence["signal"] = signal.Signals(-proc.returncode).name
                    except ValueError:
                        pass
    except TimeoutError:
        evidence.update(status="lock_timeout", wait_s=round(time.monotonic() - started, 3))
        raise
    finally:
        evidence["after"] = snapshot()
        a, b = evidence["before"], evidence["after"]
        evidence["cgroup_oom_kill_delta"] = (
            b["cgroup_memory_events"]["oom_kill"] - a["cgroup_memory_events"]["oom_kill"]
            if "oom_kill" in a["cgroup_memory_events"] and "oom_kill" in b["cgroup_memory_events"]
            else None)
        evidence["host_oom_kill_delta"] = (
            b["host_oom_kill"] - a["host_oom_kill"]
            if a["host_oom_kill"] is not None and b["host_oom_kill"] is not None else None)
        with (Path(cwd) / "resources.json").open("x", encoding="utf-8") as f:
            json.dump(evidence, f, indent=2)
            f.write("\n")
