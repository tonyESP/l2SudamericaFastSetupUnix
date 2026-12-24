# CLAUDE.md — AI Agent Guide for Lineage 2 Sudamérica Linux Core

Shared source of truth for every agent (Claude Code, Antigravity, Cursor…):
- Engineering standards & invariants: @AGENTS.md
- Always-on rules: @.agents/rules/engineering_discipline.md
- Architecture & SDD docs (read only the slice your task needs): `docs/architecture/INDEX.md` (module map & patterns), `STANDARDS.md` (Python-first/Bash/PS/security), `CONTRACTS.md` (boundaries), `REVIEW.md` (code review), `docs/DECISIONS.md` (evidence & discards).
- Skills live in `.agents/skills/` (Antigravity reads them natively; Claude Code via the `.claude/skills -> ../.agents/skills` symlink). Edit them only there.
- Pending work backlog (prioritised, with evidence): `docs/PENDING_TASKS.md`. Graphics plan: `docs/SHADER_ROADMAP.md`.
- Persistent memory: both agents share the Engram MCP server (`engram`, project `l2`). Search it (`mem_search`/`mem_context`) before re-investigating past work.

## Quick Setup Command
```bash
./quick_setup.sh --non-interactive
```
*(Interactive wizard: `./quick_setup.sh` — free add-ons ON by default, paid Lossless Scaling `lsfg-vk` opt-in OFF. Steam Deck/SteamOS: `./quick_setup.sh --deck --no-vkbasalt`. Accepts `--client-path <path_to_client_or_rar>` if client is stored outside).*

## Verification & Diagnostics
```bash
./scripts/l2_ctl.sh doctor
python3 -m unittest discover -s tests -p "test_*.py" -v
scripts/dev/ci_replay.sh                                   # CI job (scripts/dev/ci_verify.sh) in a clean python:3.12 container (docker)
PATH="$(scripts/dev/get_pwsh.sh):$PATH" python3 -m unittest tests.test_windows_setup   # Windows installer on Linux
```
Full procedure (launcher harness, ShellCheck vs HEAD, reading CI failures without `gh`, real-game check without credentials, working while the user plays): skill `l2-dev-verification`.

## Running the Game
- Daily Remaster (60 FPS):   `./scripts/l2_ctl.sh run l2suda-optimizado`
- Daily Ethical QoL Plus:    `./scripts/l2_ctl.sh run l2suda-optimizado-plus`
- With Frame Gen (WoW64):    `./scripts/l2_ctl.sh run l2suda-optimizado-plus --lsfg` *(add `--no-vkbasalt` to disable post-processing)*
- Graphics A/B (arrow keys):  `./scripts/l2_ctl.sh run l2suda-optimizado-plus --ab` *(↑ prod · ↓ variant 2 · ← variant 3 · → off; roadmap: `docs/SHADER_ROADMAP.md`)*
- Auto A/B capture loop:      `./scripts/ab_capture.py --scene <name>` *(client launched with `--ab`, character parked; only spare XF86Launch keys, no game input)*
- FPS/frametime telemetry:   `./scripts/l2_ctl.sh run l2suda-optimizado --mangohud` *(MangoHud is opt-in since 2026-12-24: loaded, it made most exits end in SIGKILL rc=137; CSV with Shift_L+F2)*
- PvP Reflex A/B (no LSFG):  `./scripts/l2_ctl.sh run l2suda-optimizado --reflex` *(experimental `VK_NV_low_latency2`)*
- RAM Page-Cache Pre-Warm:   `./scripts/l2_ctl.sh prewarm l2suda-optimizado-plus`
- Siege / Ultra-FPS:         `./scripts/l2_ctl.sh run l2suda-optimizado --asedio` *(own Option.ini per mode; no Vulkan: `--wined3d`)*
- Audit Official Updates:    `./scripts/l2_ctl.sh update --check`
- Sync Official Updates:     `./scripts/l2_ctl.sh update`
- Modern Stack Setup:        `./scripts/setup_dxvk.sh --force` | `./scripts/enable_ntsync_hwe.sh` | `./scripts/setup_scx.sh --dry-run` | `./scripts/setup_sys_tuning.sh --dry-run` | `./scripts/setup_mangohud.sh` | `./scripts/setup_vkbasalt.sh` | `./scripts/setup_lsfg.sh [--v1|--v2]` | `./scripts/adapt_display.py --detect-only` (see `docs/MODERN_STACK_GUIDE.md`)
- Session stats (auto at exit): `./scripts/l2_ctl.sh stats` *(data/l2_stats.db; opt-out `L2_STATS=0`)*
- Stop all instances:        `./scripts/l2_ctl.sh stop all`

## Strict Invariants
1. Never commit `clients/`, `prefixes/`, `downloads/`, `tools/lsfg_vk/`, `.env`, or `.rar`/`.zip`/`.7z`/`.tar.*` archives.
2. Ban-Safe: never modify `L2.exe`, `l2.ini`, `CliExt.dll`, scripts/UI packages or any other client file. All tuning is injected via DXVK, Option.ini, vkBasalt, `lsfg-vk`, and socket shims. Two deliberate, declared exceptions (user decision 2026-12-23), and no others: the catacomb map (`qol_overlay` in `servers.json`: `L2Font-e.utx` + `zonename-e.dat`, MD5-pinned, official kept as `.official`) and the `D3DDrv.dll` no-AGP patch (`l2_updater.patch_noagp`, original kept as `.orig`).
3. Keep `StartupFullScreen=False`, `UseAGP=False`, `GPUAnimation=False`, `PostProc=0` to prevent UE2.5 GPF crashes.
4. Load `lsfg-vk` ONLY as an implicit Vulkan layer via `XDG_DATA_DIRS` on pure WoW64 (`wine-11.22-staging-amd64-wow64`), never via `VK_INSTANCE_LAYERS` (breaks `DISABLE_LSFG=1` recursion guard). Mandatory 3-layer order: `vkbasalt/xdg64:lsfg_vk/xdg:mangohud/xdg:...` (`DXVK -> vkBasalt 64-bit -> lsfg-vk -> MangoHud v0.8.4 -> ICD`), with `tools/patches/vkbasalt-lsfg-compat.patch`. Default `LSFG_EXPERIMENTAL_PRESENT_MODE=fifo`.
