# /// script
# requires-python = ">=3.12"
# dependencies = ["pyyaml>=6"]
# ///
"""Plan a run, or turn Harbor's results into site/results.json.

    score.py plan runs/pilot.yaml
    score.py export jobs/round1             writes jobs/round1/summary.json
    score.py page round1.json round2.json   scores summaries together for the page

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
        # One lost to a dropped connection has no known cost, so the total is then a minimum.
        costs = [a["cost_usd"] for a in mine if a["cost_usd"] is not None]
        cost = sum(costs) if costs else None
        times = [a["seconds"] for a in graded if a["seconds"] is not None]
        rows.append({
            "model": model,
            "graded": len(graded), "passed": passes, "invalid": len(mine) - len(graded),
            "pass_rate": passes / len(graded) if graded else None,
            "pass_rate_range": wilson(passes, len(graded)),
            "complete_tasks": len(full),
            "solved_every_time": sum(all(g) for g in full),
            "solved_at_least_once": sum(any(g) for g in full),
            "cost_usd": cost, "unpriced": len(mine) - len(costs),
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


def read_json(path):
    """A file's contents, or None if it is missing or was cut off while being written."""
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return None
    except ValueError:
        print(f"Skipped {path}: it was cut off while being written.")
        return None


def restarted(job, results):
    """Harbor deletes an attempt it restarts, but keeps its cost in the job total."""
    stats = (read_json(job / "result.json") or {}).get("stats") or {}  # no file if the job stopped very early
    kept = sum((r.get("agent_result") or {}).get("cost_usd") or 0 for r in results)
    return {"attempts": stats.get("n_retries") or 0, "cost_usd": max(0.0, (stats.get("cost_usd") or 0) - kept)}


def report(data):
    for r in data["models"]:
        cost = "cost unknown" if r["cost_usd"] is None else f"${r['cost_usd']:.2f}" + ("+" if r["unpriced"] else "")
        print(f"{r['model']}: {r['passed']}/{r['graded']} passed, {r['solved_every_time']}/{r['complete_tasks']} "
              f"tasks solved every time, {r['invalid']} not graded, {cost}")
        for outcome, label in (("fail", "failed"), ("invalid", "not graded")):
            hit = [t for t, tries in data["attempts"][r["model"]].items() if any(a["outcome"] == outcome for a in tries)]
            if hit:
                print(f"  {label} at least once: {', '.join(hit)}")
    # Harbor counts its own retries, but not attempts redone by continuing a stopped run.
    lost = data["restarted"]
    if lost["attempts"] or lost["cost_usd"] >= 0.005:
        print(f"Attempts that were stopped or restarted cost ${lost['cost_usd']:.2f} on top of the costs above "
              f"({lost['attempts']} automatic retries)")


def export(job):
    """Write one job's scores to its own summary.json. The job may be finished or stopped partway."""
    job = Path(job)
    config = json.loads((job / "config.json").read_text())
    found = [(p, read_json(p)) for p in sorted(job.glob("*/result.json"))]
    paths, results = [p for p, r in found if r], [r for _, r in found if r]
    attempts = [read_attempt(r) for r in results]
    for a, path in zip(attempts, paths):
        if a["cost_usd"] is None:
            a["cost_usd"] = cost_from_log(path.parent / "agent" / "claude-code.txt")
    data = {"run": job.name, "sample": False,
            "date": max((a["started_at"] for a in attempts), default="")[:10], "restarted": restarted(job, results),
            **summarize(attempts, config.get("n_samples") or config.get("n_attempts") or 1)}
    out = job / "summary.json"
    out.write_text(json.dumps(data, indent=1) + "\n")
    report(data)
    print(f"Wrote {out}")


def page(files, out=ROOT / "site" / "results.json"):
    """Score several summaries as tries of the same tasks, and show them on the page if they show reliability."""
    parts = [json.loads(Path(f).read_text()) for f in files]
    if len({p["run"] for p in parts}) < len(parts):
        sys.exit("The same run was given twice.")
    attempts = [{**a, "model": m, "task": t, "started_at": f"{i:03}"}
                for i, p in enumerate(parts) for m, tasks in p["attempts"].items() for t, got in tasks.items() for a in got]
    data = {"run": "+".join(p["run"] for p in parts), "sample": False, "date": max(p["date"] for p in parts),
            "restarted": {k: sum(p["restarted"][k] for p in parts) for k in ("attempts", "cost_usd")},
            **summarize(attempts, sum(p["tries"] for p in parts))}
    if data["tries"] < 2 or not any(m["complete_tasks"] for m in data["models"]):
        print("The page was not changed: no task has all of its repeated tries graded yet.")
        return
    report(data)
    out.write_text(json.dumps(data, indent=1) + "\n")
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
        case ["export", job]:
            export(job)
        case ["page", *files] if files:
            page(files)
        case _:
            sys.exit(__doc__)
