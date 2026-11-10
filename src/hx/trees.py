"""Side trees (upstream ask UP-0046): a verify, judge or probe tree a driver opens beside the item's own. trk records one
tree per item, so hx records these itself, in state.json's `trees` (path -> {item, session, purpose, repo, branch,
opened}; `branch` is the branch `--at` named, whose merged PR counts as the tree's merge).
When the session that opened one leaves herdr, finish.py finishes it by the same rules as a recorded tree (clean,
pushed, merged; else kept and reported) and drops its record; the item's own trk record is never touched."""
import os
import re
import subprocess
import time
from pathlib import Path

from hx import finish
from hx.state import load, locked, save

PURPOSES = ("verify", "judge", "probe")
ROOT = "~/work/trees"


class TreeError(Exception):
    pass


def _free(base: str) -> str:
    path, n = base, 1
    while os.path.lexists(path):
        n += 1
        path = f"{base}-{n}"
    return path


def open_tree(trk, state_path: Path, item: str, purpose: str, session: str, repo: str, at: str | None = None,
              path: str | None = None, now: float | None = None) -> str:
    """Add a detached worktree of `repo` at `at` (default: the remote's default branch, fetched now), record it
    against `item` for `session`, and return its path."""
    if purpose not in PURPOSES:
        raise TreeError(f"--purpose must be one of {', '.join(PURPOSES)}")
    if not session:
        raise TreeError("no session to record it with: run it from a Claude session (TRK_SESSION) or pass --session")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", item):
        raise TreeError(f"{item!r} is not a trk item id")
    trk.show(item)                                   # a TrkError names an item trk does not have
    try:
        main = finish._worktrees(repo)[0]["path"]
        if at is None:
            finish._git("fetch", "--quiet", "origin", cwd=main)
            at = finish._default_branch(main, "origin")
            if at is None:
                raise TreeError("origin names no default branch: pass --at <ref>")
        dest = os.path.realpath(os.path.expanduser(path)) if path else _free(
            os.path.expanduser(f"{ROOT}/{Path(main).name}/{item}-{purpose}"))
        if os.path.lexists(dest):
            raise TreeError(f"{dest} already exists")
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        full = finish._ok("rev-parse", "--symbolic-full-name", at, cwd=main) or ""
        m = re.fullmatch(r"refs/(?:heads|remotes/[^/]+)/(.+)", full)
        branch = m.group(1) if m else None          # the PR branch it checks, so a squash merge still counts
        finish._git("worktree", "add", "--quiet", "--detach", dest, at, cwd=main)
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as e:
        raise TreeError(str(e)) from e
    dest = os.path.realpath(dest)
    with locked(state_path):
        state = load(state_path)
        state.trees[dest] = {"item": item, "session": session, "purpose": purpose, "repo": main, "branch": branch,
                             "opened": finish._iso(time.time() if now is None else now)}
        save(state, state_path)
    return dest
