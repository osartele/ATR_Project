from __future__ import annotations

import unittest

from atsync.openai_client import _redact_sensitive


class OpenAIClientTests(unittest.TestCase):
    def test_redacts_key_like_values(self) -> None:
        raw = 'Incorrect API key provided: sk-proj-abcdef123456'
        redacted = _redact_sensitive(raw)
        self.assertIn('sk-***REDACTED***', redacted)
        self.assertNotIn('sk-proj-abcdef123456', redacted)


if __name__ == "__main__":
    unittest.main()
