"""Write made-up results, clearly marked, so the page can be previewed before a real run."""
import json
import random
from pathlib import Path

from score import summarize

random.seed(7)
ODDS = {"claude-opus-5-6": {"session-window-debug": "PPP", "wal-recovery-ordering": "PFP", "react-lead-form": "PPP"},
        "claude-haiku-5-5": {"session-window-debug": "PFP", "wal-recovery-ordering": "FFF", "react-lead-form": "FPx"}}
WORD = {"P": "pass", "F": "fail", "x": "invalid"}
attempts = [{"model": m, "task": t, "outcome": WORD[c], "cost_usd": round(random.uniform(1, 4), 2),
             "seconds": random.randint(600, 3000), "error": "ApiOverloadedError" if c == "x" else None,
             "started_at": f"2026-01-01T00:00:0{i}Z"}
            for m, ts in ODDS.items() for t, s in ts.items() for i, c in enumerate(s)]
data = {"run": "example", "sample": True, "date": "2026-01-01", **summarize(attempts, 3)}
(Path(__file__).parent.parent / "site" / "results.json").write_text(json.dumps(data, indent=1) + "\n")
