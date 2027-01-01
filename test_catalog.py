import unittest

import core
from qt_test_support import require_qt


class CatalogTests(unittest.TestCase):
    def test_catalog_is_broad_unique_and_local(self):
        tags = [entry[0] for entry in core.MODEL_CATALOG]
        self.assertGreaterEqual(len(tags), 24)
        self.assertEqual(len(tags), len(set(tags)))
        for tag, size, need, category, caps in core.MODEL_CATALOG:
            self.assertFalse(core.cloud_model(tag), tag)
            self.assertGreater(size, 0, tag)
            self.assertGreaterEqual(need, size, tag)
            self.assertIn(category, core.CATALOG_CATEGORIES)
            self.assertTrue(caps, tag)

    def test_catalog_covers_each_category(self):
        categories = {entry[3] for entry in core.MODEL_CATALOG}
        self.assertEqual(categories, set(core.CATALOG_CATEGORIES))

    def test_fit_uses_memory_budget(self):
        big = next(e for e in core.MODEL_CATALOG if e[0] == "qwen2.5:32b")
        small = next(e for e in core.MODEL_CATALOG if e[0] == "qwen2.5:0.5b")
        laptop = {"ram": 16, "available": 10, "vram": 8, "free_vram": 7}
        self.assertEqual(core.catalog_fit(small, laptop), "fits")
        self.assertEqual(core.catalog_fit(big, laptop), "too_big")
        workstation = {"ram": 64, "available": 48, "vram": 24, "free_vram": 22}
        self.assertEqual(core.catalog_fit(big, workstation), "fits")

    def test_recommend_unchanged_by_budget_refactor(self):
        h = {"ram": 16, "available": 12, "vram": 8, "free_vram": 9}
        self.assertEqual(core.recommend(h), "qwen2.5:7b")

    def test_catalog_labels_exist_in_all_languages(self):
        require_qt()
        import panels
        for language in ("English", "中文", "日本語"):
            words = panels.labels(language)
            for key in ("catalog", "catalog_hint", "catalog_download",
                        "catalog_fits", "catalog_tight", "catalog_too_big"):
                self.assertTrue(words[key], (language, key))
            for category in core.CATALOG_CATEGORIES:
                self.assertTrue(words["cat_" + category])
                self.assertTrue(words["cap_" + category])


if __name__ == "__main__":
    unittest.main()
