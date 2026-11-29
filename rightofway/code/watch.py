"""持续监视（python -m rightofway.code watch）：一个常驻的进程，盯着项目里人的修改。

人有了新的修改、又停手了一会儿（默认 10 秒），就判断一次（layers/propose.py）：要不要主动提出一个任务。
- 人还在改（不断有新的存盘）：不判断；
- 人停手了、文件还没写完（Python 文件语法不通）：这一轮跳过，等下一次停手；
- 人只是离开了（上次判断之后没有新修改）：什么都不做，不花钱；
- 判断说意图不充足：跳过；
- 判断提出了任务（一个方向，或者拿不准时几个方向让人选）：显示出来，人回答 y / 选一个才执行（默认 `claude -p --permission-mode acceptEdits`，在项目里运行，
  照样受 RightOfWay 的 hooks 约束）。批准和拒绝都记进意图记录。

看到的"人的修改"只是存了盘的内容（和 hooks 一样）。"""
from __future__ import annotations

import os
import subprocess
import time
from typing import Callable, Optional

from ..layers import intent as I
from ..layers import propose as P
from .session import TextSession

EXEC_CMD = "claude -p --permission-mode acceptEdits"
TASK_ENV = "RIGHTOFWAY_TASK"              # 执行已批准任务的 AI 进程带着它：它收到的指令不算"人说的"（已经记过批准了）


def syntax_ok(path: str, data: Optional[bytes]) -> bool:
    """写完了吗的一个便宜的检查：Python 文件要能通过语法检查。别的文件不查。"""
    if data is None or not path.endswith(".py"):
        return True
    try:
        compile(data.decode("utf-8-sig", "replace"), path, "exec")
        return True
    except (SyntaxError, ValueError):
        return False


def command_executor(root: str, command: Optional[str] = None) -> Callable[[str], int]:
    """执行批准了的任务：把任务交给一条命令（默认取 RIGHTOFWAY_EXEC_CMD），在项目目录里运行，输出直接显示。"""
    argv = I.split_command(command or os.environ.get("RIGHTOFWAY_EXEC_CMD") or EXEC_CMD)

    def run(task: str) -> int:
        try:
            return subprocess.run(argv, input=task.encode("utf-8"), cwd=root, env={**os.environ, TASK_ENV: "1"}).returncode
        except OSError as exc:
            print(f"没有跑成（{type(exc).__name__}: {exc}）")
            return 1
    return run


def ask_in_terminal(p: P.Proposal) -> Optional[int]:
    """人选哪一个方向：返回 options 的下标；不做返回 None。"""
    try:
        if len(p.options) <= 1:
            return 0 if input("要执行吗？[y/N] ").strip().lower() in ("y", "yes", "是") else None
        got = input(f"选哪一个？输入 1-{len(p.options)}，直接回车是都不做：").strip()
    except EOFError:
        return None
    return int(got) - 1 if got.isdigit() and 1 <= int(got) <= len(p.options) else None


class Watcher:
    def __init__(self, root: str, home: Optional[str] = None, idle: float = 10.0,
                 proposer: Optional[P.Proposer] = None, executor: Optional[Callable[[str], int]] = None,
                 ask: Callable[[P.Proposal], Optional[int]] = ask_in_terminal, out: Callable[[str], None] = print,
                 clock: Callable[[], float] = time.time, judge: Optional[I.Judge] = None) -> None:
        self.session = TextSession(root, home, judge=judge)
        self.root = self.session.led.root
        self.idle, self.ask, self.out, self.clock = idle, ask, out, clock
        self.proposer = proposer or P.command_proposer(self.root)
        self.executor = executor or command_executor(self.root)
        self.burst: list[dict] = []        # 上次判断之后人的修改
        self.last = 0.0                    # 最近一次看到人的修改（或者上次跳过）的时刻
        self.note = ""                     # 上一次说过的状态（同一件事只说一次）
        self.session.observe_human()       # 启动时磁盘上已有的差异不算这一阵的
        self.cursor = len(self.session.intent.entries())

    def _fresh(self) -> list[dict]:
        """上次看之后新记下的人的修改。从意图记录里取，所以别的进程（Claude Code 的 hooks）先看到的也算。"""
        self.session.observe_human()
        entries = self.session.intent.entries()
        new, self.cursor = entries[self.cursor:], len(entries)
        return [{"path": e["evidence"].get("path"), "diff": e["text"]} for e in new if e["source"] == "edit"]

    def tick(self) -> Optional[str]:
        """看一眼。返回这一次做了什么：None（没事）| changed | unfinished | skipped | rejected | executed。"""
        now = self.clock()
        fresh = self._fresh()
        self._say("有一条 AI 的命令正在执行，这期间的修改先不看（它结束后再看）。" if self.session.led.deferred else "")
        if fresh:
            self.burst += fresh
            self.last = now
            return "changed"
        if not self.burst or now - self.last < self.idle:
            return None
        led = self.session.led
        paths = sorted({c["path"] for c in self.burst})
        if not all(syntax_ok(p, led.read_disk(p)) for p in paths):
            self.last = now                # 还没写完：这一轮跳过，过一个停手的时间再看
            self._say(f"{'、'.join(paths)} 的语法还不通，等你写完再看。")
            return "unfinished"
        burst, self.burst = self.burst, []
        log = self.session.intent
        self.out(f"\n[{time.strftime('%H:%M:%S')}] 你停手了，在看 {'、'.join(paths)} 的修改……")
        p = self.proposer({"intent": I.render(log.entries()), "changes": "\n\n".join(c["diff"] for c in burst),
                           "paths": paths})
        if not p.propose:
            self.out("  这次不提：" + (p.reason or "意图还不充足"))
            return "skipped"
        e = log.add("proposal", p.text, {"paths": paths, "reason": p.reason}, "medium")
        self.out(f"\n提议：{p.title}\n  为什么：{p.reason}")
        if len(p.options) == 1:                       # 给人看一句话的说明；完整的指令在意图记录里
            self.out(f"  会做什么：{p.options[0].get('summary') or p.task}")
        for k, o in enumerate(p.options if len(p.options) > 1 else (), 1):
            self.out(f"  ({k}) {o['label']}：{o.get('summary') or o['task']}")
        pick = self.ask(p)
        if pick is None or not 0 <= pick < len(p.options):
            log.add("rejected", p.title, {"proposal": e["id"]})
            self.out("  好，不做。以后不再提这个。")
            return "rejected"
        chosen = p.options[pick]
        log.add("approved", p.title + (f"（选了：{chosen['label']}）" if chosen["label"] else ""),
                {"proposal": e["id"], "task": chosen["task"]})
        self.out("  开始执行……\n")
        code = self.executor(chosen["task"])
        self.out(f"\n  执行结束（退出码 {code}）。")
        self._fresh()                      # 执行期间 hooks 已经把 AI 的修改记好了；这里把账对齐
        self.burst.clear()
        return "executed"

    def _say(self, text: str) -> None:
        if text and text != self.note:
            self.out(f"[{time.strftime('%H:%M:%S')}] {text}")
        self.note = text

    def run(self, poll: float = 1.0) -> None:
        self.out(f"RightOfWay 正在监视 {self.root}（停手 {self.idle:.0f} 秒后判断一次；Ctrl+C 退出）")
        try:
            while True:
                self.tick()
                time.sleep(poll)
        except KeyboardInterrupt:
            self.out("\n已停止监视。")
