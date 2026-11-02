import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class V4ResearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        required = [
            ROOT / "data" / "v4_ui_observation.json",
            ROOT / "data" / "v4_structure_analysis.json",
            ROOT / "data" / "v4_report.json",
        ]
        missing = [path.name for path in required if not path.is_file()]
        if missing:
            raise unittest.SkipTest(
                "Research evidence is missing and must not be fabricated: " + ", ".join(missing)
            )
        cls.observation = json.loads(required[0].read_text(encoding="utf-8"))
        cls.structure = json.loads(required[1].read_text(encoding="utf-8"))
        cls.report = json.loads(required[2].read_text(encoding="utf-8"))

    def test_canonical_hash_is_required_value(self):
        self.assertEqual(self.report["canonical_sha256"], "18c1390bdbf3d5db6e48939fc5c124f217ab04e2195db2cc60b3bff4e0e838bd")
        self.assertTrue(self.report["canonical_sha256_matches_required"])

    def test_only_current_algorithm_has_reliable_mapping(self):
        self.assertEqual(self.report["page_classification"], "C")
        self.assertEqual(self.report["reliable_algorithm_mapping_count"], 1)
        self.assertEqual(self.report["same_issue_independent_output_count"], 1)

    def test_structure_analysis_covers_all_pairs(self):
        self.assertEqual(self.structure["algorithm_count"], 100)
        self.assertEqual(self.structure["pair_count"], 4950)
        self.assertEqual(len(self.report["closest_10"]), 10)

    def test_no_production_side_effect(self):
        self.assertFalse(self.report["leveldb_write"])
        self.assertFalse(self.report["production_integration"])


if __name__ == "__main__":
    unittest.main()
