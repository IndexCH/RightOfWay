# Blender experiments with a real model

A real model (through `claude -p`) works in an open Blender, while a script plays the human. The same task is run
under several conditions; afterwards the scene is read back and checked.

- `run3d.py`: the runner. `python experiments/blender_rounds/run3d.py --help` lists the options.
- `scenarios3d.py`: the scene, the 21 scenarios, the human's edits, the checks, and the prompt texts used by the
  prompt-only conditions.
- `inject3d.py`: the hook that plays the human, either after the agent's first look or right before one of its
  writes runs. `tell3d.py`: the hook for the "oracle" condition.
- `results/`: `results.jsonl` (one line per run) and `summary.md` for each round. The full transcripts of the runs
  are not in the repository.

Needs: Blender 5.1 or later, open, with the official Blender MCP add-on running; a checkout of the official
`blender_mcp` repository (pass its `mcp` folder with `--lab`); Claude Code, logged in; `pip install "mcp[cli]" pyyaml docutils`.

    python experiments/blender_rounds/run3d.py --lab /path/to/blender_mcp/mcp --name my-round \
        --classes F --conditions bare,careful,check,row3 --reps 3

| Round | Folder | Runs | What it compares |
|---|---|---|---|
| 1 | `results/round1` | 144 | no RightOfWay, a careful prompt, an oracle note, RightOfWay (strict) on classes A, B, C |
| 2 | `results/round2` | 72 | RightOfWay (informed) on A, B, C; class E: the human's hand edit as an instruction |
| 3 | `results/round3_parallel` | 54 | classes F, G: the human edits right before the agent's write runs; two prompts |
| regression | `results/regression` | 48 | the final policy (`latest`) on the scenarios of rounds 1 and 2 |

The summaries are in Chinese. The write-up in English is `docs/experiments.md` on the `main` branch; the rule the
final rounds test is in `docs/latest_instruction.md`.
