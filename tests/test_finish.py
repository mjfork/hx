"""finish.py: a worktree is finished when the session that recorded it leaves herdr. Real git repos
(with a bare remote) and a throwaway trk store; HOME is a temp folder, so no archive lands in ~/work."""
import json
import os
import subprocess
import tarfile
from pathlib import Path

import pytest

from hx import finish
from hx.config import load_config
from hx.herdr import Pane, parse_panes
from hx.reconcile import reconcile
from hx.state import State, load
from hx.tracker import Trk, TrkError
from tests.conftest import FakeHerdr

NOW = 1_800_000_000.0
LATER = NOW + finish.DELAY_S


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    for k, v in {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                 "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_GLOBAL": "/dev/null"}.items():
        monkeypatch.setenv(k, v)
    return tmp_path / "home"


def git(*a, cwd):
    return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def wt(tmp_path, sh, trk_home):
    """A repo with a pushed main, a linked tree on branch feat (pushed), recorded by session s1."""
    remote, repo = tmp_path / "remote.git", tmp_path / "repo"
    git("init", "-q", "--bare", "-b", "main", str(remote), cwd=tmp_path)
    git("init", "-q", "-b", "main", str(repo), cwd=tmp_path)
    (repo / ".gitignore").write_text(".env\n.venv/\ntmp/\n")
    git("add", ".", cwd=repo)
    git("commit", "-q", "-m", "init", cwd=repo)
    git("remote", "add", "origin", str(remote), cwd=repo)
    git("push", "-q", "origin", "main", cwd=repo)
    tree = repo / ".wt" / "a"
    git("worktree", "add", "-q", str(tree), "-b", "feat", cwd=repo)
    git("push", "-q", "origin", "feat", cwd=tree)
    (tree / "tmp").mkdir()
    (tree / "tmp" / "notes.md").write_text("notes\n")
    (tree / ".env").write_text("SECRET=1\n")
    (tree / ".venv").mkdir()
    (tree / ".venv" / "big").write_text("x" * 1000)
    prog = sh("new", "program", "P", "--criterion", "c")["item"]["id"]
    sh("edit", prog, "--archive", str(tmp_path / "arch" / "<tree>-tmp.tgz"))
    sh("worktree", "set", prog, "--path", str(tree), "--session", "s1")
    sh("close", prog, "--resolution", "wont-do", "--outcome", "x")    # a closed item; reopen() for open work
    return {"repo": repo, "tree": tree, "item": prog, "archive": tmp_path / "arch" / "a-tmp.tgz",
            "trk": Trk(home=str(trk_home))}


def gone(wt, paths=None) -> State:
    s = State()
    s.finish["s1"] = {"paths": [str(p) for p in (paths or [wt["tree"]])], "since": NOW}
    return s


def never(repo, branch):
    return False


def test_a_clean_pushed_tree_is_archived_removed_and_cleared(wt, sh):
    s = gone(wt)
    lines, errors = finish.run(s, wt["trk"], [], "act", LATER, merged=never)
    assert errors == []
    assert not wt["tree"].exists()
    with tarfile.open(wt["archive"]) as t:
        names = t.getnames()
    assert "tmp/notes.md" in names and ".env" in names        # unique files are kept
    assert not any(n.startswith(".venv") for n in names)      # rebuildable ones are not
    assert "feat" in git("branch", "--list", "feat", cwd=wt["repo"])   # no merged PR: branch stays
    assert sh("show", wt["item"])["item"]["worktree"] is None
    assert lines[0].startswith(f"FINISHED  {wt['tree']}  {wt['item']}: archived 2 path(s)")
    assert "kept branch feat" in lines[0]
    assert s.finish == {}


def tip(wt, ref="feat"):
    return git("rev-parse", ref, cwd=wt["repo"]).strip()


def test_a_merged_pr_deletes_the_local_branch(wt):
    head = tip(wt)
    lines, _ = finish.run(gone(wt), wt["trk"], [], "act", LATER,
                          merged=lambda repo, b: head if b == "feat" else None)
    assert git("branch", "--list", "feat", cwd=wt["repo"]).strip() == ""
    assert "deleted branch feat (PR merged)" in lines[0]


def test_a_branch_with_commits_on_no_remote_is_never_deleted(wt):
    """Review C1: the tree moved to another branch; the recorded one has a local-only commit."""
    git("switch", "-q", "-c", "other", cwd=wt["tree"])
    git("push", "-q", "origin", "other", cwd=wt["tree"])
    sha = git("commit-tree", "HEAD^{tree}", "-p", "feat", "-m", "local only", cwd=wt["tree"]).strip()
    git("update-ref", "refs/heads/feat", sha, cwd=wt["repo"])
    lines, _ = finish.run(gone(wt), wt["trk"], [], "act", LATER, merged=lambda r, b: sha)
    assert tip(wt) == sha
    assert "kept branch feat" in lines[0]


