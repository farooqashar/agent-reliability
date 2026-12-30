# Agent reliability

Most leaderboards ask whether an AI coding agent can solve a task. This one asks whether it solves the task **every time**.

Each model gets several fresh attempts at the same coding tasks. The results page shows how many tasks it solved at least once, how many it solved on every try, and what each solved task cost.

> **Status:** no real run yet. The numbers in `site/results.json` are made up to show the layout, and the page says so.

## How it works

- **Tasks:** three software tasks from [Terminal-Bench 4.1](https://github.com/harbor-framework/terminal-bench), used unchanged and pinned to one commit. None are copied here.
- **Attempts:** [Harbor](https://github.com/laude-institute/harbor) starts each one in a new Docker cloud sandbox, runs Claude Code, then grades the result in a second clean sandbox.
- **Scoring:** `scripts/score.py` turns Harbor's results into `site/results.json`. Only numbers are published, never transcripts.
- **Page:** `site/index.html` is a static page with no build step.

## Run it

You need [uv](https://docs.astral.sh/uv/), a Docker account with Cloud Sandboxes turned on, and a Claude API key. Use a separate key with its own spending limit, because it is passed into each sandbox where the agent could read it.

1. Create a [Docker personal access token](https://docs.docker.com/security/access-tokens/personal-access-tokens/) with the **Cloud Sandboxes** permission.
2. Run `cp .env.example .env` and fill in the three values. Git ignores `.env`.
3. Run `./run.sh check`. It tests the setup with the benchmark's own solutions and uses no Claude tokens. All three should pass.
4. Run `./run.sh pilot`. It shows the number of attempts and the spending cap, then waits for you to type `yes`.
5. For the full run, start with `./run.sh candidates`. It tries 24 tasks with the benchmark's own solutions, uses no Claude tokens, and lists any task that can't be graded. Then `./run.sh round1` gives each of the 20 chosen tasks one try per model, to measure the cost. `./run.sh round2` and `./run.sh round3` add two more tries each, and all rounds are scored together.
6. Run `python3 -m http.server -d site` and open http://localhost:8000.

If a run is interrupted, run the same command again. It keeps the finished attempts, does the missing ones, and redoes any that were stopped or lost connection.

## Rules for counting

- An attempt passes only if every test for the task passes.
- Running out of time or reaching the $8 cap is graded like any other attempt, so unfinished work usually counts as a fail. The pilot allows 2 hours per attempt instead of the benchmark's 8, so its scores can't be compared with the official leaderboard.
- Sandbox, API and grader failures are shown but don't count for or against a model. Their cost still counts. Harbor restarts some of them and deletes the first try, so that cost is shown separately, not per model.
- "Solved every time" only includes tasks where every planned attempt was graded.
- Three tasks are enough to test the setup, not to draw conclusions about models.

## Develop

```sh
uv run --with pytest pytest
python3 scripts/sample.py   # restore the example data
```
