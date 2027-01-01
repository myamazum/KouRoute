"""Builds pfr and kpl when KouRoute is installed with uv or pip.

Uses the C compiler of this computer ($CC, cc, gcc or clang).  Where there is none, it asks for the PyPI package
"ziglang", which contains one, for the time of the build.
"""
import os
import re
import shlex
import shutil
import subprocess
import sys
import sysconfig
import tempfile

from hatchling.builders.hooks.plugin.interface import BuildHookInterface


def compiler():
    """-> the command of a compiler that works, or None"""
    names = [shlex.split(os.environ["CC"])] if os.environ.get("CC") else [["cc"], ["gcc"], ["clang"]]
    for cmd in names:
        if shutil.which(cmd[0]) and works(cmd):
            return cmd
    return None


def works(cmd):
    """On a Mac without the command line tools, /usr/bin/cc exists but cannot compile: so try it."""
    if sys.platform == "darwin" and shutil.which(cmd[0]) == "/usr/bin/" + cmd[0]:
        # calling /usr/bin/cc itself would open a window that offers to install the tools
        if subprocess.run(["xcode-select", "-p"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
            return False
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, "t.c")
        with open(src, "w") as f:
            f.write("#include <math.h>\n#include <stdio.h>\nint main(int n, char **v) { printf(\"%g\", sqrt(n)); return 0; }\n")
        try:
            return subprocess.run(cmd + [src, "-o", os.path.join(d, "t.exe"), "-lm"], stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL).returncode == 0
        except OSError:
            return False


def platform_tag(name):
    """linux-x86_64 -> linux_x86_64, macosx-15.2-arm64 -> macosx_15_0_arm64: from macOS 11 on, only ..._0 is accepted"""
    return re.sub(r"[-.]", "_", re.sub(r"^macosx-(1[1-9]|[2-9]\d)(\.\d+)?(?=-)", r"macosx-\1.0", name))


class CustomBuildHook(BuildHookInterface):
    def dependencies(self):
        return [] if compiler() else ["ziglang"]

    def initialize(self, version, build_data):
        cmd, ext = compiler() or [sys.executable, "-m", "ziglang", "cc"], ".exe" if os.name == "nt" else ""
        self.tmp = None if version == "editable" else tempfile.mkdtemp()
        for name in ("pfr", "kpl"):
            out = os.path.join(self.tmp or self.root, name + ext)       # "editable" builds where make does
            subprocess.run(cmd + ["-std=c99", "-O2", "-o", out, os.path.join(self.root, "src", name + ".c"), "-lm"], check=True)
            if self.tmp:
                build_data["force_include"][out] = "kouroute/bin/" + name + ext
        build_data["pure_python"] = False
        build_data["tag"] = "py3-none-" + platform_tag(sysconfig.get_platform())

    def finalize(self, version, build_data, artifact_path):
        if self.tmp:
            shutil.rmtree(self.tmp, ignore_errors=True)
