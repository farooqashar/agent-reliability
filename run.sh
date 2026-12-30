#!/usr/bin/env bash
# Usage: ./run.sh check | pilot | round1 ...   (any config in runs/). Run it again to continue a stopped run.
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

harbor=(uvx --python 3.13 --from 'harbor[sbx]==0.32.0' harbor)
if [ -f "jobs/$name/config.json" ]; then
  uv run --quiet scripts/score.py plan "jobs/$name/config.json"
  echo "This run was started before, with the settings above. Later edits to $config don't apply to it."
  echo "It will do only what's missing, plus attempts that were stopped or lost connection."
  # A plain "harbor run" would keep stopped attempts as they are instead of redoing them.
  cmd=("${harbor[@]}" job resume -p "jobs/$name" -f CancelledError -f ConnectError)
else
  uv run --quiet scripts/score.py plan "$config"
  cmd=("${harbor[@]}" run -c "$config" --yes)
fi
read -r -p "Start this run? It uses paid credits. Type yes: " answer
[ "$answer" = yes ] || { echo "Stopped. Nothing was started."; exit 1; }

# Keep a Mac awake while the run is going.
awake=(); command -v caffeinate >/dev/null && awake=(caffeinate -i)
${awake[@]+"${awake[@]}"} "${cmd[@]}"
# The rounds are tries of the same tasks, so they are scored together.
jobs=("jobs/$name"); [[ "$name" == round* ]] && jobs=(jobs/round*/config.json) && jobs=("${jobs[@]%/config.json}")
# One try per task says nothing about reliability, so it must not replace what the site shows.
out=site/results.json
if [ ${#jobs[@]} -eq 1 ] && grep -q '^n_samples: 1$' "$config"; then out="jobs/$name/summary.json"; fi
uv run --quiet scripts/score.py export "${jobs[@]}" --out "$out"
