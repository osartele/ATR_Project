from __future__ import annotations

import unittest
from unittest import mock

from atsync.codex_client import resolve_codex_executable


class CodexClientTests(unittest.TestCase):
    @mock.patch("atsync.codex_client.shutil.which", return_value="C:/codex")
    def test_resolve_codex_from_path(self, _mock_which: mock.Mock) -> None:
        self.assertEqual("C:/codex", resolve_codex_executable())


if __name__ == "__main__":
    unittest.main()
