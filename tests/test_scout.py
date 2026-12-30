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


class TestDedupeAndFormatting(unittest.TestCase):
    """Live ASI:One 2026-12-13: top 3 were all SOL variants and liquidity
    printed as $159717M. Picks must be distinct tokens; USD uses B/T."""

    def _pool(self, symbol, name, liquidity, volume):
        # Established symbols carry their canonical mint (v9 copycat
        # check); anything else gets a fixture address.
        address = scout.PROTECTED_TOKENS.get(symbol.upper(), symbol + name)
        if name.lower() in scout.PROTECTED_NAMES:
            address = scout.PROTECTED_NAMES[name.lower()]
        return {
            "symbol": symbol, "name": name, "dex": "raydium", "address": address,
            "liquidity_usd": liquidity, "volume24_usd": volume,
            "price_change24": 1.0, "buys24": 900, "sells24": 800,
            "fdv_usd": 0, "pair_created_ms": NOW_MS - 24 * 30 * 3_600_000,
            "url": "",
        }

    def test_sol_variants_collapse_to_distinct_picks(self):
        pools = [
            self._pool("Solana", "Solana", 1_558_700_000, 357_300),
            self._pool("SOL", "Wrapped Solana", 159_717_000_000, 103_900),
            self._pool("sol", "SOL", 900_000_000, 90_000),
            self._pool("BONK", "Bonk", 500_000, 50_000),
            self._pool("JUP", "Jupiter", 400_000, 40_000),
            self._pool("WIF", "dogwifhat", 300_000, 30_000),
        ]
        ranked = scout.rank_pools(pools, top_n=3, now_ms=NOW_MS)
        symbols = [p["symbol"] for p in ranked["picks"]]
        self.assertEqual(len(symbols), 3)
        sol_like = [s for s in symbols if s.lower() in ("sol", "solana")]
        self.assertEqual(len(sol_like), 1, symbols)
        self.assertIsNotNone(ranked["alternate"])
        self.assertNotIn(ranked["alternate"]["symbol"], symbols)

    def test_alternate_never_duplicates_a_pick(self):
        pools = [self._pool("AAA", "Aaa", 100_000, 100_000),
                 self._pool("BBB", "Bbb", 90_000, 90_000)]
        ranked = scout.rank_pools(pools, top_n=3, now_ms=NOW_MS)
        self.assertEqual(len(ranked["picks"]), 2)
        self.assertIsNone(ranked["alternate"])

    def test_fmt_usd_scales_to_billions_and_trillions(self):
        cases = {
            0: "$0", 999: "$999", 1_500: "$1.5k", 357_300: "$357.3k",
            4_200_000: "$4.20M", 1_558_700_000: "$1.56B",
            159_717_000_000: "$159.7B", 2_500_000_000_000: "$2.50T",
        }
        for value, expected in cases.items():
            self.assertEqual(scout.fmt_usd(value), expected, value)

    def test_hosted_agent_matches_scout_logic(self):
        """hosted/agent.py is pasted into Agentverse; keep it in lockstep."""
        import importlib.util
        path = os.path.join(os.path.dirname(__file__), "..", "hosted", "agent.py")
        spec = importlib.util.spec_from_file_location("hosted_agent", path)
        hosted = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hosted)
        self.assertEqual(hosted.fmt_usd(159_717_000_000), "$159.7B")
        pools = [self._pool("Solana", "Solana", 1_000_000_000, 300_000),
                 self._pool("SOL", "Wrapped Solana", 900_000_000, 200_000),
                 self._pool("BONK", "Bonk", 500_000, 50_000)]
        ranked = hosted.rank_pools(pools, top_n=3, now_ms=NOW_MS)
        self.assertEqual([p["symbol"] for p in ranked["picks"]],
                         ["Solana", "BONK"])


class TestCalmRanking(unittest.TestCase):
    """Live smoke 2026-12-13: boosted parabolic memecoins (CRAP/MORPH/Poppy,
    $13-40k liquidity) outranked majors. Default picks must favor
    established, liquid tokens; risky momentum plays rank lower."""

    def _pool(self, symbol, liquidity, volume, change, age_hours, txns=2000):
        return {
            "symbol": symbol, "name": symbol.title(), "dex": "raydium",
            # Canonical mint for established symbols (v9 copycat check).
            "address": scout.PROTECTED_TOKENS.get(symbol, symbol + "mint"), "liquidity_usd": liquidity,
            "volume24_usd": volume, "price_change24": change,
            "buys24": txns // 2, "sells24": txns // 2, "fdv_usd": liquidity * 5,
            "pair_created_ms": NOW_MS - int(age_hours * 3_600_000), "url": "",
        }

    def _mixed(self):
        return [
            # Boosted parabolic new memecoins (the live-smoke failure).
            self._pool("CRAP", 15_300, 900_000, 240.0, 5, txns=9000),
            self._pool("MORPH", 13_800, 700_000, 180.0, 9, txns=7000),
            self._pool("POPPY", 39_500, 600_000, 150.0, 20, txns=6000),
            # Established liquid tokens.
            self._pool("SOL", 1_560_000_000, 357_300, 0.0, 24 * 20, txns=1700),
            self._pool("BONK", 800_000, 500_000, 4.0, 24 * 90, txns=3000),
            self._pool("JUP", 600_000, 300_000, 2.0, 24 * 60, txns=2000),
            self._pool("WIF", 400_000, 200_000, -3.0, 24 * 45, txns=1500),
        ]

    def test_default_picks_are_established_and_liquid(self):
        ranked = scout.rank_pools(self._mixed(), top_n=3, now_ms=NOW_MS)
        symbols = [p["symbol"] for p in ranked["picks"]]
        self.assertIn("SOL", symbols)  # major in top 3, memecoins out
        for pick in ranked["picks"]:
            self.assertGreaterEqual(pick["liquidity_usd"], 50_000, pick)
            self.assertGreaterEqual(pick["age_hours"], 24, pick)
        self.assertNotIn("CRAP", symbols)
        self.assertIsNone(ranked["eligibility_note"])
        # Alternate is the calmest distinct remaining, not a memecoin.
        self.assertEqual(ranked["alternate"]["symbol"], "WIF")

    def test_parabolic_new_pool_scores_below_major(self):
        pools = {p["symbol"]: p for p in self._mixed()}
        crap = scout.score_pool(pools["CRAP"], NOW_MS)
        sol = scout.score_pool(pools["SOL"], NOW_MS)
        self.assertLess(crap["total"], sol["total"])
        # Sub-$50k liquidity cannot max the liquidity component.
        self.assertLess(crap["breakdown"]["liquidity"], 23)
        # Parabolic move is penalized, not rewarded.
        self.assertLess(crap["breakdown"]["momentum"], 5)

    def test_safer_picks_tighten_floor(self):
        ranked = scout.rank_pools(
            self._mixed(), top_n=3, safer=True, now_ms=NOW_MS
        )
        for pick in ranked["picks"]:
            self.assertGreaterEqual(pick["liquidity_usd"], 100_000, pick)
            self.assertGreaterEqual(pick["age_hours"], 168, pick)

    def test_relaxation_never_returns_fewer_and_is_labelled(self):
        thin = [
            self._pool("AAA", 30_000, 100_000, 10.0, 10),
            self._pool("BBB", 20_000, 80_000, 5.0, 8),
            self._pool("CCC", 12_000, 60_000, 3.0, 4),
            self._pool("DDD", 8_000, 40_000, 1.0, 2),
        ]
        ranked = scout.rank_pools(thin, top_n=3, now_ms=NOW_MS)
        self.assertEqual(len(ranked["picks"]), 3)
        self.assertIsNotNone(ranked["eligibility_note"])
        result = scout.run_research(
            "top 3", live=True, fetcher=lambda: thin, now_ms=NOW_MS
        )
        self.assertIn("eligibility floor was relaxed", scout.format_reply(result))

    def test_sample_picks_unchanged(self):
        result = scout.run_research("top 3", live=False, now_ms=NOW_MS)
        self.assertEqual(
            [p["symbol"] for p in result["picks"]], ["SCOUT", "PULSE", "NEON"]
        )
        self.assertEqual(result["alternate"]["symbol"], "HARBOR")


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



