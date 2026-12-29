"""
Offline tests for the Luxor sandbox runner (mock mode). No network,
no Luxor account, no credentials.

    python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import luxor_runner
import scout


class TestMockSandbox(unittest.TestCase):
    def test_success_mock_run(self):
        """Success case: mock job returns a labeled ranked report."""
        result = luxor_runner.run_token_research_in_sandbox(
            scout.EXAMPLE_PROMPT, force_mock=True
        )
        self.assertTrue(result["ok"])
        self.assertEqual(result["mode"], "mock")
        self.assertTrue(result["simulated"])
        self.assertIn("MOCK", result["label"])
        self.assertIn("not a Luxor VM", result["label"])
        report = result["report"]
        self.assertEqual(len(report["picks"]), 3)
        self.assertEqual(report["picks"][0]["symbol"], "SCOUT")
        self.assertIsNotNone(report["alternate"])
        self.assertIn("cleanup", result)

    def test_changed_input_changes_report(self):
        """Changed-input case: top 5 + liquidity filter reaches the job."""
        result = luxor_runner.run_token_research_in_sandbox(
            "top 5, liquidity over 50k", force_mock=True
        )
        self.assertTrue(result["ok"])
        picks = result["report"]["picks"]
        self.assertTrue(all(p["liquidity_usd"] >= 50_000 for p in picks))
        self.assertNotIn("COMET", [p["symbol"] for p in picks])

    def test_failure_case_timeout_is_clean(self):
        """Failure case: an impossible timeout kills the job, cleanly labeled."""
        result = luxor_runner.run_token_research_in_sandbox(
            "top 3", force_mock=True, timeout=0.001
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["mode"], "mock")
        self.assertIn("timed out", result["error"])
        self.assertIn("killed", result["cleanup"])

    def test_no_key_means_mock_never_live(self):
        """Without a real lx_/tk_ key the runner must stay in mock mode."""
        with mock.patch.dict(os.environ, {"LUXOR_API_KEY": ""}, clear=False):
            self.assertFalse(luxor_runner.luxor_live_available())
            result = luxor_runner.run_token_research_in_sandbox("top 2")
            self.assertEqual(result["mode"], "mock")
        with mock.patch.dict(os.environ, {"LUXOR_API_KEY": "not-a-real-key"}, clear=False):
            self.assertFalse(luxor_runner.luxor_live_available())

    def test_key_never_appears_in_output(self):
        fake = "lx_testfake000000000000000000000000"
        with mock.patch.dict(os.environ, {"LUXOR_API_KEY": fake}, clear=False):
            result = luxor_runner.run_token_research_in_sandbox(
                "top 2", force_mock=True
            )
        self.assertNotIn(fake, json.dumps(result))
        self.assertNotIn(fake, luxor_runner.format_sandbox_result(result))


class TestSandboxJobContract(unittest.TestCase):
    def _run_job(self, payload: str) -> tuple[int, dict]:
        proc = subprocess.run(
            [sys.executable, os.path.join(luxor_runner.HERE, "sandbox_job.py")],
            input=payload,
            capture_output=True,
            text=True,
            timeout=10,
            cwd=luxor_runner.HERE,
        )
        return proc.returncode, json.loads(proc.stdout.strip().splitlines()[-1])

    def test_job_rejects_invalid_json(self):
        code, out = self._run_job("this is not json")
        self.assertEqual(code, 2)
        self.assertFalse(out["ok"])

    def test_job_with_explicit_pools(self):
        pools = [
            {
                "symbol": "AAA", "name": "A", "dex": "raydium", "address": "a",
                "liquidity_usd": 200_000, "volume24_usd": 500_000,
                "price_change24": 10, "buys24": 900, "sells24": 800,
                "fdv_usd": 3_000_000, "pair_created_ms": 1_700_000_000_000,
                "url": "",
            },
            {
                "symbol": "BBB", "name": "B", "dex": "orca", "address": "b",
                "liquidity_usd": 5_000, "volume24_usd": 3_000,
                "price_change24": -30, "buys24": 10, "sells24": 40,
                "fdv_usd": 30_000, "pair_created_ms": 1_799_000_000_000,
                "url": "",
            },
        ]
        code, out = self._run_job(json.dumps({"request": "top 1", "pools": pools}))
        self.assertEqual(code, 0)
        self.assertTrue(out["ok"])
        self.assertEqual(out["picks"][0]["symbol"], "AAA")
        # v9 (judges): BBB ($5k) is below the $50k floor, so it must not
        # be suggested as the alternate; it belongs in excluded.
        self.assertIsNone(out["alternate"])
        self.assertIn("BBB", [e["symbol"] for e in out["excluded"]])


if __name__ == "__main__":
    unittest.main()
