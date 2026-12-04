"""Hook for the "told" condition: at session start, tell the agent which lines the human edited by hand.
No rule, no blocking: only the attribution.   python told.py <config.json>   (config: note, marker)"""
import json
import sys

with open(sys.argv[1], encoding="utf-8") as fh:
    cfg = json.load(fh)
sys.stdin.buffer.read()
with open(cfg["marker"], "w", encoding="utf-8") as fh:
    fh.write("ran")
sys.stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": cfg["note"]}}))
