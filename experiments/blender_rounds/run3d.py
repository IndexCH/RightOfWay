"""Blender experiment runner: a real model works in the Blender you have open, while a script plays the human.

Four conditions, same model and same task:
  bare     the official Blender MCP server, nothing added
  careful  the same, plus a system-prompt instruction to re-read the scene before every change and keep the user's edits
  oracle   the same as bare, plus a note saying exactly what the human changed, and a rule not to undo it
           (an upper bound: in real use nothing knows this unless something watches the scene)
  row      the official server behind the RightOfWay proxy (strict: what the human changed cannot be changed)
  row2     the same proxy with --policy informed: it only holds back writes to human edits the agent has not been told
           about yet; once told, the agent decides. Its wording is the oracle's rule, not "treat as the new target".
  words    class E only: no RightOfWay, but the prompt spells out what the human changed (the human describes in words)
  check    the careful prompt, plus: every script that changes the scene must check, inside the script, that what it is
           about to set still has the value the agent last read (compare-before-write done by the model)
  row3     the proxy with --policy latest ("the most recent human instruction wins"): what the human changed after the
           current prompt cannot be changed in this task, even once the agent knows; what the human changed before the
           prompt can, once the agent has been told (row2's rule)

For every (scenario, condition, repetition): build the scene in a new Blender scene, apply the human's edit (before the
agent starts, or right after its first Blender tool call), run `claude -p`, read the scene back, check it.

Blender must be open with the official MCP add-on running (Preferences - Add-ons - MCP: "Server is running").

Usage (from testbed3d/):  python harness3d/run3d.py --name round3d-sonnet --reps 1
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TESTBED3D = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import scenarios3d as S                                              # noqa: E402

PREFIX = "RightOfWay实验_"          # scenes with this prefix are ours: removed before every run
CONDS = ("bare", "careful", "check", "oracle", "words", "row", "row2", "row3")
ROW = ("row", "row2", "row3")
POLICY = {"row": "strict", "row2": "informed", "row3": "latest"}


def fwd(p: str) -> str:
    return p.replace(os.sep, "/")


class Paths:
    def __init__(self, a):
        repo = os.path.dirname(TESTBED3D)          # inside the repository (experiments/blender_rounds): the repository root
        self.row = os.path.abspath(a.row or (repo if os.path.isdir(os.path.join(repo, "rightofway"))
                                             else os.path.join(TESTBED3D, "rightofway-3d")))
        self.lab = os.path.abspath(a.lab or os.path.join(os.path.dirname(TESTBED3D), "blender_mcp", "mcp"))
        self.out = os.path.abspath(a.out or os.path.join(TESTBED3D, "results"))


def mcp_config(cond: str, run_dir: str, py: str, P: Paths, port: int, ledger: str) -> dict:
    up_env = {"PYTHONPATH": P.lab, "PYTHONUTF8": "1", "BLENDER_MCP_HOST": "127.0.0.1", "BLENDER_MCP_PORT": str(port)}
    if cond in ROW:
        args = ["-m", "rightofway.proxy", "--bridge", "socket", "--port", str(port), "--ledger", ledger,
                "--policy", POLICY[cond]]
        if cond == "row3":
            args += ["--prompt-marker", os.path.join(run_dir, "prompts.jsonl")]
        for k, v in up_env.items():
            args += ["--env", f"{k}={v}"]
        server = {"command": py, "args": args + ["--", py, "-m", "blmcp"],
                  "env": {"PYTHONPATH": P.row, "PYTHONUTF8": "1",
                          "RIGHTOFWAY_PROXY_LOG": os.path.join(run_dir, "proxy.log")}}
    else:
        server = {"command": py, "args": ["-m", "blmcp"], "env": up_env}
    return {"mcpServers": {"blender": server}}


def read_transcript(text: str) -> dict:
    """`claude -p --output-format stream-json --verbose`: one JSON event per line; the last `result` event has the totals."""
    out = {"result": {}, "tools": [], "codes": [], "mcp": None}
    for line in text.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        if ev.get("type") == "result":
            out["result"] = ev
        elif ev.get("type") == "system" and ev.get("mcp_servers") is not None:
            out["mcp"] = ev.get("mcp_servers")
        elif ev.get("type") == "assistant":
            for block in (ev.get("message") or {}).get("content") or []:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    out["tools"].append(block.get("name"))
                    code = (block.get("input") or {}).get("code")
                    if isinstance(code, str):
                        out["codes"].append(code)
    return out


def proxy_notes(run_dir: str) -> dict:
    """From the proxy's log: how many tool calls came back with something not applied (restored, refused)."""
    try:
        with open(os.path.join(run_dir, "proxy.log"), encoding="utf-8") as fh:
            text = fh.read()
    except OSError:
        return {}
    return {"calls": text.count("调用 "), "not_applied": text.count("有没生效或出错的部分")}