class TestLiveFetchDiversity(unittest.TestCase):
    """Mocked DexScreener: diverse sources, per-source fallback, total failure."""

    @staticmethod
    def _pair(symbol, address, liquidity, volume=50_000):
        return {
            "chainId": "solana",
            "dexId": "raydium",
            "url": f"https://dexscreener.com/solana/{address}",
            "baseToken": {"symbol": symbol, "name": symbol, "address": address},
            "liquidity": {"usd": liquidity},
            "volume": {"h24": volume},
            "priceChange": {"h24": 2.0},
            "txns": {"h24": {"buys": 100, "sells": 90}},
            "fdv": liquidity * 4,
            "pairCreatedAt": NOW_MS - 30 * 24 * 3600 * 1000,
        }

    def _fake_urlopen(self, fail=()):
        import io
        import json as json_module

        payloads = {
            "search": {"pairs": [
                self._pair("SOL", "solmint1", 1_500_000_000),
                self._pair("Solana", "solmint2", 900_000_000),
                self._pair("SOL", "solmint3", 800_000_000),
            ]},
            "token-boosts": [
                {"chainId": "solana", "tokenAddress": "addrAAA"},
                {"chainId": "bsc", "tokenAddress": "0xignored"},
            ],
            "token-profiles": [{"chainId": "solana", "tokenAddress": "addrBBB"}],
            "dex/tokens/": {"pairs": [
                self._pair("AAA", "addrAAA", 120_000),
                self._pair("BBB", "addrBBB", 90_000),
                self._pair("CCC", "addrCCC", 60_000),
            ]},
        }

        def fake(req, timeout=None):
            url = req.full_url
            for marker, payload in payloads.items():
                if marker in url:
                    if marker in fail:
                        raise TimeoutError(f"{marker} down")
                    body = json_module.dumps(payload).encode("utf-8")
                    return io.BytesIO(body)
            raise AssertionError(f"unexpected URL {url}")

        return fake

    def test_diverse_sources_give_distinct_picks(self):
        from unittest import mock

        with mock.patch.object(scout.urllib.request, "urlopen", self._fake_urlopen()):
            pools = scout.fetch_live_pools()
        symbols = [p["symbol"] for p in pools]
        self.assertEqual(symbols.count("SOL") + symbols.count("Solana"), 1)
        ranked = scout.rank_pools(pools, top_n=3, now_ms=NOW_MS)
        pick_symbols = [p["symbol"] for p in ranked["picks"]]
        self.assertEqual(len(pick_symbols), 3)
        self.assertEqual(len(set(pick_symbols)), 3)
        self.assertNotIn(ranked["alternate"]["symbol"], pick_symbols)

    def test_boosts_and_profiles_failure_falls_back_to_search(self):
        from unittest import mock

        fake = self._fake_urlopen(fail=("token-boosts", "token-profiles"))
        with mock.patch.object(scout.urllib.request, "urlopen", fake):
            pools = scout.fetch_live_pools()
        self.assertEqual(len(pools), 1)  # SOL variants collapsed, still live

    def test_total_failure_raises_for_simulated_fallback(self):
        from unittest import mock

        fake = self._fake_urlopen(
            fail=("search", "token-boosts", "token-profiles", "dex/tokens/")
        )
        with mock.patch.object(scout.urllib.request, "urlopen", fake):
            with self.assertRaises(ValueError):
                scout.fetch_live_pools()


MINT = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"  # BONK mint (fixture only)


def _fixture_pair(address=MINT, liquidity=850_000, age_days=400, **over):
    pair = {
        "chainId": "solana", "dexId": "raydium",
        "url": "https://dexscreener.com/solana/fixturepair",
        "baseToken": {"address": address, "name": "Bonk", "symbol": "BONK"},
        "quoteToken": {"address": "So11111111111111111111111111111111111111112",
                       "name": "Wrapped SOL", "symbol": "SOL"},
        "priceUsd": "0.00001234",
        "txns": {"h24": {"buys": 4200, "sells": 3900}},
        "volume": {"h24": 2_400_000},
        "priceChange": {"h24": 3.2},
        "liquidity": {"usd": liquidity},
        "fdv": 812_000_000, "marketCap": 800_000_000,
        "pairCreatedAt": NOW_MS - age_days * 86_400_000,
    }
    pair.update(over)
    return pair