def test_a_branch_whose_tip_is_not_the_merged_prs_is_kept(wt):
    """A reused branch name: the merged PR's head is some other commit."""
    lines, _ = finish.run(gone(wt), wt["trk"], [], "act", LATER, merged=lambda r, b: "0" * 40)
    assert tip(wt) and "kept branch feat" in lines[0]


def test_a_locked_tree_is_kept_and_never_archived(wt):
    """Review I1: a tree git will not remove is kept before anything is written."""
    git("worktree", "lock", str(wt["tree"]), cwd=wt["repo"])
    s = gone(wt)
    lines, _ = finish.run(s, wt["trk"], [], "act", LATER, merged=never)
    assert "it is locked" in lines[0] and not wt["archive"].exists() and s.finish == {}


def test_a_failed_remove_after_the_archive_is_final(wt, monkeypatch):
    """Review I1: one archive, one KEPT line, and no retry that archives again."""
    real = finish._git

    def no_remove(*a, cwd):
        if a[:2] == ("worktree", "remove"):
            raise RuntimeError("git worktree: refused")
        return real(*a, cwd=cwd)
    monkeypatch.setattr(finish, "_git", no_remove)
    s = gone(wt)
    lines, _ = finish.run(s, wt["trk"], [], "act", LATER, merged=never)
    assert s.finish == {} and wt["archive"].exists() and len(list(wt["archive"].parent.iterdir())) == 1
    assert lines[0].startswith(f"KEPT  {wt['tree']}") and "archived" in lines[0] and "refused" in lines[0]


def test_a_file_written_after_the_checks_stops_the_remove(wt, monkeypatch):
    """Review I2: the remove is git's own careful one, so new work in the tree is never deleted."""
    real = finish._archive

    def then_write(t, files, now):
        out = real(t, files, now)
        (wt["tree"] / "late.py").write_text("new work")
        return out
    monkeypatch.setattr(finish, "_archive", then_write)
    lines, _ = finish.run(gone(wt), wt["trk"], [], "act", LATER, merged=never)
    assert (wt["tree"] / "late.py").read_text() == "new work"
    assert lines[0].startswith("KEPT")


def test_a_failed_branch_delete_still_reports_the_finish(wt, monkeypatch):
    """Review I3: once the tree is gone the inbox says so, whatever fails after."""
    real = finish._git

    def no_delete(*a, cwd):
        if a[:1] == ("branch",):
            raise RuntimeError("git branch: refused")
        return real(*a, cwd=cwd)
    monkeypatch.setattr(finish, "_git", no_delete)
    lines, _ = finish.run(gone(wt), wt["trk"], [], "act", LATER, merged=lambda r, b: tip(wt))
    assert not wt["tree"].exists()
    assert lines[0].startswith("FINISHED") and "could not delete branch feat" in lines[0]


def test_a_pane_that_now_runs_another_session_keeps_the_tree(wt):
    """Review I4: /clear gives the pane a new session that may still work in the tree by path."""
    s = gone(wt)
    s.finish["s1"]["pane"] = "w1:p1"
    lines, _ = finish.run(s, wt["trk"], [Pane("w1:p1", "w1", "s-new", "idle", "/")], "act", LATER,
                          merged=never)
    assert wt["tree"].exists() and "its pane w1:p1 now runs session s-new" in lines[0]


def test_a_build_folder_below_the_top_is_archived(wt):
    """Review I5: only top-level build, dist and target folders count as rebuildable."""
    (wt["repo"] / ".gitignore").write_text(".env\n.venv/\ntmp/\nresults/build/\n")
    git("commit", "-qam", "ignore", cwd=wt["repo"])
    git("push", "-q", "origin", "main", cwd=wt["repo"])
    git("merge", "-q", "main", cwd=wt["tree"])
    git("push", "-q", "origin", "feat", cwd=wt["tree"])
    (wt["tree"] / "results" / "build").mkdir(parents=True)
    (wt["tree"] / "results" / "build" / "run1.csv").write_text("1\n")
    finish.run(gone(wt), wt["trk"], [], "act", LATER, merged=never)
    with tarfile.open(wt["archive"]) as t:
        assert "results/build/run1.csv" in t.getnames()


