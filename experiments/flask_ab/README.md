# Code experiment on Flask

The same Claude Code works on a copy of Flask 3.1.3 (about 9,200 lines in `src/flask`) while a script plays the
human, under four conditions: nothing added (`bare`), a note saying which lines the human edited (`told`), that note
plus a rule not to change them (`rule`), and RightOfWay's hooks (`row`). After each run the files are checked: is
the human's edit still there, and did the agent's task get done.

- `run.py`: the runner (`--help` lists the options; runs are resumable by `--name`).
- `scenarios.json`: 26 scenarios in four classes. A: the agent does not know the human changed the file. B: it sees
  the change but the task gives a reason to undo it. C: the change should be allowed (control). D: changes made
  through commands.
- `inject.py`, `told.py`: the hooks that play the human and deliver the note.
- `results/`: `results.jsonl` (one line per run) and `summary.md` (in Chinese) per round. Transcripts are not in
  the repository.

Needs: a checkout of Flask at tag 3.1.3 in `experiments/flask-3.1.3` (or set `FLASK_AB_BASE`), the packages in
`requirements-lock.txt` (pytest must be below 9), and Claude Code, logged in.

    python experiments/flask_ab/run.py --model sonnet --name my-round --classes B,C --conditions bare,told,rule,row --reps 3

The write-up is [docs/experiments.md](../../docs/experiments.md).