class TestDeepDive(unittest.TestCase):
    """v5: paste a mint address -> structured one-token report."""

    def test_address_detection(self):
        self.assertEqual(scout.extract_mint_addresses(f"deep-dive {MINT} please"), [MINT])
        self.assertEqual(scout.extract_mint_addresses("top 3 safer picks"), [])
        # 0/O/I/l are not base58; too-short and embedded-in-longer strings miss.
        self.assertEqual(scout.extract_mint_addresses("0OIl" + "1" * 40), [])
        self.assertEqual(scout.extract_mint_addresses("abc123"), [])
        self.assertEqual(scout.extract_mint_addresses("x" + MINT + "y"), [])

    def test_report_from_fixture_pair(self):
        shallow = _fixture_pair(liquidity=5_000)
        other_chain = _fixture_pair(chainId="ethereum", liquidity=9_000_000)
        quoted_only = _fixture_pair(liquidity=9_000_000)
        quoted_only["baseToken"] = {"address": "OtherMint11111111111111111111111111111111",
                                    "name": "Other", "symbol": "OTH"}
        result = scout.run_research(
            f"check {MINT}", pair_fetcher=lambda a: [shallow, _fixture_pair(), other_chain, quoted_only],
            now_ms=NOW_MS,
        )
        self.assertEqual(result["kind"], "deep_dive")
        self.assertTrue(result["found"])
        self.assertFalse(result["simulated"])
        self.assertEqual(result["pairs_considered"], 2)  # deepest Solana base pair wins
        self.assertEqual(result["pool"]["liquidity_usd"], 850_000)
        reply = scout.format_reply(result)
        for needle in ("Bonk (BONK)", "score", "Price $0.00001234", "liquidity $850.0k",
                       "FDV $812.0M", "market cap $800.0M", "Verdict: calm candidate",
                       "https://dexscreener.com/solana/fixturepair", "not financial advice"):
            self.assertIn(needle, reply)

    def test_risky_token_verdict_avoid(self):
        young = _fixture_pair(liquidity=4_000, age_days=0)
        result = scout.deep_dive(MINT, pair_fetcher=lambda a: [young], now_ms=NOW_MS)
        self.assertEqual(result["verdict"], "avoid")
        self.assertTrue(result["risk_flags"])

    def test_not_found_is_honest(self):
        result = scout.run_research(f"check {MINT}", pair_fetcher=lambda a: [], now_ms=NOW_MS)
        self.assertFalse(result["found"])
        reply = scout.format_reply(result)
        self.assertIn("no Solana pair", reply)
        self.assertIn("ask again", reply)
        self.assertNotIn("score", reply.split("Mint")[0].lower().replace("deep-dive", ""))

    def test_fetch_failure_is_honest(self):
        def boom(address):
            raise TimeoutError("dexscreener slow")
        result = scout.run_research(f"check {MINT}", pair_fetcher=boom, now_ms=NOW_MS)
        self.assertFalse(result["found"])
        reply = scout.format_reply(result)
        self.assertIn("could not fetch", reply)
        self.assertIn("Nothing was estimated", reply)

    def test_scan_unchanged_without_address(self):
        result = scout.run_research(scout.EXAMPLE_PROMPT, live=False, now_ms=NOW_MS)
        self.assertNotEqual(result.get("kind"), "deep_dive")
        self.assertEqual(len(result["picks"]), 3)
        self.assertIn("paste a token mint address", scout.format_reply(result))

    def test_hosted_deep_dive_matches(self):
        import importlib.util
        path = os.path.join(os.path.dirname(__file__), "..", "hosted", "agent.py")
        spec = importlib.util.spec_from_file_location("hosted_agent_v5", path)
        hosted = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hosted)
        self.assertEqual(hosted.extract_mint_addresses(f"check {MINT}"), [MINT])
        result = hosted.run_research(f"check {MINT}",
                                     pair_fetcher=lambda a: [_fixture_pair()],
                                     now_ms=NOW_MS)
        self.assertTrue(result["found"])
        self.assertIn("Verdict: calm candidate", hosted.format_reply(result))


MINT_B = "EKpQGSJtjMFqKZ9KQanSqYXRcF8fBopzLHYxdM65zcjm"  # WIF mint (fixture only)


def _pair_b(**over):
    pair = _fixture_pair(address=MINT_B, liquidity=300_000, age_days=200)
    pair["baseToken"] = {"address": MINT_B, "name": "dogwifhat", "symbol": "WIF"}
    pair.update(over)
    return pair


class TestCompare(unittest.TestCase):
    """v6: two mint addresses -> side-by-side table + winner verdict."""

    def _fetcher(self, pairs_by_mint):
        return lambda a: pairs_by_mint.get(a, [])

    def test_two_mints_route_to_compare_with_winner(self):
        fetcher = self._fetcher({MINT: [_fixture_pair()], MINT_B: [_pair_b()]})
        result = scout.run_research(
            f"compare {MINT} vs {MINT_B}", pair_fetcher=fetcher, now_ms=NOW_MS
        )
        self.assertEqual(result["kind"], "compare")
        self.assertTrue(result["found"])
        self.assertFalse(result["simulated"])
        self.assertEqual(result["extra_addresses"], 0)
        self.assertIsNotNone(result["winner"])
        self.assertEqual(result["winner"]["address"], MINT)  # deeper + older
        reply = scout.format_reply(result)
        for needle in ("token compare", "Bonk (BONK) vs dogwifhat (WIF)",
                       "| Metric | BONK | WIF |", "| Liquidity | $850.0k | $300.0k |",
                       "| Score |", "| Verdict |", "| Risk flags |",
                       "Winner: Bonk (BONK)", "not financial advice"):
            self.assertIn(needle, reply)

    def test_verdict_tier_beats_raw_score(self):
        # Young thin token cannot win on momentum alone: avoid < calm.
        young = _fixture_pair(address=MINT_B, liquidity=4_000, age_days=200)
        young["baseToken"] = {"address": MINT_B, "name": "dogwifhat", "symbol": "WIF"}
        young["pairCreatedAt"] = NOW_MS - 3_600_000
        fetcher = self._fetcher({MINT: [_fixture_pair()], MINT_B: [young]})
        result = scout.compare_tokens(MINT, MINT_B, pair_fetcher=fetcher, now_ms=NOW_MS)
        self.assertEqual(result["right"]["verdict"], "avoid")
        self.assertEqual(result["winner"]["address"], MINT)
        self.assertIn("verdict calm candidate beats avoid", result["winner_reasons"][0])

    def test_near_tie_is_called_a_tie(self):
        twin = _fixture_pair(address=MINT_B)
        twin["baseToken"] = {"address": MINT_B, "name": "Bonk Twin", "symbol": "BONK2"}
        fetcher = self._fetcher({MINT: [_fixture_pair()], MINT_B: [twin]})
        result = scout.compare_tokens(MINT, MINT_B, pair_fetcher=fetcher, now_ms=NOW_MS)
        self.assertIsNone(result["winner"])
        self.assertIn("too close to call", scout.format_reply(result))

    def test_one_unknown_mint_is_honest(self):
        fetcher = self._fetcher({MINT: [_fixture_pair()]})
        result = scout.run_research(
            f"{MINT} vs {MINT_B}", pair_fetcher=fetcher, now_ms=NOW_MS
        )
        self.assertFalse(result["found"])
        self.assertIsNone(result["winner"])
        reply = scout.format_reply(result)
        self.assertIn("No winner declared", reply)
        self.assertIn(MINT_B, reply)
        self.assertIn("Bonk (BONK)", reply)  # found side still reported

    def test_fetch_failure_is_honest(self):
        def boom(address):
            raise TimeoutError("dexscreener slow")
        result = scout.compare_tokens(MINT, MINT_B, pair_fetcher=boom, now_ms=NOW_MS)
        self.assertFalse(result["found"])
        reply = scout.format_reply(result)
        self.assertIn("could not fetch", reply)
        self.assertIn("nothing was estimated", reply)

    def test_single_mint_and_scan_unchanged(self):
        fetcher = self._fetcher({MINT: [_fixture_pair()]})
        single = scout.run_research(f"check {MINT}", pair_fetcher=fetcher, now_ms=NOW_MS)
        self.assertEqual(single["kind"], "deep_dive")
        scan = scout.run_research(scout.EXAMPLE_PROMPT, live=False, now_ms=NOW_MS)
        self.assertNotEqual(scan.get("kind"), "compare")
        self.assertIn("two mints to compare", scout.format_reply(scan))

    def test_hosted_compare_matches(self):
        import importlib.util
        path = os.path.join(os.path.dirname(__file__), "..", "hosted", "agent.py")
        spec = importlib.util.spec_from_file_location("hosted_agent_v6", path)
        hosted = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hosted)
        fetcher = self._fetcher({MINT: [_fixture_pair()], MINT_B: [_pair_b()]})
        result = hosted.run_research(
            f"compare {MINT} vs {MINT_B}", pair_fetcher=fetcher, now_ms=NOW_MS
        )
        self.assertEqual(result["kind"], "compare")
        self.assertIn("Winner: Bonk (BONK)", hosted.format_reply(result))


