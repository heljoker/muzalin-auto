import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import pipeline


class Editorial(unittest.TestCase):
    def test_statement_is_not_a_viewer_question(self):
        scenes = [{"role": role, "narration": text} for role, text in [
            ("opening_hook", "10 phones"), ("body", "A test"), ("mid_hook", "But wait"),
            ("audience_question", "Tell us in the comments."),
            ("final_cta", "Like, subscribe and share with friends.")]]
        self.assertFalse(pipeline._script_roles_ok(scenes))
        self.assertTrue(any("?" in error for error in pipeline._script_validation_errors({"scenes": scenes})))
        scenes[-2]["narration"] = "Which phone would you use? Tell us in the comments."
        self.assertTrue(pipeline._script_roles_ok(scenes))

    def test_news_number_requires_source_after_edit(self):
        for opening in ("5 devices", "50 devices", "5% faster"):
            with self.subTest(opening=opening):
                job = {"topic": {"kind": "news", "title": "Phones", "source_url": "https://example.test/a",
                                 "source_date": "2026-01-01"}, "draft": {"title": "Original"}}
                draft = {"scenes": [{"narration": opening}], "description": "Review"}
                with patch.object(pipeline.news, "article_text", return_value="Lab measured 5 devices, not for sale. " * 4), patch.object(pipeline.llm, "ask_json", return_value=draft):
                    if opening == "5 devices":
                        pipeline.apply_edited_draft(job, {"short": {}}, "edit")
                        self.assertEqual(job["draft"]["opening_evidence"]["source"], job["topic"]["source_url"])
                    else:
                        with self.assertRaises(ValueError):
                            pipeline.apply_edited_draft(job, {"short": {}}, "edit")
                        self.assertEqual(job["draft"], {"title": "Original"})
