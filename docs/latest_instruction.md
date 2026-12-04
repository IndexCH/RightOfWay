# The most recent human instruction wins

How the MCP proxy (`python -m rightofway.proxy`) treats what the human changed. This is the default policy
(`--policy latest`). The rule lives in `rightofway/core/rules.py` (`may_override`).

## The rule

A human gives instructions in two ways: a prompt, and an edit made by hand in the application. Both go on one
timeline, and the later one wins.

An agent's write is not a new instruction. The agent is carrying out a prompt, so its write is as old as that
prompt, however late it actually lands.

| The human's hand edit, compared with the prompt the agent is carrying out | Result |
|---|---|
| The edit is newer (made while the agent was working) | The agent cannot change it in this task, even after it has been told about it. A write composed from an older view is put back, the rest of the script takes effect, and the agent is told why. It may become changeable after the human's next prompt. |
| The edit is older (made before the prompt) | Once the agent has been told about the edit, it may change it. Whether to do so is left to the agent, which knows what the prompt asks; the human is notified in the application when it does. |

Deletions follow the same rule: an object the human deleted during the task is not rebuilt in that task.

What the rule does not decide: whether a later, general prompt ("tidy the crown") is meant to cover an earlier,
specific edit (one leaf pulled out on purpose). The agent is told that the edit is the human's decision, and that
it should ask when the task seems to need changing it.

## How the proxy knows when a prompt was sent

- By default the start of the agent's session counts as a prompt. Whatever changed while RightOfWay was not running
  is older than it.
- For clients with a "user submitted a prompt" hook (Claude Code: `UserPromptSubmit`), run
  `python -m rightofway.proxy.prompt_hook <file>` from that hook and start the proxy with `--prompt-marker <file>`.
  Only the time is recorded, not the prompt's text.

At the first tool call after a new prompt, the proxy first records the human's edits up to that moment (older than
the prompt); edits it sees after that are newer.

## The other policies

- `--policy informed`: the agent may change a human edit once it has been told about it, whenever it was made.
  Only edits it has not seen yet are held. Superseded: "the agent knows about it" is not "the human agreed".
- `--policy strict`: nothing the human changed can be changed until the human hands it back. The original
  behaviour; in experiments it blocked a task the human had explicitly asked for.

Code that builds a `Runtime()` directly keeps the original behaviour unless it passes `latest_instruction=True`.

## What it was tested on

`experiments/blender_rounds/` has the harness, the scenarios and the result summaries (real model, Blender 5.3,
the official Blender MCP add-on). The write-up is `docs/experiments.md` on the `main` branch.