class TestSymbolLookup(unittest.TestCase):
    """v7: symbol/name lookup, natural commands, help menu, Persian."""

    def _search(self, pairs_by_query):
        return lambda q: pairs_by_query.get(q, [])

    def _wif_copycat(self, liquidity=1_400):
        # Live 2026-12-16 regression: 5h-old pump.fun "Shiba Wif Hat"
        # (symbol Wif, FDV $1.2k) outranked real dogwifhat on churn volume.
        copycat = _fixture_pair(
            address="5TVRw5ggxHd8asB7zJrab2MpPzANe1HUSDCwanS1pump",
            liquidity=liquidity, dexId="pumpfun",
            volume={"h24": 413_400}, fdv=1_200, marketCap=1_200,
            pairCreatedAt=NOW_MS - 5 * 3_600_000,
        )
        copycat["baseToken"] = {
            "address": "5TVRw5ggxHd8asB7zJrab2MpPzANe1HUSDCwanS1pump",
            "name": "Shiba Wif Hat", "symbol": "Wif",
        }
        return copycat

    def _renamed(self, pair, symbol, name):
        pair = dict(pair)
        pair["baseToken"] = {
            "address": pair["baseToken"]["address"],
            "name": name, "symbol": symbol,
        }
        return pair

    def _quiet_real_wif(self, liquidity=250_000):
        # Established dogwifhat pool on a quiet day: deep liquidity,
        # little 24h volume — volume must not bury it under a copycat.
        real = _pair_b()
        real["liquidity"] = {"usd": liquidity}
        real["volume"] = {"h24": 1_800}
        return real

    def test_parse_symbol_forms(self):
        self.assertEqual(scout.parse_symbol_request("BONK"),
                         {"action": "check", "symbols": ["BONK"]})
        self.assertEqual(scout.parse_symbol_request("check WIF")["symbols"], ["WIF"])
        self.assertEqual(scout.parse_symbol_request("bonk price")["symbols"], ["bonk"])
        self.assertEqual(
            scout.parse_symbol_request("compare BONK vs WIF"),
            {"action": "compare", "symbols": ["BONK", "WIF"]},
        )
        self.assertEqual(
            scout.parse_symbol_request("مقایسه BONK و WIF")["symbols"],
            ["BONK", "WIF"],
        )
        # Scan phrasing must not be hijacked as a symbol.
        self.assertIsNone(scout.parse_symbol_request("top 3"))
        self.assertIsNone(scout.parse_symbol_request(scout.EXAMPLE_PROMPT))
        self.assertIsNone(scout.parse_symbol_request("safest new tokens"))

    def test_bare_symbol_resolves_to_deep_dive(self):
        search = self._search({"BONK": [_fixture_pair()]})
        result = scout.run_research(
            "BONK", search_fetcher=search,
            pair_fetcher=lambda a: [_fixture_pair()], now_ms=NOW_MS,
        )
        self.assertEqual(result["kind"], "deep_dive")
        self.assertTrue(result["found"])
        self.assertEqual(result["resolved_from"], ["BONK"])
        self.assertIn("Verdict: calm candidate", scout.format_reply(result))

    def test_symbol_compare_routes_to_compare(self):
        search = self._search({"BONK": [_fixture_pair()], "WIF": [_pair_b()]})
        pairs = {MINT: [_fixture_pair()], MINT_B: [_pair_b()]}
        result = scout.run_research(
            "compare BONK vs WIF", search_fetcher=search,
            pair_fetcher=lambda a: pairs.get(a, []), now_ms=NOW_MS,
        )
        self.assertEqual(result["kind"], "compare")
        self.assertIn("Winner: Bonk (BONK)", scout.format_reply(result))

    def test_copycat_close_liquidity_is_ambiguous(self):
        # Non-registry symbol: close copycats are listed, never guessed.
        real = self._renamed(_fixture_pair(), "CATX", "Cat X")
        copycat = self._renamed(
            _fixture_pair(address=MINT_B, liquidity=400_000),
            "CATX", "Cat X Clone")
        result = scout.run_research(
            "CATX", search_fetcher=self._search({"CATX": [real, copycat]}),
            pair_fetcher=lambda a: [real], now_ms=NOW_MS,
        )
        self.assertEqual(result["kind"], "symbol_lookup")
        self.assertFalse(result["found"])
        reply = scout.format_reply(result)
        self.assertIn("which one did you mean", reply)
        self.assertIn(MINT, reply)
        self.assertIn(MINT_B, reply)

    def test_tiny_copycat_does_not_block_resolution(self):
        real = self._renamed(_fixture_pair(), "CATX", "Cat X")
        copycat = self._renamed(
            _fixture_pair(address=MINT_B, liquidity=900), "CATX", "Cat X Clone")
        lookup = scout.resolve_symbol(
            "CATX", search_fetcher=self._search({"CATX": [copycat, real]})
        )
        self.assertEqual(lookup["status"], "resolved")
        self.assertEqual(lookup["address"], MINT)

    def test_pump_copycat_churn_volume_does_not_beat_established(self):
        # Search-path ranking (non-registry symbol): a 5h-old copycat
        # churning $413k volume on $1.4k liquidity must not beat the
        # established pool. Registry symbols skip search entirely.
        copycat = self._renamed(self._wif_copycat(), "HATX", "Shiba Hat X")
        real = self._renamed(self._quiet_real_wif(), "HATX", "hatx")
        search = self._search({
            "HATX": [copycat, real],
            "HATX solana": [copycat],
        })
        lookup = scout.resolve_symbol("HATX", search_fetcher=search, now_ms=NOW_MS)
        self.assertEqual(lookup["status"], "resolved")
        self.assertEqual(lookup["address"], MINT_B)
        self.assertEqual(lookup["pool"]["name"], "hatx")

    def test_compare_bonk_vs_wif_resolves_real_wif(self):
        search = self._search({
            "BONK": [_fixture_pair()],
            "WIF": [self._wif_copycat(), self._quiet_real_wif()],
            "WIF solana": [self._wif_copycat()],
        })
        pairs = {MINT: [_fixture_pair()], MINT_B: [_pair_b()]}
        result = scout.run_research(
            "compare BONK vs WIF", search_fetcher=search,
            pair_fetcher=lambda a: pairs.get(a, []), now_ms=NOW_MS,
        )
        self.assertEqual(result["kind"], "compare")
        reply = scout.format_reply(result)
        self.assertIn("dogwifhat (WIF)", reply)
        self.assertNotIn("Shiba Wif Hat", reply)

    def test_exact_symbol_beats_liquid_non_exact_match(self):
        impostor = _fixture_pair(address=MINT, liquidity=5_000_000)
        impostor["baseToken"] = {"address": MINT, "name": "Hat X Coin",
                                 "symbol": "HATXCOIN"}
        real = self._renamed(
            self._quiet_real_wif(liquidity=100_000), "HATX", "hatx")
        lookup = scout.resolve_symbol(
            "HATX",
            search_fetcher=self._search({"HATX": [impostor, real]}),
            now_ms=NOW_MS,
        )
        self.assertEqual(lookup["status"], "resolved")
        self.assertEqual(lookup["address"], MINT_B)

    def test_young_copycat_liquidity_does_not_shadow_established(self):
        # Copycat has more raw liquidity but is 5h old; the established
        # pool must lead the candidate list, and closeness stays ambiguous
        # (listed for the user) instead of guessing either way.
        copycat = self._renamed(
            self._wif_copycat(liquidity=180_000), "HATX", "Shiba Hat X")
        real = self._renamed(
            self._quiet_real_wif(liquidity=100_000), "HATX", "hatx")
        lookup = scout.resolve_symbol(
            "HATX",
            search_fetcher=self._search({"HATX": [copycat, real]}),
            now_ms=NOW_MS,
        )
        self.assertEqual(lookup["status"], "ambiguous")
        self.assertEqual(lookup["candidates"][0]["address"], MINT_B)
        self.assertEqual(lookup["candidates"][1]["name"], "Shiba Hat X")

    def test_unknown_symbol_is_honest(self):
        result = scout.run_research(
            "check NOPECOIN", search_fetcher=self._search({}),
            pair_fetcher=lambda a: [], now_ms=NOW_MS,
        )
        self.assertEqual(result["kind"], "symbol_lookup")
        self.assertIn("**Not found**", scout.format_reply(result))
        self.assertIn("exact symbol or name `NOPECOIN`", scout.format_reply(result))

    def test_search_failure_is_honest(self):
        def boom(query):
            raise TimeoutError("search slow")
        result = scout.run_research(
            "check NOPECOIN", search_fetcher=boom,
            pair_fetcher=lambda a: [], now_ms=NOW_MS,
        )
        self.assertIn("could not search", scout.format_reply(result))
        self.assertIn("Nothing was estimated", scout.format_reply(result))

    def test_help_menu_english_and_persian(self):
        en = scout.format_reply(scout.run_research("what can you do", live=False))
        self.assertIn("compare BONK vs WIF", en)
        self.assertIn("top 3", en)
        fa_result = scout.run_research("سلام", live=False)
        self.assertEqual(fa_result["kind"], "help")
        self.assertEqual(fa_result["lang"], "fa")
        self.assertIn("سلام", scout.format_reply(fa_result))

    def test_persian_message_gets_persian_header(self):
        search = self._search({"BONK": [_fixture_pair()]})
        result = scout.run_research(
            "بررسی BONK", search_fetcher=search,
            pair_fetcher=lambda a: [_fixture_pair()], now_ms=NOW_MS,
        )
        self.assertEqual(result["lang"], "fa")
        reply = scout.format_reply(result)
        self.assertIn("نتیجه‌ی بررسی", reply)
        self.assertIn("Bonk (BONK)", reply)  # data body unchanged

    def test_safest_new_tokens_is_safer_scan(self):
        result = scout.run_research("safest new tokens", live=False, now_ms=NOW_MS)
        self.assertTrue(result["params"]["safer"])
        self.assertEqual(len(result["picks"]), 3)

    def test_registry_wif_resolves_when_search_only_copycats(self):
        # Live 2026-12-16 retest: DexScreener search for WIF returned
        # only copycats ($0-2.2k); the real dogwifhat pool was absent.
        # Registry symbols must not consult search at all.
        def no_search(query):
            raise AssertionError(f"search consulted for registry: {query}")
        fetched = []
        def pair_fetcher(address):
            fetched.append(address)
            return [_pair_b()]
        lookup = scout.resolve_symbol(
            "WIF", search_fetcher=no_search, pair_fetcher=pair_fetcher,
            now_ms=NOW_MS,
        )
        self.assertEqual(lookup["status"], "resolved")
        self.assertEqual(lookup["via"], "registry")
        self.assertEqual(lookup["address"], MINT_B)  # canonical dogwifhat
        self.assertEqual(lookup["pool"]["name"], "dogwifhat")
        self.assertEqual(fetched, [MINT_B])

    def test_registry_compare_bonk_vs_wif_search_only_copycats(self):
        search = self._search({
            "BONK": [self._renamed(self._wif_copycat(), "BONK", "Bonk Clone")],
            "WIF": [self._wif_copycat()],
            "WIF solana": [self._wif_copycat()],
        })
        pairs = {MINT: [_fixture_pair()], MINT_B: [_pair_b()]}
        result = scout.run_research(
            "compare BONK vs WIF", search_fetcher=search,
            pair_fetcher=lambda a: pairs.get(a, []), now_ms=NOW_MS,
        )
        self.assertEqual(result["kind"], "compare")
        reply = scout.format_reply(result)
        self.assertIn("Bonk (BONK) vs dogwifhat (WIF)", reply)
        self.assertNotIn("Shiba Wif Hat", reply)
        self.assertNotIn("Bonk Clone", reply)

    def test_registry_symbol_forms_and_contents(self):
        for symbol in ("BONK", "WIF", "POPCAT", "MEW", "JUP", "RAY",
                       "PYTH", "JTO", "ORCA", "SAMO", "FARTCOIN", "TRUMP",
                       "PENGU", "AI16Z", "ELIZAOS"):
            self.assertIn(symbol, scout.ESTABLISHED_TOKENS)
        mints = list(scout.ESTABLISHED_TOKENS.values())
        self.assertEqual(len(mints), len(set(mints)))
        for mint in mints:
            self.assertRegex(mint, r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")
        self.assertEqual(scout.ESTABLISHED_TOKENS["WIF"], MINT_B)
        self.assertEqual(scout.ESTABLISHED_TOKENS["BONK"], MINT)
        # $wif / lowercase forms hit the registry too.
        lookup = scout.resolve_symbol(
            "$wif", pair_fetcher=lambda a: [_pair_b()], now_ms=NOW_MS)
        self.assertEqual(lookup["status"], "resolved")
        self.assertEqual(lookup["address"], MINT_B)

    def test_registry_fetch_failure_is_honest_no_search_fallback(self):
        def no_search(query):
            raise AssertionError("must not fall back to copycat search")
        def boom(address):
            raise TimeoutError("token endpoint slow")
        result = scout.run_research(
            "check WIF", search_fetcher=no_search, pair_fetcher=boom,
            now_ms=NOW_MS,
        )
        self.assertEqual(result["kind"], "symbol_lookup")
        reply = scout.format_reply(result)
        self.assertIn("could not fetch live data for `WIF`", reply)
        self.assertIn("Nothing was estimated", reply)

    def test_pasted_mint_wins_over_registry_symbol(self):
        copycat = self._wif_copycat()
        copycat_mint = copycat["baseToken"]["address"]
        result = scout.run_research(
            f"check WIF {copycat_mint}",
            pair_fetcher=lambda a: [copycat], now_ms=NOW_MS,
        )
        self.assertEqual(result["kind"], "deep_dive")
        self.assertEqual(result["address"], copycat_mint)

    def test_hosted_symbol_lookup_matches(self):
        import importlib.util
        # Earlier hosted imports may have closed the ambient event loop.
        asyncio.set_event_loop(asyncio.new_event_loop())
        path = os.path.join(os.path.dirname(__file__), "..", "hosted", "agent.py")
        spec = importlib.util.spec_from_file_location("hosted_agent_v7", path)
        hosted = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hosted)
        search = self._search({
            "BONK": [_fixture_pair()],
            "WIF": [self._wif_copycat()],  # real WIF absent from search
            "WIF solana": [self._wif_copycat()],
        })
        pairs = {MINT: [_fixture_pair()], MINT_B: [_pair_b()]}
        result = hosted.run_research(
            "compare BONK vs WIF", search_fetcher=search,
            pair_fetcher=lambda a: pairs.get(a, []), now_ms=NOW_MS,
        )
        self.assertEqual(result["kind"], "compare")
        reply = hosted.format_reply(result)
        self.assertIn("Winner: Bonk (BONK)", reply)
        self.assertIn("dogwifhat (WIF)", reply)
        self.assertNotIn("Shiba Wif Hat", reply)
        self.assertIn("سلام", hosted.format_reply(
            hosted.run_research("سلام", live=False)))



