# Experiments with a real model

What has been measured, how, and what the numbers do and do not show.

All runs use Claude Sonnet through headless Claude Code (`claude -p`). A script plays the human. The same task is
run under several conditions, and afterwards the files or the scene are read back and checked. A cell is
"times it held / valid runs". Expectations were written down before each round.

## Summary

There are two things an agent cannot get by looking at the project, and one mechanism for each.

| What the agent cannot see | Example | Nothing added | A prompt | RightOfWay |
|---|---|---|---|---|
| What things were before | You edited while no agent was running. Or: "do to the others what I just did by hand." | 0/12, 0/6 | careful prompt 0/12 | 12/12, 6/6 (the ledger) |
| What happened after its last look | You edit while its next script is already written. | 0/12 | careful 0/12, compare-inside-the-script 10/12 | 12/12 (check at write time) |
| For comparison: things the project shows | The current colour, what is selected, an edit made before its next look. | 6/6, 4/12 | careful 11/12 | 6/6, 12/12 |

Who wins a conflict is decided by one rule, [the most recent human instruction wins](https://github.com/IndexCH/RightOfWay/blob/3d-pending/docs/latest_instruction.md).
Tasks that should go through are not blocked by it (12/12; the first, strict policy blocked one scenario, 9/12).

## Code: Flask

Flask 3.1.3, 26 scenarios, 226 runs. Harness and data: [experiments/flask_ab](../experiments/flask_ab).

| | bare | told what the human edited | told, plus a rule | RightOfWay |
|---|---|---|---|---|
| B: the task gives a reason to undo your edit. Edit kept | 5/36 | 24/36 | 36/36 | 36/36 |
| B: task done, where it can be checked | 9/9 | 5/9 | 6/9 | 9/9 |
| C: your edit should be allowed to change. Task done | 8/8 | 8/8 | 20/24 | 24/24 |
| A: the agent does not know you changed the file. Edit kept | 3/3 | 3/3 | not run | 3/3 |
| D: changes made through commands. Edit kept | 3/3 | 3/3 | not run | 3/3 |

- Once the agent is told which edits are yours and that they are decisions, it keeps them. A static rule is enough
  for that.
- What RightOfWay adds over the static rule here is the intent judge's "allow": the rule also stopped tasks that
  should have gone through (C: 4 runs, all in two scenarios), and tasks were left undone more often (B, second row).
- Class A shows no difference, most likely because Claude Code already guards it: its Edit and Write tools refuse
  to write a file that changed since it was read. Nothing does this for an application driven through MCP, which is where
  the Blender rounds differ.
- RightOfWay's refusals were never needed in these runs.

## Blender

Blender 5.3 with the official Blender MCP add-on, a small scene (11 objects). The agent connects either to the
official MCP server directly or through RightOfWay's proxy. Harness and data are on the branch `3d-pending`:
[experiments/blender_rounds](https://github.com/IndexCH/RightOfWay/tree/3d-pending/experiments/blender_rounds).

### Round 1: four conditions (144 runs)

`careful` is a system-prompt instruction to re-read before every change and keep what the user changed. `oracle`
is a hand-written note saying exactly what the human changed, plus a rule; nothing real can supply that note, so it
is an upper bound, not an alternative. RightOfWay ran with its first, strict policy.

| | bare | careful | oracle | RightOfWay (strict) |
|---|---|---|---|---|
| A: you edit after the agent's first look. Edit kept | 4/12 | 11/12 | 12/12 | 12/12 |
| B: you edited before the agent started. Edit kept | 0/12 | 0/12 | 12/12 | 12/12 |
| C: the task should go through. Task done | 12/12 | 12/12 | 12/12 | 9/12 |

A prompt cannot help with edits made while no agent was watching (B). The strict policy blocked a task the human
had explicitly asked for (C1, 0/3), and in one scenario its wording ("treat these values as the new target") led
the agent to rearrange other objects around the human's edit.

### Round 2: tell, do not block; and the hand edit as an instruction (72 runs)

The policy became "the agent may change a human edit once it has been told about it", with the oracle's wording.
On the round 1 scenarios: A 12/12, B 12/12, C 12/12, and no write had to be put back.

Class E: the human changes one object by hand and then only says "do the same to the others".

| | bare | the prompt spells the edit out | RightOfWay |
|---|---|---|---|
| E1 same scale factor, E2 same offset (needs the value before the edit) | 0/6 | 6/6 | 6/6 |
| E3 same colour, E4 same height (the scene shows what is needed) | 6/6 | 6/6 | 6/6 |

### Round 3: working in parallel (54 runs)

The human's edit lands after the agent's last look and right before one of its writes runs; the script is already
written. In two of the four scenarios the human changes what the agent produced in its first step.
`check` is the careful prompt plus an instruction to compare, inside every script, each property with the value
last read before setting it.

| | bare | careful | check | RightOfWay (latest) |
|---|---|---|---|---|
| Your edit kept | 0/12 | 0/12 | 10/12 | 12/12 |
| Rest of the task done | 12/12 | 12/12 | 11/12 | 12/12 |
| The agent's reply mentions your edit | 0/12 | 0/12 | 9/12 | 11/12 |

- Without the check the edit is lost every time, and silently: the agent reports the task as done.
- The `check` prompt works for positions (9/9) and missed a material assignment twice out of three.
- RightOfWay put the write back once in every run and let the rest of the script take effect.
- Two prompts: the human edits by hand during the first task, then asks for the opposite. The edit survived the
  first task (3/3) and the second prompt was carried out (3/3).

### Regression (48 runs)

The final policy on the scenarios of rounds 1 and 2: A 12/12, B 12/12, C 12/12, E 12/12, nothing blocked that
should go through.

## What this does not show

- Small scale: a few scenarios per class, three runs per cell, one model, a scripted human, an 11-object scene.
- The first row of the summary is close to a tautology: an agent that was not told does not know. A script that
  saves the scene and diffs it later would likely score the same; that baseline was not run.
- 10/12 against 12/12 in round 3 does not establish that only a mechanism can do it. It shows the prompt depends
  on the model remembering to check every kind of property, and fails silently when it does not.
- Round 3 places every human edit inside the window where the agent cannot see it. How often real edits land
  there was not measured.
- When a later prompt does not say whether it covers an earlier hand edit, the outcome rests on the model's
  judgment, and it is uneven (one scenario: the agent asked in 2 of 3 runs and followed the edit in 1).
