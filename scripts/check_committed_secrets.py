"""No credential may be tracked by git — checked by name and by content.

This exists because two of them already were. `Backend/token.json` and
`Backend/credentials.json` — the non-expiring Google refresh token for the whole
of Drive, and the OAuth client secret beside it — were committed early and are
still reachable in history. `Backend/.gitignore` names both today, and
`deploy.yml` restores them from GitHub Secrets into `Backend/secrets/`, which is
bind-mounted rather than baked in. The hole that stayed open is the one a
.gitignore cannot close:

*   It stops exactly the two names it lists. `token.json.bak`,
    `gdrive-token.json`, `sa-key.json` are all new files as far as it is
    concerned.
*   It stops nothing at all against `git add -f`, which is how the useful
    version of that mistake actually happens — somebody is debugging the backup
    job, force-adds the key "just to compare on the server", and pushes.

`deploy.yml` already searches the built IMAGE for the same files (🔍 Verify no
secrets baked into the image). That check and this one do not overlap: the image
is what runs, and the repository is what the world can read. A key committed to
`dev` is burned the moment it is pushed, whether or not any image ever carries
it.

So this looks at what git is tracking RIGHT NOW, two ways:

1.  **By name** — the filenames a credential arrives under. Cheap, and it is
    what catches the rename.
2.  **By content** — the shapes the values themselves have. This is the one that
    catches a key pasted into a file with an innocent name, which is the case
    the name list can never grow fast enough to cover.

Every content pattern below matches a real credential's own prefix (`1//` for a
Google refresh token, `GOCSPX-` for a client secret, `NNNNNNNN:AA…` for a
Telegram bot token), never the bare word. The words `refresh_token` and
`client_secret` appear in `deploy.yml` and `Backend/.gitignore` as prose, and a
guard that cries about those would be turned off within a week.

Run it from the repository root:

    python scripts/check_committed_secrets.py

It needs git, and it reads only tracked files — an ignored `Backend/.env` on a
developer's machine is not a finding, it is the arrangement working.
"""

from __future__ import annotations

import re
import subprocess
import sys
from fnmatch import fnmatch
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# This file quotes every pattern it searches for, so it would report itself.
SELF = "scripts/check_committed_secrets.py"

# Filename globs matched against the whole tracked path, case-insensitively.
FORBIDDEN_NAMES: tuple[tuple[str, str], ...] = (
    ("**/token.json", "the Google Drive refresh token — deploy.yml restores it"),
    ("**/credentials.json", "the Google OAuth client secret — deploy.yml restores it"),
    (
        "**/service-account.json",
        "the Drive service account's private key — deploy.yml restores it («И-7a»)",
    ),
    ("**/*service-account*.json", "a Google service-account key"),
    ("**/*service_account*.json", "a Google service-account key"),
    ("**/*.pem", "a certificate or private key"),
    ("**/*.p12", "a PKCS#12 key bundle"),
    ("**/*.pfx", "a PKCS#12 key bundle"),
    ("**/id_rsa", "an SSH private key"),
    ("**/id_ed25519", "an SSH private key"),
    ("**/.env", "a live environment file — deploy.yml writes Backend/.env on the server"),
    ("**/*.env", "a live environment file"),
    ("**/.env.local", "a live environment file"),
    ("**/.env.prod", "a live environment file"),
    ("**/.env.prod.*", "a live environment file"),
)

# Tracked paths that match a glob above and are meant to be in the repository.
# Each one is here because somebody read it and found no value in it; adding a
# path to this list is a decision, not a formality.
ALLOWED_PATHS: dict[str, str] = {
    # Keys with no values beside them — that is the whole point of the file.
    "Backend/.env.example": "the template, values stripped",
    # Vite compiles VITE_* into the bundle, so anything in these two files is
    # already public by construction. Production is empty (same-origin);
    # development points at localhost.
    "Frontend/.env.development": "a localhost URL the bundle would carry anyway",
    "Frontend/.env.production": "empty — production is same-origin",
}

