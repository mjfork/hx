from hx.config import Config, MODEL, _default_commands
from hx.herdr import Pane, Workspace
from hx.spaces import CLAIM_WAIT_S, Close, Launch, MapRow, Note, Release, Report, Snapshot, decide, iso
from hx.state import State

CFG = Config({"michael": ["console"]}, {"orchestrator": MODEL, "worker": MODEL, "solo": MODEL, "verify": MODEL},
             _default_commands(), 600)
T = 1_000_000.0


def item(id, root=None, status="open", stage="built", kind="work-item", depth=1, jira=None, crit=("pass", "fail")):
    return {"id": id, "root": root, "status": status, "stage": stage, "kind": kind, "depth": depth,
            "jira_url": jira, "criteria": [{"status": s, "retired": False} for s in crit]}


def claim(it, session, actor="worker"):
    return {"item": it, "session": session, "actor": actor}


def snap(claims=(), items=(), asks=(), panes=(), workspaces=None, now=T):
    panes = list(panes)
    ws = workspaces if workspaces is not None else [Workspace(w, "") for w in sorted({p.workspace_id for p in panes})]
    return Snapshot(list(claims), {i["id"]: i for i in items}, list(asks), panes, ws, now)


ROOT = item("tr-r", depth=0, stage=None, kind="program", crit=())
TICK = item("tr-t", root="tr-r", jira="https://x.atlassian.net/browse/PROJ-9")
P_ORCH = Pane("w1:p1", "w1", "s-orch", "idle", "/", "w1:t1")
P_WORK = Pane("w1:p2", "w1", "s-work", "working", "/", "w1:t1")


def test_claim_from_a_pane_adopts_its_workspace():
    p = decide(snap([claim("tr-t", "s-work")], [ROOT, TICK], panes=[P_WORK]), State(), CFG)
    assert p.bindings["tr-r"]["workspace"] == "w1" and p.bindings["tr-r"]["origin"] == "adopted"


def test_claim_from_outside_herdr_opens_nothing():
    p = decide(snap([claim("tr-t", "s-sub")], [ROOT, TICK], panes=[P_ORCH]), State(), CFG)
    assert p.bindings == {} and not [e for e in p.effects if not isinstance(e, Report)]


def test_adopted_orchestrator_is_the_root_claimant():
    s = snap([claim("tr-r", "s-orch", "orchestrator"), claim("tr-t", "s-work")], [ROOT, TICK],
             panes=[P_ORCH, P_WORK])
    assert decide(s, State(), CFG).bindings["tr-r"]["orchestrator"] == "s-orch"


def test_adopted_space_is_never_closed_and_drops_with_its_root():
    st = State(bindings={"tr-r": {"workspace": "w1", "origin": "adopted", "orchestrator": None, "role": None,
                                  "pane": None, "tab": None, "opened_at": "x", "idle_since": None}})
    closed = dict(ROOT, status="closed")
    p = decide(snap([], [closed], panes=[P_ORCH], now=T + 10_000), st, CFG)
    assert "tr-r" not in p.bindings and not any(isinstance(e, Close) for e in p.effects)


def hx_binding(**kw):
    b = {"workspace": "w1", "origin": "hx", "orchestrator": "s-orch", "role": "orchestrator",
         "pane": "w1:p1", "tab": "w1:t1", "opened_at": "o", "idle_since": None}
    return {**b, **kw}


def test_hx_space_closes_after_delay_when_root_closed_and_all_quiet():
    closed = dict(ROOT, status="closed")
    st = State(bindings={"tr-r": hx_binding()})
    ws = [Workspace("w1", "tr-r Thing")]
    p1 = decide(snap([], [closed], panes=[P_ORCH], workspaces=ws), st, CFG)
    assert p1.bindings["tr-r"]["idle_since"] == T and not any(isinstance(e, Close) for e in p1.effects)
    st.bindings = p1.bindings
    p2 = decide(snap([], [closed], panes=[P_ORCH], workspaces=ws, now=T + 600), st, CFG)
    assert Close("close:tr-r:o", "tr-r", "w1") in p2.effects and "tr-r" not in p2.bindings


