# /// script
# requires-python = ">=3.12"
# dependencies = ["pyyaml>=6"]
# ///
"""Plan a run, or turn Harbor's results into site/results.json.

    score.py plan runs/pilot.yaml
    score.py export jobs/round1 jobs/round2 [--out file]    (several jobs are scored together)

Only numbers leave the jobs folder: no transcripts, commands or keys.
"""

import json
import math
import statistics
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Dollars per million tokens: input, output, cache read, 5-minute and 1-hour cache write.
# Used only when Harbor couldn't price an attempt. Checked 2026-12-29 at
# https://platform.claude.com/docs/en/about-claude/pricing
PRICES = {"claude-opus-5-6": (4, 20, 0.20, 5, 8), "claude-sonnet-5-6": (2, 10, 0.10, 2.50, 4)}
WEB_SEARCH = 0.01  # each


def wilson(passes, n, z=1.96):
    """95% range for a pass rate. Behaves sensibly for small n and for 0% or 100%."""
    if not n:
        return None
    p, d = passes / n, 1 + z * z / n
    mid = (p + z * z / (2 * n)) / d
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [max(0.0, mid - half), min(1.0, mid + half)]


def seconds(span):
    if not span or not span.get("started_at") or not span.get("finished_at"):
        return None
    start, end = (datetime.fromisoformat(span[k].replace("Z", "+00:00")) for k in ("started_at", "finished_at"))
    return (end - start).total_seconds()


def cost_from_log(log):
    """Price an attempt from the token totals in Claude Code's last result, or None."""
    last = None
    try:
        for line in log.read_text(errors="replace").splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict) and event.get("type") == "result":
                last = event
    except OSError:
        return None
    if not last or not last.get("modelUsage"):
        return None
    total = 0.0
    for model, u in last["modelUsage"].items():
        price = PRICES.get(model.split("[")[0])
        if price:
            # Cache writes with no reported lifetime are priced as 5-minute ones.
            long = u.get("cacheCreationEphemeral1hInputTokens", 0)
            short = u.get("cacheCreationInputTokens", 0) - long
            total += (u["inputTokens"] * price[0] + u["outputTokens"] * price[1]
                      + u.get("cacheReadInputTokens", 0) * price[2] + short * price[3] + long * price[4]) / 1e6
            total += u.get("webSearchRequests", 0) * WEB_SEARCH
        elif u.get("costBasis") != "unknown" and u.get("costUSD") is not None:
            total += u["costUSD"]
        else:
            return None
    return total


def read_attempt(result):
    """One Harbor result -> one row. outcome is pass, fail or invalid.

    Invalid means we never got a fair grade (sandbox, API or grader failure).
    It is reported but never counted against the model.
    """
    info = result["agent_info"]
    model = (info.get("model_info") or {}).get("name") or info["name"]
    rewards = (result.get("verifier_result") or {}).get("rewards") or {}
    reward = rewards.get("reward")
    if not result.get("reward_valid") or reward is None:
        outcome = "invalid"
    else:
        outcome = "pass" if reward >= 1 else "fail"
    return {
        "model": model.split("/")[-1],
        "task": result["task_name"].split("/")[-1],
        "outcome": outcome,
        "cost_usd": (result.get("agent_result") or {}).get("cost_usd"),
        "seconds": seconds(result.get("agent_execution")),
        "error": (result.get("exception_info") or {}).get("exception_type"),
        "started_at": result.get("started_at") or "",
    }


def summarize(attempts, tries):
    models, tasks = sorted({a["model"] for a in attempts}), sorted({a["task"] for a in attempts})
    cells = defaultdict(list)
    for a in sorted(attempts, key=lambda a: a["started_at"]):
        cells[a["model"], a["task"]].append(a)
    rows = []
    for model in models:
        mine = [a for t in tasks for a in cells[model, t]]
        graded = [a for a in mine if a["outcome"] != "invalid"]
        passes = sum(a["outcome"] == "pass" for a in graded)
        # Consistency is only fair on tasks where every planned try was graded.
        full = []
        for t in tasks:
            got = [a["outcome"] == "pass" for a in cells[model, t] if a["outcome"] != "invalid"]
            if len(got) >= tries:
                full.append(got)
        # Invalid attempts cost money too, so they stay in the bill.
        costs = [a["cost_usd"] for a in mine]
        cost = sum(costs) if costs and None not in costs else None
        times = [a["seconds"] for a in graded if a["seconds"] is not None]
        rows.append({
            "model": model,
            "graded": len(graded), "passed": passes, "invalid": len(mine) - len(graded),
            "pass_rate": passes / len(graded) if graded else None,
            "pass_rate_range": wilson(passes, len(graded)),
            "complete_tasks": len(full),
            "solved_every_time": sum(all(g) for g in full),
            "solved_at_least_once": sum(any(g) for g in full),
            "cost_usd": cost,
            "cost_per_solve_usd": cost / passes if cost is not None and passes else None,
            "median_seconds": statistics.median(times) if times else None,
        })
    rows.sort(key=lambda r: (-(r["solved_every_time"] / r["complete_tasks"] if r["complete_tasks"] else -1),
                             -(r["pass_rate"] if r["pass_rate"] is not None else -1), r["model"]))
    return {
        "tries": tries, "tasks": tasks, "models": rows,
        "attempts": {m: {t: [{k: a[k] for k in ("outcome", "cost_usd", "seconds", "error")}
                             for a in cells[m, t]] for t in tasks} for m in models},
    }