# Each pattern matches the SHAPE of a real secret, not a word that describes one.
CONTENT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "a private key block",
        re.compile(r"-{5}BEGIN (?:[A-Z ]+ )?PRIVATE KEY-{5}"),
    ),
    (
        "a Google service-account key",
        re.compile(r'"type"\s*:\s*"service_account"'),
    ),
    (
        "a Google OAuth refresh token",
        re.compile(r'"refresh_token"\s*:\s*"1//'),
    ),
    (
        "a Google OAuth client secret",
        re.compile(r'"client_secret"\s*:\s*"GOCSPX-'),
    ),
    (
        "a Telegram bot token",
        # The live one belongs to the factory's bot; two pollers on one token
        # steal each other's updates, so a leaked one is an outage as well as a
        # breach (invariant 12).
        re.compile(r"\b\d{8,10}:AA[A-Za-z0-9_-]{33}\b"),
    ),
)

# Deliberately NOT here: `postgresql://user:password@host`. It was written, run
# against HEAD, and reported three files, all of them right to be there —
# `admin:pass@db` in Backend/alembic.ini, `admin:secret@db` in a backup test,
# `staging:staging@staging-db` in docker-compose.staging.yml (minted per run
# since «M2-21b», F22). The production
# DATABASE_URL is a GitHub Secret and lands in Backend/.env on the server, which
# the name list above already refuses. A guard that reports three known-good
# files on the day it ships is a guard somebody deletes in a week.

# Reading a 1 MB lockfile is cheap; a binary is not text and cannot be grepped.
BINARY_SNIFF_BYTES = 8192


def tracked_files() -> list[str]:
    """Every path git is tracking, as forward-slash strings."""
    out = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=ROOT,
        capture_output=True,
        check=True,
    ).stdout
    return [name for name in out.decode("utf-8").split("\0") if name]


def name_findings(paths: list[str]) -> list[str]:
    found = []
    for path in paths:
        if path in ALLOWED_PATHS:
            continue
        lowered = path.lower()
        for pattern, what in FORBIDDEN_NAMES:
            # fnmatch's `*` crosses `/`, so `**/x` also matches a root-level `x`.
            if fnmatch(lowered, pattern) or fnmatch(lowered, pattern.removeprefix("**/")):
                found.append(f"  NAME:    {path} — {what}")
                break
    return found


def content_findings(paths: list[str]) -> list[str]:
    found = []
    for path in paths:
        if path == SELF:
            continue
        blob = ROOT / path
        try:
            raw = blob.read_bytes()
        except OSError:
            # A path in the index with nothing on disk: a half-finished
            # checkout, not a secret. CI checks out cleanly.
            continue
        if b"\0" in raw[:BINARY_SNIFF_BYTES]:
            continue
        text = raw.decode("utf-8", errors="replace")
        for what, pattern in CONTENT_PATTERNS:
            match = pattern.search(text)
            if match:
                line = text.count("\n", 0, match.start()) + 1
                found.append(f"  CONTENT: {path}:{line} — {what}")
                break
    return found


def main() -> int:
    if not (ROOT / ".git").exists():
        print("No .git here — run this from the repository root.")
        return 1

    paths = tracked_files()
    findings = name_findings(paths) + content_findings(paths)

    if not findings:
        print(f"OK: {len(paths)} tracked files, no credential by name or by content.")
        return 0

    print("A credential is tracked by git:")
    print()
    for line in findings:
        print(line)
    print()
    print("Do not just delete the file and commit. Anything that has been pushed is")
    print("already public to everyone who can read the repository, and it stays in")
    print("history after the delete. Rotate the credential first — the runbook for")
    print("the Google Drive pair is in docs/backups.md — then remove the file and")
    print("make sure .gitignore names it.")
    print()
    print("If this file genuinely carries no value, add its path to ALLOWED_PATHS in")
    print(f"{SELF} with one line saying what you checked.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
