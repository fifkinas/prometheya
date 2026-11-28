#!/bin/bash
# sign_release.sh -- signs the station agent for release («ПГ-6a», plan P-175, D2-D3).
#
#     git add Backend/station_agent/agent.py
#     bash scripts/station-agent/sign_release.sh ~/.ssh/prometheya_agent_release
#     git commit            # agent.py and agent.py.sig in the same commit
#
# The key is the first argument or $PROMETHEYA_RELEASE_KEY. Its path is all this
# script ever prints of it.
#
# What is signed is the STAGED blob of agent.py, never the working file: a
# Windows checkout hands the working tree CRLF, and a signature over those bytes
# would fail on every PC, which receives the LF blob. .gitattributes pins
# agent.py, agent.py.sig and release_signers to LF for the same reason.
#
# Refused: unstaged edits to agent.py (the signature would be over something
# other than what the person just edited), and an AGENT_VERSION that is not
# above origin/main's while the bytes differ -- a PC takes only a newer version,
# so such a release would be ignored by all of them. The signature is verified
# against the tree's release_signers before it is staged.
set -euo pipefail

die() { printf 'STOPPED: %s\n' "$*" >&2; exit 1; }

KEY="${1:-${PROMETHEYA_RELEASE_KEY:-}}"
[ -n "$KEY" ] || die "name the release key: sign_release.sh <key file>, or PROMETHEYA_RELEASE_KEY=<key file>"
[ -f "$KEY" ] || die "no key file at $KEY"
command -v ssh-keygen > /dev/null || die "ssh-keygen is not on PATH (Git for Windows ships it in usr/bin)"

ROOT="$(git rev-parse --show-toplevel)"
AGENT=Backend/station_agent/agent.py
SIG=Backend/station_agent/agent.py.sig
SIGNERS="$ROOT/Backend/station_agent/release_signers"
IDENTITY=prometheya-agent-release
NAMESPACE=prometheya-agent

git -C "$ROOT" cat-file -e ":$AGENT" 2> /dev/null || die "$AGENT is not in the index"
git -C "$ROOT" diff --quiet -- "$AGENT" || die "$AGENT has unstaged changes -- git add it first: the staged blob is what is signed"
[ -f "$SIGNERS" ] || die "release_signers is missing from the tree"

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
git -C "$ROOT" show ":$AGENT" > "$WORK/agent.py"

version_of() { sed -n 's/^AGENT_VERSION = "\([0-9][0-9.]*\)"$/\1/p' "$1" | head -n 1; }
key4() { printf '%s' "$1" | awk -F. '{ printf "%06d%06d%06d%06d", $1, $2, $3, $4 }'; }

VERSION="$(version_of "$WORK/agent.py")"
printf '%s\n' "$VERSION" | grep -Eqx '[0-9]{1,6}(\.[0-9]{1,6}){0,3}' \
    || die "the staged agent.py has no AGENT_VERSION = \"<n.n>\" line"

git -C "$ROOT" rev-parse -q --verify origin/main > /dev/null || die "origin/main is unknown here -- git fetch origin first"
if git -C "$ROOT" cat-file -e "origin/main:$AGENT" 2> /dev/null; then
    git -C "$ROOT" show "origin/main:$AGENT" > "$WORK/main.py"
    MAIN_VERSION="$(version_of "$WORK/main.py")"
    if [ -n "$MAIN_VERSION" ] && ! cmp -s "$WORK/agent.py" "$WORK/main.py"; then
        if [[ ! "$(key4 "$VERSION")" > "$(key4 "$MAIN_VERSION")" ]]; then
            die "agent.py differs from origin/main but its AGENT_VERSION $VERSION is not above main's $MAIN_VERSION -- every PC would ignore it. Raise the version."
        fi
    fi
fi

# -Y sign writes <file>.sig beside the file and reads the key itself.
ssh-keygen -Y sign -q -f "$KEY" -n "$NAMESPACE" "$WORK/agent.py" > /dev/null \
    || die "ssh-keygen could not sign with $KEY"
ssh-keygen -Y verify -f "$SIGNERS" -I "$IDENTITY" -n "$NAMESPACE" -s "$WORK/agent.py.sig" \
    < "$WORK/agent.py" > /dev/null 2>&1 \
    || die "the signature does not verify against release_signers -- $KEY is not the release key"

cp "$WORK/agent.py.sig" "$ROOT/$SIG"
git -C "$ROOT" add -- "$SIG"
SHA="$(sha256sum "$WORK/agent.py" | cut -d' ' -f1)"
printf 'Signed agent %s\nsha256 %s\nStaged %s -- commit it together with agent.py.\n' "$VERSION" "$SHA" "$SIG"
