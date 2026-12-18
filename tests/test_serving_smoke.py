from __future__ import annotations

import sys
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_ROOT = REPO_ROOT / "scripts"
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))

from serving_smoke import run_smoke  # noqa: E402


class ServingSmokeTests(unittest.TestCase):
    def test_unavailable_endpoint_is_explicitly_skipped(self) -> None:
        result = run_smoke(endpoint="http://127.0.0.1:1", model="test", requests=2, timeout=0.1)
        self.assertEqual(result["status"], "skipped_endpoint_unavailable")
        self.assertEqual(result["successful_requests"], 0)
        self.assertIn("latency_ms", result)


if __name__ == "__main__":
    unittest.main()
