"""Check indexed blobs or reachable commits. Never display matched values."""
import argparse
import hashlib
import io
import re
import subprocess
import sys
import zipfile

# Compare known private identifiers and groups of metrics without embedding raw data.
IDENTIFIERS = {
    "616b86eadd34468c19fbe3bd0d4fdd87759142c56e22edec4856b57e4cabd697",
    "f836f874c6c0b49e173bfa001f088ffdde88c9e215d7c010410aedd4cfc83be0",
    "1e9b9b674022224fc6b57791e4e61b07afdb117af5c0007c090b88a03dbcb3d2",
    "fdbff69e139d11f7db7d7c81e6ccfb39af50619de5d0f9e362347f0c3dc7d93f",
}
REPORTS = {
    "b51eeb70b2c46d397e010e89963be0a29561f7cd5817b6ebafb1b4dad2da740d",
    "4f5a8bc996b9cc6b0ed98e58b4dc782a7789b4a6e5f80f71dcf34089e78e560f",
    "a34a59d740d5983480a50afa2fde99bacf40c806cb3ee174a0b64d48f187608f",
}
FORBIDDEN = re.compile(
    rb"@gmail[.]com\b|[a-z][a-z0-9-]+-\d{6,}[.]iam[.]gserviceaccount[.]com"
    rb"|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----", re.I
)
EXPORT = re.compile(rb"(^|/)(data/inputs/|reports/\d{4}-|config[.][^/]+[.]toml$|"
                    rb"[.]env$|[^/]+[.](?:p8|p12|jks|sqlite|pem)$)", re.I)


def git(*args):
    return subprocess.check_output(["git", *args])


def digest(value):
    return hashlib.sha256(value).hexdigest()


def sensitive(data, depth=0):
    if data.startswith(b"PK\x03\x04"):
        if depth >= 3:
            return True
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if sum(f.file_size for f in archive.infolist()) > 32_000_000:
                return True
            return any(EXPORT.search(f.filename.encode()) or sensitive(archive.read(f), depth + 1)
                       for f in archive.infolist())
    if FORBIDDEN.search(data):
        return True
    lower = data.lower()
    words = re.findall(rb"[a-z0-9_-]+", lower)
    if any(digest(w) in IDENTIFIERS for w in set(words) if len(w) >= 7):
        return True
    values = re.findall(rb"\b\d+[.]\d{2,}\b", lower)
    return any(digest(b" ".join(values[i:i+3])) in REPORTS for i in range(len(values)-2))


def objects(revision, changes_only):
    if revision:
        for commit in git("rev-list", revision).splitlines():
            yield b"", git("show", "-s", "--format=%B", commit)
            if changes_only:
                paths = git("diff-tree", "--root", "-m", "-r", "--no-commit-id", "--name-only",
                            "--diff-filter=AMT", "-z", commit)
                for path in set(paths.split(b"\0")) - {b""}:
                    yield path, git("rev-parse", commit + b":" + path).strip()
                continue
            for item in git("ls-tree", "-rz", commit).split(b"\0"):
                if item:
                    info, path = item.split(b"\t", 1)
                    yield path, info.split()[2]
    else:
        for path in git("diff", "--cached", "--no-renames", "--name-only",
                        "--diff-filter=AMT", "-z").split(b"\0"):
            if path:
                yield path, git("rev-parse", b":" + path).strip()


def main():
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--staged", action="store_true")
    group.add_argument("--history", metavar="REVISION")
    group.add_argument("--changes", metavar="BASE..HEAD")
    args = parser.parse_args()
    seen = set()
    for path, value in objects(args.history or args.changes, bool(args.changes)):
        if not path:
            blocked = sensitive(value)
        elif (path, value) in seen:
            continue
        elif EXPORT.search(path) or sensitive(path):
            blocked = True
        else:
            seen.add((path, value))
            blocked = sensitive(git("cat-file", "blob", value))
        if blocked:
            print("Blocked potential customer data or credentials. Inspect privately.", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