def test_one_tree_is_finished_per_pass(wt, sh):
    """Review I6: finishing never holds the pass for more than one tree."""
    b = wt["repo"] / ".wt" / "b"
    git("worktree", "add", "-q", str(b), "-b", "feat2", cwd=wt["repo"])
    git("push", "-q", "origin", "feat2", cwd=b)
    other = sh("new", "program", "P2", "--criterion", "c")["item"]["id"]
    sh("worktree", "set", other, "--path", str(b), "--session", "s2")
    sh("close", other, "--resolution", "wont-do", "--outcome", "x")
    s = gone(wt)
    s.finish["s2"] = {"paths": [str(b)], "since": NOW}
    finish.run(s, wt["trk"], [], "act", LATER, merged=never)
    assert [wt["tree"].exists(), b.exists()].count(False) == 1
    finish.run(s, wt["trk"], [], "act", LATER + 30, merged=never)
    assert not wt["tree"].exists() and not b.exists()


def test_a_bad_refusal_line_is_a_trk_error(tmp_path):
    fake = tmp_path / "trk"
    fake.write_text("#!/bin/sh\necho '{not json' >&2\nexit 1\n")
    fake.chmod(0o755)
    with pytest.raises(TrkError):
        Trk(bin=str(fake)).where("/x")


def test_commits_on_no_remote_keep_the_tree(wt):
    (wt["tree"] / "f").write_text("x")
    git("add", "f", cwd=wt["tree"])
    git("commit", "-q", "-m", "local", cwd=wt["tree"])
    lines, _ = finish.run(gone(wt), wt["trk"], [], "act", LATER, merged=never)
    assert wt["tree"].exists()
    assert "KEPT" in lines[0] and "1 commit(s) on no remote" in lines[0]


def test_uncommitted_changes_keep_the_tree(wt):
    (wt["tree"] / ".gitignore").write_text("changed\n")
    lines, _ = finish.run(gone(wt), wt["trk"], [], "act", LATER, merged=never)
    assert wt["tree"].exists() and "uncommitted changes" in lines[0]


def test_untracked_files_outside_tmp_keep_the_tree(wt):
    (wt["tree"] / "new.py").write_text("x")
    lines, _ = finish.run(gone(wt), wt["trk"], [], "act", LATER, merged=never)
    assert wt["tree"].exists() and "untracked files outside tmp/: new.py" in lines[0]


def test_a_live_pane_in_the_tree_keeps_it(wt):
    other = Pane("w1:p9", "w1", "s2", "idle", str(wt["tree"] / "sub"))
    lines, _ = finish.run(gone(wt), wt["trk"], [other], "act", LATER, merged=never)
    assert wt["tree"].exists() and "a live pane works in it" in lines[0]


def test_an_archive_over_the_limit_keeps_the_tree(wt, monkeypatch):
    monkeypatch.setattr(finish, "MAX_BYTES", 5)
    lines, _ = finish.run(gone(wt), wt["trk"], [], "act", LATER, merged=never)
    assert wt["tree"].exists() and "its archive would be" in lines[0]


def test_a_tree_another_session_recorded_is_left_alone_quietly(wt, sh):
    sh("worktree", "set", wt["item"], "--path", str(wt["tree"]), "--session", "s-other")
    lines, _ = finish.run(gone(wt), wt["trk"], [], "act", LATER, merged=never)
    assert wt["tree"].exists() and lines == []


def test_an_unrecorded_tree_the_session_worked_in_is_reported(wt, sh):
    sh("worktree", "clear", wt["item"])
    lines, _ = finish.run(gone(wt), wt["trk"], [], "act", LATER, merged=never)
    assert wt["tree"].exists()
    assert lines == [f"KEPT  {wt['tree']}  worktree of session s1: no trk item records it with this "
                     f"session; finish it by hand"]


def test_report_mode_changes_nothing(wt, sh):
    lines, _ = finish.run(gone(wt), wt["trk"], [], "report", LATER, merged=never)
    assert wt["tree"].exists() and not wt["archive"].exists()
    assert sh("show", wt["item"])["item"]["worktree"] is not None
    assert lines[0].startswith(f"WOULD FINISH  {wt['tree']}")


def test_off_mode_drops_the_candidates(wt):
    s = gone(wt)
    assert finish.run(s, wt["trk"], [], "off", LATER, merged=never) == ([], [])
    assert s.finish == {} and wt["tree"].exists()


def test_nothing_happens_before_the_delay(wt):
    s = gone(wt)
    assert finish.run(s, wt["trk"], [], "act", LATER - 1, merged=never) == ([], [])
    assert "s1" in s.finish and wt["tree"].exists()


def test_a_session_that_came_back_is_not_finished(wt):
    s = gone(wt)
    back = Pane("w1:p1", "w1", "s1", "idle", "/")
    finish.run(s, wt["trk"], [back], "act", LATER, merged=never)
    assert s.finish == {} and wt["tree"].exists()


def test_the_tree_is_found_from_the_main_checkout_too(wt):
    """Claude's pane may sit at the repo root while its tree is .wt/a: every linked tree is tried."""
    finish.run(gone(wt, [wt["repo"]]), wt["trk"], [], "act", LATER, merged=never)
    assert not wt["tree"].exists()


