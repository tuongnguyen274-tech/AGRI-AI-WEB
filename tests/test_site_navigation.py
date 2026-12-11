"""Simple static checks for the five-section website.

These do not require Docker or a database. For browser behavior see
UPDATE_v0.11.2.md.
"""
from pathlib import Path
import unittest

from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"


class SiteNavigationTests(unittest.TestCase):
    def test_combined_pages_have_their_required_sections(self):
        monitoring = BeautifulSoup((STATIC / "monitoring.html").read_text(), "html.parser")
        for element_id in (
            "monitor-health", "monitor-charts", "overall-status",
            "health-details", "scope-type", "metric-picker", "sensor-chart",
        ):
            self.assertIsNotNone(monitoring.find(id=element_id), element_id)

        operations = BeautifulSoup((STATIC / "operations.html").read_text(), "html.parser")
        self.assertEqual(operations.body.get("data-operation-page"), "operations")
        self.assertIsNotNone(operations.find(id="operation-root"))

    def test_no_duplicate_ids_in_combined_monitoring_page(self):
        doc = BeautifulSoup((STATIC / "monitoring.html").read_text(), "html.parser")
        ids = [node["id"] for node in doc.select("[id]")]
        self.assertEqual(len(ids), len(set(ids)))

    def test_new_script_is_explicitly_allowlisted(self):
        from page_routes import JAVASCRIPT_FILES, GREENHOUSE_PAGES

        self.assertIn("monitoring.js", JAVASCRIPT_FILES)
        self.assertEqual(GREENHOUSE_PAGES["monitoring"], "monitoring.html")
        self.assertEqual(GREENHOUSE_PAGES["operations"], "operations.html")
        for name in JAVASCRIPT_FILES:
            self.assertTrue((STATIC / "js" / name).is_file(), name)
        for name in GREENHOUSE_PAGES.values():
            self.assertTrue((STATIC / name).is_file(), name)

    def test_only_one_shared_top_nav_definition(self):
        common = (STATIC / "js" / "common.js").read_text()
        self.assertIn("GREENHOUSE_SECTIONS", common)
        self.assertIn("GREENHOUSE_SUBSECTIONS", common)
        for old in ["greenhouse.js", "health_ui.js", "operations_ui.js", "growth.js", "workspace.js"]:
            self.assertNotIn("const pageLinks = [", (STATIC / "js" / old).read_text())


if __name__ == "__main__":
    unittest.main()
