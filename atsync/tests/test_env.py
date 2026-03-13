from __future__ import annotations

import os
import tempfile
import unittest

from atsync.env import get_openai_api_key, load_dotenv


class EnvTests(unittest.TestCase):
    def test_load_and_get_api_key_from_dotenv(self) -> None:
        os.environ.pop("OPENAI_API_KEY", None)

        with tempfile.TemporaryDirectory() as tmp:
            dotenv_path = f"{tmp}/.env"
            with open(dotenv_path, "w", encoding="utf-8") as handle:
                handle.write("OPENAI_API_KEY=test_key_123\n")

            loaded = load_dotenv(dotenv_path)
            self.assertEqual("test_key_123", loaded["OPENAI_API_KEY"])

            resolved = get_openai_api_key(dotenv_path)
            self.assertEqual("test_key_123", resolved)


if __name__ == "__main__":
    unittest.main()
