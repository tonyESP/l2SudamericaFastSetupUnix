#!/usr/bin/env python3
"""Guard for docs/architecture/: script index, dead entries, relative links, symbols, and compact Tier 0 files."""

import os
import re
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
INDEX_PATH = os.path.join(ROOT, "docs", "architecture", "INDEX.md")
AGENTS_PATH = os.path.join(ROOT, "AGENTS.md")
CLAUDE_PATH = os.path.join(ROOT, "CLAUDE.md")

REQUIRED_DOCS = (
    "docs/architecture/INDEX.md",
    "docs/architecture/STANDARDS.md",
    "docs/architecture/CONTRACTS.md",
    "docs/architecture/REVIEW.md",
    "docs/architecture/specs/TEMPLATE.md",
)

EXTRA_INDEXED_FILES = (
    "quick_setup.sh",
    "setup_windows.ps1",
    "setup_windows.cmd",
    "tools/shims/l2_auth_redir.c",
)

_SCRIPT_EXTS = (".py", ".sh", ".cpp", ".c")
_IGNORED_PREFIXES = (
    "tools/lsfg_vk/",
    "tools/vkbasalt/",
    "tools/runners/",
    "tools/dxvk_32/",
    "tools/mangohud/",
    "tools/shims/l2_auth_redir.so",
)
_DEAD_CHECK_PREFIXES = (
    "scripts/",
    "tools/",
    "tests/test_",
    "quick_setup.sh",
    "setup_windows.",
)

_BACKTICK_RE = re.compile(r"`([^`]+)`")
_MD_LINK_RE = re.compile(r"\[[^\]]+\]\(([^)]+)\)")

_REAL_SYMBOLS = (
    ("scripts/l2config.py", "def resolve("),
    ("scripts/qol_overlay.py", "class Overlay"),
    ("scripts/l2_msn_bridge.py", "class MsnContactPlugin"),
    ("scripts/run_modes.py", "def select_option_ini("),
)


def _read(path: str) -> str:
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def _discover_scripts() -> list[str]:
    scripts_dir = os.path.join(ROOT, "scripts")
    found: list[str] = []
    for dirpath, dirnames, filenames in os.walk(scripts_dir):
        dirnames[:] = [d for d in dirnames if d != "__pycache__"]
        for fname in filenames:
            if fname.endswith(_SCRIPT_EXTS):
                rel = os.path.relpath(os.path.join(dirpath, fname), ROOT)
                found.append(rel.replace(os.sep, "/"))
    for extra in EXTRA_INDEXED_FILES:
        if os.path.isfile(os.path.join(ROOT, extra)):
            found.append(extra)
    return sorted(set(found))


def _markdown_files_to_check() -> list[str]:
    targets = [
        "AGENTS.md",
        "CLAUDE.md",
        "docs/ARCHITECTURE.md",
        "docs/DECISIONS.md",
        "docs/FINE_TUNING.md",
    ]
    arch_dir = os.path.join(ROOT, "docs", "architecture")
    for dirpath, _, filenames in os.walk(arch_dir):
        for fname in filenames:
            if fname.endswith(".md"):
                rel = os.path.relpath(os.path.join(dirpath, fname), ROOT)
                targets.append(rel.replace(os.sep, "/"))
    return sorted(set(targets))


def _git_known_paths() -> set[str]:
    """Tracked files and their folders, as a fresh clone has them; empty outside a git checkout."""
    import subprocess
    res = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True)
    if res.returncode != 0:
        return set()
    known: set[str] = set()
    for f in res.stdout.splitlines():
        known.add(f)
        d = os.path.dirname(f)
        while d:
            known.add(d)
            d = os.path.dirname(d)
    return known


def _skill_and_arch_md_files() -> list[str]:
    targets: list[str] = []
    for base in (os.path.join(ROOT, ".agents", "skills"), os.path.join(ROOT, "docs", "architecture")):
        if not os.path.isdir(base):
            continue
        for dirpath, _, filenames in os.walk(base):
            for fname in filenames:
                if (base.endswith("skills") and fname == "SKILL.md") or (
                    base.endswith("architecture") and fname.endswith(".md")
                ):
                    rel = os.path.relpath(os.path.join(dirpath, fname), ROOT)
                    targets.append(rel.replace(os.sep, "/"))
    return sorted(set(targets))


