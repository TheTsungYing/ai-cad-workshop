"""Checks on the templates and on the links the workshop rules point at.

AGENTS.md names headings of templates/model/brief.md and links to sections of the
docs. Renaming either side without the other leaves a rule that points nowhere.
"""

import re
import unittest
from pathlib import Path
from urllib.parse import unquote

REPO = Path(__file__).resolve().parents[1]
LINK = re.compile(r"(?<!!)\[[^\]]*\]\(([^)\s]+)\)")
IMAGE = re.compile(r"!\[[^\]]*\]\(([^)\s]+)\)")
BRIEF_HEADINGS = (
    "## 安裝位置、配合物及實測依據",
    "## 方案與選擇理由",
    "## 需另購的零件",
    "## 驗收條件",
)


# AGENTS.md is loaded into every conversation: make room before adding to it.
RULES_LIMIT = 15302
RELEASE_LINES_LIMIT = 169


def read(path):
    return path.read_text(encoding="utf-8")


def headings(text):
    """Markdown headings outside fenced code blocks."""
    found, fenced = [], False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
        elif not fenced and line.startswith("#"):
            found.append(line)
    return found


def anchor(heading):
    """The anchor GitHub gives a heading."""
    title = heading.lstrip("#").strip().lower()
    title = re.sub(r"[^\w\- ]", "", title)
    return title.replace(" ", "-")


def relative_links(path):
    for target in LINK.findall(read(path)):
        if not re.match(r"[a-z]+:", target):
            yield target


class LengthTests(unittest.TestCase):
    def test_rules(self):
        self.assertLessEqual(len(read(REPO / "AGENTS.md")), RULES_LIMIT)

    def test_release_template(self):
        self.assertLessEqual(len(read(REPO / "templates" / "release.md").splitlines()), RELEASE_LINES_LIMIT)


class BriefTemplateTests(unittest.TestCase):
    def test_headings_the_rules_name(self):
        found = headings(read(REPO / "templates" / "model" / "brief.md"))
        for heading in BRIEF_HEADINGS:
            self.assertEqual(found.count(heading), 1, heading)
        self.assertEqual(found[-1], "## 驗收條件")  # new_model.py inserts the remix sections before it

    def test_rules_name_headings_that_exist(self):
        rules = read(REPO / "AGENTS.md")
        brief = read(REPO / "templates" / "model" / "brief.md")
        for name in ("安裝位置、配合物及實測依據", "方案與選擇理由", "需另購的零件", "列印方式", "設計假設與待量尺寸"):
            self.assertIn(f"「{name}」", rules, name)
            self.assertIn(f"## {name}\n", brief, name)

    def test_files_the_rules_name_exist(self):
        named = set(re.findall(r"`((?:templates|tools|docs|config)/[\w./-]+)`", read(REPO / "AGENTS.md")))
        self.assertIn("templates/publish.md", named)
        for name in named - {"config/workshop.local.json"}:  # made on each computer
            self.assertTrue((REPO / name).is_file(), name)

    def test_reference_notes_is_not_copied_into_new_models(self):
        self.assertTrue((REPO / "templates" / "reference-notes.md").is_file())
        self.assertFalse((REPO / "templates" / "model" / "reference-notes.md").exists())
        self.assertIn("templates/reference-notes.md", read(REPO / "AGENTS.md"))


class LinkTests(unittest.TestCase):
    def check(self, source):
        for target in relative_links(source):
            path, _, fragment = target.partition("#")
            file = (source.parent / unquote(path)).resolve() if path else source
            self.assertTrue(file.exists(), f"{source.name}: {target}")
            if fragment and file.suffix == ".md":
                anchors = {anchor(h) for h in headings(read(file))}
                self.assertIn(unquote(fragment).lower(), anchors, f"{source.name}: {target}")

    def test_rules(self):
        self.check(REPO / "AGENTS.md")

    def test_docs(self):
        self.check(REPO / "docs" / "setup.md")
        self.check(REPO / "docs" / "measuring.md")
        self.check(REPO / "README.md")
        self.check(REPO / "examples" / "README.md")

    def test_sections_the_rules_link_to(self):
        targets = set(relative_links(REPO / "AGENTS.md"))
        for wanted in ("docs/measuring.md", "docs/setup.md#自寫檢查", "docs/setup.md#從網格取配合輪廓",
                       "docs/setup.md#在-bambu-studio-開啟交付檔"):
            self.assertIn(wanted, targets)

    def test_images_of_the_measuring_guide(self):
        page = REPO / "docs" / "measuring.md"
        images = IMAGE.findall(read(page))
        self.assertEqual(len(images), 3)
        for target in images:
            file = page.parent / target
            self.assertTrue(file.is_file(), target)
            self.assertIn("<svg", read(file))


if __name__ == "__main__":
    unittest.main()