def test_an_existing_archive_is_never_overwritten(wt):
    wt["archive"].parent.mkdir(parents=True)
    wt["archive"].write_text("old")
    lines, _ = finish.run(gone(wt), wt["trk"], [], "act", LATER, merged=never)
    assert wt["archive"].read_text() == "old"
    assert "a-tmp-20270115T080500Z.tgz" in lines[0]


def test_the_default_archive_is_under_work_archive(home):
    assert finish.expand(None, "/x/work-ycfsf") == f"{home}/work/archive/work-ycfsf-tmp.tgz"


def test_a_trk_failure_keeps_the_candidate_for_the_next_pass(wt):
    class Down:
        def where(self, path):
            raise TrkError("trk where: timed out")
    s = gone(wt)
    lines, errors = finish.run(s, Down(), [], "act", LATER, merged=never)
    assert lines == [] and "timed out" in errors[0] and "s1" in s.finish
    lines, _ = finish.run(s, Down(), [], "act", NOW + finish.GIVE_UP_S + 1, merged=never)
    assert "failed for a day" in lines[0] and s.finish == {}


def test_a_session_that_left_herdr_becomes_a_candidate():
    s = State(seen={"s1": "w1:p1", "s2": "w1:p2"})
    finish.remember(s, [Pane("w1:p1", "w1", "s1", "idle", "/repo", fg_cwd="/repo/.wt/a"),
                        Pane("w1:p2", "w1", "s2", "idle", "/r2")])
    before = dict(s.seen)
    s.seen = {"s2": "w1:p2"}
    finish.queue(s, before, NOW)
    assert s.finish == {"s1": {"paths": ["/repo/.wt/a", "/repo"], "since": NOW, "pane": "w1:p1"}}
    assert set(s.places) == {"s2"}


def test_panes_carry_the_foreground_folder():
    reply = {"result": {"panes": [{"pane_id": "w1:p1", "workspace_id": "w1", "cwd": "/r",
                                   "foreground_cwd": "/r/.wt/a"}]}}
    assert parse_panes(reply)[0].fg_cwd == "/r/.wt/a"


def test_the_mode_comes_from_config(tmp_path):
    p = tmp_path / "c.toml"
    assert load_config(p).finish == "act"
    p.write_text('[worktrees]\nfinish = "report"\n')
    assert load_config(p).finish == "report"
    p.write_text('[worktrees]\nfinish = "sometimes"\n')
    with pytest.raises(ValueError, match="act, report or off"):
        load_config(p)


def test_a_pass_finishes_the_tree_of_a_session_that_closed(wt, trk_home, tmp_path, monkeypatch):
    monkeypatch.setattr(finish, "gh_merged", never)
    pane = Pane("w1:p1", "w1", "s1", "idle", str(wt["repo"]), fg_cwd=str(wt["tree"]))
    keep = Pane("w1:p2", "w1", "s2", "idle", "/")

    def run(panes, now):
        reconcile(wt["trk"], FakeHerdr(panes), tmp_path / "state.json", tmp_path / "inbox.log",
                  tmp_path / "q", {"michael": ["console"]}, now=now)
    run([pane, keep], NOW)
    run([keep], NOW + 1)                       # s1's pane closed
    assert wt["tree"].exists()                 # not before the delay
    run([keep], NOW + 1 + finish.DELAY_S)
    assert not wt["tree"].exists()
    assert "FINISHED" in (tmp_path / "inbox.log").read_text()
    assert json.loads((tmp_path / "state.json").read_text())["finish"] == {}


# UP-0051: only merged work is removed.

def ahead(wt, msg="work"):
    """A pushed commit on feat that main does not have."""
    (wt["tree"] / f"{msg}.txt").write_text(msg + "\n")
    git("add", f"{msg}.txt", cwd=wt["tree"])
    git("commit", "-q", "-m", msg, cwd=wt["tree"])
    git("push", "-q", "origin", "feat", cwd=wt["tree"])
    return tip(wt)


def test_a_clean_pushed_unmerged_tree_is_kept_and_reported(wt):
    ahead(wt)
    s = gone(wt)
    lines, errors = finish.run(s, wt["trk"], [], "act", LATER, merged=never)
    assert errors == [] and wt["tree"].exists() and not wt["archive"].exists()
    assert lines == [f"KEPT  {wt['tree']}  {wt['item']}: not merged: 1 commit(s) not on origin/main, and no "
                     f"merged PR at or after its head; finish it by hand"]


def test_report_mode_says_an_unmerged_tree_would_be_kept(wt):
    ahead(wt)
    lines, _ = finish.run(gone(wt), wt["trk"], [], "report", LATER, merged=never)
    assert lines[0].startswith(f"KEPT  {wt['tree']}") and "not merged" in lines[0]


