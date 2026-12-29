#!/usr/bin/env bash
# Usage: ./run.sh check | pilot        (any config in runs/)
set -euo pipefail
cd "$(dirname "$0")"
name="${1:-}"; config="runs/$name.yaml"
[ -n "$name" ] && [ -f "$config" ] || { echo "Usage: ./run.sh <name of a file in runs/>"; exit 2; }
command -v uv >/dev/null || { echo "Install uv first: https://docs.astral.sh/uv/"; exit 2; }
[ -f .env ] || { echo "Copy .env.example to .env and fill it in first."; exit 2; }
set -a; . ./.env; set +a

needed=(SBX_DOCKER_USERNAME SBX_DOCKER_PAT)
grep -q 'claude-code' "$config" && needed+=(ANTHROPIC_API_KEY)
for v in "${needed[@]}"; do [ -n "${!v:-}" ] || { echo "$v is empty in .env"; exit 2; }; done

uv run --quiet scripts/score.py plan "$config"
read -r -p "Start this run? It uses paid credits. Type yes: " answer
[ "$answer" = yes ] || { echo "Stopped. Nothing was started."; exit 1; }

# Keep a Mac awake while the run is going.
awake=(); command -v caffeinate >/dev/null && awake=(caffeinate -i)
${awake[@]+"${awake[@]}"} uvx --python 3.13 --from 'harbor[sbx]==0.32.0' harbor run -c "$config" --yes
# One try per task says nothing about reliability, so it must not replace what the site shows.
out=site/results.json; grep -q '^n_samples: 1$' "$config" && out="jobs/$name/summary.json"
uv run --quiet scripts/score.py export "jobs/$name" "$out"
