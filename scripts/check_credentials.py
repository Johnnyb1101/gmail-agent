"""Offline checks for the Git index and all objects reachable from pushed refs."""

import io
import re
import subprocess
import sys


SENSITIVE_NAME = re.compile(
    rb"(?:\.env(?:[.~_-].*|rc)?|.*\.env|.*(?:credentials|token).*\.json.*|client_secret.*"
    rb"|.*\.(?:pem|key|p12|pfx|db|sqlite.*|log|zip|tar|gz|7z))"
)
TOKEN = re.compile(
    rb"\bsk-[A-Za-z0-9_-]{20,}|AIza[A-Za-z0-9_-]{35}|GOCSPX-[\w-]{15,}"
    rb"|ya29\.[\w.-]{15,}|1//[\w-]{20,}|gh[pousr]_[\w]{30,}|github_pat_[\w]{30,}"
    rb"|-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----"
)
FIELD = rb"\b(?:[A-Z0-9]+_)*(?:API[_-]?KEY|CLIENT_SECRET|PRIVATE_KEY|TOKEN|PASSWORD)"
QUOTED = re.compile(FIELD + rb"""["']?\s*[:=]\s*["'](\S[^"'\r\n]{7,})["']""", re.I)
# Restrict unquoted assignments to environment and YAML forms. Python variables
# such as page_token = next_page_token are common in Gmail pagination.
UNQUOTED = re.compile(
    rb"(?m)^[ \t]*(?:export[ \t]+)?(?:"
    + FIELD + rb"[ \t]*=|(?i:" + FIELD + rb")[ \t]*:)[ \t]*"
    + rb"""(?!os\.|re\.)([^"'\s(){},]{8,})(?=\s|$)"""
)
PLACEHOLDER = re.compile(rb"(?:sk-ant-)?your[-_][a-z_-]+[-_]here")


class Rejected(Exception):
    """Only fixed descriptions may be shown. Paths and content may be sensitive."""


def blocked_path(path: bytes) -> bool:
    for name in path.lower().replace(b"\\", b"/").split(b"/"):
        if name != b".env.example" and SENSITIVE_NAME.fullmatch(name):
            return True
    return False


def has_secret(data: bytes) -> bool:
    # Also catch ASCII credentials saved in UTF-16 by Windows tools.
    data = data.replace(b"\0", b"")
    if TOKEN.search(data):
        return True
    return any(
        not PLACEHOLDER.fullmatch(match[1])
        for pattern in (QUOTED, UNQUOTED)
        for match in pattern.finditer(data)
    )


def git(*args, data=b""):
    return subprocess.run(
        ["git", "--no-lazy-fetch", "--no-replace-objects", *args],
        input=data, check=True, capture_output=True,
    ).stdout


def check_name(name):
    if blocked_path(name) or has_secret(name):
        raise Rejected("a sensitive filename or ref was found")


def index_objects():
    # Inspect the actual staged snapshot, even for partial staging and git add -f.
    for record in git("ls-files", "--stage", "-z").split(b"\0"):
        if record:
            info, name = record.split(b"\t", 1)
            mode, oid, stage = info.split()
            if stage != b"0" or mode == b"160000":
                raise Rejected("unmerged index or unsupported submodule")
            check_name(name)
            yield oid


def push_objects(lines):
    tips = set()
    for line in lines:
        local_ref, oid, remote_ref, _ = line.split()
        if not re.fullmatch(rb"[0-9a-f]{40}(?:[0-9a-f]{24})?", oid):
            raise ValueError("invalid object ID")
        if oid.strip(b"0"):  # Ref deletions transfer no objects.
            check_name(local_ref)
            check_name(remote_ref)
            tips.add(oid)
    if not tips:
        return []
    # Include earlier commits, even if a later commit removes the secret.
    return git(
        "rev-list", "--objects", "--no-object-names", "--stdin",
        data=b"\n".join(tips) + b"\n",
    ).splitlines()


def check_tree(data, hash_size):
    # A tree entry is "<mode> <name>\0<raw object id>". Check every name,
    # including renames where the blob already had a harmless name.
    pos = 0
    while pos < len(data):
        start = data.index(b" ", pos) + 1
        end = data.index(b"\0", start)
        check_name(data[start:end])
        pos = end + 1 + hash_size
    if pos != len(data):
        raise ValueError("truncated tree")


def scan(objects):
    ids = list(dict.fromkeys(objects))
    if not ids:
        return
    request = b"\n".join(ids) + b"\n"
    # Keep the in-memory scan bounded and reject anything we cannot inspect.
    sizes = git("cat-file", "--batch-check=%(objectsize)", data=request).splitlines()
    if len(sizes) != len(ids) or sum(map(int, sizes)) > 64 * 1024 * 1024:
        raise Rejected("scan exceeds 64 MiB or object metadata is missing")
    stream = io.BytesIO(git("cat-file", "--batch", data=request))
    for expected in ids:
        oid, kind, size = stream.readline().split()
        content = stream.read(int(size))
        if oid != expected or stream.read(1) != b"\n":
            raise ValueError("invalid Git batch response")
        if kind == b"tree":
            check_tree(content, len(oid) // 2)
        elif kind not in {b"blob", b"commit", b"tag"}:
            raise ValueError("unknown Git object")
        elif has_secret(content):
            raise Rejected("possible credential in " + kind.decode() + " " + oid[:12].decode())


def main():
    try:
        if sys.argv[1:] == ["pre-commit"]:
            scan(index_objects())
        elif sys.argv[1:] == ["pre-push"]:
            scan(push_objects(sys.stdin.buffer))
        else:
            raise ValueError("unknown hook")
    except Rejected as error:
        print(f"Git blocked because {error}. Review locally before retrying.", file=sys.stderr)
        return 1
    except (OSError, ValueError, subprocess.CalledProcessError):
        print("Git blocked because the credential check could not finish.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