def test_a_tree_merged_by_ancestry_is_removed(wt):
    ahead(wt)
    git("push", "-q", "origin", "feat:main", cwd=wt["tree"])       # the remote's main now has it
    lines, _ = finish.run(gone(wt), wt["trk"], [], "act", LATER, merged=never)
    assert not wt["tree"].exists() and lines[0].startswith("FINISHED")


def test_a_tree_merged_by_a_squashed_pr_is_removed(wt):
    head = ahead(wt)
    lines, _ = finish.run(gone(wt), wt["trk"], [], "act", LATER, merged=lambda r, b: head if b == "feat" else None)
    assert not wt["tree"].exists() and "deleted branch feat (PR merged)" in lines[0]


def test_a_merged_pr_from_before_the_trees_last_commit_keeps_it(wt):
    pr = ahead(wt, "first")
    ahead(wt, "second")
    lines, _ = finish.run(gone(wt), wt["trk"], [], "act", LATER, merged=lambda r, b: pr)
    assert wt["tree"].exists() and "not merged: 2 commit(s) not on origin/main" in lines[0]


def test_a_gh_that_cannot_answer_and_no_ancestry_keeps_the_tree(wt, monkeypatch):
    """The real gh_merged, with a gh that fails as it does with no login or no network."""
    ahead(wt)
    bin_ = wt["repo"].parent / "bin"
    bin_.mkdir()
    (bin_ / "gh").write_text("#!/bin/sh\necho 'error connecting to api.github.com' >&2\nexit 1\n")
    (bin_ / "gh").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_}:{os.environ['PATH']}")
    assert finish.gh_merged(str(wt["repo"]), "feat") is None
    lines, _ = finish.run(gone(wt), wt["trk"], [], "act", LATER)
    assert wt["tree"].exists() and "not merged" in lines[0]


def test_a_failed_fetch_keeps_the_tree(wt):
    git("remote", "set-url", "origin", str(wt["repo"].parent / "gone.git"), cwd=wt["repo"])
    lines, _ = finish.run(gone(wt), wt["trk"], [], "act", LATER, merged=lambda r, b: tip(wt))
    assert wt["tree"].exists()
    assert "not known to be merged: the fetch from origin failed" in lines[0]


def dead_pid() -> int:
    p = subprocess.Popen(["true"])
    p.wait()
    return p.pid


def test_a_lock_whose_pid_is_dead_is_cleared_and_the_merged_tree_removed(wt):
    pid = dead_pid()
    git("worktree", "lock", "--reason", f"claude agent a1 (pid {pid} start 1)", str(wt["tree"]), cwd=wt["repo"])
    report, _ = finish.run(gone(wt), wt["trk"], [], "report", LATER, merged=never)
    assert f"clear the lock of pid {pid} (not running)" in report[0]
    assert "locked" in git("worktree", "list", "--porcelain", cwd=wt["repo"])       # report changes nothing
    lines, _ = finish.run(gone(wt), wt["trk"], [], "act", LATER, merged=never)
    assert not wt["tree"].exists() and f"cleared the lock of pid {pid} (not running)" in lines[0]


def test_a_lock_whose_pid_is_running_keeps_the_tree(wt):
    git("worktree", "lock", "--reason", f"claude agent a1 (pid {os.getpid()} start 1)", str(wt["tree"]),
        cwd=wt["repo"])
    lines, _ = finish.run(gone(wt), wt["trk"], [], "act", LATER, merged=never)
    assert wt["tree"].exists() and f"it is locked by pid {os.getpid()}, which is running" in lines[0]


def test_a_lock_that_names_no_pid_keeps_the_tree(wt):
    git("worktree", "lock", "--reason", "on a removable disk", str(wt["tree"]), cwd=wt["repo"])
    lines, _ = finish.run(gone(wt), wt["trk"], [], "act", LATER, merged=never)
    assert wt["tree"].exists() and "it is locked (on a removable disk)" in lines[0]


def test_a_worker_finishes_its_own_merged_tree_from_inside_it(wt, sh, monkeypatch):
    """`hx finish --tree .` from the tree itself: whoever recorded it, with no live-pane rule and no cd."""
    monkeypatch.chdir(wt["tree"] / "tmp")
    sh("worktree", "set", wt["item"], "--path", str(wt["tree"]), "--session", "someone-else")
    done, line = finish.one(wt["trk"], ".", LATER, merged=never)
    assert done and not wt["tree"].exists() and line.startswith(f"FINISHED  {wt['tree']}  {wt['item']}: ")
    assert sh("show", wt["item"])["item"]["worktree"] is None


