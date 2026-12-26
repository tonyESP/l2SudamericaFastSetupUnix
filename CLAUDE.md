# CLAUDE.md — AI Agent Guide for L2 Linux Core

Shared rules & invariants: @AGENTS.md

SDD docs (load only the slice your task needs):
- `docs/architecture/INDEX.md` — module map, routing & patterns
- `docs/architecture/STANDARDS.md` — Python-first, Bash, PS, security, TDD
- `docs/architecture/CONTRACTS.md` — `servers.json`, slots, dual-box, Vulkan, MSN, stats
- `docs/architecture/REVIEW.md` — multi-agent code review checklist
- `docs/DECISIONS.md` · `docs/PENDING_TASKS.md` · `docs/SHADER_ROADMAP.md` · `docs/MODERN_STACK_GUIDE.md`

Skills: `.agents/skills/` (`.claude/skills -> ../.agents/skills`). Edit only there.
Memory: Engram MCP (`mem_context` / `mem_search`) before re-investigating past work.

## Key Commands
```bash
./quick_setup.sh --non-interactive                              # --deck --no-vkbasalt | --client-path <path>
./scripts/l2_ctl.sh doctor
python3 -m mypy
python3 -m unittest discover -s tests -p "test_*.py" -v
scripts/dev/coverage.sh                                         # suite under coverage, as CI (floor in .coveragerc)
.venv/bin/python scripts/dev/mutation.py                        # mutation testing on demand (cosmic-ray, throwaway copy)
scripts/dev/ci_replay.sh                                        # CI job in clean python:3.12 container (main checkout)
PATH="$(scripts/dev/get_pwsh.sh):$PATH" python3 -m unittest tests.test_windows_setup
```
Full verification procedure: skill `l2-dev-verification`.

## Running
- Daily: `./scripts/l2_ctl.sh run l2suda-optimizado` | Plus: `l2suda-optimizado-plus` | Frame Gen: `--lsfg` *(WoW64, `docs/MODERN_STACK_GUIDE.md`)*
- Modes/flags: `--asedio` | `--wined3d` | `--mangohud` *(opt-in)* | `--reflex` | `--ab` *(+ `ab_capture.py`)* | `--no-vkbasalt`
- Ops: `prewarm <id>` | `update [--check]` | `stats` *(`data/l2_stats.db`, opt-out `L2_STATS=0`)* | `items [inv|craft]` *(web 127.0.0.1:7781, `docs/architecture/specs/l2items.md`)* | `stop all`
- Stack setup: `setup_dxvk.sh --force` | `enable_ntsync_hwe.sh` | `setup_scx.sh --dry-run` | `setup_sys_tuning.sh --dry-run` | `setup_mangohud.sh` | `setup_vkbasalt.sh` | `setup_lsfg.sh [--v1|--v2]` | `adapt_display.py --detect-only`
