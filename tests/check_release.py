"""Offline checks of the staged source tree and optional Git history."""
import argparse
import json
import posixpath
import re
import subprocess
from pathlib import PurePosixPath
from urllib.parse import unquote, urlsplit

LOCAL = re.compile(rb"/(?:home|workspace|Users|mnt/data)/[^/\s]+/|[A-Za-z]:[\\/]Users[\\/]")
SECRET = re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----|(?:gh[pousr]_|github_pat_)[A-Za-z0-9_]{30,}")
BLOCK = re.compile(r"^```(\w*)[ \t]*\n(.*?)^```[ \t]*$", re.M | re.S)
PAIRS = ["README"] + ["docs/" + name for name in
                      ("commands", "development", "krt-concurrency", "pareto", "partial", "pipeline", "relocate", "revision")]


def git(*args, data=None):
    return subprocess.run(["git", *args], input=data, check=True, stdout=subprocess.PIPE).stdout


def entries(rev=None):
    raw = git("ls-tree", "-rz", rev) if rev else git("ls-files", "--stage", "-z")
    for item in raw.split(b"\0"):
        if not item:
            continue
        meta, name = item.split(b"\t", 1)
        mode, mid, last = meta.split()
        if mode not in (b"100644", b"100755") or (not rev and last != b"0"):
            raise ValueError(f"review non-regular or unmerged entry: {name!r}")
        yield name.decode(), last if rev else mid


def blobs(ids):
    # Read each distinct blob once, even for long-lived files in the history.
    data = git("cat-file", "--batch", data=b"".join(i + b"\n" for i in ids))
    offset = 0
    for oid in ids:
        end = data.index(b"\n", offset)
        sha, kind, size = data[offset:end].split()
        if sha != oid or kind != b"blob":
            raise ValueError("unexpected Git object")
        offset = end + 1 + int(size)
        yield oid, data[end + 1:offset]
        offset += 1


def private_name(name):
    path = PurePosixPath(name)
    return (any(part in {"out", ".venv", "venv", "__pycache__"} or
                part.endswith(("_kouroute", "-backups")) for part in path.parts)
            or path.name in {"kpl", "pfr", "fp-info-cache", ".env"}
            or path.name.startswith(".env.")
            or path.suffix.lower() in {".zip", ".gz", ".exe", ".so", ".pyc", ".bin", ".dll",
                                       ".kicad_prl", ".lck", ".bundle", ".key", ".pem"}
            or (path.suffix.startswith(".kicad_") and not name.startswith("examples/")))


def content_issue(data):
    if b"\x00" in data:
        return "binary content"
    if LOCAL.search(data):
        return "absolute local path"
    if SECRET.search(data):
        return "possible credential"
    return None


def check_docs(docs, names):
    issues, examples = [], {}
    clean = {key: BLOCK.sub("", value) for key, value in docs.items()}
    anchors = {key: {re.sub(r"[^\w -]", "", s.lower()).replace(" ", "-")
                     for s in re.findall(r"^#+ +(.+)$", value, re.M)}
               for key, value in clean.items()}
    for key, value in docs.items():
        for link in re.findall(r"\]\(([^)]+)\)", clean[key]):
            url = urlsplit(link)
            if url.scheme or url.netloc:
                continue
            target = posixpath.normpath(posixpath.join(posixpath.dirname(key),
                                        unquote(url.path))) if url.path else key
            if target not in names or (url.fragment and target in docs and
                                      unquote(url.fragment) not in anchors[target]):
                issues.append(f"{key}: broken local link {link}")
        examples[key] = []
        for lang, body in BLOCK.findall(value):
            if lang in ("sh", "bash", "json"):
                examples[key].append((lang, body))
                if lang == "json":
                    try:
                        json.loads(body)
                    except ValueError as exc:
                        issues.append(f"{key}: {exc}")
                elif subprocess.run([lang, "-n"], input=body, text=True).returncode:
                    issues.append(f"{key}: invalid {lang} syntax")
    for base in PAIRS:
        ja = base + (".md" if base == "README" else ".ja.md")
        en = base + ".en.md"
        if ja not in docs or en not in docs or examples[ja] != examples[en]:
            issues.append(f"{ja} and {en}: missing guide or inconsistent examples")
    return issues


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--since", help="also scan all file versions in BASE..HEAD")
    args = parser.parse_args()
    staged = dict(entries())
    versions = set(staged.items())
    history = git("rev-list", args.since + "..HEAD").splitlines() if args.since else []
    for commit in history:
        versions.update(entries(commit.decode()))
    names = {}
    issues = []
    for name, oid in sorted(versions):
        names.setdefault(oid, set()).add(name)
        if private_name(name):
            issues.append(f"{name}: check whether this file belongs in the release")
    docs = {}
    for oid, data in blobs(names):
        problem = content_issue(data)
        for name in names[oid]:
            if problem:
                issues.append(f"{name} ({oid[:9].decode()}): {problem}")
            if name.endswith(".md") and staged.get(name) == oid:
                docs[name] = data.decode()
    issues.extend(check_docs(docs, staged))
    print(f"Checked {len(staged)} staged files, {len(docs)} Markdown files, "
          f"{len(history)} commits, {len(names)} distinct blobs")
    for problem in sorted(set(issues)):
        print(problem)
    return int(bool(issues))


if __name__ == "__main__":
    raise SystemExit(main())
