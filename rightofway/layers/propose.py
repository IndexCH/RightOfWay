"""意图层的进攻（不在核心里）：人停手之后，看人刚做的修改意味着什么，要不要主动提出一个任务。

和防守读的是同一份意图记录（layers/intent.py）。提不提由模型决定，没有写死的触发条件：模型拿到意图记录和
人这一阵的修改，可以在项目里读文件、搜索（只读），然后回答"提"还是"不提"。意图不充足就不提。
提出的任务要人批准才执行；批准和拒绝都是人的行为，记进意图记录，拒绝过的不再提。

提议由一个可以替换的函数做（Proposer）：收到一份请求（dict），交回 Proposal。默认的实现把请求写成一段话交给
一条命令（默认 `claude -p --tools Read,Glob,Grep`，在项目目录里运行，只能读）。出任何错都算"不提"。"""
from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from typing import Callable, Optional

from .intent import INSIDE, split_command

DEFAULT_CMD = 'claude -p --tools "Read,Glob,Grep"'


@dataclass
class Proposal:
    propose: bool = False
    title: str = ""                      # 一句话，给人看
    task: str = ""                       # 交给执行的 AI 的完整指令
    reason: str = ""                     # 为什么提（或者为什么不提）

    @property
    def text(self) -> str:
        return f"{self.title}\n{self.task}"


Proposer = Callable[[dict], Proposal]

PROMPT = """You are the proactive side of RightOfWay. A human is editing this project by hand. They have just paused.
Look at what they changed and decide whether to OFFER one follow-up task that an AI agent could do for them.
You may read and search files in the current directory to understand the project. Do not modify anything.

Offer a task only when the human's changes clearly imply work elsewhere that they would otherwise have to do by
hand, for example: they renamed or re-signed something and other places still use the old form; they wrote a new
function that is meant to replace an old one and callers have not been switched; they changed behaviour and tests or
docs now disagree. Check the project before offering: if nothing else needs to change, do not offer.

Do NOT offer when:
- the change looks unfinished or the human may still be in the middle of it;
- you cannot tell what the human is going for (insufficient intent): skip this round, there will be another;
- the same or an equivalent task was already offered and rejected (see 拒绝 entries in the record), or is already
  approved or done;
- the task would undo or contradict anything the human decided (see "现在有效的意图" and the human's edits).

The intent record below lists, oldest first: 人说的 = what the human told an agent; 人改的 = edits the human made by
hand; 推断 = inferred intents; 判断 = earlier verdicts; 提议 / 批准 / 拒绝 = earlier offers and the human's answers.

Output one JSON object and nothing else. Write "title", "task" and "reason" in the language the human uses:
{{"propose": true | false, "title": "one line the human reads, e.g. what you would do and how many places", "task": "complete instructions for the agent that will do it: what to change, where, and what to leave alone", "reason": "one or two sentences: why this follows from the human's change, or why you are not offering"}}

## Intent record

{intent}

## What the human changed just now (before / after)

{changes}
"""


def build_prompt(req: dict) -> str:
    return PROMPT.format(intent=req.get("intent") or "(empty)", changes=req.get("changes") or "(none)")


def parse_reply(text: str) -> Proposal:
    """从模型的输出里读出 JSON。读不出来、字段不全：不提。"""
    start = text.find("{")
    while start != -1:
        depth = 0
        for k in range(start, len(text)):
            if text[k] == "{":
                depth += 1
            elif text[k] == "}":
                depth -= 1
                if depth == 0:
                    try:
                        d = json.loads(text[start:k + 1])
                    except ValueError:
                        break
                    if isinstance(d, dict) and isinstance(d.get("propose"), bool):
                        title, task = str(d.get("title") or "").strip(), str(d.get("task") or "").strip()
                        ok = d["propose"] and bool(title) and bool(task)
                        return Proposal(ok, title, task, str(d.get("reason") or "").strip())
                    break
        start = text.find("{", start + 1)
    return Proposal(False, reason="提议没有给出能读懂的结果")


def command_proposer(root: str, command: Optional[str] = None, timeout: float = 180.0) -> Proposer:
    """把请求交给一条命令：在项目目录里运行（它要能读项目），带上 INSIDE，这样它触发的 RightOfWay hooks 什么都不做。
    命令默认取环境变量 RIGHTOFWAY_PROPOSE_CMD。"""
    argv = split_command(command or os.environ.get("RIGHTOFWAY_PROPOSE_CMD") or DEFAULT_CMD)

    def propose(req: dict) -> Proposal:
        try:
            out = subprocess.run(argv, input=build_prompt(req).encode("utf-8"), capture_output=True, timeout=timeout,
                                 cwd=root, env={**os.environ, INSIDE: "1"})
        except (OSError, subprocess.SubprocessError) as exc:
            return Proposal(False, reason=f"提议没有跑成（{type(exc).__name__}）")
        if out.returncode != 0:
            return Proposal(False, reason=f"提议没有跑成（退出码 {out.returncode}）")
        return parse_reply(out.stdout.decode("utf-8", "replace"))
    return propose
