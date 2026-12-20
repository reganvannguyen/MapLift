Closes #

## What this PR does


## What's included
- 

## How to test locally
```bash
# Pipeline
cd pipeline && uv run pytest -q && uv run ruff check src tests

# Viewer
cd viewer && npm run typecheck && npm run build
```

## Portfolio & Quality Checklist
- [ ] Tests and lint/typecheck pass cleanly
- [ ] If this touches a pipeline stage: relevant stats are recorded for `metrics.json`
- [ ] If this reaches a visual milestone or fixes a real CV failure mode: updated `docs/assets/` (progression shot or `broken_vs_fixed_*.png`)
- [ ] If a meaningful design trade-off was made: added a 2–3 line entry to `docs/DECISIONS.md`
