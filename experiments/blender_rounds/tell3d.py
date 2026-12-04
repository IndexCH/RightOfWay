"""SessionStart hook for the "oracle" condition: tell the agent what the human changed before it started.
python tell3d.py <config.json>   (config: note, marker)"""
import json
import sys

with open(sys.argv[1], encoding="utf-8") as fh:
    cfg = json.load(fh)
sys.stdin.buffer.read()
with open(cfg["marker"], "w", encoding="utf-8") as fh:
    fh.write("ran")
sys.stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": cfg["note"]}}))