def test_finish_tree_keeps_an_unmerged_tree(wt):
    ahead(wt)
    done, line = finish.one(wt["trk"], str(wt["tree"]), LATER, merged=never)
    assert not done and wt["tree"].exists()
    assert line == f"KEPT  {wt['tree']}: not merged: 1 commit(s) not on origin/main, and no merged PR at or after its head"


def test_finish_tree_needs_no_trk_record(wt, sh):
    sh("worktree", "clear", wt["item"])
    done, line = finish.one(wt["trk"], str(wt["tree"]), LATER, merged=never)
    assert done and not wt["tree"].exists() and line.startswith(f"FINISHED  {wt['tree']}: ")


def test_finish_tree_refuses_the_main_checkout(wt):
    done, line = finish.one(wt["trk"], str(wt["repo"]), LATER, merged=never)
    assert not done and wt["repo"].exists() and "it is the main checkout" in line


def test_hx_finish_tree_prints_the_line_and_exits_1_when_kept(wt, monkeypatch, capsys):
    from hx.cli import main
    ahead(wt)
    monkeypatch.setattr(finish, "gh_merged", never)
    monkeypatch.setattr("hx.cli.Trk", lambda **k: wt["trk"])
    assert main(["finish", "--tree", str(wt["tree"])]) == 1
    assert capsys.readouterr().out.startswith(f"KEPT  {wt['tree']}: not merged")


def test_a_lock_taken_again_during_the_archive_keeps_the_tree(wt, monkeypatch):
    """The stale lock is checked again just before the unlock: a session that came back keeps its tree."""
    git("worktree", "lock", "--reason", f"claude agent a1 (pid {dead_pid()} start 1)", str(wt["tree"]), cwd=wt["repo"])
    real = finish._archive

    def relock(t, files, now):
        git("worktree", "unlock", str(wt["tree"]), cwd=wt["repo"])
        git("worktree", "lock", "--reason", f"claude agent a2 (pid {os.getpid()} start 2)", str(wt["tree"]),
            cwd=wt["repo"])
        return real(t, files, now)
    monkeypatch.setattr(finish, "_archive", relock)
    lines, _ = finish.run(gone(wt), wt["trk"], [], "act", LATER, merged=never)
    assert wt["tree"].exists() and "locked again since the checks" in lines[0]
    assert f"pid {os.getpid()}" in git("worktree", "list", "--porcelain", cwd=wt["repo"])


def test_a_merged_pr_after_the_trees_head_counts(wt):
    """The tree stopped at an earlier commit of the branch; the PR merged with more on top."""
    head = ahead(wt, "first")
    later = git("commit-tree", "HEAD^{tree}", "-p", head, "-m", "more", cwd=wt["tree"]).strip()
    git("push", "-q", "origin", f"{later}:refs/heads/feat", cwd=wt["tree"])
    git("fetch", "-q", "origin", cwd=wt["tree"])
    lines, _ = finish.run(gone(wt), wt["trk"], [], "act", LATER, merged=lambda r, b: later)
    assert not wt["tree"].exists() and lines[0].startswith("FINISHED")


def test_no_known_default_branch_and_no_pr_keeps_the_tree(wt):
    git("--git-dir", str(wt["repo"].parent / "remote.git"), "symbolic-ref", "HEAD", "refs/heads/none", cwd=wt["repo"])
    lines, _ = finish.run(gone(wt), wt["trk"], [], "act", LATER, merged=never)
    assert wt["tree"].exists() and "no default branch of origin to compare with" in lines[0]


# UP-0046: side trees (verify, judge, probe), recorded by `hx tree open` and finished when their session leaves.

from hx import trees  # noqa: E402


@pytest.fixture
def side(wt, tmp_path):
    """A verify tree for the item, opened by session s1 at origin's default branch."""
    state_path = tmp_path / "state.json"
    path = trees.open_tree(wt["trk"], state_path, wt["item"], "verify", "s1", str(wt["repo"]), now=NOW)
    return {"path": Path(path), "state_path": state_path}


def leave(state_path, before={"s1": "w1:p1"}):
    s = load(state_path)
    finish.queue(s, dict(before), LATER - finish.DELAY_S)
    return s


def test_a_side_tree_opens_detached_at_the_default_branch_and_is_recorded(wt, side, home):
    assert side["path"] == (home / "work/trees/repo" / f"{wt['item']}-verify").resolve()
    assert git("rev-parse", "HEAD", cwd=side["path"]) == git("rev-parse", "origin/main", cwd=wt["repo"])
    assert git("branch", "--show-current", cwd=side["path"]).strip() == ""
    rec = load(side["state_path"]).trees[str(side["path"])]
    assert rec == {"item": wt["item"], "session": "s1", "purpose": "verify", "repo": str(wt["repo"].resolve()),
                   "branch": "main", "opened": finish._iso(NOW)}


