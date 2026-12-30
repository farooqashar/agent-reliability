import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))
from score import cost_from_log, export, read_attempt, restarted, summarize, wilson


def attempt(model, task, outcome, cost=1.0, i=0):
    return {"model": model, "task": task, "outcome": outcome, "cost_usd": cost,
            "seconds": 60.0, "error": None, "started_at": f"2026-01-01T00:00:{i:02d}Z"}


def run(cells, tries=3, cost=1.0):
    codes = {"P": "pass", "F": "fail", "x": "invalid"}
    return summarize([attempt(m, t, codes[c], cost, i) for (m, t), s in cells.items() for i, c in enumerate(s)], tries)


def test_a_lucky_pass_is_not_consistency():
    m = run({("a", "t1"): "PPP", ("a", "t2"): "PFF"})["models"][0]
    assert (m["passed"], m["graded"]) == (4, 6)
    assert (m["solved_every_time"], m["solved_at_least_once"]) == (1, 2)
    assert m["cost_per_solve_usd"] == pytest.approx(6 / 4)


def test_ungraded_attempts_are_not_failures_but_do_cost_money():
    m = run({("a", "t1"): "PPx", ("a", "t2"): "PPP"})["models"][0]
    assert m["pass_rate"] == 1 and m["invalid"] == 1
    assert m["complete_tasks"] == 1  # t1 lacks a third graded try
    assert m["cost_per_solve_usd"] == pytest.approx(6 / 5)


def test_consistency_outranks_a_higher_pass_rate():
    d = run({("steady", "t1"): "PPP", ("steady", "t2"): "FFF", ("streaky", "t1"): "PPF", ("streaky", "t2"): "PPF"})
    assert [m["model"] for m in d["models"]] == ["steady", "streaky"]


def test_no_passes_and_unknown_cost():
    m = run({("a", "t1"): "FFF"})["models"][0]
    assert m["cost_per_solve_usd"] is None and m["cost_usd"] == 3
    assert run({("a", "t1"): "PPP"}, cost=None)["models"][0]["cost_usd"] is None


def test_wilson():
    assert wilson(0, 0) is None
    assert wilson(5, 10) == pytest.approx([0.2366, 0.7634], abs=1e-4)
    assert wilson(3, 3)[1] == 1


BASE = {"agent_info": {"name": "claude-code", "model_info": {"name": "claude-opus-5-6", "provider": "anthropic"}},
        "task_name": "terminal-bench/some-task", "reward_valid": True, "verifier_result": {"rewards": {"reward": 1.0}},
        "agent_result": {"cost_usd": 2.5}, "exception_info": None, "started_at": "2026-01-01T00:00:00Z",
        "agent_execution": {"started_at": "2026-01-01T00:00:00Z", "finished_at": "2026-01-01T00:02:00Z"}}


@pytest.mark.parametrize("change,expected", [
    ({}, "pass"),
    ({"verifier_result": {"rewards": {"reward": 0.0}}}, "fail"),
    ({"reward_valid": False, "exception_info": {"exception_type": "ApiOverloadedError"}}, "invalid"),
    ({"reward_valid": False, "verifier_result": None}, "invalid"),
    # Running out of time still gets graded, so it counts.
    ({"verifier_result": {"rewards": {"reward": 0.0}}, "exception_info": {"exception_type": "AgentTimeoutError"}}, "fail"),
])
def test_outcomes(change, expected):
    row = read_attempt(BASE | change)
    assert row["outcome"] == expected
    assert (row["model"], row["task"], row["seconds"]) == ("claude-opus-5-6", "some-task", 120)


M = 1_000_000


def usage(**k):
    return {"inputTokens": 0, "outputTokens": 0, "cacheReadInputTokens": 0, "cacheCreationInputTokens": 0, **k}


