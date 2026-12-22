import tempfile
import unittest
from pathlib import Path

import json

from server import AnswerCache, Question, build_user_prompt, load_config, read_path


class ServerTests(unittest.TestCase):
    def test_cache_returns_same_question(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cache = AnswerCache(Path(tmpdir) / "answers.sqlite3", ttl_seconds=3600)
            question = Question("1 + 1 = ?", "single", "A. 1\nB. 2")

            cache.set(question, "B")

            self.assertEqual(cache.get(question), "B")

    def test_cache_key_normalizes_whitespace(self):
        first = Question("1   + 1 = ?", "Single", "A. 1\nB. 2")
        second = Question("1 + 1 = ?", "single", " A. 1 \n\n B. 2 ")

        self.assertEqual(AnswerCache.key_for(first), AnswerCache.key_for(second))

    def test_build_user_prompt_contains_context(self):
        prompt = build_user_prompt(Question("1+1=?", "single", "A. 1\nB. 2"))

        self.assertIn("题目：1+1=?", prompt)
        self.assertIn("题型：single", prompt)
        self.assertIn("A. 1", prompt)

    def test_read_path_supports_lists_and_dicts(self):
        data = {"choices": [{"message": {"content": "B"}}]}

        self.assertEqual(read_path(data, "choices.0.message.content"), "B")

    def test_load_config_reads_prompt_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            prompt_path = tmp_path / "prompt.md"
            prompt_path.write_text("STRICT PROMPT", encoding="utf-8")
            config_path = tmp_path / "config.json"
            config_path.write_text(
                json.dumps({"ai": {"system_prompt_file": "prompt.md"}}, ensure_ascii=False),
                encoding="utf-8",
            )

            config = load_config(config_path)

            self.assertEqual(config["ai"]["system_prompt"], "STRICT PROMPT")


if __name__ == "__main__":
    unittest.main()