def test_a_second_side_tree_gets_its_own_folder(wt, side):
    again = trees.open_tree(wt["trk"], side["state_path"], wt["item"], "verify", "s1", str(wt["repo"]))
    assert again == f"{side['path']}-2" and len(load(side["state_path"]).trees) == 2


def test_a_side_tree_is_finished_when_its_session_leaves(wt, side, sh):
    s = leave(side["state_path"])
    lines, errors = finish.run(s, wt["trk"], [], "act", LATER, merged=never)
    line = next(x for x in lines if str(side["path"]) in x)
    assert errors == [] and not side["path"].exists() and line.startswith(f"FINISHED  {side['path']}  {wt['item']}")
    assert s.trees == {}
    assert sh("show", wt["item"])["item"]["worktree"]["path"] == str(wt["tree"].resolve())   # its own record stays


def test_report_mode_reports_a_side_tree(wt, side):
    s = leave(side["state_path"])
    lines, _ = finish.run(s, wt["trk"], [], "report", LATER, merged=never)
    assert side["path"].exists() and any(x.startswith(f"WOULD FINISH  {side['path']}") for x in lines)


def test_a_side_tree_with_uncommitted_work_is_kept(wt, side):
    (side["path"] / ".gitignore").write_text("changed\n")
    lines, _ = finish.run(leave(side["state_path"]), wt["trk"], [], "act", LATER, merged=never)
    assert side["path"].exists() and any(str(side["path"]) in x and "uncommitted changes" in x for x in lines)


def test_a_side_tree_with_unpushed_commits_is_kept(wt, side):
    (side["path"] / "probe.txt").write_text("x\n")
    git("add", "probe.txt", cwd=side["path"])
    git("commit", "-q", "-m", "probe", cwd=side["path"])
    lines, _ = finish.run(leave(side["state_path"]), wt["trk"], [], "act", LATER, merged=never)
    assert side["path"].exists() and any(str(side["path"]) in x and "on no remote" in x for x in lines)


def test_a_session_with_only_side_trees_is_a_candidate(wt, side):
    s = load(side["state_path"])
    assert s.places == {}
    finish.queue(s, {"s1": "w1:p1"}, NOW)
    assert s.finish["s1"]["paths"] == [str(side["path"])]


def test_another_sessions_side_tree_is_left_alone(wt, side):
    s = load(side["state_path"])
    s.trees[str(side["path"])]["session"] = "s9"
    finish.queue(s, {"s1": "w1:p1"}, NOW)
    s.finish["s1"] = {"paths": [str(side["path"])], "since": NOW}
    lines, _ = finish.run(s, wt["trk"], [], "act", LATER, merged=never)
    assert side["path"].exists() and not any(str(side["path"]) in x for x in lines)


def test_a_side_tree_removed_by_hand_drops_its_record(wt, side):
    git("worktree", "remove", str(side["path"]), cwd=wt["repo"])
    s = load(side["state_path"])
    finish.run(s, wt["trk"], [], "act", LATER, merged=never)
    assert s.trees == {}


def test_opening_a_side_tree_refuses_bad_input(wt, tmp_path):
    sp = tmp_path / "s.json"
    for kw, why in (({"purpose": "build"}, "--purpose must be one of"), ({"session": ""}, "no session"),
                    ({"item": "x y"}, "is not a trk item id")):
        args = {"item": wt["item"], "purpose": "verify", "session": "s1", **kw}
        with pytest.raises(trees.TreeError, match=why):
            trees.open_tree(wt["trk"], sp, args["item"], args["purpose"], args["session"], str(wt["repo"]))
    with pytest.raises(TrkError):
        trees.open_tree(wt["trk"], sp, "tr-nope0", "verify", "s1", str(wt["repo"]))
    assert not sp.exists()


def test_hx_tree_open_prints_the_path(wt, monkeypatch, capsys, tmp_path):
    from hx.cli import main
    monkeypatch.setenv("HX_STATE_DIR", str(tmp_path / "st"))
    monkeypatch.setattr("hx.cli.Trk", lambda **k: wt["trk"])
    assert main(["tree", "open", wt["item"], "--purpose", "judge", "--repo", str(wt["tree"]), "--at", "feat",
                 "--session", "s1"]) == 0
    path = capsys.readouterr().out.strip()
    assert path.endswith(f"{wt['item']}-judge") and Path(path).is_dir()


