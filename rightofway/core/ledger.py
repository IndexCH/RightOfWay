"""账本（spec/core.md 第 2 节）：核心里唯一存东西的地方。规则在 rules.py 里算，这里只记事实、问规则。

账本记的东西：
- 标记（marks）：一次修改。{"author": 谁, "container": 哪个容器, "version": 容器的第几版, "released": 人交还时打的}。
- 容器（containers）：一组单元。每个单元指向最后改出它的那个标记；没有标记的单元是基线（没人改过）。
    按位置的容器  {"version", "owners": 每个位置的标记, "points": 墓碑（落在两个位置之间）}        例如一个文本文件的行
    按编号的容器  {"version", "units": {编号: 标记}, "tombs": {编号: 标记}（墓碑落在编号上）}   例如一个场景里的属性
- AI（agents）：每个 AI 看过每个容器的第几版（seen）。
- 还没结束的许可单（permits）、总闸的状态（paused、suspended）、日志（log）。

"这个 AI 能不能改这个单元"只有一条路：单元 → 标记 → last() → rules.judge。两种容器都走它。

核心不知道单元是什么，也不存内容：内容、指纹、名字都在适配侧。状态是一个普通的 dict（state），能整份存成 JSON；
改了哪些记录记在 _dirty 里，存盘时只追加这些（store.AppendLog）。适配侧可以在容器记录、许可单记录、AI 记录里
带上自己的字段，也可以加自己的分区（sections）。"""
from __future__ import annotations

import time
from typing import Callable, Iterable, Optional

from . import rules as R
from .positional import Describe, Opcode, apply, changed, group_by_mark, hits, ranges, rle, unrle

SECTIONS = ("containers", "marks", "agents", "permits")
LOG_KEEP = 200
FORGET_AFTER = 86400.0                     # 一天没动静的 AI、一天前的未结束许可单：不再留


def empty_state() -> dict:
    return {"n": 0, "containers": {}, "marks": {}, "agents": {}, "permits": {}, "paused": False, "suspended": {},
            "log": []}


def marks_in(entry: dict) -> set[str]:
    """一个容器记录里引用的全部标记（两种容器都算）。"""
    return ({m for m in unrle(entry.get("owners")) if m is not None} | {p["id"] for p in entry.get("points") or ()}
            | set((entry.get("units") or {}).values()) | set((entry.get("tombs") or {}).values()))


