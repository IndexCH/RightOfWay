# RightOfWay

**When a human and AI agents edit the same project at the same time, the human's intent has the right of way.**

RightOfWay sits between an AI coding agent and your files. You keep working in your editor and never do anything for its sake: no locks, no "hand back" command, no commit to release your lines. It reads your intent from what you tell the agent and from the edits you make by hand, and uses it in two directions:

- **Defense.** An agent may not undo or contradict what you decided. Its edits are checked before they are written.
- **Offense.** When you pause, it may offer to finish what you started. Nothing runs unless you approve.

It works with [Claude Code](https://code.claude.com) through hooks. Status: research preview.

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
- [docs/research](docs/research): related work

## Status

A research preview by one author. The rules and the plumbing are covered by automated tests (`python -m pytest`). The model-driven parts have been exercised by hand on a small project and have no accuracy numbers yet.

Support for Blender and Unity, where the project started, is on the branch [`3d-pending`](https://github.com/IndexCH/RightOfWay/tree/3d-pending) until it is re-verified against the current core.

## License

Apache-2.0
