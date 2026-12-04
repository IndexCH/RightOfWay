# RightOfWay

**When a human and AI agents edit the same project at the same time, the human's intent has the right of way.**

RightOfWay sits between an AI coding agent and your files. You keep working in your editor and never do anything for its sake: no locks, no "hand back" command, no commit to release your lines. It reads your intent from what you tell the agent and from the edits you make by hand, and uses it in two directions:

- **Defense.** An agent may not undo or contradict what you decided. Its edits are checked before they are written.
- **Offense.** When you pause, it may offer to finish what you started. Nothing runs unless you approve.

It works with [Claude Code](https://code.claude.com) through hooks and, on a separate branch, with applications driven through MCP (Blender so far). Status: research preview.

[中文说明](README.zh-CN.md)

## Architecture

```mermaid
flowchart TD
    H["You, in your editor"] -->|direct, never blocked| F[("Project files")]
    A["AI agent"] --> K["Hooks<br/>before and after every agent action"]
    K -->|allowed edits only| F
    K -->|touches what you decided?| J["Intent judge"]
    W["Watcher"] -->|you paused| P["Proposer"]
    P -->|offer| H
    H -->|approve| X["Executor"]
    X --> K
    K <--> S[("Ledger + intent record")]
    W <--> S
```

| Layer | Where | What it does |
|---|---|---|
| Core | `rightofway/core` | The rules and the ledger. Knows nothing about code or any particular agent. |
| Intent layer | `rightofway/layers` | The intent record, the judge (defense), the proposer (offense). |
| Code adapter | `rightofway/code` | Claude Code hooks, line-level tracking of files, the watcher. |

**Core.** The ledger records who last changed each line. Agent edits pass through RightOfWay; any other change on disk is yours. One table decides whether an agent may change a line: lines you changed are off limits until released, and another agent's lines must be read before they are changed. See [docs/core.md](docs/core.md).

**Intent record.** One append-only log per project: what you said, what you changed by hand, what was inferred, what you approved and rejected. Both halves read it, and you can open it to see what RightOfWay currently believes you want.

## What it does

### Defense

When an agent's edit would touch lines you changed:

- If the agent has not read your version, the edit is refused outright.
- Otherwise a model judges one narrow question: does this edit undo or contradict what you decided? If not, it is allowed, your version is backed up, and you get a one-line notice. If so, or if the judge is unsure, it is refused and the agent is told why.

A decision stays protected after its lines change hands: the judge attaches checkable anchors to it (a value, a name), and any later edit that breaks an anchor is judged again.

### Offense

`python -m rightofway.code watch` stays running. After you make edits and stop for a few seconds, a read-only model looks at what you changed and at the rest of the project, and decides whether to offer a task: finishing a rename, updating callers, fixing an error your change introduced. When the direction is unclear it offers a few options. You approve or ignore it; an approved task is carried out by an ordinary agent session, under the same defense.

Details of both: [docs/intent.md](docs/intent.md).

### In an application

Through MCP, an agent changes an application by sending it scripts, and nothing on that path checks whether the scene still looks the way the agent last saw it. On the branch [`3d-pending`](https://github.com/IndexCH/RightOfWay/tree/3d-pending), RightOfWay runs in front of the application's MCP server (Blender so far) and settles conflicts by one rule: **the most recent human instruction wins**, where an instruction is a prompt or an edit you made by hand. An agent's write is as old as the prompt it is carrying out. So an edit you make while the agent is working cannot be overwritten in that task, even by a script the agent had already written; an edit you made before your prompt can be changed when the prompt asks for it, and you are told.

Details: [docs/latest_instruction.md](https://github.com/IndexCH/RightOfWay/blob/3d-pending/docs/latest_instruction.md) on that branch.

## Evidence

Controlled runs with a real model (Claude Sonnet) and a script playing the human; the same task with and without RightOfWay. A cell is "your edit survived / runs".

| Situation | Without | With |
|---|---|---|
| Code (Flask): the task gives the agent a reason to undo your edit | 5/36 | 36/36 |
| Blender: you edited while no agent was running | 0/12 | 12/12 |
| Blender: you edit right before the agent's write runs | 0/12 | 12/12 |
| Blender: tasks that should go through still do | 12/12 | 12/12 |

The scale is small: a few scenarios, one model, a scripted human. A prompt can do part of this (a static rule matches the first row; a prompt that makes the agent compare before writing gets 10/12 in the third). The full tables, what did not work, and the limits are in [docs/experiments.md](docs/experiments.md).

## Quick start

Requires Python 3.10+ and Claude Code, logged in.

```bash
git clone https://github.com/IndexCH/RightOfWay && cd RightOfWay
pip install -e .

cd /path/to/your/project
python -m rightofway.code install     # defense: adds hooks for this project
python -m rightofway.code watch       # offense: run in a second terminal
```

Turn on auto-save in your editor, since only saved changes are visible. Commands, configuration and limits: [docs/code.md](docs/code.md).

## Documentation

- [docs/core.md](docs/core.md): the rules, the ledger, the invariants
- [docs/code.md](docs/code.md): the Claude Code integration and its commands
- [docs/intent.md](docs/intent.md): defense and offense in detail, what has been verified, known limits
- [docs/experiments.md](docs/experiments.md): the experiments with a real model, in code and in Blender
- [docs/research](docs/research): related work

## Status

A research preview by one author. The rules and the plumbing are covered by automated tests (`python -m pytest`). The model-driven parts have been measured in small controlled experiments ([docs/experiments.md](docs/experiments.md)).

Support for applications is on the branch [`3d-pending`](https://github.com/IndexCH/RightOfWay/tree/3d-pending). The Blender path there is verified with Blender 5.3 and the official Blender MCP add-on; it has not been moved onto the core on `main` yet, and the Unity path has not been re-tested.

## License

Apache-2.0
