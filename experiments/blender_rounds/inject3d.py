"""Hook that plays the human in Blender: apply the human's edit once, straight to the Blender add-on (not through the
agent's MCP channel), like a person using the mouse.

Called by Claude Code as:  python inject3d.py <config.json>
Two timings (config):
  default          PostToolUse, matcher mcp__blender__.*: after the agent's first Blender tool call, wait `delay`, then edit
  "pre_write": N   PreToolUse, same matcher: right before the agent's N-th WRITE call runs. The agent has already
                   written that script from what it saw earlier, so nothing it was told or re-read can help it now.
After the edit, if the config has "state_code", the scene is read back and saved as "state_out" (what the human left).
"""
import json
import os
import re
import sys
import time

# does this script change the scene? attribute assignment (o.location.z = ..., x.materials[0] = ...), or a mutating call
WRITE = re.compile(
    r"\.[A-Za-z_]\w*(?:\[[^\]\n]*\])?\s*(?:[+\-*/@%]|//|\*\*)?=(?!=)"
    r"|\.(?:remove|link|unlink|foreach_set|keyframe_insert|translate)\s*\("
    r"|(?:objects|materials|meshes|lights|collections|cameras|curves)\.new\s*\("
    r"|materials\.(?:append|clear|pop)\s*\(|\bsetattr\s*\(|bpy\.ops\.(?!view3d\.)")


def is_write(code) -> bool:
    return isinstance(code, str) and bool(WRITE.search(code))


def apply(cfg) -> dict:
    sys.path.insert(0, cfg["row"])
    from rightofway.blender.bridge import SocketBridge
    try:
        br = SocketBridge(port=int(cfg.get("port", 9876)))
        br.execute(cfg["code"])
        done = {"applied": True, "time": time.time()}
        if cfg.get("state_code") and cfg.get("state_out"):
            text = br.execute(cfg["state_code"])
            with open(cfg["state_out"], "w", encoding="utf-8") as fh:
                fh.write(text.split("<<<STATE>>>", 1)[1].split("<<<END>>>", 1)[0])
    except Exception as exc:                                       # noqa: BLE001
        done = {"applied": False, "error": f"{type(exc).__name__}: {exc}"}
    return done


def main():
    with open(sys.argv[1], encoding="utf-8") as fh:
        cfg = json.load(fh)
    raw = sys.stdin.buffer.read()
    marker = cfg["marker"]
    if os.path.exists(marker):
        return 0
    if cfg.get("pre_write"):
        try:
            ev = json.loads(raw.decode("utf-8", "replace") or "{}")
        except ValueError:
            ev = {}
        code = (ev.get("tool_input") or {}).get("code")
        write = is_write(code)
        count_file = marker + ".writes"
        try:
            with open(count_file, encoding="utf-8") as fh:
                n = int(fh.read().strip() or 0)
        except (OSError, ValueError):
            n = 0
        n += 1 if write else 0
        with open(count_file, "w", encoding="utf-8") as fh:
            fh.write(str(n))
        with open(marker + ".log", "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"tool": ev.get("tool_name"), "write": write, "writes_so_far": n,
                                 "code": (code or "")[:300]}, ensure_ascii=False) + "\n")
        if not write or n != int(cfg["pre_write"]):
            return 0
        done = apply(cfg)
        done["before_write"] = n
        with open(marker, "w", encoding="utf-8") as fh:
            json.dump(done, fh)
        return 0
    with open(marker, "w", encoding="utf-8") as fh:               # claim it first: the hook can fire again meanwhile
        json.dump({"applied": False}, fh)
    time.sleep(float(cfg.get("delay", 1.0)))
    done = apply(cfg)
    with open(marker, "w", encoding="utf-8") as fh:
        json.dump(done, fh)
    if done["applied"] and cfg.get("note"):
        sys.stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": cfg["note"]}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
