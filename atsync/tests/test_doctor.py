from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from atsync.doctor import run_system_checks


class DoctorTests(unittest.TestCase):
    @mock.patch("atsync.doctor.resolve_codex_executable", return_value="codex")
    @mock.patch("atsync.doctor.get_openai_api_key", return_value="dummy")
    @mock.patch("atsync.doctor.RuntimeConfig.resolve_docker_executable", return_value="docker")
    def test_doctor_reports_ok(self, _docker_mock: mock.Mock, _key_mock: mock.Mock, _codex_mock: mock.Mock) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dotenv_path = Path(tmp) / ".env"
            dotenv_path.write_text("OPENAI_API_KEY=dummy\n", encoding="utf-8")
            result = run_system_checks(str(dotenv_path))
        self.assertEqual("ok", result["overall_status"])
        self.assertEqual("ok", result["checks"]["codex_cli"]["status"])
        self.assertEqual("ok", result["checks"]["openai_api_key_optional"]["status"])
        self.assertEqual("ok", result["checks"]["docker"]["status"])


if __name__ == "__main__":
    unittest.main()
