# Agent reliability

Most leaderboards ask whether an AI coding agent can solve a task. This one asks whether it solves the task **every time**.

Each model gets several fresh attempts at the same coding tasks. The results page shows how many tasks it solved at least once, how many it solved on every try, and what each solved task cost.

**[See the results](https://farooqashar.github.io/agent-reliability/)**

> **Results:** 20 tasks, three models, five tries each, run on 29 and 30 December 2026. See `site/results.json`, or `results/` for each round.

## How it works

- **Tasks:** 20 tasks from [Terminal-Bench 4.1](https://github.com/harbor-framework/terminal-bench), used unchanged and pinned to one commit. None are copied here.
- **Attempts:** [Harbor](https://github.com/laude-institute/harbor) starts each one in a new Docker cloud sandbox, runs Claude Code, then grades the result in a second clean sandbox.
- **Scoring:** `scripts/score.py` turns Harbor's results into `site/results.json`. Only numbers are published, never transcripts.
- **Page:** `site/index.html` is a static page with no build step. The **Publish page** workflow puts it on GitHub Pages when it changes on `main`.

## Run it

You need [uv](https://docs.astral.sh/uv/), a Docker account with Cloud Sandboxes turned on, and a Claude API key. Use a separate key with its own spending limit, because it is passed into each sandbox where the agent could read it.

1. Create a [Docker personal access token](https://docs.docker.com/security/access-tokens/personal-access-tokens/) with the **Cloud Sandboxes** permission.
2. Run `cp .env.example .env` and fill in the three values. Git ignores `.env`.
3. Run `./run.sh check`. It tests the setup with the benchmark's own solutions and uses no Claude tokens. All three should pass.
4. Run `./run.sh pilot`. It shows the number of attempts and the spending cap, then waits for you to type `yes`.
5. For the full run, start with `./run.sh candidates`. It tries 24 tasks with the benchmark's own solutions, uses no Claude tokens, and lists any task that can't be graded. Then `./run.sh round1` gives each of the 20 chosen tasks one try per model, to measure the cost. `./run.sh round2` to `round5` each add one more try with the same settings. `score.py page` scores the rounds together for the page, as in `uv run scripts/score.py page results/round*.json`.
6. Run `python3 -m http.server -d site` and open http://localhost:8000.

### Without your computer

The **Run benchmark** workflow does the same on GitHub's machines, which are free for public repositories. Add the three values as [repository secrets](https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-secrets), then start it from the Actions tab. It saves only the scores, on a branch named `scores-` and the run's number. Transcripts are deleted with the machine.

A round cut off at GitHub's time limit keeps its finished attempts, but can't be continued there.

### Interrupted runs

On your own computer, if a run is interrupted, run the same command again. It keeps the finished attempts, does the missing ones, and redoes any that were stopped or lost connection.

## Rules for counting

- An attempt passes only if every test for the task passes.
- Running out of time or reaching the $8 cap is graded like any other attempt, so unfinished work usually counts as a fail. Runs here allow 2 hours per attempt instead of the benchmark's 8, so their scores can't be compared with the official leaderboard.
- Sandbox, API and grader failures are shown but don't count for or against a model. Their cost still counts. Harbor restarts some of them and deletes the first try, so that cost is shown separately, not per model.
- "Solved every time" only includes tasks where every planned attempt was graded.
- Twenty tasks are enough to see large gaps between models, not small ones.

## Develop

```sh
uv run --with pytest pytest
python3 scripts/sample.py   # restore the example data
```
