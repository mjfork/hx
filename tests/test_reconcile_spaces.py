import json

from hx.herdr import Pane
from hx.reconcile import reconcile
from hx.spaces import Release
from hx.tracker import Trk
from tests.conftest import FakeHerdr

W = Pane("w1:p2", "w1", "s-worker", "idle", "/", "w1:t1")


def go(trk_home, tmp_path, herdr, **kw):
    return reconcile(Trk(home=str(trk_home)), herdr, tmp_path / "state.json", tmp_path / "inbox.log",
                     tmp_path / "q", {"michael": ["console"]}, **kw)


def test_adopts_reports_and_maps(trk_home, tree, tmp_path):
    h = FakeHerdr([W])
    go(trk_home, tmp_path, h)
    st = json.loads((tmp_path / "state.json").read_text())
    assert st["bindings"][tree["program"]]["workspace"] == "w1"
    assert ("report_space", "w1", f"{tree['program']} · program · 1w") in h.calls
    row = json.loads((tmp_path / "sessions.jsonl").read_text().splitlines()[0])
    assert row["session"] == "s-worker" and row["item"] == tree["ticket"] and row["role"] == "worker"


def test_second_pass_is_quiet(trk_home, tree, tmp_path):
    go(trk_home, tmp_path, FakeHerdr([W]))
    h = FakeHerdr([W])
    go(trk_home, tmp_path, h)
    assert h.calls == [] and len((tmp_path / "sessions.jsonl").read_text().splitlines()) == 1


def test_session_leaving_herdr_has_its_claim_released(trk_home, sh, tree, tmp_path):
    go(trk_home, tmp_path, FakeHerdr([W]))
    other = Pane("w2:p1", "w2", None, "unknown", "/")
    acts = go(trk_home, tmp_path, FakeHerdr([other]))
    assert [a.session for a in acts if isinstance(a, Release)] == ["s-worker"]
    assert sh("claims")["claims"] == []


def test_dry_run_changes_nothing(trk_home, tree, tmp_path):
    go(trk_home, tmp_path, FakeHerdr([W]))
    before = (tmp_path / "state.json").read_text()
    h = FakeHerdr([Pane("w2:p1", "w2", None, "unknown", "/")])
    acts = go(trk_home, tmp_path, h, dry_run=True)
    assert any(isinstance(a, Release) for a in acts) and h.calls == []
    assert (tmp_path / "state.json").read_text() == before


def test_map_rows_carry_routing_fields_as_null(trk_home, tree, tmp_path):
    go(trk_home, tmp_path, FakeHerdr([W]))
    row = json.loads((tmp_path / "sessions.jsonl").read_text().splitlines()[0])
    assert {k: row[k] for k in ("parent", "effort", "reason")} == \
        {"parent": None, "effort": None, "reason": None}


# UP-0044: starting the verify session.

class ShowRepos:
    def __init__(self, repos):
        self.repos = repos

    def show(self, item):
        return {"item": {"id": item, "repos": self.repos}}


def verify_effect():
    from hx.spaces import Launch
    return Launch("verify:tr-s:o:1", "tr-s", "w1", "verify", "claude '/hx-verify tr-s'",
                  {"HX_ROLE": "verify", "HX_ROOT": "tr-s"})


def test_a_verify_session_opens_in_a_new_tab_of_the_roots_space(tmp_path, monkeypatch):
    from hx import reconcile as r
    from hx.state import State
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    monkeypatch.setattr(r, "guard", lambda label, check_only: None)
    h, st = FakeHerdr([]), State()
    r._act_space(verify_effect(), h, ShowRepos([str(repo)]), tmp_path / "inbox.log", tmp_path / "s.jsonl", st, 0.0)
    assert h.calls == [("create_tab", "w1", "verify", str(repo), {"HX_ROLE": "verify", "HX_ROOT": "tr-s"}),
                       ("run", "w1:p9", "claude '/hx-verify tr-s'")]
    assert "VERIFY  tr-s  merged and released" in (tmp_path / "inbox.log").read_text()
    assert "verify:tr-s:o:1" in st.done


def test_a_held_machine_starts_no_verify_session_yet_and_asks_again_a_minute_later(tmp_path, monkeypatch):
    """Quietly: no error line each pass while the machine is held, and the guard runs once a minute."""
    from hx import reconcile as r
    from hx.state import State
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    asked = []
    monkeypatch.setattr(r, "guard", lambda label, check_only: asked.append(label) or "machine-wide hold (swap)")
    monkeypatch.setattr(r, "_held_until", {})
    h, st = FakeHerdr([]), State()
    for t in (0.0, 30.0, 61.0):
        r._act_space(verify_effect(), h, ShowRepos([str(repo)]), tmp_path / "inbox.log", tmp_path / "s.jsonl", st, t)
    assert h.calls == [] and st.done == {} and asked == ["tr-s", "tr-s"]     # not done: a later pass starts it


def test_a_failed_run_closes_the_tab_so_the_retry_makes_the_only_one(tmp_path, monkeypatch):
    import pytest
    from hx import reconcile as r
    from hx.herdr import HerdrError
    from hx.state import State
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    monkeypatch.setattr(r, "guard", lambda label, check_only: None)
    h = FakeHerdr([])
    h.run = lambda pane, cmd: (_ for _ in ()).throw(HerdrError("pane gone"))
    st = State()
    with pytest.raises(HerdrError):
        r._act_space(verify_effect(), h, ShowRepos([str(repo)]), tmp_path / "inbox.log", tmp_path / "s.jsonl", st, 0.0)
    assert ("close_tab", "w1:t9") in h.calls and st.done == {}


def test_a_rebuild_session_opens_in_a_rebuild_tab(tmp_path, monkeypatch):
    from hx import reconcile as r
    from hx.spaces import Launch
    from hx.state import State
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    monkeypatch.setattr(r, "guard", lambda label, check_only: None)
    h, st = FakeHerdr([]), State()
    e = Launch("rebuild:tr-s:o:1", "tr-s", "w1", "rebuild", "claude '/hx-work tr-s'",
               {"HX_ROLE": "solo", "HX_ROOT": "tr-s", "HX_REBUILD": "1"})
    r._act_space(e, h, ShowRepos([str(repo)]), tmp_path / "inbox.log", tmp_path / "s.jsonl", st, 0.0)
    assert h.calls[0] == ("create_tab", "w1", "rebuild", str(repo), e.env)
    assert "REBUILD  tr-s  failed its verification: a fresh solo session fixes it" in (tmp_path / "inbox.log").read_text()
