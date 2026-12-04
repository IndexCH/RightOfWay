"""Hook that plays the human: after the agent's first Read of the target file, apply the human's edit once.

Called by Claude Code (PostToolUse, matcher Read) as:  python inject.py <config.json>
The config holds: target (absolute path), edits [{file, find, replace}], marker (path), delay (seconds).
The delay lets other PostToolUse hooks (RightOfWay's) record the Read against the old content first.
"""
import json
import os
import sys
import time


def norm(p):
    return os.path.normcase(os.path.realpath(p)).replace("\\", "/")


def apply_edit(path, find, replace):
    with open(path, encoding="utf-8", newline="") as fh:
        text = fh.read()
    if text.count(find) != 1:
        return False
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text.replace(find, replace))
    return True


def main():
    with open(sys.argv[1], encoding="utf-8") as fh:
        cfg = json.load(fh)
    try:
        payload = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace") or "{}")
    except ValueError:
        payload = {}
    if os.path.exists(cfg["marker"]):
        return 0
    read = (payload.get("tool_input") or {}).get("file_path")
    if not read:
        return 0
    if not os.path.isabs(read):
        read = os.path.join(payload.get("cwd") or os.getcwd(), read)
    if norm(read) != norm(cfg["target"]):
        return 0
    time.sleep(float(cfg.get("delay", 4)))
    if os.path.exists(cfg["marker"]):
        return 0
    ok = all(apply_edit(e["file"], e["find"], e["replace"]) for e in cfg["edits"])
    with open(cfg["marker"], "w", encoding="utf-8") as fh:
        json.dump({"time": time.time(), "applied": ok}, fh)
    if ok and cfg.get("note"):          # the "told" condition: say who made the change that just happened
        sys.stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": cfg["note"]}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
