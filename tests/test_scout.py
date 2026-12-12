"""
Offline tests for TokenScout. No network, no uAgents, no credentials.

    python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import asyncio
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import agent
import fetch_users_ping
import scout
from fetch_users_ping import hashed_person_id

NOW_MS = 1_800_000_000_000  # fixed clock -> deterministic sample ages


def failing_fetcher():
    raise TimeoutError("simulated live-fetch failure")


class TestScoring(unittest.TestCase):
    def test_success_sample_ranking(self):
        """Success case: sample data ranks deterministically with an alternate."""
        result = scout.run_research(scout.EXAMPLE_PROMPT, live=False, now_ms=NOW_MS)
        self.assertTrue(result["simulated"])
        self.assertEqual(result["source"], "sample")
        self.assertEqual(len(result["picks"]), 3)
        scores = [p["score"] for p in result["picks"]]
        self.assertEqual(scores, sorted(scores, reverse=True))
        self.assertEqual(result["picks"][0]["symbol"], "SCOUT")
        self.assertIsNotNone(result["alternate"])
        self.assertNotIn(
            result["alternate"]["symbol"], [p["symbol"] for p in result["picks"]]
        )
        for pick in result["picks"]:
            self.assertTrue(pick["reason"])
            self.assertIn("liquidity", pick["breakdown"])

    def test_changed_input_changes_result(self):
        """Changed-input case: top 5 + liquidity filter + safer re-ranks."""
        base = scout.run_research("top 3", live=False, now_ms=NOW_MS)
        changed = scout.run_research(
            "top 5, liquidity over 50k, safer picks", live=False, now_ms=NOW_MS
        )
        self.assertEqual(changed["params"]["top_n"], 5)
        self.assertEqual(changed["params"]["min_liquidity"], 50_000)
        self.assertTrue(changed["params"]["safer"])
        # COMET ($8.4k) and GHOST ($3.9k) and DRIFT ($41k) are filtered out.
        symbols = [p["symbol"] for p in changed["picks"]]
        self.assertNotIn("COMET", symbols)
        self.assertNotIn("GHOST", symbols)
        self.assertTrue(all(p["liquidity_usd"] >= 50_000 for p in changed["picks"]))
        # A stricter changed input must shrink the shortlist: only SCOUT
        # ($182k) and HARBOR ($320k) clear a $100k liquidity floor.
        strict = scout.run_research(
            "top 5, liquidity over 100k", live=False, now_ms=NOW_MS
        )
        self.assertEqual(
            [p["symbol"] for p in strict["picks"]], ["SCOUT", "HARBOR"]
        )
        self.assertNotEqual(
            [p["symbol"] for p in base["picks"]],
            [p["symbol"] for p in strict["picks"]],
        )

    def test_parse_request_variants(self):
        self.assertEqual(scout.parse_request("top 10")["top_n"], 10)
        self.assertEqual(scout.parse_request("top 99")["top_n"], 10)  # capped
        self.assertEqual(
            scout.parse_request("liquidity above $1.5m")["min_liquidity"], 1_500_000
        )
        self.assertEqual(scout.parse_request("hello")["top_n"], 3)


class TestLiveFallback(unittest.TestCase):
    def test_failure_case_falls_back_to_labeled_sample(self):
        """Failure case: live fetch raises -> simulated sample, still a result."""
        result = scout.run_research(
            scout.EXAMPLE_PROMPT, live=True, fetcher=failing_fetcher, now_ms=NOW_MS
        )
        self.assertTrue(result["simulated"])
        self.assertEqual(result["source"], "sample")
        self.assertIn("TimeoutError", result["live_error"])
        self.assertEqual(len(result["picks"]), 3)
        reply = scout.format_reply(result)
        self.assertIn("Simulated result", reply)
        self.assertIn("TokenScout", reply)
        self.assertIn("Alternate", reply)

    def test_alternate_pick_labelled_not_zero_rank(self):
        """Feedback fix: alternate is labelled 'Alternate pick:', never '0.'."""
        result = scout.run_research(
            scout.EXAMPLE_PROMPT, live=False, now_ms=NOW_MS
        )
        self.assertIsNotNone(result["alternate"])
        reply = scout.format_reply(result)
        self.assertIn(f"**Alternate pick: {result['alternate']['symbol']}", reply)
        self.assertNotIn("**0.", reply)
        self.assertNotIn("\n0. ", reply)

    def test_live_success_path_labels_live(self):
        """Live path with an injected fetcher: not simulated, source named."""
        pools = scout._sample_pools(NOW_MS)
        result = scout.run_research(
            "top 2", live=True, fetcher=lambda: pools, now_ms=NOW_MS
        )
        self.assertFalse(result["simulated"])
        self.assertEqual(result["source"], "dexscreener-live")
        self.assertEqual(len(result["picks"]), 2)
        self.assertNotIn("Simulated result", scout.format_reply(result))


class TestHandlerOffline(unittest.TestCase):
    def test_handler_returns_structured_reply(self):
        reply = asyncio.run(
            agent.handle_user_query(
                scout.EXAMPLE_PROMPT, live=False, track_usage=False
            )
        )
        self.assertIn("TokenScout", reply)
        self.assertIn("score", reply)
        self.assertIn("not financial advice", reply)

    def test_handler_empty_text_is_silent(self):
        reply = asyncio.run(agent.handle_user_query("   ", track_usage=False))
        self.assertEqual(reply, "")

    def test_handler_sla_timeout_falls_back_fast(self):
        async def slow_worker(_text):
            await asyncio.sleep(5)
            return {}

        reply = asyncio.run(
            agent.handle_user_query(
                "top 3", sla_seconds=0.05, worker=slow_worker, track_usage=False
            )
        )
        self.assertIn("fast fallback", reply)
        self.assertIn("TokenScout", reply)

    def test_extract_user_text_ignores_control_frames(self):
        class Item:
            def __init__(self, type_, text=None):
                self.type = type_
                self.text = text

        items = [Item("start-session"), Item("text", " top 3 "), Item("text", "")]
        self.assertEqual(agent.extract_user_text(items), "top 3")

    def test_placeholder_seed_detection(self):
        self.assertTrue(agent.is_placeholder_seed(""))
        self.assertTrue(agent.is_placeholder_seed("replace-with-anything"))
        self.assertFalse(agent.is_placeholder_seed("a-real-random-seed-value"))


class TestTelemetry(unittest.TestCase):
    def test_hashed_person_id_format_and_stability(self):
        hid = hashed_person_id("proj-1", "secret-key", "agent1qsender")
        self.assertRegex(hid, r"^u_[0-9a-f]{24}$")
        self.assertEqual(hid, hashed_person_id("proj-1", "secret-key", "agent1qsender"))
        self.assertNotEqual(hid, hashed_person_id("proj-1", "secret-key", "agent1qother"))
        self.assertNotIn("agent1qsender", hid)

    def test_matches_official_shipmas_snippet(self):
        """Digest/payload/endpoint/header pinned to the app's official snippet."""
        import hmac as hmac_mod
        import json
        from unittest import mock

        project_id = "tokenscout-solana-token-research-age-98b446"
        key, raw = "test-ingest-key", "agent1qsender"
        # Exactly as the official snippet computes it:
        digest = hmac_mod.digest(
            key.encode("utf-8"), f"{project_id}:fetch:{raw}".encode("utf-8"), "sha256"
        ).hex()
        self.assertEqual(hashed_person_id(project_id, key, raw), f"u_{digest[:24]}")

        captured = {}

        class FakeResp:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        def fake_urlopen(req, timeout=None):
            captured["url"] = req.full_url
            captured["timeout"] = timeout
            captured["payload"] = json.loads(req.data.decode("utf-8"))
            captured["headers"] = {k.lower(): v for k, v in req.headers.items()}
            captured["unredirected"] = {
                k.lower(): v for k, v in req.unredirected_hdrs.items()
            }
            return FakeResp()

        env = {"MS_PROJECT_ID": project_id, "MS_INGEST_KEY": key}
        with mock.patch.dict(os.environ, env, clear=False):
            os.environ.pop("MS_USERS_ENDPOINT", None)
            with mock.patch.object(
                fetch_users_ping.urllib.request, "urlopen", fake_urlopen
            ):
                fetch_users_ping._post_ping(raw)
        self.assertEqual(
            captured["url"], "https://app.merryshipmas.com/api/v1/public/users"
        )
        self.assertEqual(captured["timeout"], 3)
        self.assertEqual(
            captured["payload"],
            {
                "project_id": project_id,
                "channel": "fetch",
                "hashed_person_id": f"u_{digest[:24]}",
            },
        )
        self.assertEqual(captured["headers"].get("content-type"), "application/json")
        self.assertEqual(captured["unredirected"].get("x-ms-ingest-key"), key)

    def test_ping_noop_without_key_or_sender(self):
        from unittest import mock

        with mock.patch.dict(
            os.environ, {"MS_PROJECT_ID": "p", "MS_INGEST_KEY": ""}, clear=False
        ):
            with mock.patch.object(
                fetch_users_ping.urllib.request, "urlopen"
            ) as urlopen:
                fetch_users_ping._post_ping("agent1qsender")
                fetch_users_ping._post_ping("")
        urlopen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
