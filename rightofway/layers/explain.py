"""说明（spec/core.md 第 6 节）：给 AI 和给人的话只从账本生成。这里产出结构化的事实，措辞由各媒介自己写
（rightofway/code/messages.py）。按编号的容器（3D）那一半在 3d-pending 分支上。"""
from __future__ import annotations

from ..core.ledger import Ledger
from ..core.positional import ranges


def hit_items(led: Ledger, hits: dict[str, dict]) -> list[dict]:
    """一次修改碰到的不能改的部分，按位置排好：[{"mark", "reason": locked|human|unattributed|stale, "author",
    "positions": [位置...], "units": [(起, 止)], "points": [墓碑...]}]。"""
    out = []
    for m, d in sorted(hits.items(), key=lambda kv: (kv[1]["units"] or [p["pos"] for p in kv[1]["points"]])[0]):
        out.append({"mark": m, "reason": led.reason(m), "author": (led.marks.get(m) or {}).get("author"),
                    "positions": list(d["units"]), "units": ranges(d["units"]), "points": list(d["points"])})
    return out
