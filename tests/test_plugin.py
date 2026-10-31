"""The hx Claude Code plugin: this repo is its marketplace and claude/ is the plugin."""
import hashlib
import json
from pathlib import Path

REPO = Path(__file__).parent.parent
PLUGIN = REPO / "claude"


def manifest():
    return json.loads((PLUGIN / ".claude-plugin/plugin.json").read_text())


def digest():
    """Every file the plugin ships, but its own manifest: what a version number has to stand for."""
    h = hashlib.sha256()
    for f in sorted(p for p in PLUGIN.rglob("*") if p.is_file() and p.name != "plugin.json"):
        h.update(str(f.relative_to(PLUGIN)).encode() + b"\0" + f.read_bytes() + b"\0")
    return h.hexdigest()


def test_the_marketplace_lists_the_plugin_folder():
    m = json.loads((REPO / ".claude-plugin/marketplace.json").read_text())
    assert m["name"] == "hx" and [(p["name"], p["source"]) for p in m["plugins"]] == [("hx", "./claude")]
    assert manifest()["name"] == "hx"


def test_every_hook_names_a_script_the_plugin_ships():
    hooks = json.loads((PLUGIN / "hooks/hooks.json").read_text())["hooks"]
    assert set(hooks) == {"SessionStart", "UserPromptSubmit", "PreToolUse"}
    for entries in hooks.values():
        for e in entries:
            for h in e["hooks"]:
                cmd = h["command"]
                assert cmd.startswith('HX_PLUGIN=1 bash "${CLAUDE_PLUGIN_ROOT}/hooks/')
                assert (PLUGIN / cmd.split("${CLAUDE_PLUGIN_ROOT}/")[1].rstrip('"')).is_file()


def test_a_change_to_the_plugin_comes_with_a_new_version():
    """A marketplace from GitHub serves a cached copy until the version changes: bump plugin.json's
    version with every change under claude/, then record both here."""
    pinned = json.loads((REPO / "tests/plugin_version.json").read_text())
    if digest() != pinned["digest"]:
        assert manifest()["version"] != pinned["version"], (
            "claude/ changed: bump the version in claude/.claude-plugin/plugin.json")
        raise AssertionError(f"record the new plugin in tests/plugin_version.json: "
                             f'{{"version": "{manifest()["version"]}", "digest": "{digest()}"}}')
    assert manifest()["version"] == pinned["version"]