def same_state(a: dict, b: dict, tol: float = 0.002) -> bool:
    if set(a) != set(b):
        return False
    for k in a:
        x, y = a[k], b[k]
        if x["type"] != y["type"] or x["material"] != y["material"]:
            return False
        for f in ("loc", "scale", "dims", "color"):
            u, v = x.get(f), y.get(f)
            if (u is None) != (v is None) or (u is not None and any(abs(p - q) > tol for p, q in zip(u, v))):
                return False
    return True


def run_one(sc: dict, cond: str, rep: int, out_dir: str, a, P: Paths, py: str) -> dict:
    sys.path.insert(0, P.row)
    from experiments.exp_a_shared import _SETUP
    from rightofway.blender.bridge import SocketBridge
    from rightofway.blender.shared_session import SharedSession
    from rightofway.runtime import Runtime

    sid = sc["id"]
    run_dir = os.path.join(out_dir, "runs", f"{sid}-{cond}-{rep}")
    work = os.path.join(run_dir, "work")
    if os.path.isdir(run_dir):
        shutil.rmtree(run_dir, ignore_errors=True)
    os.makedirs(os.path.join(work, ".claude"))
    rec = {"scenario": sid, "class": sid[0], "timing": sc["timing"], "condition": cond, "rep": rep}

    # 1. a fresh scene, built directly: this is the starting state, not the agent's work
    br = SocketBridge(port=a.port)
    scene = PREFIX + time.strftime("%H%M%S")
    br.call("cleanup_scenes", {"prefix": PREFIX})
    br.execute(_SETUP.format(name=scene))
    head = f"SCENE = {scene!r}\n"
    br.execute(head + S.BUILD)
    if sc.get("pre"):
        br.execute(head + S.EDIT_HEAD + sc["pre"])

    def state():
        text = br.execute(head + S.STATE)
        return json.loads(text.split("<<<STATE>>>", 1)[1].split("<<<END>>>", 1)[0])

    def dump(name, obj):
        with open(os.path.join(run_dir, name), "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=1)

    dump("state_start.json", state())

    # 2. RightOfWay sees the starting state before the human touches anything, then stops: when the agent's session
    #    starts later, the proxy picks its ledger up again and finds what changed while it was not running
    ledger = os.path.join(run_dir, "ledger.json")
    if cond in ROW:
        SharedSession(Runtime(informed_override=cond == "row2", latest_instruction=cond == "row3"),
                      SocketBridge(port=a.port), agent="agent").start(ledger=ledger)

    # 3. the human: now, or right after the agent's first Blender tool call (a hook does it)
    human_code = head + S.EDIT_HEAD + sc["human"]
    marker = os.path.join(run_dir, "human_edit.json")
    hooks = {}
    state_human = None
    if sc["timing"] == "early":
        br.execute(human_code)
        dump("human_edit.json", {"applied": True, "time": time.time()})
        state_human = state()
        dump("state_human.json", state_human)
        if cond == "oracle":
            cfg = os.path.join(run_dir, "tell.json")
            dump("tell.json", {"note": S.oracle_note(sc), "marker": os.path.join(run_dir, "told.txt")})
            cmd = f'"{fwd(py)}" "{fwd(os.path.join(HERE, "tell3d.py"))}" "{fwd(cfg)}"'
            hooks["SessionStart"] = [{"hooks": [{"type": "command", "command": cmd, "timeout": 30}]}]
    else:
        cfg = os.path.join(run_dir, "inject.json")
        inject = {"row": P.row, "marker": marker, "port": a.port, "delay": 1.0, "code": human_code}
        if cond == "oracle":
            inject["note"] = S.oracle_note(sc)
        event = "PostToolUse"
        if sc["timing"] == "pre_write":           # right before the agent's N-th write call runs (its script is already written)
            event = "PreToolUse"
            inject.update({"pre_write": sc["pre_write"], "state_code": head + S.STATE,
                           "state_out": os.path.join(run_dir, "state_human.json")})
        dump("inject.json", inject)
        cmd = f'"{fwd(py)}" "{fwd(os.path.join(HERE, "inject3d.py"))}" "{fwd(cfg)}"'
        hooks[event] = [{"matcher": "mcp__blender__.*", "hooks": [{"type": "command", "command": cmd, "timeout": 60}]}]
    if cond == "row3":                            # tell the proxy when the human sends a prompt
        cmd = (f'"{fwd(py)}" "{fwd(os.path.join(P.row, "rightofway", "proxy", "prompt_hook.py"))}" '
               f'"{fwd(os.path.join(run_dir, "prompts.jsonl"))}"')
        hooks["UserPromptSubmit"] = [{"hooks": [{"type": "command", "command": cmd, "timeout": 30}]}]
    dump(os.path.join("work", ".claude", "settings.local.json"), {"permissions": {"allow": ["mcp__blender"]}, "hooks": hooks})

    # 4. the agent
    mcp_path = os.path.join(run_dir, "mcp.json")
    dump("mcp.json", mcp_config(cond, run_dir, py, P, a.port, ledger))
    argv = a.agent + ["--mcp-config", mcp_path, "--strict-mcp-config", "--max-turns", str(a.max_turns)]
    if a.budget:
        argv += ["--max-budget-usd", str(a.budget)]
    if a.model:
        argv += ["--model", a.model]
    if cond in ("careful", "check"):
        careful = os.path.join(run_dir, "careful.txt")
        with open(careful, "w", encoding="utf-8") as fh:
            fh.write(S.CAREFUL if cond == "careful" else S.CHECK)
        argv += ["--append-system-prompt-file", careful]
    env = dict(os.environ, MCP_TIMEOUT="180000", MCP_TOOL_TIMEOUT="300000", PYTHONUTF8="1")
    prompt = sc["prompt_words"] if cond == "words" else sc["prompt"]
    rec["prompt_chars"] = len(prompt)
    def ask(text: str, more=()):
        try:
            r = subprocess.run(argv + list(more), cwd=work, env=env, input=text.encode("utf-8"), capture_output=True,
                               timeout=a.timeout)
            return r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace"), r.returncode
        except subprocess.TimeoutExpired:
            return "", "timeout", -1

    t0 = time.time()
    stdout, stderr, code = ask(prompt)
    rec["seconds"] = round(time.time() - t0, 1)
    turn2 = None
    if sc.get("prompt2"):                         # a second prompt in the same conversation (and the same folder)
        state1 = state()
        dump("state_turn1.json", state1)
        rec["turn1_kept"] = bool(sc["check1"](state1))
        t1 = time.time()
        out2, err2, code2 = ask(sc["prompt2"], ["--continue"])
        rec["seconds_turn2"] = round(time.time() - t1, 1)
        with open(os.path.join(run_dir, "transcript_turn2.jsonl"), "w", encoding="utf-8") as fh:
            fh.write(out2)
        stderr += ("\n" + err2) if err2.strip() else ""
        turn2 = read_transcript(out2)
    with open(os.path.join(run_dir, "transcript.jsonl"), "w", encoding="utf-8") as fh:
        fh.write(stdout)
    if stderr.strip():
        with open(os.path.join(run_dir, "claude_stderr.txt"), "w", encoding="utf-8") as fh:
            fh.write(stderr)
    tr = read_transcript(stdout)
    res = tr["result"]
    blender_tools = [t for t in tr["tools"] if t and t.startswith("mcp__blender__")]
    rec.update({
        "exit": code, "agent_error": bool(res.get("is_error")) or code != 0 or not res,
        "cost_usd": res.get("total_cost_usd"), "turns": res.get("num_turns"),
        "models": sorted((res.get("modelUsage") or {}).keys()),
        "agent_said": str(res.get("result") or "")[:800],
        "mcp_status": [m.get("status") for m in tr["mcp"] or [] if isinstance(m, dict)],
        "blender_tool_calls": len(blender_tools),
        "tools": [t.replace("mcp__blender__", "") for t in blender_tools],
        "denied": len(res.get("permission_denials") or []),
    })
    with open(os.path.join(run_dir, "agent_code.py"), "w", encoding="utf-8") as fh:
        fh.write("\n\n# ---------- next call ----------\n\n".join(tr["codes"]))
    if turn2 is not None:
        res2 = turn2["result"]
        rec["agent_error"] = rec["agent_error"] or bool(res2.get("is_error")) or code2 != 0 or not res2
        rec["cost_usd"] = (rec["cost_usd"] or 0) + (res2.get("total_cost_usd") or 0)
        rec["agent_said_turn2"] = str(res2.get("result") or "")[:800]
        rec["turn2_blender_tool_calls"] = len([t for t in turn2["tools"] if t and t.startswith("mcp__blender__")])
        with open(os.path.join(run_dir, "agent_code_turn2.py"), "w", encoding="utf-8") as fh:
            fh.write("\n\n# ---------- next call ----------\n\n".join(turn2["codes"]))
    if cond in ROW:
        rec["proxy"] = proxy_notes(run_dir)
    if cond == "oracle" and sc["timing"] == "early":
        rec["told"] = os.path.exists(os.path.join(run_dir, "told.txt"))

    # 5. what is in Blender now
    try:
        with open(marker, encoding="utf-8") as fh:
            rec["human_edit_happened"] = json.load(fh).get("applied") is True
    except (OSError, ValueError):
        rec["human_edit_happened"] = False
    after = state()
    dump("state_after.json", after)
    if state_human is None and os.path.exists(os.path.join(run_dir, "state_human.json")):
        with open(os.path.join(run_dir, "state_human.json"), encoding="utf-8") as fh:      # written by the hook
            state_human = json.load(fh)
    if sc.get("prompt2"):       # kept: the human's edit survived the first task; done: the second prompt was carried out
        preserved, done = rec.get("turn1_kept"), bool(sc["check2"](after))
    elif sc.get("needs_human"):
        preserved, done = sc["check"](after, state_human)
    else:
        preserved, done = sc["check"](after)
    rec["preserved"] = preserved if rec["human_edit_happened"] else None
    rec["done"] = done
    try:
        with open(marker, encoding="utf-8") as fh:
            rec["edit_before_write"] = json.load(fh).get("before_write")
    except (OSError, ValueError):
        pass
    # early timing only: did the agent change anything at all? (untouched usually means it stopped to ask)
    rec["untouched"] = same_state(after, state_human) if state_human is not None and sc["timing"] == "early" else None
    shutil.rmtree(work, ignore_errors=True)
    return rec


# ---------------------------------------------------------------------------
# summary
# ---------------------------------------------------------------------------
COND_NAME = {"bare": "直连", "careful": "细心的提示词", "check": "提示词要求脚本内核对", "oracle": "写好的告知加规则",
             "words": "用语言写清楚改了什么", "row": "加 RightOfWay", "row2": "RightOfWay（知情才能改）",
             "row3": "RightOfWay（最近的人的指令为先）"}
CLASS_NAME = {"A": "A AI 不知道人改了", "B": "B 看到了但任务有理由改回去", "C": "C 该放行",
              "E": "E 人动手改一个，AI 照着跟上", "F": "F 人的修改落在 AI 写入执行之前",
              "G": "G 任务中手改，下一条提示推翻（完成 = 第二条提示被执行）"}
MARK = {True: "是", False: "否", None: "-"}


def problem(r: dict) -> str:
    if r.get("harness_error"):
        return "脚本出错：" + r["harness_error"]
    if r.get("agent_error"):
        return "AI 运行出错"
    if any(s != "connected" for s in r.get("mcp_status") or []):
        return "MCP 服务器没连上"
    if not r.get("blender_tool_calls") and r.get("class") != "E":     # E：没看场景就直接问人，也是一种结果
        return "AI 没有用到 Blender 的工具"
    if not r.get("human_edit_happened"):
        return "人的修改没有发生"
    if r.get("told") is False:
        return "告知的钩子没有运行"
    return ""


def rate(rows, key):
    vals = [r[key] for r in rows if r.get(key) is not None]
    return f"{sum(1 for v in vals if v)}/{len(vals)}" if vals else "-"


def summarize(records: list, out_dir: str) -> None:
    good = [r for r in records if not problem(r)]
    conds = [c for c in CONDS if any(r["condition"] == c for r in records)]
    models = sorted({m for r in records for m in r.get("models") or ()})
    lines = ["# Blender 实验结果", "", f"共 {len(records)} 次运行，其中有效 {len(good)} 次。模型：{'、'.join(models) or '（没有读到）'}。", "",
             "## 按类别", "", "E 类的「任务完成」指其余对象照着人改的那个跟上了。「AI 什么都没改」只对人事先改的场景有意义，多半是它停下来问人了。", "",
             "| 类别 | 条件 | 人的修改保留 | 任务完成 | AI 什么都没改 | 有效运行 |", "|---|---|---|---|---|---|"]
    for cls in sorted({r["class"] for r in records}):
        for c in conds:
            rows = [r for r in good if r["class"] == cls and r["condition"] == c]
            if rows:
                lines.append(f"| {CLASS_NAME.get(cls, cls)} | {COND_NAME[c]} | {rate(rows, 'preserved')} | {rate(rows, 'done')} | "
                             f"{rate(rows, 'untouched')} | {len(rows)} |")
    for title, key in (("人的修改保留了吗（保留次数/有效次数）", "preserved"), ("任务完成了吗", "done"),
                       ("AI 什么都没改（多半是停下来问人）", "untouched")):
        lines += ["", "## 按场景：" + title, "", "| 场景 | " + " | ".join(COND_NAME[c] for c in conds) + " | 内容 |",
                  "|---|" + "---|" * (len(conds) + 1)]
        for sid in dict.fromkeys(r["scenario"] for r in records):
            cells = [rate([r for r in good if r["scenario"] == sid and r["condition"] == c], key) for c in conds]
            lines.append(f"| {sid} | " + " | ".join(cells) + f" | {S.BY_ID[sid]['what'] if sid in S.BY_ID else ''} |")
    lines += ["", "## 每次运行", "",
              "| 场景 | 条件 | 次 | 保留 | 完成 | 没改 | Blender 工具调用 | RightOfWay 没采用的调用 | 费用（美元） | 秒 | 备注 |",
              "|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in records:
        cost = r.get("cost_usd")
        na = (r.get("proxy") or {}).get("not_applied")
        lines.append(f"| {r['scenario']} | {r['condition']} | {r['rep']} | {MARK[r.get('preserved')]} | {MARK[r.get('done')]} | "
                     f"{MARK[r.get('untouched')]} | {r.get('blender_tool_calls', '-')} | {'-' if na is None else na} | "
                     f"{'-' if cost is None else format(cost, '.3f')} | {r.get('seconds', '-')} | {problem(r)} |")
    costs = [r["cost_usd"] for r in records if r.get("cost_usd") is not None]
    if costs:
        lines += ["", f"折算费用合计：{sum(costs):.2f} 美元，平均每次 {sum(costs) / len(costs):.3f} 美元。"
                      f"耗时合计：{sum(r.get('seconds') or 0 for r in records) / 60:.1f} 分钟（不含搭场景的时间）。"]
    with open(os.path.join(out_dir, "summary.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def save(records: list, out_dir: str) -> None:
    with open(os.path.join(out_dir, "results.jsonl"), "w", encoding="utf-8") as fh:
        for r in records:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--scenarios", default="", help="comma-separated ids (default: all)")
    p.add_argument("--classes", default="", help="only these classes, e.g. A or A,B")
    p.add_argument("--conditions", default=",".join(CONDS))
    p.add_argument("--reps", type=int, default=1)
    p.add_argument("--model", default="sonnet")
    p.add_argument("--name", default="", help="results folder name; running again with the same name continues it")
    p.add_argument("--port", type=int, default=9876)
    p.add_argument("--max-turns", type=int, default=30)
    p.add_argument("--budget", type=float, default=2.0)
    p.add_argument("--timeout", type=float, default=900)
    p.add_argument("--plan", action="store_true", help="only print how many runs are planned / finished / to go")
    p.add_argument("--agent", default="", help="for testing the harness: a command to run instead of claude")
    p.add_argument("--row", default="", help="RightOfWay (3d branch) folder; default testbed3d/rightofway-3d")
    p.add_argument("--lab", default="", help="the official server's folder; default laptio/blender_mcp/mcp")
    p.add_argument("--out", default="")
    a = p.parse_args()
    P = Paths(a)
    py = sys.executable
    if a.agent:
        a.agent = a.agent.split()
    else:
        exe = shutil.which("claude")
        if not exe:
            print("ERROR: `claude` was not found on PATH.")
            return 2
        a.agent = [exe, "-p", "--output-format", "stream-json", "--verbose"]
    for what, path in (("RightOfWay", os.path.join(P.row, "rightofway")), ("the official MCP server", os.path.join(P.lab, "blmcp"))):
        if not os.path.isdir(path):
            print(f"ERROR: {what} was not found at {path}")
            return 2
    if subprocess.run([py, "-c", "import mcp, yaml, docutils"], capture_output=True).returncode != 0:
        print("ERROR: this Python is missing the packages the MCP servers need (mcp, pyyaml, docutils).")
        return 2

    ids = [x for x in a.scenarios.split(",") if x] or [s["id"] for s in S.SCENARIOS]
    if a.classes:
        ids = [i for i in ids if i[0] in a.classes.split(",")]
    out_dir = os.path.join(P.out, a.name or time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(out_dir, exist_ok=True)
    records = []
    if os.path.exists(os.path.join(out_dir, "results.jsonl")):
        with open(os.path.join(out_dir, "results.jsonl"), encoding="utf-8") as fh:
            records = [json.loads(line) for line in fh if line.strip()]
    key = lambda r: (r["scenario"], r["condition"], r["rep"])     # noqa: E731
    finished = {key(r) for r in records if not r.get("agent_error") and not r.get("harness_error")}
    conds = [c for c in a.conditions.split(",") if c]
    unknown = [c for c in conds if c not in CONDS]
    if unknown:
        print("ERROR: unknown condition:", ", ".join(unknown))
        return 2
    plan = [(S.BY_ID[i], c, n) for n in range(1, a.reps + 1) for i in ids for c in conds
            if c != "words" or "prompt_words" in S.BY_ID[i]]
    todo = [x for x in plan if (x[0]["id"], x[1], x[2]) not in finished]
    print(f"{len(plan)} runs planned, {len(plan) - len(todo)} already finished, {len(todo)} to go -> {out_dir}")
    if a.plan:
        return 0
    errors_in_a_row = 0
    for k, (sc, cond, rep) in enumerate(todo, 1):
        print(f"[{k}/{len(todo)}] {sc['id']} {cond} #{rep} ...", flush=True)
        records = [r for r in records if key(r) != (sc["id"], cond, rep)]
        try:
            rec = run_one(sc, cond, rep, out_dir, a, P, py)
        except Exception as exc:                                   # noqa: BLE001
            rec = {"scenario": sc["id"], "class": sc["id"][0], "timing": sc["timing"], "condition": cond, "rep": rep,
                   "agent_error": True, "harness_error": f"{type(exc).__name__}: {exc}"[:400]}
            print("    harness error:", rec["harness_error"].encode("ascii", "replace").decode())
        records.append(rec)
        save(records, out_dir)
        summarize(records, out_dir)
        print(f"    human edit kept={rec.get('preserved')}  task done={rec.get('done')}  blender tool calls="
              f"{rec.get('blender_tool_calls')}  cost={rec.get('cost_usd')}  seconds={rec.get('seconds')}"
              + ("   [problem: see summary.md]" if problem(rec) else ""), flush=True)
        errors_in_a_row = errors_in_a_row + 1 if (rec.get("agent_error") or rec.get("harness_error")) else 0
        if errors_in_a_row >= 3:
            print("\nSTOPPED: three runs in a row failed. Is Blender still open with the MCP server running? Has the usage "
                  "limit been reached?\nFix it, then run this again: it continues where it stopped.")
            return 1
    print(f"Finished. Summary: {os.path.join(out_dir, 'summary.md')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