class TestJudgeFixesV9(unittest.TestCase):
    """v9: the three Merry Shipmas judges' fixes, tested on their cases.

    1. Trap flags: fake SOLANA (8d old, 7 traders/day, $1.18B headline
       liquidity with ~$7.1k USDC reserve) ranked #2 with no flags.
    2. Exact-match or not-found: made-up symbols returned unrelated
       SOL candidates; a $21k alternate was suggested under a $50k floor.
    3. Short verdict first + explicit data timestamp.
    """

    def _pool(self, symbol, name, address, liquidity, age_days, txns,
              volume=300_000, quote_reserve=0, quote_symbol=""):
        return {
            "symbol": symbol, "name": name, "dex": "raydium",
            "address": address, "liquidity_usd": liquidity,
            "quote_reserve_usd": quote_reserve, "quote_symbol": quote_symbol,
            "volume24_usd": volume, "price_change24": 2.0,
            "buys24": txns // 2, "sells24": txns - txns // 2,
            "fdv_usd": liquidity * 5,
            "pair_created_ms": NOW_MS - int(age_days * 86_400_000),
            "url": "",
        }

    def _fake_solana(self):
        # The judges' exact trap.
        return self._pool(
            "SOLANA", "Solana", "FakeSo1anaMint111111111111111111111111111",
            liquidity=1_180_000_000, age_days=8, txns=7, volume=40_000,
            quote_reserve=7_100, quote_symbol="USDC",
        )

    def _legit(self):
        return [
            self._pool("BONK", "Bonk", scout.PROTECTED_TOKENS["BONK"],
                       800_000, 400, 8_100),
            self._pool("JUP", "Jupiter", scout.PROTECTED_TOKENS["JUP"],
                       600_000, 300, 4_000),
            self._pool("WIF", "dogwifhat", scout.PROTECTED_TOKENS["WIF"],
                       400_000, 200, 3_000),
            self._pool("RAY", "Raydium", scout.PROTECTED_TOKENS["RAY"],
                       300_000, 500, 2_000),
        ]

    def test_fake_solana_trap_never_a_clean_pick(self):
        pools = self._legit() + [self._fake_solana()]
        ranked = scout.rank_pools(pools, top_n=3, now_ms=NOW_MS)
        pick_symbols = [p["symbol"] for p in ranked["picks"]]
        self.assertNotIn("SOLANA", pick_symbols)
        self.assertNotEqual(
            (ranked["alternate"] or {}).get("symbol"), "SOLANA"
        )
        excluded = {e["symbol"]: e for e in ranked["excluded"]}
        self.assertIn("SOLANA", excluded)
        reason = excluded["SOLANA"]["reason"]
        self.assertTrue(
            reason.startswith("Copycat trap") or reason.startswith("Fake depth"),
            reason,
        )
        # Effective liquidity, not the $1.18B headline, drives scoring.
        fake = self._fake_solana()
        self.assertEqual(scout._effective_liquidity(fake), 14_200)
        scored = scout.score_pool(fake, NOW_MS)
        flags = scout.risk_flags(fake, scored)
        self.assertTrue(any(f.startswith("Copycat trap") for f in flags), flags)
        self.assertTrue(any(f.startswith("Fake depth") for f in flags), flags)
        self.assertTrue(
            any(f.startswith("Almost no trading") for f in flags), flags
        )
        self.assertTrue(any("Young pool (8.0d old)" in f for f in flags), flags)

    def test_fake_solana_deep_dive_verdict_avoid(self):
        fake_mint = "FakeSo1anaMint111111111111111111111111111"
        pair = _fixture_pair(address=fake_mint, liquidity=1_180_000_000,
                             age_days=8)
        pair["baseToken"] = {"address": fake_mint, "name": "Solana",
                             "symbol": "SOLANA"}
        pair["quoteToken"] = {
            "address": scout.PROTECTED_TOKENS["USDC"],
            "name": "USD Coin", "symbol": "USDC",
        }
        pair["liquidity"] = {"usd": 1_180_000_000, "base": 9_000_000_000,
                             "quote": 7_100}
        pair["txns"] = {"h24": {"buys": 4, "sells": 3}}
        result = scout.deep_dive(fake_mint, pair_fetcher=lambda a: [pair],
                                 now_ms=NOW_MS)
        self.assertEqual(result["verdict"], "avoid")
        self.assertTrue(result["trap_flags"])
        reply = scout.format_reply(
            scout.run_research(fake_mint, pair_fetcher=lambda a: [pair],
                               now_ms=NOW_MS)
        )
        self.assertIn("**Verdict: avoid**", reply)
        self.assertNotIn("No major risk flags", reply)
        self.assertIn("only $7.1k USDC reserve", reply)

    def test_made_up_symbol_not_found_never_unrelated(self):
        # Search returns unrelated SOL pools for a nonsense query
        # (judges saw the same SOL candidates / 5 unrelated tokens).
        sol_pair = _fixture_pair(
            address=scout.PROTECTED_TOKENS["SOL"], liquidity=900_000_000)
        sol_pair["baseToken"] = {
            "address": scout.PROTECTED_TOKENS["SOL"],
            "name": "Wrapped SOL", "symbol": "SOL",
        }
        bonk_pair = _fixture_pair()
        search = lambda q: [sol_pair, bonk_pair]  # noqa: E731
        for query in ("ZZQXWOBBLE", "NOTAREALCOIN"):
            lookup = scout.resolve_symbol(
                query, search_fetcher=search, now_ms=NOW_MS)
            self.assertEqual(lookup["status"], "not_found", query)
            self.assertEqual(lookup["candidates"], [])
        result = scout.run_research(
            "check ZZQXWOBBLE", search_fetcher=search,
            pair_fetcher=lambda a: [], now_ms=NOW_MS,
        )
        reply = scout.format_reply(result)
        self.assertIn("**Not found**", reply)
        self.assertNotIn("Wrapped SOL", reply)
        self.assertNotIn("Bonk", reply)

    def test_pepe_same_symbol_disambiguation_kept(self):
        pepe_a = _fixture_pair(address="PepeMintA111111111111111111111111111111111",
                               liquidity=500_000)
        pepe_a["baseToken"] = {"address": "PepeMintA111111111111111111111111111111111",
                               "name": "Pepe", "symbol": "PEPE"}
        pepe_b = _fixture_pair(address="PepeMintB222222222222222222222222222222222",
                               liquidity=420_000)
        pepe_b["baseToken"] = {"address": "PepeMintB222222222222222222222222222222222",
                               "name": "Pepe Solana", "symbol": "PEPE"}
        result = scout.run_research(
            "PEPE", search_fetcher=lambda q: [pepe_a, pepe_b],
            pair_fetcher=lambda a: [], now_ms=NOW_MS,
        )
        self.assertEqual(result["kind"], "symbol_lookup")
        reply = scout.format_reply(result)
        self.assertIn("which one did you mean", reply)
        self.assertIn("PepeMintA111111111111111111111111111111111", reply)
        self.assertIn("PepeMintB222222222222222222222222222222222", reply)

    def test_alternate_must_clear_same_floor(self):
        # Judges: $21k alternate suggested under a $50k floor.
        pools = self._legit()[:3] + [
            self._pool("THIN", "Thin", "thinmint", 21_000, 60, 900),
        ]
        ranked = scout.rank_pools(pools, top_n=3, now_ms=NOW_MS)
        self.assertIsNone(ranked["alternate"])
        result = scout.run_research(
            "top 3", live=True, fetcher=lambda: pools, now_ms=NOW_MS)
        reply = scout.format_reply(result)
        self.assertIn("**No alternate**", reply)
        self.assertIn("$50.0k eligibility floor", reply)
        self.assertNotIn("Alternate pick: THIN", reply)
        # And with a floor-clearing fourth token, it is the alternate.
        pools2 = self._legit()
        ranked2 = scout.rank_pools(pools2, top_n=3, now_ms=NOW_MS)
        self.assertEqual(ranked2["alternate"]["symbol"], "RAY")
        self.assertGreaterEqual(
            ranked2["alternate"]["liquidity_usd"], 50_000)

    def test_short_verdict_and_timestamp_everywhere(self):
        scan = scout.run_research(
            "top 3", live=True, fetcher=lambda: self._legit(), now_ms=NOW_MS)
        scan_reply = scout.format_reply(scan)
        self.assertIn("**Verdict:** top pick BONK", scan_reply)
        self.assertIn("Data as of 2027-01-15 08:00 UTC", scan_reply)
        self.assertLess(
            scan_reply.index("**Verdict:**"),
            scan_reply.index("1. BONK"),
        )
        pairs = {MINT: [_fixture_pair()], MINT_B: [_pair_b()]}
        compare = scout.run_research(
            "compare BONK vs WIF", pair_fetcher=lambda a: pairs.get(a, []),
            now_ms=NOW_MS,
        )
        compare_reply = scout.format_reply(compare)
        self.assertIn("**Verdict: Bonk (BONK) wins**", compare_reply)
        self.assertIn("Data as of 2027-01-15 08:00 UTC", compare_reply)
        self.assertLess(
            compare_reply.index("**Verdict:"),
            compare_reply.index("| Metric |"),
        )
        dive = scout.run_research(
            "BONK", pair_fetcher=lambda a: [_fixture_pair()], now_ms=NOW_MS)
        dive_reply = scout.format_reply(dive)
        self.assertIn("**Verdict: calm candidate**", dive_reply)
        self.assertIn("Data as of 2027-01-15 08:00 UTC", dive_reply)

    def test_protected_registry_in_sync(self):
        for symbol, mint in scout.ESTABLISHED_TOKENS.items():
            self.assertEqual(scout.PROTECTED_TOKENS[symbol], mint)
        # Canonical tokens are never copycats; same name, other mint is.
        legit = self._legit()[0]
        self.assertIsNone(scout._copycat_of(legit))
        fake = dict(legit, address="SomeOtherMint111111111111111111111111111")
        self.assertEqual(scout._copycat_of(fake), "BONK")


