"""按位置的容器里，标记怎么跟着位置走（spec/core.md 第 2.2 节）。这里全是纯函数，不存任何东西；存在 ledger.py。

单元没有自己的编号，按位置排。每个位置上有一个标记（owners：最后改出这个单元的那次修改；None 是基线），
墓碑（points）落在两个位置之间：有人在这里删掉了几个单元。
适配侧交来新旧内容的对应关系（五元组 (tag, i1, i2, j1, j2)，tag 是 equal / replace / delete / insert，坐标从 0 开始、
左闭右开），这里据此移动标记：没变的单元带着原来的标记，新写出来的带上这次修改的标记，删掉的地方留墓碑。

核心不知道单元是什么：两个单元是否相同、单元的文字是什么，都由适配侧给（对应关系、describe）。"""
from __future__ import annotations

from typing import Callable, Iterable, Optional


Opcode = tuple[str, int, int, int, int]
Describe = Callable[[int, int], list[str]]        # 旧内容里 [i1, i2) 这几个单元的文字（墓碑里记前几个，告诉 AI 用）


# ---------------------------------------------------------------------------
# 标记跟着位置走
# ---------------------------------------------------------------------------
def changed(ops: list[Opcode]) -> bool:
    return any(op[0] != "equal" for op in ops)


def map_point(pos: int, ops: list[Opcode]) -> Optional[int]:
    """墓碑（两个单元之间的位置）在新内容里的位置。落在没变的部分（含边界）就跟着移动；落在被改写的部分里面，
    说明那一块被这次修改重写了，墓碑没了（返回 None）。"""
    for tag, i1, i2, j1, _j2 in ops:
        if tag == "equal" and i1 <= pos <= i2:
            return j1 + (pos - i1)
    if not ops and pos == 0:
        return 0
    return None


def apply(owners: list[Optional[str]], points: list[dict], ops: list[Opcode], mark: str,
          describe: Optional[Describe] = None) -> tuple[list[Optional[str]], list[dict]]:
    """把一次修改（标记 mark）记到位置上：没变的单元带着原来的标记，新写出来的带上 mark，删掉的地方留墓碑。
    墓碑记下删掉了几个、删掉的前几个的文字（describe 给）。"""
    new_owners: list[Optional[str]] = []
    for tag, i1, i2, j1, j2 in ops:
        if tag == "equal":
            new_owners.extend(owners[i1:i2])
        else:
            new_owners.extend([mark] * (j2 - j1))
    new_points = []
    for p in points:
        q = map_point(p["pos"], ops)
        if q is not None:
            new_points.append({**p, "pos": q})
    for tag, i1, i2, j1, _j2 in ops:
        if tag == "delete":
            new_points.append({"id": mark, "pos": j1, "count": i2 - i1,
                               "text": describe(i1, min(i2, i1 + 3)) if describe else []})
    seen, uniq = set(), []
    for p in sorted(new_points, key=lambda p: (p["pos"], p["id"])):
        if (p["id"], p["pos"]) not in seen:
            seen.add((p["id"], p["pos"]))
            uniq.append(p)
    return new_owners, uniq


def hits(owners: list[Optional[str]], points: list[dict], ops: list[Opcode],
         protected: Callable[[str], bool]) -> dict[str, dict]:
    """一次修改会碰到哪些受保护的标记：{标记: {"units": [位置...], "points": [墓碑...]}}（现在的坐标）。
    改写、删掉了受保护的单元算碰到；受保护的墓碑落在改写的范围里（含两端，例如正好在人删掉的地方插入）也算。
    紧挨着受保护的单元插入、修改别的单元，不算。"""
    out: dict[str, dict] = {}
    for tag, i1, i2, _j1, _j2 in ops:
        if tag == "equal":
            continue
        for k in range(i1, i2):
            m = owners[k] if k < len(owners) else None
            if m is not None and protected(m):
                out.setdefault(m, {"units": [], "points": []})["units"].append(k)
        for p in points:
            if i1 <= p["pos"] <= i2 and protected(p["id"]):
                d = out.setdefault(p["id"], {"units": [], "points": []})
                if p not in d["points"]:
                    d["points"].append(p)
    return out


def group_by_mark(owners: list[Optional[str]], points: Optional[Iterable[dict]],
                  wanted: Callable[[str], bool]) -> dict[str, dict]:
    """标记符合 wanted 的单元和墓碑，按标记分组：{标记: {"units": [位置...], "points": [墓碑...]}}。"""
    out: dict[str, dict] = {}
    for k, m in enumerate(owners):
        if m is not None and wanted(m):
            out.setdefault(m, {"units": [], "points": []})["units"].append(k)
    for p in points or ():
        if wanted(p["id"]):
            out.setdefault(p["id"], {"units": [], "points": []})["points"].append(p)
    return out


def ranges(positions: Iterable[int]) -> list[tuple[int, int]]:
    """位置（从 0 开始）合并成连续的段，返回从 1 开始、两端都含的 (起, 止)。"""
    out: list[tuple[int, int]] = []
    for k in sorted(set(positions)):
        if out and out[-1][1] == k:
            out[-1] = (out[-1][0], k + 1)
        else:
            out.append((k + 1, k + 1))
    return out


def rle(owners: list[Optional[str]]) -> list[list]:
    """存盘用：[[标记, 连续几个], ...]。"""
    out: list[list] = []
    for m in owners:
        if out and out[-1][0] == m:
            out[-1][1] += 1
        else:
            out.append([m, 1])
    return out


def unrle(runs) -> list[Optional[str]]:
    out: list[Optional[str]] = []
    for m, n in runs or ():
        out.extend([m] * int(n))
    return out


def equal_spans(ops: list[Opcode]) -> list[tuple[int, int]]:
    """对应关系里没变的部分，在新内容里的坐标 [(j1, j2)]。"""
    return [(j1, j2) for tag, _i1, _i2, j1, j2 in ops if tag == "equal"]
