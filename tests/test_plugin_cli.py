"""The hx plugin through the real `claude plugin` CLI, in a Claude config of its own: what install.sh relies on.
Opt-in (HX_REAL_CLAUDE=1), since it needs Claude Code installed. It needs no login and spends nothing: a
session that is not logged in still runs its SessionStart and UserPromptSubmit hooks before it stops."""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).parent.parent
pytestmark = pytest.mark.skipif(os.environ.get("HX_REAL_CLAUDE") != "1" or not shutil.which("claude"),
                                reason="set HX_REAL_CLAUDE=1, with claude on PATH")


def sh(*args, cwd=None, env=None):
    done = subprocess.run(args, cwd=cwd, env=env, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout.strip()


@pytest.fixture
def clone(tmp_path):
    repo = tmp_path / "hx"
    sh("git", "clone", "-q", str(REPO), str(repo))
    env = {**os.environ, "CLAUDE_CONFIG_DIR": str(tmp_path / "config")}
    (tmp_path / "config").mkdir()
    return repo, env


def probe(repo, mark, log):
    """Commit a hold-notice.sh that says which copy of it ran, and which commit it is."""
    hook = repo / "claude/hooks/hold-notice.sh"
    lines = [x for x in hook.read_text().splitlines(keepends=True) if not x.endswith("# probe\n")]
    hook.write_text("".join(lines[:1] + [f'echo "{mark} $0" >> {log}  # probe\n'] + lines[1:]))
    sh("git", "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qam", mark, cwd=repo)
    return sh("git", "rev-parse", "HEAD", cwd=repo)


def copy_commit(env):
    reg = json.loads((Path(env["CLAUDE_CONFIG_DIR"]) / "plugins/installed_plugins.json").read_text())
    return reg["plugins"]["hx@hx"][0]


def test_a_reinstall_brings_the_copy_and_the_sessions_to_the_new_commit(clone, tmp_path):
    repo, env = clone
    log = tmp_path / "ran.log"
    first = probe(repo, "first", log)
    sh("claude", "plugin", "marketplace", "add", str(repo), env=env)
    sh("claude", "plugin", "install", "hx@hx", env=env)
    assert copy_commit(env)["gitCommitSha"] == first

    second = probe(repo, "second", log)
    sh("claude", "plugin", "update", "hx@hx", env=env)         # keeps a copy whose version did not change
    assert copy_commit(env)["gitCommitSha"] == first
    sh("claude", "plugin", "uninstall", "hx@hx", env=env)      # what install.sh does when the commits differ
    sh("claude", "plugin", "install", "hx@hx", env=env)
    row = copy_commit(env)
    assert row["gitCommitSha"] == second
    assert "second" in (Path(row["installPath"]) / "hooks/hold-notice.sh").read_text()

    subprocess.run(["claude", "-p", "hi", "--max-turns", "1"], cwd=tmp_path, env=env, capture_output=True,
                   timeout=120)
    ran = log.read_text().splitlines()
    assert ran and all(line.startswith("second ") for line in ran), ran   # whichever copy runs, it is this commit
