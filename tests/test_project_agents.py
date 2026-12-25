#!/usr/bin/env python3
"""Project subagents (.claude/agents/*.md): each is born with its role, tools and limits, and routes to the repo's
own docs instead of copying them (one home per fact)."""
import os
import re
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
AGENTS_DIR = os.path.join(ROOT, ".claude", "agents")
WRITE_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}


def parse(name):
    with open(os.path.join(AGENTS_DIR, name), encoding="utf-8") as f:
        text = f.read()
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.S)
    assert m, f"{name}: falta el frontmatter"
    meta = {}
    for line in m.group(1).splitlines():
        key, _, value = line.partition(":")
        meta[key.strip()] = value.strip()
    return meta, m.group(2)


class TestProjectAgents(unittest.TestCase):
    def test_every_agent_declares_name_description_and_tools(self):
        files = sorted(f for f in os.listdir(AGENTS_DIR) if f.endswith(".md"))
        self.assertTrue({"l2-reviewer.md", "l2-verifier.md"} <= set(files), files)
        for name in files:
            meta, body = parse(name)
            with self.subTest(agent=name):
                self.assertEqual(meta.get("name"), name[:-3])
                self.assertGreater(len(meta.get("description", "")), 40)
                self.assertTrue(meta.get("tools"), "herramientas explícitas: nada que sobre")
                self.assertLess(len(body), 4000, "el cuerpo enruta a los documentos, no los copia")

    def test_reviewer_and_verifier_cannot_edit(self):
        for name in ("l2-reviewer.md", "l2-verifier.md"):
            tools = {t.strip() for t in parse(name)[0]["tools"].split(",")}
            self.assertFalse(tools & WRITE_TOOLS, f"{name}: solo lectura y comandos")

    def test_agents_route_to_the_repo_docs(self):
        _, reviewer = parse("l2-reviewer.md")
        for ref in ("AGENTS.md", "docs/architecture/REVIEW.md", "docs/architecture/INDEX.md"):
            self.assertIn(ref, reviewer)
        _, verifier = parse("l2-verifier.md")
        for ref in ("AGENTS.md", "l2-dev-verification", "scripts/dev/ci_replay.sh"):
            self.assertIn(ref, verifier)


if __name__ == "__main__":
    unittest.main()