def test_busy_pane_holds_the_close():
    closed = dict(ROOT, status="closed")
    st = State(bindings={"tr-r": hx_binding(idle_since=T - 5000)})
    p = decide(snap([], [closed], panes=[P_ORCH, P_WORK]), st, CFG)
    assert p.bindings["tr-r"]["idle_since"] is None and not any(isinstance(e, Close) for e in p.effects)


def test_open_root_never_closes():
    st = State(bindings={"tr-r": hx_binding(idle_since=T - 5000)})
    p = decide(snap([], [ROOT], panes=[P_ORCH]), st, CFG)
    assert not any(isinstance(e, Close) for e in p.effects)


def test_hx_space_closed_by_hand_notes_once_and_does_not_reopen():
    st = State(bindings={"tr-r": hx_binding()})
    other = Pane("w9:p1", "w9", None, "unknown", "/")
    st.bindings = decide(snap([], [ROOT], panes=[other]), st, CFG).bindings   # missing, not yet gone
    p = decide(snap([], [ROOT], panes=[other], now=T + 60), st, CFG)
    notes = [e for e in p.effects if isinstance(e, Note)]
    assert p.bindings == {} and len(notes) == 1 and "hx start tr-r" in notes[0].text
    st.done[notes[0].key] = "t"
    st.bindings = {"tr-r": hx_binding(missing_since=T)}
    assert not [e for e in decide(snap([], [ROOT], panes=[other], now=T + 60), st, CFG).effects
                if isinstance(e, Note)]


def test_no_workspaces_reported_drops_nothing():
    st = State(bindings={"tr-r": hx_binding()})
    p = decide(snap([], [ROOT], panes=[], workspaces=[]), st, CFG)
    assert "tr-r" in p.bindings


def test_hx_binding_learns_orchestrator_from_tab_one():
    st = State(bindings={"tr-r": hx_binding(orchestrator=None)})
    assert decide(snap([], [ROOT], panes=[P_ORCH]), st, CFG).bindings["tr-r"]["orchestrator"] == "s-orch"


def test_sidebar_tokens():
    asks = [{"id": "tr-a", "root": "tr-r"}]
    p = decide(snap([claim("tr-t", "s-work")], [ROOT, TICK], asks, panes=[P_WORK]), State(), CFG)
    reps = {(e.kind, e.target): e.value for e in p.effects if isinstance(e, Report)}
    assert reps[("ws", "w1")] == "tr-r · program · 1w · ⚑1"
    assert reps[("pane", "w1:p2")] == "tr-t ac 1/2"


def test_two_roots_in_one_workspace_share_one_token():
    r2, t2 = item("tr-r2", depth=0, stage=None, kind="project", crit=()), item("tr-t2", root="tr-r2")
    p2 = Pane("w1:p3", "w1", "s-two", "idle", "/")
    p = decide(snap([claim("tr-t", "s-work"), claim("tr-t2", "s-two")], [ROOT, TICK, r2, t2],
                    panes=[P_WORK, p2]), State(), CFG)
    ws = [e.value for e in p.effects if isinstance(e, Report) and e.kind == "ws"]
    assert ws == ["tr-r · program · 1w  tr-r2 · project · 1w"]


def test_unchanged_token_is_not_re_reported_until_refresh():
    s = snap([claim("tr-t", "s-work")], [ROOT, TICK], panes=[P_WORK])
    st = State(reported={"ws:w1": ["tr-r · program · 1w", T - 10], "pane:w1:p2": ["tr-t ac 1/2", T - 10]})
    assert not [e for e in decide(s, st, CFG).effects if isinstance(e, Report)]
    st.reported["ws:w1"][1] = T - 600
    assert [e.target for e in decide(s, st, CFG).effects if isinstance(e, Report)] == ["w1"]


def test_stale_token_cleared_if_alive_else_forgotten():
    st = State(reported={"ws:w1": ["old", T], "pane:w1:p9": ["old", T]})
    p = decide(snap([], [], panes=[P_ORCH]), st, CFG)
    assert Report("report:ws:w1", "ws", "w1", None) in p.effects
    assert "pane:w1:p9" in p.forget