def restarted(job, results):
    """Harbor deletes an attempt it restarts, but keeps its cost in the job total."""
    total = job / "result.json"  # missing if the job stopped very early
    stats = json.loads(total.read_text())["stats"] if total.is_file() else {}
    kept = sum((r.get("agent_result") or {}).get("cost_usd") or 0 for r in results)
    return {"attempts": stats.get("n_retries") or 0, "cost_usd": max(0.0, (stats.get("cost_usd") or 0) - kept)}


def load(job):
    """Attempts of one finished or partly finished job, its planned tries and what restarts cost."""
    config = json.loads((job / "config.json").read_text())
    paths = sorted(job.glob("*/result.json"))
    results = [json.loads(p.read_text()) for p in paths]
    attempts = [read_attempt(r) for r in results]
    for a, path in zip(attempts, paths):
        if a["cost_usd"] is None:
            a["cost_usd"] = cost_from_log(path.parent / "agent" / "claude-code.txt")
    return attempts, config.get("n_samples") or config.get("n_attempts") or 1, restarted(job, results)


def export(job_dirs, out=None, page=ROOT / "site" / "results.json"):
    """Score jobs together. Without out, replaces the page's results only if they show reliability."""
    jobs = [Path(j) for j in job_dirs]
    loaded = [load(j) for j in jobs]
    attempts = [a for got, _, _ in loaded for a in got]
    if not attempts:
        sys.exit(f"No finished attempts in {', '.join(map(str, jobs))}")
    tries = sum(n for _, n, _ in loaded)
    lost_attempts = {k: sum(r[k] for _, _, r in loaded) for k in ("attempts", "cost_usd")}
    data = {"run": "+".join(j.name for j in jobs), "sample": False,
            "date": max(a["started_at"] for a in attempts)[:10], "restarted": lost_attempts,
            **summarize(attempts, tries)}
    if out is None:
        repeated = tries > 1 and any(m["complete_tasks"] for m in data["models"])
        out = page if repeated else jobs[0] / "summary.json"
    out.write_text(json.dumps(data, indent=1) + "\n")
    for r in data["models"]:
        cost = "cost unknown" if r["cost_usd"] is None else f"${r['cost_usd']:.2f}"
        print(f"{r['model']}: {r['passed']}/{r['graded']} passed, {r['solved_every_time']}/{r['complete_tasks']} "
              f"tasks solved every time, {r['invalid']} not graded, {cost}")
        for outcome, label in (("fail", "failed"), ("invalid", "not graded")):
            hit = [t for t, tries_ in data["attempts"][r["model"]].items() if any(a["outcome"] == outcome for a in tries_)]
            if hit:
                print(f"  {label} at least once: {', '.join(hit)}")
    # Harbor counts its own retries, but not attempts redone by continuing a stopped run.
    lost = data["restarted"]
    if lost["attempts"] or lost["cost_usd"] >= 0.005:
        print(f"Attempts that were stopped or restarted cost ${lost['cost_usd']:.2f} on top of the costs above "
              f"({lost['attempts']} automatic retries)")
    print(f"Wrote {out}")


def plan(path):
    import yaml
    c = yaml.safe_load(Path(path).read_text())
    n = len(c["tasks"]) * c.get("n_samples", 1)
    print(f"{c['job_name']}: {len(c['tasks'])} tasks x {c.get('n_samples', 1)} tries")
    ceiling = 0.0
    for a in c["agents"]:
        cap = (a.get("kwargs") or {}).get("max_budget_usd")
        print(f"  {a.get('model_name') or a['name']}: {n} attempts" + (f", stops at ${cap} each" if cap else ""))
        if a["name"] == "claude-code":
            ceiling = math.inf if cap is None else ceiling + n * float(cap)
    print(f"Claude spending cap before retries: {'NONE SET' if ceiling == math.inf else f'${ceiling:.0f}'}")


if __name__ == "__main__":
    match sys.argv[1:]:
        case ["plan", path]:
            plan(path)
        case ["export", *jobs, "--out", out] if jobs:
            export(jobs, Path(out))
        case ["export", *jobs] if jobs:
            export(jobs)
        case _:
            sys.exit(__doc__)