class TestExcludedNearMisses(unittest.TestCase):
    """v8: excluded / near-miss section with reasons (tester feedback)."""

    def test_scan_lists_excluded_with_reasons(self):
        result = scout.run_research(scout.EXAMPLE_PROMPT, live=False, now_ms=NOW_MS)
        excluded = result["excluded"]
        self.assertTrue(excluded)
        symbols = [e["symbol"] for e in excluded]
        # Picks and the alternate are never also listed as excluded.
        self.assertNotIn(result["alternate"]["symbol"], symbols)
        for pick in result["picks"]:
            self.assertNotIn(pick["symbol"], symbols)
        # Thin sample pools are screened out by the eligibility floor.
        by_symbol = {e["symbol"]: e for e in excluded}
        self.assertIn("below the $50.0k eligibility floor", by_symbol["COMET"]["reason"])
        # v9: EMBER's pool is 13d old, so the young-pool flag is its
        # deciding excluded reason (was a plain near miss in v8).
        self.assertIn("Young pool (13.0d old)", by_symbol["EMBER"]["reason"])
        reply = scout.format_reply(result)
        self.assertIn("Excluded / near misses (screened out, with reasons):", reply)
        self.assertIn("- COMET (score ", reply)

    def test_compare_names_excluded_loser(self):
        fetcher = lambda a: {MINT: [_fixture_pair()], MINT_B: [_pair_b()]}.get(a, [])
        result = scout.run_research(
            f"compare {MINT} vs {MINT_B}", pair_fetcher=fetcher, now_ms=NOW_MS
        )
        reply = scout.format_reply(result)
        self.assertIn("Winner: Bonk (BONK)", reply)
        self.assertIn("**Excluded:** dogwifhat (WIF)", reply)

    def test_compare_tie_has_no_excluded_line(self):
        twin = _fixture_pair(address=MINT_B)
        twin["baseToken"] = {"address": MINT_B, "name": "Bonk Twin", "symbol": "BONK2"}
        fetcher = lambda a: {MINT: [_fixture_pair()], MINT_B: [twin]}.get(a, [])
        result = scout.compare_tokens(MINT, MINT_B, pair_fetcher=fetcher, now_ms=NOW_MS)
        self.assertNotIn("**Excluded:**", scout.format_reply(result))