@pytest.mark.parametrize("models,expected", [
    ({"claude-opus-5-6": usage(inputTokens=M, outputTokens=M, cacheReadInputTokens=M, cacheCreationInputTokens=M)}, 29.2),
    ({"claude-opus-5-6[1m]": usage(cacheCreationInputTokens=2 * M, cacheCreationEphemeral1hInputTokens=M)}, 13),
    ({"claude-opus-5-6": usage(inputTokens=M, webSearchRequests=10)}, 4.1),
    ({"claude-opus-5-6": usage(inputTokens=M), "other": usage(costUSD=0.5)}, 4.5),
    ({"claude-opus-5-6": usage(inputTokens=M), "other": usage(costUSD=0.5, costBasis="unknown")}, None),
])
def test_missing_cost_is_priced_from_tokens(tmp_path, models, expected):
    log = tmp_path / "claude-code.txt"
    early = {"type": "result", "modelUsage": {"claude-opus-5-6": usage(inputTokens=9 * M)}}
    last = {"type": "result", "modelUsage": models}
    log.write_text("not json\n" + json.dumps(early) + "\n" + json.dumps(last) + "\n")
    got = cost_from_log(log)
    assert got is None if expected is None else got == pytest.approx(expected)


def test_no_log_means_unknown_cost(tmp_path):
    assert cost_from_log(tmp_path / "missing.txt") is None


def test_cost_of_restarted_attempts_is_reported(tmp_path):
    (tmp_path / "result.json").write_text(json.dumps({"stats": {"n_retries": 1, "cost_usd": 8.0}}))
    kept = [{"agent_result": {"cost_usd": 3.0}}, {"agent_result": {"cost_usd": None}}, {"agent_result": None}]
    assert restarted(tmp_path, kept) == {"attempts": 1, "cost_usd": 5.0}


def test_rounds_are_scored_together(tmp_path, capsys):
    def job(name, samples, rewards):
        for i, reward in enumerate(rewards):
            d = tmp_path / name / f"t{i}"
            d.mkdir(parents=True)
            (d / "result.json").write_text(json.dumps({
                "agent_info": {"name": "a"}, "task_name": "t", "reward_valid": True, "agent_result": {"cost_usd": 1},
                "verifier_result": {"rewards": {"reward": reward}}, "started_at": f"2026-01-0{i + 1}T00:00:00Z"}))
        (tmp_path / name).mkdir(exist_ok=True)
        (tmp_path / name / "config.json").write_text(json.dumps({"n_samples": samples}))
        (tmp_path / name / "result.json").write_text(json.dumps({"stats": {"n_retries": 0, "cost_usd": samples}}))
        return tmp_path / name

    export([job("round1", 1, [1]), job("round2", 2, [1, 0])], tmp_path / "out.json")
    got = json.loads((tmp_path / "out.json").read_text())
    m = got["models"][0]
    assert (got["tries"], m["graded"], m["passed"]) == (3, 3, 2)
    assert (m["complete_tasks"], m["solved_every_time"], m["solved_at_least_once"]) == (1, 0, 1)

    # A round stopped before its first result adds planned tries but must not block the others.
    empty = job("round3", 2, [])
    export([tmp_path / "round1", tmp_path / "round2", empty], tmp_path / "out.json")
    m = json.loads((tmp_path / "out.json").read_text())["models"][0]
    assert (m["graded"], m["complete_tasks"]) == (3, 0)
    with pytest.raises(SystemExit):
        export([empty], tmp_path / "out.json")

    # Money spent on attempts that were stopped and redone shows even without automatic retries.
    (tmp_path / "round1" / "result.json").write_text(json.dumps({"stats": {"n_retries": 0, "cost_usd": 4}}))
    capsys.readouterr()
    export([tmp_path / "round1"], tmp_path / "out.json")
    assert "cost $3.00 on top" in capsys.readouterr().out

    # The page is replaced only when some task has all of its repeated tries graded.
    page = tmp_path / "page.json"
    export([tmp_path / "round1"], page=page)
    export([tmp_path / "round1", empty], page=page)
    assert not page.exists() and (tmp_path / "round1" / "summary.json").exists()
    export([tmp_path / "round1", tmp_path / "round2"], page=page)
    assert page.exists()

    # Cost of deleted attempts shows even if the round has no finished attempt left.
    (empty / "result.json").write_text(json.dumps({"stats": {"n_retries": 0, "cost_usd": 5}}))
    export([tmp_path / "round2", empty], tmp_path / "out.json")
    assert json.loads((tmp_path / "out.json").read_text())["restarted"]["cost_usd"] == 5
    (empty / "result.json").unlink()
    export([tmp_path / "round2", empty], tmp_path / "out.json")