def test_session_gone_from_every_pane_releases_its_claims():
    st = State(seen={"s-work": "w1:p2"})
    p = decide(snap([claim("tr-t", "s-work")], [ROOT, TICK], panes=[P_ORCH]), st, CFG)
    assert [e.session for e in p.effects if isinstance(e, Release)] == ["s-work"]


def test_clear_into_new_uuid_releases_only_the_old_one():
    st = State(seen={"s-old": "w1:p2"})
    now = Pane("w1:p2", "w1", "s-new", "idle", "/")
    p = decide(snap([claim("tr-t", "s-old")], [ROOT, TICK], panes=[now]), st, CFG)
    assert [e.session for e in p.effects if isinstance(e, Release)] == ["s-old"]
    assert p.seen == {"s-new": "w1:p2"}


def test_pane_move_releases_nothing():
    st = State(seen={"s-work": "w1:p2"})
    moved = Pane("w7:p1", "w7", "s-work", "working", "/")
    p = decide(snap([claim("tr-t", "s-work")], [ROOT, TICK], panes=[moved]), st, CFG)
    assert not [e for e in p.effects if isinstance(e, Release)]


def test_no_panes_releases_nothing():
    st = State(seen={"s-work": "w1:p2"})
    p = decide(snap([claim("tr-t", "s-work")], [ROOT, TICK], panes=[], workspaces=[]), st, CFG)
    assert not [e for e in p.effects if isinstance(e, Release)] and p.seen == st.seen


def test_session_without_claims_is_not_released():
    st = State(seen={"s-x": "w1:p5"})
    assert not [e for e in decide(snap([], [], panes=[P_ORCH]), st, CFG).effects if isinstance(e, Release)]


def test_map_rows_for_hx_orchestrator_and_adopted_worker():
    st = State(bindings={"tr-r": hx_binding()})
    p = decide(snap([claim("tr-r", "s-orch", "orchestrator"), claim("tr-t", "s-work")], [ROOT, TICK],
                    panes=[P_ORCH, P_WORK]), st, CFG)
    rows = {e.session: e.row for e in p.effects if isinstance(e, MapRow)}
    assert rows["s-orch"] | {"at": None} == {"at": None, "session": "s-orch", "root": "tr-r", "item": "tr-r",
                                            "role": "orchestrator", "ticket": None, "model": MODEL, "pane": "w1:p1",
                                            "parent": None, "effort": None, "reason": None}
    assert rows["s-work"]["role"] == "worker" and rows["s-work"]["ticket"] == "PROJ-9"
    assert rows["s-work"]["model"] is None


def test_map_row_only_when_item_or_role_changes():
    st = State(bindings={"tr-r": hx_binding()}, sessions={"s-orch": ["tr-r", "orchestrator"]})
    p = decide(snap([], [ROOT], panes=[P_ORCH]), st, CFG)
    assert not [e for e in p.effects if isinstance(e, MapRow)]


def test_session_with_two_claims_maps_to_the_deepest():
    deep = item("tr-d", root="tr-r", depth=2)
    p = decide(snap([claim("tr-t", "s-work"), claim("tr-d", "s-work")], [ROOT, TICK, deep], panes=[P_WORK]),
               State(), CFG)
    assert [e.item for e in p.effects if isinstance(e, MapRow)] == ["tr-d"]


LAUNCH = {"model": "claude-opus-5-5", "effort": "high", "reason": "kickoff framing", "parent": "s-boss"}


def test_map_row_carries_launch_values_for_the_hx_session():
    st = State(bindings={"tr-r": hx_binding(role="solo", launch=LAUNCH)})
    p = decide(snap([claim("tr-r", "s-orch")], [ROOT], panes=[P_ORCH]), st, CFG)
    row = next(e.row for e in p.effects if isinstance(e, MapRow) and e.session == "s-orch")
    assert {k: row[k] for k in ("model", "effort", "reason", "parent")} == LAUNCH and row["role"] == "solo"


def test_map_row_without_launch_keeps_nulls():
    st = State(bindings={"tr-r": hx_binding(role="solo")})
    p = decide(snap([claim("tr-r", "s-orch")], [ROOT], panes=[P_ORCH]), st, CFG)
    row = next(e.row for e in p.effects if isinstance(e, MapRow) and e.session == "s-orch")
    assert (row["parent"], row["effort"], row["reason"]) == (None, None, None) and row["model"] == MODEL


