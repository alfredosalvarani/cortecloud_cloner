import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import main


class TestMain(unittest.TestCase):
    def test_frozen_app_defaults_to_bundled_playwright_browsers(self):
        with patch.dict(os.environ, {}, clear=True):
            with patch.object(sys, "frozen", True, create=True):
                main._configurar_caminho_navegadores_playwright()

            self.assertEqual(os.environ["PLAYWRIGHT_BROWSERS_PATH"], "0")

    def test_smoke_failure_is_logged_when_stderr_is_unavailable(self):
        class BrokenStderr:
            def write(self, _message):
                raise OSError("invalid stderr")

        with tempfile.TemporaryDirectory() as temp_dir:
            log_path = Path(temp_dir) / "smoke.log"
            with patch.dict(os.environ, {"CORTECLOUD_SMOKE_TEST_LOG": str(log_path)}):
                with patch.object(sys, "argv", ["main.py", "--playwright-smoke-test"]):
                    with patch.object(sys, "stderr", BrokenStderr()):
                        with patch.object(
                            main,
                            "_testar_playwright",
                            side_effect=RuntimeError("missing Chromium"),
                        ):
                            with self.assertRaises(SystemExit) as error:
                                main.main()

            self.assertEqual(error.exception.code, 1)
            self.assertIn("RuntimeError: missing Chromium", log_path.read_text(encoding="utf-8"))