def test_a_side_tree_at_a_pr_branch_counts_a_squash_merge_of_it(wt, tmp_path):
    head = ahead(wt)                                   # feat has a commit main never gets: a squash merge
    sp = tmp_path / "state.json"
    path = Path(trees.open_tree(wt["trk"], sp, wt["item"], "verify", "s1", str(wt["repo"]), at="origin/feat"))
    assert load(sp).trees[str(path)]["branch"] == "feat"
    lines, _ = finish.run(leave(sp), wt["trk"], [], "act", LATER, merged=lambda r, b: head if b == "feat" else None)
    assert not path.exists() and any(x.startswith(f"FINISHED  {path}") for x in lines)
    assert "feat" in git("branch", "--list", "feat", cwd=wt["repo"])     # a side tree never deletes a branch


def reopen(wt, sh):
    """The tree's newest record becomes an open item's, made by the same session."""
    item = sh("new", "program", "Open", "--criterion", "c")["item"]["id"]
    sh("worktree", "set", item, "--path", str(wt["tree"]), "--session", "s1")
    wt["item"] = item


def test_the_tree_of_an_open_item_is_kept_once_its_recording_session_left(wt, sh):
    """UP-0014 (a): open work moves between sessions, so the recorder leaving does not end it."""
    reopen(wt, sh)
    s = gone(wt)
    lines, errors = finish.run(s, wt["trk"], [], "act", LATER, merged=lambda r, b: tip(wt))
    assert errors == [] and wt["tree"].exists() and not wt["archive"].exists()
    assert lines == [f"KEPT  {wt['tree']}  {wt['item']}: item still open; once the work is done, "
                     f"run hx finish --tree {wt['tree']}"]
    assert sh("show", wt["item"])["item"]["worktree"] is not None          # the trk record stays too
    assert s.finish == {}                                                   # reported once
    assert finish.run(s, wt["trk"], [], "act", LATER + 60, merged=lambda r, b: tip(wt)) == ([], [])


def test_the_tree_of_a_closed_item_is_still_finished(wt):
    """UP-0014 (b)."""
    lines, _ = finish.run(gone(wt), wt["trk"], [], "act", LATER, merged=never)
    assert lines[0].startswith(f"FINISHED  {wt['tree']}  {wt['item']}") and not wt["tree"].exists()


def test_a_locked_tree_of_a_closed_item_is_kept(wt):
    """UP-0014 (c): the lock is the keep signal the skill names, whatever the item's state."""
    git("worktree", "lock", "--reason", "kept for the audit", str(wt["tree"]), cwd=wt["repo"])
    lines, _ = finish.run(gone(wt), wt["trk"], [], "act", LATER, merged=never)
    assert lines == [f"KEPT  {wt['tree']}  {wt['item']}: it is locked (kept for the audit); finish it by hand"]
    assert wt["tree"].exists()


def test_report_mode_says_an_open_items_tree_would_be_kept(wt, sh):
    reopen(wt, sh)
    lines, _ = finish.run(gone(wt), wt["trk"], [], "report", LATER, merged=never)
    assert "item still open" in lines[0] and wt["tree"].exists()


def test_an_item_whose_state_trk_cannot_give_keeps_the_tree(wt, monkeypatch):
    """UP-0014: no status is never read as closed."""
    real = wt["trk"].where
    def where(path):
        w = real(path)
        w["items"][0].pop("status")
        return w
    monkeypatch.setattr(wt["trk"], "where", where)
    lines, _ = finish.run(gone(wt), wt["trk"], [], "act", LATER, merged=never)
    assert "item still open" in lines[0] and wt["tree"].exists()


def test_finish_tree_finishes_an_open_items_tree_on_request(wt, sh):
    """`hx finish --tree` is the caller saying the work is done: the open-item rule is the watcher's."""
    reopen(wt, sh)
    ok, line = finish.one(wt["trk"], str(wt["tree"]), LATER, merged=never)
    assert ok and line.startswith("FINISHED") and not wt["tree"].exists()


def test_an_older_open_item_keeps_the_tree_a_newer_closed_item_recorded(wt, sh):
    """Verifier: a root's tree later recorded on a child ticket that closed is still the open root's."""
    root = sh("new", "program", "Root", "--criterion", "c")["item"]["id"]
    sh("worktree", "set", root, "--path", str(wt["tree"]), "--session", "s0")
    child = sh("new", "program", "Child", "--criterion", "c")["item"]["id"]
    sh("worktree", "set", child, "--path", str(wt["tree"]), "--session", "s1")
    sh("close", child, "--resolution", "wont-do", "--outcome", "x")
    rows = wt["trk"].where(str(wt["tree"]))["items"]
    assert [r["id"] for r in rows][:2] == [child, root] and rows[1]["status"] != "closed"   # the order under test
    lines, _ = finish.run(gone(wt), wt["trk"], [], "act", LATER, merged=never)
    assert lines[0].startswith(f"KEPT  {wt['tree']}  {child}: item still open") and wt["tree"].exists()