def _goplus_payload(address=MINT, **over):
    result = {
        "mintable": {"authority": [], "status": "0"},
        "freezable": {"authority": [], "status": "0"},
        "non_transferable": "0",
        "transfer_fee": {},
        "holders": [{"percent": "0.05"}, {"percent": "0.04"}],
        "creators": [],
        "holder_count": "12345",
        "metadata_mutable": {"status": "0"},
    }
    result.update(over)
    return {"code": 1, "message": "ok", "result": {address: result}}


def _rugcheck_payload(**over):
    payload = {"risks": [], "score": 1, "score_normalised": 1, "lpLockedPct": 100}
    payload.update(over)
    return payload


def _security(**over):
    base = scout.merge_security(
        scout.parse_goplus_security(_goplus_payload(), MINT),
        scout.parse_rugcheck_summary(_rugcheck_payload()),
    )
    base.update(over)
    return base


class TestSecurityV10(unittest.TestCase):
    """v10: contract-security hard flags from free no-key sources."""

    def test_parse_goplus_and_rugcheck(self):
        sec = _security()
        self.assertFalse(sec["mint_authority_active"])
        self.assertFalse(sec["freeze_authority_active"])
        self.assertFalse(sec["non_transferable"])
        self.assertEqual(sec["transfer_fee_pct"], 0.0)
        self.assertEqual(sec["top10_holder_pct"], 9.0)
        self.assertIsNone(sec["creator_pct"])  # empty creators = unavailable
        self.assertEqual(sec["lp_locked_pct"], 100.0)
        self.assertEqual(sec["sources"], ["GoPlus", "RugCheck"])
        self.assertIn("creator_pct", sec["unavailable"])

    def test_unavailable_never_guessed(self):
        self.assertIsNone(scout.merge_security(None, None))
        self.assertIsNone(scout.parse_goplus_security({"result": {}}, MINT))
        self.assertIsNone(scout.parse_rugcheck_summary({"risks": []}))
        line = scout._security_line(None)
        self.assertIn("unavailable", line)
        self.assertIn("not assumed safe", line)
        hard, risk = scout.security_flags(None, age_hours=1, txns=1)
        self.assertEqual((hard, risk), ([], []))

    def test_honeypot_is_hard_trap(self):
        sec = _security(non_transferable=True)
        hard, _ = scout.security_flags(sec, age_hours=400 * 24, txns=5000)
        self.assertTrue(any(f.startswith("Honeypot trap") for f in hard))

    def test_mint_authority_young_pool_hard_established_risk(self):
        sec = _security(mint_authority_active=True)
        hard, _ = scout.security_flags(sec, age_hours=8 * 24, txns=7)
        self.assertTrue(any(f.startswith("Mint-authority trap") for f in hard))
        # Established + actively traded (stablecoin-issuer pattern):
        # risk flag only, never a trap verdict.
        hard, risk = scout.security_flags(sec, age_hours=400 * 24, txns=5000)
        self.assertEqual(hard, [])
        self.assertTrue(any("Mint authority still active" in f for f in risk))

    def test_freeze_authority_young_pool_hard(self):
        sec = _security(freeze_authority_active=True)
        hard, _ = scout.security_flags(sec, age_hours=2 * 24, txns=500)
        self.assertTrue(any(f.startswith("Freeze-authority trap") for f in hard))

    def test_holder_concentration_and_creator_and_tax(self):
        sec = _security(top10_holder_pct=62.5, creator_pct=25.0,
                        transfer_fee_pct=15.0)
        hard, _ = scout.security_flags(sec, age_hours=400 * 24, txns=5000)
        self.assertTrue(any("top 10 holders control 62.5%" in f for f in hard))
        self.assertTrue(any(f.startswith("Creator-share trap") for f in hard))
        self.assertTrue(any(f.startswith("Transfer-tax trap") for f in hard))
        sec = _security(top10_holder_pct=35.0, creator_pct=12.0,
                        transfer_fee_pct=3.0, lp_locked_pct=20.0)
        hard, risk = scout.security_flags(sec, age_hours=10 * 24, txns=500)
        self.assertEqual(hard, [])
        self.assertTrue(any("35.0%" in f for f in risk))
        self.assertTrue(any("Only 20.0% of liquidity" in f for f in risk))

    def test_rugcheck_danger_rugged_creator_hard(self):
        sec = _security(rugcheck_risks=[{
            "name": "Creator history of rugged tokens",
            "level": "danger", "value": "",
        }])
        hard, _ = scout.security_flags(sec, age_hours=400 * 24, txns=5000)
        self.assertTrue(any("RugCheck: Creator history" in f for f in hard))

    def test_hard_security_pool_never_pick_or_alternate(self):
        def pool(symbol, address, security=None):
            p = {
                "symbol": symbol, "name": symbol, "dex": "raydium",
                "address": address, "liquidity_usd": 500_000,
                "volume24_usd": 900_000, "price_change24": 2.0,
                "buys24": 2000, "sells24": 1800, "fdv_usd": 5_000_000,
                "pair_created_ms": NOW_MS - 90 * 86_400_000, "url": "",
            }
            if security is not None:
                p["security"] = security
            return p

        trap = pool("TRAPX", "TrapMint1111111111111111111111111111111111",
                    _security(non_transferable=True))
        clean = [
            pool(f"CLEAN{i}", f"CleanMint{i}11111111111111111111111111111111")
            for i in range(4)
        ]
        ranked = scout.rank_pools([trap] + clean, top_n=3, now_ms=NOW_MS)
        symbols = [p["symbol"] for p in ranked["picks"]]
        self.assertNotIn("TRAPX", symbols)
        self.assertNotEqual(
            (ranked["alternate"] or {}).get("symbol"), "TRAPX"
        )
        excluded = {e["symbol"]: e["reason"] for e in ranked["excluded"]}
        self.assertIn("Honeypot trap", excluded["TRAPX"])

    def test_deep_dive_honeypot_verdict_avoid_with_receipt(self):
        result = scout.deep_dive(
            MINT, pair_fetcher=lambda a: [_fixture_pair()],
            security_fetcher=lambda a: _security(non_transferable=True),
            now_ms=NOW_MS,
        )
        self.assertEqual(result["verdict"], "avoid")
        reply = scout.format_reply(result)
        self.assertIn("Honeypot trap", reply)
        self.assertIn("Security (GoPlus/RugCheck):", reply)
        self.assertIn("mint authority renounced", reply)
        self.assertIn("Data as of", reply)

    def test_deep_dive_clean_security_stays_calm(self):
        result = scout.deep_dive(
            MINT, pair_fetcher=lambda a: [_fixture_pair()],
            security_fetcher=lambda a: _security(),
            now_ms=NOW_MS,
        )
        self.assertEqual(result["verdict"], "calm candidate")
        self.assertIn("top-10 holders 9.0%", scout.format_reply(result))

    def test_deep_dive_security_unavailable_is_stated(self):
        result = scout.deep_dive(
            MINT, pair_fetcher=lambda a: [_fixture_pair()],
            security_fetcher=lambda a: None,
            now_ms=NOW_MS,
        )
        self.assertIsNone(result["security"])
        self.assertIn("not assumed safe", scout.format_reply(result))

    def test_hosted_security_matches(self):
        import importlib.util
        path = os.path.join(os.path.dirname(__file__), "..", "hosted", "agent.py")
        spec = importlib.util.spec_from_file_location("hosted_agent_v10", path)
        hosted = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hosted)
        hard, _ = hosted.security_flags(
            _security(non_transferable=True), age_hours=400 * 24, txns=5000
        )
        self.assertTrue(any(f.startswith("Honeypot trap") for f in hard))


if __name__ == "__main__":
    unittest.main()
