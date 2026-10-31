#!/usr/bin/env bash
# Claude Code SessionStart and UserPromptSubmit hook: tells a session of a machine-wide hold at the moments
# it could act on one, so hx never has to wake an idle session to say it. While held, every new session and
# every prompt hears HOLD; a session that heard it hears RESUME once, at its first prompt after the hold ends.
# It reads hx's hold.json by the contract's own rules and needs no hx install: held when the file
# has every key and until is null or a zoned time later than now; anything else counts as held.
# Which hold a session heard is kept in hold-told/<session_id> beside hold.json (the id comes from the
# hook's JSON on stdin; without one it only says HOLD). Prints nothing when there is no hold and nothing
# is owed, never waits more than 5 seconds, and always exits 0.
# The hx plugin runs it on every box; hooks-off lists the hooks a box opted out of (install.sh writes it).
[[ -n ${HX_PLUGIN:-} ]] && grep -qsx hold-notice "${XDG_CONFIG_HOME:-$HOME/.config}/hx/hooks-off" && exit 0
f=${HX_STATE_DIR:-$HOME/.local/state/hx}/hold.json
[[ -e ${f%/*} ]] || exit 0                                # no state folder: hx never ran, no hold
unreadable="HOLD: $f cannot be read, so the machine counts as held. Start no new sessions, builds, tests or deploys; ask who holds it."
limit=(); command -v timeout >/dev/null && limit=(timeout 5)
read -r -d '' check <<'PY'
import json, os, re, select, stat, sys, time
from datetime import datetime, timezone
TIME = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$")
TOLD = os.path.join(os.path.dirname(sys.argv[1]), "hold-told")
WEEK = 7 * 86400


def session():
    """The hook's session_id, when stdin carries the hook's JSON in time; else None (no RESUME is kept)."""
    try:
        if sys.stdin.isatty() or not select.select([sys.stdin], [], [], 0.5)[0]:
            return None
        sid = json.loads(sys.stdin.read(1 << 20) or "{}").get("session_id")
    except Exception:
        return None
    return sid if isinstance(sid, str) and re.match(r"^[A-Za-z0-9_.-]{1,128}$", sid) and sid[0] != "." else None


def heard(sid, hold_id):
    """Record that this session heard `hold_id`, so its first prompt after the hold hears RESUME."""
    if sid:
        try:
            os.makedirs(TOLD, mode=0o700, exist_ok=True)
            with open(os.path.join(TOLD, sid), "w") as out:
                out.write(hold_id)
        except OSError:
            pass


def free(sid):
    """No hold: RESUME once for the hold this session heard, if it heard one. Old records are dropped."""
    owed = None
    if sid:
        try:
            with open(os.path.join(TOLD, sid)) as got:
                owed = got.read().strip()[:64]
            os.unlink(os.path.join(TOLD, sid))
        except OSError:
            pass
    try:
        for name in os.listdir(TOLD):                     # sessions that ended during a hold
            if os.path.getmtime(os.path.join(TOLD, name)) < time.time() - WEEK:
                os.unlink(os.path.join(TOLD, name))
    except OSError:
        pass
    if owed:
        print(f"RESUME (hx {owed}): the machine-wide hold you were told of is over. Normal rules apply again.")
    sys.exit(0)


sid = session()
try:
    fd = os.open(sys.argv[1], os.O_RDONLY | os.O_NONBLOCK)  # never waits on a FIFO swapped in
except FileNotFoundError:
    if os.path.lexists(sys.argv[1]):                      # a link to nothing
        heard(sid, "unreadable")
        sys.exit(1)
    free(sid)


def unreadable():
    heard(sid, "unreadable")
    sys.exit(1)


try:
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        unreadable()
    data = b""
    while len(data) <= 65536:                             # hx.hold.MAX_BYTES; read(2) may return early
        chunk = os.read(fd, 65537 - len(data))
        if not chunk:
            break
        data += chunk
    if len(data) > 65536:
        unreadable()
    r = json.loads(data.decode("utf-8"))
    if not isinstance(r, dict) or not {"id", "reason", "by", "since", "until"} <= r.keys():
        unreadable()
    until = r["until"]
    if until is not None:
        if not isinstance(until, str) or not TIME.match(until):
            unreadable()
        # a trailing Z as +00:00: python3 before 3.11 (macOS ships 3.9) cannot parse Z
        if datetime.fromisoformat(re.sub(r"Z$", "+00:00", until)).timestamp() <= datetime.now(timezone.utc).timestamp():
            free(sid)
except (ValueError, OSError):
    unreadable()
heard(sid, str(r["id"])[:64])
print(f"HOLD (hx {r['id']}): a machine-wide hold by {r['by']} since {r['since']}, "
      f"until {until or 'hx resume'}: {r['reason']} "
      "Start no new sessions, builds, tests or deploys until it ends. You hear this on each prompt while it "
      "lasts, and RESUME once when it is over. `hx held` says whether it still holds.")
PY
# -I -S: no user site, sitecustomize or PYTHON* variables can slow it down or print into the session
out=$("${limit[@]}" python3 -I -S -c "$check" "$f" 2>/dev/null)
case $? in
  0) [[ -z $out ]] || echo "$out" ;;
  *) echo "$unreadable" ;;
esac
exit 0