class Ledger:
    def __init__(self, state: Optional[dict] = None, sections: Iterable[str] = (),
                 tighten: Optional[R.Tightener] = None) -> None:
        """sections：适配侧自己的分区（{键: 记录}，和核心的分区一样存盘）。
        tighten：可选的收紧层（rules.tighten）：可以让 keep() 多保持一些单元，不能少。"""
        self.sections = SECTIONS + tuple(sections)
        self.state = state if state is not None else empty_state()
        for k, v in {**empty_state(), **{s: {} for s in self.sections}}.items():
            self.state.setdefault(k, v)
        self.tighten_layer = tighten
        self._dirty: dict[str, set] = {s: set() for s in self.sections}
        self._dirty_top: set[str] = set()
        self._log_saved = len(self.state["log"])

    # ------------------------------------------------------------------
    # 记录
    # ------------------------------------------------------------------
    @property
    def containers(self) -> dict:
        return self.state["containers"]

    @property
    def marks(self) -> dict:
        return self.state["marks"]

    @property
    def agents(self) -> dict:
        return self.state["agents"]

    @property
    def permits(self) -> dict:
        return self.state["permits"]

    def touch(self, section: str, key: str) -> None:
        self._dirty[section].add(key)

    def put_container(self, cid: str, entry: dict) -> None:
        self.containers[cid] = entry
        self.touch("containers", cid)

    def update_container(self, cid: str, **fields) -> None:
        self.containers[cid].update(fields)
        self.touch("containers", cid)

    def log(self, kind: str, **kw) -> None:
        self.state["log"].append({"time": round(time.time(), 3), "kind": kind, **kw})
        if len(self.state["log"]) > LOG_KEEP:
            drop = len(self.state["log"]) - LOG_KEEP
            del self.state["log"][:drop]
            self._log_saved = max(0, self._log_saved - drop)

    def new_mark(self, author: str, cid: str, version: int, **extra) -> str:
        self.state["n"] += 1
        mid = f"m{self.state['n']}"
        self.marks[mid] = {"author": author, "container": cid, "version": version, "time": round(time.time(), 3),
                           "released": False, **extra}
        self.touch("marks", mid)
        return mid

    def baseline(self, cid: str, entry: Optional[dict] = None, keyed: bool = False) -> None:
        """第一次看到这个容器时的样子：里面的单元都没有标记（基线，不保护）。entry：适配侧要一起记的字段。
        keyed：按编号的容器（否则按位置）。"""
        shape = {"units": {}, "tombs": {}} if keyed else {"owners": [], "points": []}
        self.put_container(cid, {**(entry or {}), "version": 0, **shape})

    # ------------------------------------------------------------------
    # 判断：标记 → rules.judge（两种容器同一条路）
    # ------------------------------------------------------------------
    def last(self, mid: str) -> R.Last:
        """判断要知道的四件事。归人（held）：人或来源不明改的、还没交还；或者 AI 违规改了、原来归谁记在标记的 held 里。"""
        meta = self.marks.get(mid) or {}
        author = meta.get("author")
        own = author if R.category(author) in (R.HUMAN, R.EXTERNAL) and not meta.get("released") else None
        return R.Last(author=author, kind=None, stamp=meta.get("version", 0), held=meta.get("held") or own)

    def seen(self, agent: str, cid: str) -> int:
        return self.agents.get(agent, {}).get("seen", {}).get(cid, -1)

    def verdict(self, mid: Optional[str], agent: str, cid: str, tomb: bool = False) -> Optional[dict]:
        """这个标记的单元（tomb=True：墓碑），agent 能不能改（补回）：返回要保持的原因，None 表示能。"""
        if mid is None or mid not in self.marks:
            return None
        judge = R.judge_tombstone if tomb else R.judge
        return judge(self.last(mid), agent, self.seen(agent, cid))

    def held(self, mid: Optional[str]) -> bool:
        """对所有 AI 都不能改（归人、还没交还）。"""
        return mid is not None and mid in self.marks and self.last(mid).held is not None

    def protected(self, mid: str, agent: Optional[str], cid: str) -> bool:
        """agent 不能改这个标记的单元。agent 为 None：对所有 AI 都不能改。"""
        if agent is None:
            return self.held(mid)
        return self.verdict(mid, agent, cid) is not None

    def has_seen(self, agent: str, mid: str) -> bool:
        """agent 看过这个标记的那一版了（它上次看这个容器，是在这次修改之后）。"""
        meta = self.marks.get(mid)
        return meta is not None and self.seen(agent, meta["container"]) >= meta.get("version", 0)

    def has_held(self, cid: str) -> bool:
        return any(self.held(m) for m in marks_in(self.containers.get(cid) or {}))

    def reason(self, mid: str) -> str:
        """说明用的原因类别：locked | human | unattributed | stale（只从账本来）。"""
        if mid == R.KEEP_LOCKED:
            return "locked"
        cat = R.category((self.marks.get(mid) or {}).get("author"))
        if cat == R.HUMAN:
            return "human"
        if cat == R.EXTERNAL:
            return "unattributed"
        return "stale"

    # ------------------------------------------------------------------
    # 总闸
    # ------------------------------------------------------------------
    def gate(self, agent: str) -> Optional[dict]:
        """这个 AI 现在能不能开始一次新的执行（rules.gate）。返回不许的原因，None 表示可以。"""
        in_doubt = {pid: rec for pid, rec in self.permits.items() if rec.get("state") == "in_doubt"}
        return R.gate(agent, paused=self.state["paused"], in_doubt=in_doubt, suspended=self.state["suspended"])

    def pause(self, on: bool = True) -> None:
        """人暂停（恢复）全部 AI。"""
        self.state["paused"] = bool(on)
        self._dirty_top.add("paused")

    def suspend(self, agent: str, **why) -> None:
        """这个 AI 违规了（或可能违规）：暂停它，等人处理。"""
        self.state["suspended"][agent] = why
        self._dirty_top.add("suspended")
        self.log("suspend", agent=agent, **why)

    def resume(self, agent: str) -> None:
        """人处理完了，让这个 AI 继续。"""
        if self.state["suspended"].pop(agent, None) is not None:
            self._dirty_top.add("suspended")
            self.log("resume", agent=agent)

    # ------------------------------------------------------------------
    # 许可单：这里只存还没结束的。每张正好结束一次。
    # ------------------------------------------------------------------
    def open_permit(self, pid: str, agent: str, **extra) -> dict:
        rec = {"agent": agent, "state": "dispatched", "time": round(time.time(), 3), **extra}
        self.permits[pid] = rec
        self.touch("permits", pid)
        return rec

    def doubt_permit(self, pid: str) -> None:
        """发出去了，结果没收到：查清之前总闸不放行任何 AI。"""
        if pid in self.permits:
            self.permits[pid]["state"] = "in_doubt"
            self.touch("permits", pid)

    def end_permit(self, pid: str) -> Optional[dict]:
        """结束一张许可单。已经结束（或者没有）的返回 None。"""
        rec = self.permits.pop(pid, None)
        if rec is not None:
            self.touch("permits", pid)
        return rec

    # ------------------------------------------------------------------
    # AI 看过什么
    # ------------------------------------------------------------------
    def agent(self, agent: str, name: Optional[str] = None) -> dict:
        a = self.agents.setdefault(agent, {"name": name or agent, "seen": {}, "since": round(time.time(), 3)})
        if name:
            a["name"] = name
        a["last"] = round(time.time(), 3)
        self.touch("agents", agent)
        return a

    def see(self, agent: str, cid: str) -> None:
        """agent 看了这个容器：到这一版为止别人改的，它都看到了。"""
        e = self.containers.get(cid)
        if e is not None:
            self.agent(agent)["seen"][cid] = e.get("version", 0)

    # ------------------------------------------------------------------
    # 按位置的容器
    # ------------------------------------------------------------------
    def owners(self, cid: str, n: int) -> list[Optional[str]]:
        """每个位置的标记，长度正好是 n（没记过的是基线：None）。"""
        owners = unrle((self.containers.get(cid) or {}).get("owners"))
        return (owners + [None] * n)[:n]

    def hits(self, cid: str, ops: list[Opcode], agent: str, n_old: int, locked: bool = False) -> dict[str, dict]:
        """agent 按对应关系 ops 改这个容器，会碰到哪些不能改的标记：{标记: {"units", "points"}}（现在的坐标）。
        locked：只有人能改的容器（rules.KEEP_LOCKED）：任何改动都算碰到（调用方已经确认内容确实变了）。"""
        if locked:
            units = [k for tag, i1, i2, _j1, _j2 in ops if tag != "equal" for k in range(i1, i2)]
            return {R.KEEP_LOCKED: {"units": units, "points": [] if units else [{"id": R.KEEP_LOCKED, "pos": 0, "count": 0}]}}
        if not changed(ops):
            return {}
        e = self.containers.get(cid) or {}
        return hits(self.owners(cid, n_old), e.get("points") or [], ops, lambda m: self.protected(m, agent, cid))

    def all_protected(self, cid: str, agent: str) -> dict[str, dict]:
        """这个容器里对这个 AI 不能改的全部（事先算不出结果的执行只能这样粗查）。"""
        e = self.containers.get(cid) or {}
        return group_by_mark(unrle(e.get("owners")), e.get("points"), lambda m: self.protected(m, agent, cid))

    def record(self, cid: str, ops: list[Opcode], author: str, n_old: int, *, whole_deleted: bool = False,
               describe: Optional[Describe] = None, entry: Optional[dict] = None, **extra) -> str:
        """把按位置的容器 cid 的一次修改（对应关系 ops，作者 author）记进账本，返回这次的标记。
        whole_deleted：整个容器被删掉了，留一个容器的墓碑。entry：适配侧要一起记的字段。"""
        e = self.containers.get(cid) or {}
        version = e.get("version", 0) + 1
        mark = self.new_mark(author, cid, version, **extra)
        owners, points = apply(self.owners(cid, n_old), e.get("points") or [], ops, mark, describe)
        if whole_deleted:
            owners, points = [], [p for p in points if p["id"] != mark] + [
                {"id": mark, "pos": 0, "count": n_old, "whole": True, "text": describe(0, min(3, n_old)) if describe else []}]
        self.put_container(cid, {**(entry or {}), "version": version, "owners": rle(owners), "points": points})
        self.log("change", container=cid, author=author, mark=mark)
        return mark

    def settle_to_baseline(self, cid: str, n: int, positions: Iterable[int],
                           points_gone: Callable[[dict], bool]) -> bool:
        """适配侧观察到人把一部分定下来了（例如提交）：这些位置、这些墓碑不再归人，变成基线。
        n：容器现在有几个单元；positions：定下来的位置；points_gone(墓碑)：这个删除也定下来了。返回有没有变化。"""
        e = self.containers.get(cid) or {}
        owners = self.owners(cid, n)
        hit = False
        for k in positions:
            if k < len(owners) and owners[k] is not None and self.held(owners[k]):
                owners[k] = None
                hit = True
        keep = []
        for p in e.get("points") or []:
            if self.held(p["id"]) and points_gone(p):
                hit = True
                continue
            keep.append(p)
        if hit:
            self.update_container(cid, owners=rle(owners), points=keep)
        return hit

    def drop_points(self, cid: str) -> None:
        self.update_container(cid, points=[])

    def protected_regions(self, agent: Optional[str] = None) -> dict[str, list[dict]]:
        """按位置的容器里现在受保护的部分：{容器: [{"mark", "author", "units": [(起, 止)], "points": [...]}]}。
        agent 为 None 时只列对所有 AI 都受保护的（归人的）。"""
        out: dict[str, list[dict]] = {}
        for cid, e in sorted(self.containers.items()):
            by = group_by_mark(unrle(e.get("owners")), e.get("points"), lambda m: self.protected(m, agent, cid))
            for m, d in sorted(by.items(), key=lambda kv: (kv[1]["units"] or [p["pos"] for p in kv[1]["points"]])[0]):
                out.setdefault(cid, []).append({"mark": m, "author": self.marks[m]["author"],
                                                "units": ranges(d["units"]), "points": d["points"]})
        return out

    def unseen(self, agent: str, cid: Optional[str] = None, skip: Iterable[str] = ()) -> dict[str, list[dict]]:
        """按位置的容器里，别人在 agent 上次看之后改的、现在还在的部分：{容器: [区域]}。skip：不用再列的标记。"""
        a = self.agent(agent)
        skip = set(skip)
        out: dict[str, list[dict]] = {}
        for p, e in sorted(self.containers.items()):
            if cid is not None and p != cid:
                continue
            seen = a["seen"].get(p, -1)

            def fresh(m: str) -> bool:
                meta = self.marks.get(m) or {}
                return meta.get("author") not in (None, agent) and meta.get("version", 0) > seen and m not in skip
            for m, d in group_by_mark(unrle(e.get("owners")), e.get("points"), fresh).items():
                out.setdefault(p, []).append({"mark": m, "author": self.marks[m]["author"],
                                              "units": ranges(d["units"]), "points": d["points"],
                                              "protected": self.protected(m, agent, p)})
        return out

    # ------------------------------------------------------------------
    # 按编号的容器
    # ------------------------------------------------------------------
    def record_units(self, cid: str, changed_units: Iterable[str], deleted_units: Iterable[str], author: str,
                     **extra) -> str:
        """把按编号的容器 cid 的一次修改记进账本，返回这次的标记：改了（或新建）的单元带上这个标记，
        删掉的单元留下墓碑。"""
        e = self.containers.get(cid) or {}
        version = e.get("version", 0) + 1
        mark = self.new_mark(author, cid, version, **extra)
        units, tombs = dict(e.get("units") or {}), dict(e.get("tombs") or {})
        for u in changed_units:
            units[u] = mark
            tombs.pop(u, None)
        for u in deleted_units:
            units.pop(u, None)
            tombs[u] = mark
        self.put_container(cid, {**e, "version": version, "units": units, "tombs": tombs})
        self.log("change", container=cid, author=author, mark=mark)
        return mark

    def keep(self, cid: str, agent: str) -> dict[str, dict]:
        """许可单的内容：这个 AI 现在不能改的单元、不能补回的墓碑 {编号: 原因}。可选的收紧层只能多加。"""
        e = self.containers.get(cid) or {}
        out: dict[str, dict] = {}
        for u, m in sorted((e.get("units") or {}).items()):
            why = self.verdict(m, agent, cid)
            if why is not None:
                out[u] = why
        for u, m in sorted((e.get("tombs") or {}).items()):
            why = self.verdict(m, agent, cid, tomb=True)
            if why is not None:
                out[u] = {**why, "tomb": True}
        return R.tighten(agent, out, self.tighten_layer)

    def settle_units(self, cid: str, agent: str, keep: dict[str, dict], before: dict, raw: dict,
                     final: dict) -> dict[str, list[str]]:
        """按编号的容器里一次 AI 执行结束：每个单元按 rules.classify 归类，再照实际状态记账。
        keep：这次的许可单（keep() 开出的）；before / raw / final：执行前、执行后（放回前）、最终的 {编号: 指纹}，
        不存在的单元没有键。返回 {类别: [编号]}。
        生效的记在这个 AI 名下。违规的（要保持、却变了）也照实记在它名下，但仍然归原来的人，并暂停这个 AI。"""
        out: dict[str, list[str]] = {}
        for u in sorted(set(before) | set(raw) | set(final)):
            c = R.classify(before.get(u), raw.get(u), final.get(u), required=u in keep)
            if c is not None:
                out.setdefault(c, []).append(u)
        mine = out.get(R.APPLIED, []) + out.get(R.CREATED, []) + out.get(R.SIDE_EFFECT, [])
        if mine:
            self.record_units(cid, [u for u in mine if u in final], [u for u in mine if u not in final], agent)
        breach = out.get(R.BREACH, [])
        if breach:
            e = self.containers.get(cid) or {}
            by_holder: dict[Optional[str], list[str]] = {}
            for u in breach:
                m = (e.get("units") or {}).get(u) or (e.get("tombs") or {}).get(u)
                by_holder.setdefault(self.last(m).held if m else None, []).append(u)
            for holder, us in by_holder.items():
                self.record_units(cid, [u for u in us if u in final], [u for u in us if u not in final], agent,
                                  breach=True, **({"held": holder} if holder else {}))
            self.suspend(agent, container=cid, units=breach)
        self.see(agent, cid)
        return out

    def unseen_units(self, agent: str, cid: str) -> dict[str, str]:
        """按编号的容器里，别人在 agent 上次看之后改的（或删的）单元：{编号: 作者}。"""
        e, seen = self.containers.get(cid) or {}, self.seen(agent, cid)
        out = {}
        for u, m in {**(e.get("units") or {}), **(e.get("tombs") or {})}.items():
            meta = self.marks.get(m) or {}
            if meta.get("author") not in (None, agent) and meta.get("version", 0) > seen:
                out[u] = meta["author"]
        return out

    # ------------------------------------------------------------------
    # 交还（人的决定；两种容器）
    # ------------------------------------------------------------------
    def hand_back(self, cid: Optional[str] = None, first: Optional[int] = None, last: Optional[int] = None,
                  units: Optional[Iterable[str]] = None) -> list[dict]:
        """人交还：cid 为 None 时全部；只给 cid 时整个容器；按位置的容器可以只交还几个位置（first、last：从 1 开始、
        两端都含），按编号的容器可以只交还几个编号（units）。
        交还的单元换上一个"人交还了"的标记（released）：之后任何 AI 都能改（判断表第一行），账本里仍知道是人改的。
        交还范围里人删掉的地方（墓碑）直接去掉：AI 可以补回了。
        返回 [{"container", "units": 按位置是 [(起, 止)]、按编号是 [编号], "points": 去掉了几个墓碑}]。"""
        out = []
        only = None if units is None else set(units)
        for p, e in sorted(self.containers.items()):
            if cid is not None and p != cid:
                continue
            new_mark: list[str] = []

            def released() -> str:
                if not new_mark:
                    new_mark.append(self.new_mark(R.HUMAN, p, e.get("version", 0), released=True))
                return new_mark[0]
            if "units" in e:
                mine, tombs = dict(e["units"]), dict(e.get("tombs") or {})
                done = sorted(u for u, m in mine.items() if self.held(m) and (only is None or u in only))
                gone = [u for u, m in tombs.items() if self.held(m) and (only is None or u in only)]
                for u in done:
                    mine[u] = released()
                for u in gone:
                    del tombs[u]
                if done or gone:
                    self.update_container(p, units=mine, tombs=tombs)
                    out.append({"container": p, "units": done, "points": len(gone)})
                continue
            owners = unrle(e.get("owners"))
            lo = (first - 1) if first else 0
            hi = last if last else len(owners)
            done = [k for k in range(lo, min(hi, len(owners))) if owners[k] is not None and self.held(owners[k])]
            for k in done:
                owners[k] = released()
            keep = [pt for pt in e.get("points") or []
                    if not (self.held(pt["id"]) and (first is None or lo <= pt["pos"] <= hi))]
            pts = len(e.get("points") or []) - len(keep)
            if done or pts:
                self.update_container(p, owners=rle(owners), points=keep)
                out.append({"container": p, "units": ranges(done), "points": pts})
        if out:
            self.log("release", items=[o["container"] for o in out])
        return out

    def hand_back_hits(self, cid: str, hits: dict[str, dict], by: str = "human") -> dict:
        """交还按位置的容器里一次修改碰到的那些（hits：Ledger.hits 的结果）：只交还碰到的、归人的位置和墓碑，
        同一次人的修改里没碰到的照旧归人。by：谁做的决定（人自己，或者替人判断的一层），记在标记和日志里。
        返回 {"container", "units": [(起, 止)], "points": 去掉了几个墓碑}。"""
        e = self.containers.get(cid) or {}
        owners = unrle(e.get("owners"))
        done = sorted({k for d in hits.values() for k in d["units"]
                       if k < len(owners) and owners[k] is not None and self.held(owners[k])})
        if done:
            mark = self.new_mark(R.HUMAN, cid, e.get("version", 0), released=True, released_by=by)
            for k in done:
                owners[k] = mark
        gone = {(p["id"], p["pos"]) for d in hits.values() for p in d["points"] if self.held(p["id"])}
        keep = [p for p in e.get("points") or [] if (p["id"], p["pos"]) not in gone]
        pts = len(e.get("points") or []) - len(keep)
        if done or pts:
            self.update_container(cid, owners=rle(owners), points=keep)
            self.log("release", items=[cid], by=by)
        return {"container": cid, "units": ranges(done), "points": pts}

    # ------------------------------------------------------------------
    # 整理（存盘前）
    # ------------------------------------------------------------------
    def forget(self, now: Optional[float] = None) -> None:
        """别的 AI 留下的标记，所有（一天内活动过的）AI 都看过了，就不用再留（变成基线）；
        不再被任何单元、墓碑引用的标记删掉；一天没动静的 AI、一天前的未结束许可单也删掉。"""
        now = time.time() if now is None else now
        for a in [a for a, v in self.agents.items() if now - v.get("last", now) > FORGET_AFTER]:
            del self.agents[a]
            self.touch("agents", a)
        for pid in [t for t, op in self.permits.items() if now - op.get("time", now) > FORGET_AFTER]:
            self.end_permit(pid)

        def settled(m: Optional[str], cid: str) -> bool:
            meta = self.marks.get(m or "") or {}
            if not m or R.category(meta.get("author")) != R.AGENT:
                return False
            last = self.last(m)
            return all(R.judge(last, name, v.get("seen", {}).get(cid, -1)) is None
                       for name, v in self.agents.items() if name != meta.get("author"))
        used: set[str] = set()
        for cid, e in self.containers.items():
            drop = {m for m in marks_in(e) if settled(m, cid)}
            if drop and "units" in e:
                self.update_container(cid, units={u: m for u, m in e["units"].items() if m not in drop},
                                      tombs={u: m for u, m in (e.get("tombs") or {}).items() if m not in drop})
            elif drop:
                owners = [None if m in drop else m for m in unrle(e.get("owners"))]
                self.update_container(cid, owners=rle(owners),
                                      points=[p for p in e.get("points") or () if p["id"] not in drop])
            used |= marks_in(e)
        for m in [m for m in self.marks if m not in used]:
            del self.marks[m]
            self.touch("marks", m)

    # ------------------------------------------------------------------
    # 存盘（store.AppendLog）：整份，或者这一步的变化
    # ------------------------------------------------------------------
    def snapshot(self) -> dict:
        self.mark_saved()
        return self.state

    def mark_saved(self) -> None:
        for s in self.sections:
            self._dirty[s].clear()
        self._dirty_top.clear()
        self._log_saved = len(self.state["log"])

    def delta(self, top: Iterable[str] = ()) -> dict:
        """上次存盘之后的变化：每个分区变了的记录（删掉的记 None）、新的日志、变了的顶层字段（top：适配侧的顶层字段）。"""
        d: dict = {}
        for s in self.sections:
            keys = self._dirty[s]
            if keys:
                sec = self.state[s]
                d[s] = {k: sec.get(k) for k in sorted(keys)}
        d["n"] = self.state["n"]
        for k in sorted(self._dirty_top) + list(top):
            d[k] = self.state.get(k)
        if len(self.state["log"]) > self._log_saved:
            d["log_add"] = self.state["log"][self._log_saved:]
        self.mark_saved()
        return d

    def apply_delta(self, d: dict) -> None:
        for s in self.sections:
            for k, v in (d.get(s) or {}).items():
                if v is None:
                    self.state[s].pop(k, None)
                else:
                    self.state[s][k] = v
        for k, v in d.items():
            if k not in self.sections and k not in ("t", "log_add"):
                self.state[k] = v
        if d.get("log_add"):
            self.state["log"].extend(d["log_add"])
            del self.state["log"][:-LOG_KEEP]
        self.mark_saved()

    def dirty(self) -> bool:
        return (any(self._dirty[s] for s in self.sections) or bool(self._dirty_top)
                or len(self.state["log"]) > self._log_saved)