def test_adopted_worker_in_an_hx_space_gets_nulls():
    st = State(bindings={"tr-r": hx_binding(role="solo", launch=LAUNCH)})
    p = decide(snap([claim("tr-r", "s-orch"), claim("tr-t", "s-work")], [ROOT, TICK],
                    panes=[P_ORCH, P_WORK]), st, CFG)
    row = next(e.row for e in p.effects if isinstance(e, MapRow) and e.session == "s-work")
    assert (row["parent"], row["effort"], row["reason"], row["model"]) == (None, None, None, None)


def test_launch_values_stay_with_the_launched_session():
    st = State(bindings={"tr-r": hx_binding(role="solo", launch=LAUNCH, orchestrator=None)})
    p1 = decide(snap([claim("tr-r", "s-orch")], [ROOT], panes=[P_ORCH]), st, CFG)
    assert p1.bindings["tr-r"]["launched"] == "s-orch"
    st.bindings, st.sessions = p1.bindings, {"s-orch": ["tr-r", "solo"]}
    other = Pane("w1:p1", "w1", "s-other", "idle", "/", "w1:t1")
    p2 = decide(snap([claim("tr-r", "s-other")], [ROOT], panes=[other]), st, CFG)
    row = next(e.row for e in p2.effects if isinstance(e, MapRow) and e.session == "s-other")
    assert (row["parent"], row["effort"], row["reason"]) == (None, None, None) and row["model"] == MODEL


# UP-0044: an agent never verifies its own work. A solo root merged and released gets a fresh verify session.

SOLO = item("tr-s", depth=0, stage="merged")
P_SOLO = Pane("w1:p1", "w1", "s-solo", "idle", "/", "w1:t1")


def rounds(claims=(), it=SOLO, role="solo", done=(), claimed_at=T - 10, panes=(P_SOLO,), now=T):
    """One pass. Each done round was started at T - 100; a session last claimed the root at `claimed_at`."""
    b = hx_binding(role=role, orchestrator="s-solo", **({"claimed_at": claimed_at} if claimed_at else {}))
    st = State(bindings={"tr-s": b}, done={k: iso(T - 100) for k in done})
    plan = decide(snap(claims, [it], panes=list(panes), workspaces=[Workspace("w1", "tr-s Thing")], now=now), st, CFG)
    return [e for e in plan.effects if isinstance(e, (Launch, Note))]


def verifies(**kw):
    return [e for e in rounds(**kw) if isinstance(e, Launch) and e.tab == "verify"]


def test_a_merged_solo_root_with_no_claim_gets_a_fresh_verify_session():
    [v] = verifies()
    assert (v.key, v.root, v.workspace, v.tab) == ("verify:tr-s:o:1", "tr-s", "w1", "verify")
    assert v.env == {"HX_ROLE": "verify", "HX_ROOT": "tr-s"}
    assert "-w tr-s-verify1" in v.command and v.command.endswith(" tr-s'") and "hx-verify" in v.command


def test_no_verify_session_while_the_root_is_claimed():
    assert verifies(claims=[claim("tr-s", "s-solo")]) == []


def test_no_verify_session_before_merged_or_after_close():
    assert verifies(it=dict(SOLO, stage="built")) == []
    assert verifies(it=dict(SOLO, stage="verified", status="closed")) == []


def test_only_a_solo_space_gets_a_verify_session():
    assert verifies(role="orchestrator") == []


def test_the_verify_session_starts_once():
    assert verifies(done=["verify:tr-s:o:1"]) == []


def test_a_root_the_verify_session_sent_back_gets_a_fresh_solo_session():
    [r] = rounds(it=dict(SOLO, stage="built"), done=["verify:tr-s:o:1"])
    assert (r.key, r.tab) == ("rebuild:tr-s:o:1", "rebuild")
    assert r.env == {"HX_ROLE": "solo", "HX_ROOT": "tr-s", "HX_REBUILD": "1"}
    assert "-w tr-s-fix1" in r.command and "hx-work" in r.command


