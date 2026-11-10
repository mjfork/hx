"""Whether this machine's Claude Code runs hx's own plugin (hx@hx: its hooks and the hx-work skill), as
install.sh left it. Without the plugin, install.sh falls back to entries in settings.json and a skill in
~/.claude/skills, where the skill is /hx-work, not /hx:hx-work."""
import json
import os
from pathlib import Path

ID = "hx@hx"


def claude_dir() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def hooks_off() -> Path:
    """The hooks a box opted out of, one name a line: the plugin carries every hook, so install.sh lists
    the ones its flags turned off, and the plugin's copy of each reads this first."""
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "hx" / "hooks-off"


def _json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def installed() -> bool:
    """hx@hx is installed and not disabled."""
    d = claude_dir()
    if not _json(d / "plugins/installed_plugins.json").get("plugins", {}).get(ID):
        return False
    return (_json(d / "settings.json").get("enabledPlugins") or {}).get(ID) is not False


def commit() -> str | None:
    """The commit Claude Code made its copy of hx@hx from, when it is installed."""
    rows = _json(claude_dir() / "plugins/installed_plugins.json").get("plugins", {}).get(ID)
    sha = rows[0].get("gitCommitSha") if isinstance(rows, list) and rows and isinstance(rows[0], dict) else None
    return sha if isinstance(sha, str) and sha else None


def _off(name: str) -> bool:
    try:
        return name in hooks_off().read_text().split()
    except OSError:
        return False


def hold_notice() -> bool:
    """Something tells each session of a hold at its next prompt, so hx never has to wake one: the
    plugin's hold-notice hook (unless this box opted out of it), or one in settings.json."""
    if installed() and not _off("hold-notice"):
        return True
    hooks = _json(claude_dir() / "settings.json").get("hooks") or {}
    try:
        return any("hold-notice.sh" in (h.get("command") or "")
                   for e in hooks.get("UserPromptSubmit") or [] for h in e.get("hooks") or [])
    except (AttributeError, TypeError):
        return False


def skill(name: str = "hx-work") -> str:
    """The command that starts an hx skill: plugin skills are named after their plugin."""
    return f"/hx:{name}" if installed() else f"/{name}"