class TestArchitectureDocs(unittest.TestCase):
    def test_sdd_docs_exist_and_are_non_empty(self) -> None:
        for rel in REQUIRED_DOCS:
            path = os.path.join(ROOT, rel)
            with self.subTest(doc=rel):
                self.assertTrue(os.path.isfile(path), f"Falta documento SDD: {rel}")
                self.assertGreater(os.path.getsize(path), 0, f"Documento SDD vacío: {rel}")

    def test_every_script_is_indexed_and_no_dead_entries(self) -> None:
        self.assertTrue(os.path.isfile(INDEX_PATH), f"Falta {INDEX_PATH}")
        index_text = _read(INDEX_PATH)
        tokens = {t.strip() for t in _BACKTICK_RE.findall(index_text)}

        missing = [rel for rel in _discover_scripts() if rel not in tokens]
        self.assertEqual(
            missing,
            [],
            f"Scripts no indexados (token exacto entre backticks) en docs/architecture/INDEX.md: {missing}",
        )

        dead: list[str] = []
        for tok in sorted(tokens):
            if "*" in tok or "<" in tok:
                continue
            if any(tok.startswith(pfx) for pfx in _IGNORED_PREFIXES):
                continue
            if not any(tok.startswith(pfx) for pfx in _DEAD_CHECK_PREFIXES):
                continue
            target = os.path.join(ROOT, tok)
            if not os.path.exists(target):
                dead.append(tok)

        self.assertEqual(
            dead,
            [],
            f"Entradas muertas en docs/architecture/INDEX.md: {dead}",
        )

    def test_relative_markdown_links_resolve(self) -> None:
        broken: list[str] = []
        for rel in _markdown_files_to_check():
            full = os.path.join(ROOT, rel)
            if not os.path.isfile(full):
                broken.append(f"{rel} (archivo ausente)")
                continue
            base_dir = os.path.dirname(full)
            for raw_target in _MD_LINK_RE.findall(_read(full)):
                target = raw_target.strip()
                if target.startswith(("http://", "https://", "#", "mailto:", "<")):
                    continue
                target = target.split("#", 1)[0]
                if not target:
                    continue
                resolved = os.path.normpath(os.path.join(base_dir, target))
                if not os.path.exists(resolved):
                    broken.append(f"{rel} -> {raw_target}")
        self.assertEqual(broken, [], f"Enlaces Markdown relativos rotos: {broken}")

    def test_no_hardcoded_workspace_file_uris(self) -> None:
        offenders: list[str] = []
        for rel in _skill_and_arch_md_files():
            if "file:///mnt/disk4u" in _read(os.path.join(ROOT, rel)):
                offenders.append(rel)
        self.assertEqual(
            offenders,
            [],
            f"Rutas file:///mnt/disk4u detectadas en docs/skills: {offenders}",
        )

    def test_index_documents_real_symbols(self) -> None:
        index_text = _read(INDEX_PATH)
        for rel_path, snippet in _REAL_SYMBOLS:
            symbol = snippet.split()[-1].rstrip("(")
            with self.subTest(file=rel_path, symbol=symbol):
                self.assertIn(symbol, index_text, f"Símbolo {symbol} ausente en INDEX.md")
                src_text = _read(os.path.join(ROOT, rel_path))
                self.assertIn(snippet, src_text, f"Símbolo {snippet!r} no existe en {rel_path}")

    def test_context_root_stays_compact_and_routes_to_architecture(self) -> None:
        agents_size = os.path.getsize(AGENTS_PATH)
        self.assertLess(
            agents_size,
            9000,
            f"AGENTS.md supera 9000 bytes ({agents_size} bytes)",
        )
        agents_text = _read(AGENTS_PATH)
        for target in (
            "docs/architecture/INDEX.md",
            "docs/architecture/STANDARDS.md",
            "docs/architecture/CONTRACTS.md",
            "docs/architecture/REVIEW.md",
            "docs/DECISIONS.md",
            ".agents/skills/",
        ):
            with self.subTest(file="AGENTS.md", target=target):
                self.assertIn(target, agents_text)

        claude_size = os.path.getsize(CLAUDE_PATH)
        self.assertLess(
            claude_size,
            4000,
            f"CLAUDE.md supera 4000 bytes ({claude_size} bytes)",
        )
        claude_text = _read(CLAUDE_PATH)
        for target in (
            "docs/architecture/INDEX.md",
            "docs/architecture/STANDARDS.md",
            "docs/architecture/CONTRACTS.md",
            "docs/architecture/REVIEW.md",
        ):
            with self.subTest(file="CLAUDE.md", target=target):
                self.assertIn(target, claude_text)

    def test_backlog_holds_only_open_work(self) -> None:
        # docs/PENDING_TASKS.md is read at the start of most tasks: closed work is one line, its evidence lives in
        # docs/DECISIONS.md, so the file cannot grow back into a history log (context rot)
        path = os.path.join(ROOT, "docs", "PENDING_TASKS.md")
        size = os.path.getsize(path)
        self.assertLess(size, 12000, f"PENDING_TASKS.md supera 12000 bytes ({size}): mover evidencia a DECISIONS.md")
        text = _read(path)
        self.assertIn("\n## Hechas\n", text)
        done = text.split("\n## Hechas\n", 1)[1]
        for line in done.splitlines():
            if not line.strip():
                continue
            with self.subTest(line=line[:60]):
                self.assertTrue(line.startswith("- "), "Hechas: una viñeta por entrada, sin sub-viñetas")
                self.assertLessEqual(len(line), 320, "Hechas: una línea corta; la evidencia va a DECISIONS.md")

    def test_agent_docs_name_only_paths_that_exist(self) -> None:
        # a stale path in a routing doc sends a fresh agent to a file that is gone (a deleted relay script, a tool
        # that was never written). Specs, the roadmap and the decision log name planned or past files on purpose.
        exempt = ("docs/DECISIONS.md", "docs/SHADER_ROADMAP.md", "docs/MSN_BRIDGE_DEEP_RESEARCH.md")
        docs = ["AGENTS.md", "CLAUDE.md", ".cursorrules", "README.md"]
        for name in sorted(os.listdir(os.path.join(ROOT, "docs"))):
            rel = f"docs/{name}"
            if name.endswith(".md") and rel not in exempt and not name.endswith("_SPEC.md"):
                docs.append(rel)
        docs += _skill_and_arch_md_files()
        prefixes = ("scripts/", "tests/", "docs/", "config/", "tools/shims/", "tools/patches/", ".agents/", ".claude/", ".github/")
        known = _git_known_paths()  # what a fresh clone has: local leftovers must not hide a stale reference
        dead = []
        for rel in sorted(set(docs)):
            with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
                for n, line in enumerate(f, 1):
                    for tok in _BACKTICK_RE.findall(line):
                        words = tok.strip().lstrip("./").split()  # a command: check the script it runs
                        path = re.sub(r":\d+(-\d+)?$", "", words[0].rstrip(".,;:)")) if words else ""
                        if not path.startswith(prefixes) or any(c in path for c in "*<>@{$…|"):
                            continue
                        exists = path.rstrip("/") in known if known else os.path.exists(os.path.join(ROOT, path))
                        if not exists:
                            dead.append(f"{rel}:{n}: {path}")
        self.assertEqual(dead, [], "rutas que no existen (o no están en git) en documentos para agentes")

    def test_index_carries_no_line_counts(self) -> None:
        # a line count is stale at the next commit (l2_msn_bridge.py: "~1693 LOC" while it had 1850)
        text = _read(os.path.join(ROOT, "docs", "architecture", "INDEX.md"))
        self.assertEqual(re.findall(r"~?\d+ (?:LOC|líneas)\b", text), [])

    def test_l2items_whitelist_in_the_spec_matches_the_code(self) -> None:
        # the ban-safe whitelist is written out in one document only, and it must be the one the code applies
        code = _read(os.path.join(ROOT, "scripts", "l2items", "protocol.py"))
        values = dict(re.findall(r"^(OP_\w+)\s*=\s*(0x[0-9A-Fa-f]+)", code, re.M))
        used = re.search(r"^PARSED_OPCODES = frozenset\(\{([^}]*)\}\)", code, re.M)
        spec = re.search(r"PARSED_OPCODES = \{([^}]*)\}",
                         _read(os.path.join(ROOT, "docs", "architecture", "specs", "l2items.md")))
        assert used is not None and spec is not None
        self.assertEqual({int(x, 16) for x in spec.group(1).split(",")},
                         {int(values[name.strip()], 16) for name in used.group(1).split(",")})
        index = _read(os.path.join(ROOT, "docs", "architecture", "INDEX.md"))
        self.assertFalse("`0x1B`" in index, "la lista blanca vive en specs/l2items.md §4; el índice solo enlaza")


if __name__ == "__main__":
    unittest.main()