def test_no_rebuild_while_someone_claims_it_or_before_any_verify():
    assert rounds(claims=[claim("tr-s", "s-v")], it=dict(SOLO, stage="built"), done=["verify:tr-s:o:1"]) == []
    assert rounds(it=dict(SOLO, stage="built")) == []                  # never verified: the solo is still on it


def test_merged_again_after_a_rebuild_gets_a_second_fresh_verify():
    [v] = verifies(done=["verify:tr-s:o:1", "rebuild:tr-s:o:1"])
    assert v.key == "verify:tr-s:o:2" and "-w tr-s-verify2" in v.command


def test_two_failed_verifications_stop_and_report_once():
    sent_back = dict(SOLO, stage="built")
    done = ["verify:tr-s:o:1", "rebuild:tr-s:o:1", "verify:tr-s:o:2"]
    [n] = rounds(it=sent_back, done=done)
    assert isinstance(n, Note) and n.key == "stuck:tr-s:o"
    assert n.text == "STUCK  tr-s  failed 2 fresh verifications; it waits at built for a person: trk show tr-s"
    assert rounds(it=sent_back, done=done + ["stuck:tr-s:o"]) == []


def test_a_root_merged_before_any_session_claimed_it_waits_for_one():
    """`hx start` on a root already at merged: the solo has not claimed it yet, so no verifier races it."""
    assert verifies(claimed_at=None) == []


def test_a_claim_records_when_and_releasing_then_starts_the_round():
    st = State(bindings={"tr-s": hx_binding(role="solo", orchestrator="s-solo")})
    ws = [Workspace("w1", "tr-s Thing")]
    p1 = decide(snap([claim("tr-s", "s-solo")], [SOLO], panes=[P_SOLO], workspaces=ws), st, CFG)
    assert p1.bindings["tr-s"]["claimed_at"] == T and not [e for e in p1.effects if isinstance(e, Launch)]
    st.bindings = p1.bindings
    p2 = decide(snap([], [SOLO], panes=[P_SOLO], workspaces=ws, now=T + 1), st, CFG)
    assert [e.tab for e in p2.effects if isinstance(e, Launch)] == ["verify"]


def test_no_round_starts_while_a_pane_in_the_space_is_busy():
    assert verifies(panes=(Pane("w1:p1", "w1", "s-solo", "working", "/", "w1:t1"),)) == []


def test_no_second_round_until_the_started_session_claims():
    sent_back = dict(SOLO, stage="built")
    assert rounds(it=sent_back, done=["verify:tr-s:o:1"], claimed_at=T - 200) == []      # the verifier never claimed
    assert [e.tab for e in rounds(it=sent_back, done=["verify:tr-s:o:1"], claimed_at=T - 50)] == ["rebuild"]


def test_a_started_session_that_never_claims_is_reported_once():
    later = T - 100 + CLAIM_WAIT_S
    [n] = rounds(done=["verify:tr-s:o:1"], claimed_at=T - 200, now=later)
    assert isinstance(n, Note) and n.key == "unclaimed:verify:tr-s:o:1"
    assert n.text.startswith("NOT CLAIMED  tr-s  the verify session hx started at ")
    assert rounds(done=["verify:tr-s:o:1", "unclaimed:verify:tr-s:o:1"], claimed_at=T - 200, now=later) == []
    assert rounds(done=["verify:tr-s:o:1"], claimed_at=T - 200, now=later - 1) == []         # not yet


def test_a_round_whose_session_claimed_and_left_without_moving_the_stage_is_reported_once():
    [n] = rounds(done=["verify:tr-s:o:1"], claimed_at=T - 50)                     # the verifier left it at merged
    assert isinstance(n, Note) and n.key == "left:verify:tr-s:o:1" and n.text.startswith("LEFT  tr-s  the verify session")
    assert rounds(done=["verify:tr-s:o:1", "left:verify:tr-s:o:1"], claimed_at=T - 50) == []
    [m] = rounds(it=dict(SOLO, stage="built"), done=["verify:tr-s:o:1", "rebuild:tr-s:o:1"], claimed_at=T - 50)
    assert m.key == "left:rebuild:tr-s:o:1"                                           # a rebuild that never merged
