"""
TokenScout — Agentverse HOSTED single-file agent.

Paste this whole file into Agentverse: Launch an Agent -> Create an Agent
-> Blank/Skeleton -> Build tab. Then add Agent Secrets MS_INGEST_KEY and
MS_PROJECT_ID (Merry Shipmas telemetry; optional, skipped if unset),
press Start, and claim the handle.

What it does: hire TokenScout in ASI:One to research Solana tokens. It
scans live pools (DexScreener public API, stdlib urllib, 6s timeout),
scores them 0-100 on liquidity / volume / momentum / activity / maturity,
and replies with a ranked shortlist, plain-language reasons, risk flags,
and an alternate pick, plus an excluded / near-misses section with the
reason each screened-out token missed the shortlist (v8). Judge fixes
(v9): trap flags first (copycat names, fake headline liquidity checked
against the quote-side reserve, almost-no-trading and young pools — a
trap never ranks as a clean pick), exact-match-or-not-found symbol
lookup, an alternate that must clear the same eligibility floor as the
picks, and a short verdict with an explicit data timestamp leading
every reply. Contract-security hard flags (v10): mint/freeze authority,
holder concentration, non-transferable (honeypot) tokens, transfer tax,
creator share and locked-LP percentage from free no-key GoPlus +
RugCheck sources; a hard-flagged token never ranks as a pick and its
verdict is avoid, and unavailable fields are named, never guessed.
If live data
is unavailable it answers from
bundled sample data and labels the result simulated. Research only —
not financial advice.

Example prompts:
    BONK  /  check WIF  /  compare BONK vs WIF  (symbol lookup, v7 —
    no 44-character mint address needed; major symbols resolve via an
    established-token registry, other close matches are listed)
    Research Solana tokens now: give me your top 3 ranked picks with
    reasons and risk flags.
    Deep-dive this token: <Solana mint address>  (one-token report:
    price, liquidity, FDV, score, risk flags, verdict)
    help  (menu; Persian messages get a Persian header/menu)

Hosted conventions: Agent() with no seed/mailbox/port (Agentverse manages
identity and hosting), AgentChatProtocol with immediate acknowledgement,
15s SLA guard with a structured fallback instead of a silent hang.
Only the Python standard library plus uagents is used.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import os
from datetime import datetime, timezone
from uuid import uuid4

import json
import math
import re
import time
import urllib.request
from typing import Any, Callable, Optional

AGENT_NAME = "TokenScout"
EXAMPLE_PROMPT = (
    "Research Solana tokens now: give me your top 3 ranked picks "
    "with reasons and risk flags."
)

DEXSCREENER_SEARCH_URL = "https://api.dexscreener.com/latest/dex/search?q={query}"
DEXSCREENER_BOOSTS_URL = "https://api.dexscreener.com/token-boosts/top/v1"
DEXSCREENER_PROFILES_URL = "https://api.dexscreener.com/token-profiles/latest/v1"
DEXSCREENER_TOKENS_URL = "https://api.dexscreener.com/latest/dex/tokens/{addresses}"
# Contract-security sources (v10), both free and keyless. GeckoTerminal's
# free token-info endpoint was checked live 2026-12-30 and exposes no
# security fields; CoinGecko's onchain pools megafilter (honeypot/tax
# filters) requires an API key, so those fields come from GoPlus /
# RugCheck here and anything still missing is reported unavailable.
GOPLUS_SOLANA_SECURITY_URL = (
    "https://api.gopluslabs.io/api/v1/solana/token_security"
    "?contract_addresses={address}"
)
RUGCHECK_SUMMARY_URL = "https://api.rugcheck.xyz/v1/tokens/{address}/report/summary"
SECURITY_TIMEOUT_SECONDS = 4.0
LIVE_TIMEOUT_SECONDS = 6.0
DEFAULT_TOP_N = 3
MAX_TOP_N = 10


# --------------------------------------------------------------------------
# Sample data (simulated). Invented pools so the demo and offline tests are
# deterministic. Always labeled as simulated wherever they are shown.
# --------------------------------------------------------------------------

def _sample_pools(now_ms: int) -> list[dict[str, Any]]:
    hour = 3_600_000
    return [
        {
            "symbol": "SCOUT", "name": "Scout Sample Token", "dex": "raydium",
            "address": "SAMPLEscout1111111111111111111111111111111",
            "liquidity_usd": 182_000, "volume24_usd": 640_000,
            "price_change24": 18.4, "buys24": 1_240, "sells24": 980,
            "fdv_usd": 4_200_000, "pair_created_ms": now_ms - 24 * 21 * hour,
            "url": "",
        },
        {
            "symbol": "NEON", "name": "Neon Sample", "dex": "orca",
            "address": "SAMPLEneon22222222222222222222222222222222",
            "liquidity_usd": 96_500, "volume24_usd": 410_000,
            "price_change24": 9.2, "buys24": 860, "sells24": 790,
            "fdv_usd": 2_800_000, "pair_created_ms": now_ms - 24 * 9 * hour,
            "url": "",
        },
        {
            "symbol": "PULSE", "name": "Pulse Sample", "dex": "meteora",
            "address": "SAMPLEpulse3333333333333333333333333333333",
            "liquidity_usd": 68_000, "volume24_usd": 420_000,
            "price_change24": 42.0, "buys24": 1_510, "sells24": 1_180,
            "fdv_usd": 1_650_000, "pair_created_ms": now_ms - 96 * hour,
            "url": "",
        },
        {
            "symbol": "HARBOR", "name": "Harbor Sample", "dex": "raydium",
            "address": "SAMPLEharbor444444444444444444444444444444",
            "liquidity_usd": 320_000, "volume24_usd": 90_000,
            "price_change24": 2.1, "buys24": 150, "sells24": 140,
            "fdv_usd": 9_700_000, "pair_created_ms": now_ms - 24 * 64 * hour,
            "url": "",
        },
        {
            "symbol": "COMET", "name": "Comet Sample", "dex": "pumpfun",
            "address": "SAMPLEcomet5555555555555555555555555555555",
            "liquidity_usd": 8_400, "volume24_usd": 96_000,
            "price_change24": 128.0, "buys24": 2_300, "sells24": 1_940,
            "fdv_usd": 380_000, "pair_created_ms": now_ms - 3 * hour,
            "url": "",
        },
        {
            "symbol": "DRIFT", "name": "Drift Sample", "dex": "orca",
            "address": "SAMPLEdrift6666666666666666666666666666666",
            "liquidity_usd": 41_000, "volume24_usd": 37_000,
            "price_change24": -24.6, "buys24": 210, "sells24": 390,
            "fdv_usd": 890_000, "pair_created_ms": now_ms - 24 * 5 * hour,
            "url": "",
        },
        {
            "symbol": "EMBER", "name": "Ember Sample", "dex": "meteora",
            "address": "SAMPLEember7777777777777777777777777777777",
            "liquidity_usd": 67_000, "volume24_usd": 152_000,
            "price_change24": 6.8, "buys24": 520, "sells24": 470,
            "fdv_usd": 2_100_000, "pair_created_ms": now_ms - 24 * 13 * hour,
            "url": "",
        },
        {
            "symbol": "GHOST", "name": "Ghost Sample", "dex": "raydium",
            "address": "SAMPLEghost8888888888888888888888888888888",
            "liquidity_usd": 3_900, "volume24_usd": 2_600,
            "price_change24": -8.0, "buys24": 14, "sells24": 31,
            "fdv_usd": 42_000, "pair_created_ms": now_ms - 24 * 40 * hour,
            "url": "",
        },
    ]


# --------------------------------------------------------------------------
# Scoring (deterministic, transparent)
# --------------------------------------------------------------------------

def _log10(n: float) -> float:
    return math.log10(max(n, 1.0))


def _round1(n: float) -> float:
    return round(n * 10) / 10


def fmt_usd(n: float) -> str:
    sign = "-" if n < 0 else ""
    n = abs(n)
    for limit, suffix in ((1e12, "T"), (1e9, "B"), (1e6, "M")):
        if n >= limit:
            value = n / limit
            text = f"{value:.1f}" if value >= 100 else f"{value:.2f}"
            return f"{sign}${text}{suffix}"
    if n >= 1_000:
        return f"{sign}${n / 1_000:.1f}k"
    return f"{sign}${round(n)}"


_TOKEN_ALIASES = {"solana": "sol", "wrapped solana": "sol", "wsol": "sol"}

# Canonical mints of established tokens (v9, judges' notes): a token that
# borrows one of these symbols/names but carries a different mint is a
# copycat. Keep in sync with ESTABLISHED_TOKENS below (a test pins the
# overlap); SOL/USDC/USDT are added here because impersonating them is
# the classic trap (judges caught a fake 8-day-old "SOLANA" ranked #2).
PROTECTED_TOKENS: dict[str, str] = {
    "SOL": "So11111111111111111111111111111111111111112",
    # The judges' trap wore the symbol SOLANA, not SOL.
    "SOLANA": "So11111111111111111111111111111111111111112",
    "USDC": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
    "USDT": "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",
    "BONK": "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263",
    "WIF": "EKpQGSJtjMFqKZ9KQanSqYXRcF8fBopzLHYxdM65zcjm",
    "POPCAT": "7GCihgDB8fe6KNjn2MYtkzZcRjQy3t9GHdC8uHYmW2hr",
    "MEW": "MEW1gQWJ3nEXg2qgERiKu7FAFj79PHvQVREQUzScPP5",
    "JUP": "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN",
    "RAY": "4k3Dyjzvzp8eMZWUXbBCjEvwSkkk59S5iCNLY3QrkX6R",
    "PYTH": "HZ1JovNiVvGrGNiiYvEozEVgZ58xaU3RKwX8eACQBCt3",
    "JTO": "jtojtomepa8beP8AuQc6eXt5FriJwfFMwQx2v2f9mCL",
    "ORCA": "orcaEKTdK7LKz57vaAYr9QeNsVEPfiu6QeMU1kektZE",
    "SAMO": "7xKXtg2CW87d97TXJSDpbD5jBkheTqA83TZRuJosgAsU",
    "FARTCOIN": "9BB6NFEcjBCtnNLFko2FqVQBq8HHM13kCyYcdQbgpump",
    "TRUMP": "6p6xgHyF7AeE6TZkSmFsko444wqoP15icUSqi2jfGiPN",
    "PENGU": "2zMMhcVQEXDtdE6vsFS7S7D5oUodfJHE8vd1gnBouauv",
    "AI16Z": "HeLp6NuQkmYB4pYWo2zYs22mESHXPQYzXbB8n4V98jwC",
    "ELIZAOS": "DuMbhu7mvQvqQHGcnikDgb4XegXJRyhUBfdU22uELiZA",
}

# Normalized established names -> canonical mint (exact match only).
PROTECTED_NAMES: dict[str, str] = {
    "solana": PROTECTED_TOKENS["SOL"],
    "wrapped sol": PROTECTED_TOKENS["SOL"],
    "wrapped solana": PROTECTED_TOKENS["SOL"],
    "usd coin": PROTECTED_TOKENS["USDC"],
    "tether usd": PROTECTED_TOKENS["USDT"],
    "bonk": PROTECTED_TOKENS["BONK"],
    "dogwifhat": PROTECTED_TOKENS["WIF"],
    "popcat": PROTECTED_TOKENS["POPCAT"],
    "jupiter": PROTECTED_TOKENS["JUP"],
    "raydium": PROTECTED_TOKENS["RAY"],
    "orca": PROTECTED_TOKENS["ORCA"],
    "fartcoin": PROTECTED_TOKENS["FARTCOIN"],
    "pudgy penguins": PROTECTED_TOKENS["PENGU"],
}


def _effective_liquidity(pool: dict[str, Any]) -> float:
    """
    Liquidity you can actually exit against (v9).

    Headline pool liquidity counts both sides; when the base token is
    worthless-but-huge-supply, the headline can read $1.18B while the
    quote-side (USDC/SOL) reserve is only ~$7.1k (judges' example).
    Effective liquidity caps the headline at twice the quote reserve.
    Pools without quote-reserve data keep their headline value.
    """
    headline = float(pool.get("liquidity_usd") or 0)
    quote_reserve = float(pool.get("quote_reserve_usd") or 0)
    if quote_reserve > 0:
        return min(headline, 2 * quote_reserve)
    return headline


def _copycat_of(pool: dict[str, Any]) -> Optional[str]:
    """
    Established symbol this pool impersonates, or None.

    Exact symbol/name match against PROTECTED_TOKENS/PROTECTED_NAMES
    with a different mint = copycat. The canonical token itself (mint
    matches) is never a copycat.
    """
    address = str(pool.get("address") or "")
    symbol = str(pool.get("symbol") or "").strip().strip("$").upper()
    canonical = PROTECTED_TOKENS.get(symbol)
    if canonical and address and address != canonical:
        return symbol
    name = " ".join(str(pool.get("name") or "").lower().split())
    canonical = PROTECTED_NAMES.get(name)
    if canonical and address and address != canonical:
        return name.upper()
    return None


def _data_as_of(now_ms: Optional[int] = None) -> str:
    """Explicit UTC timestamp for the data behind a reply (v9)."""
    if now_ms is None:
        now_ms = int(time.time() * 1000)
    return datetime.fromtimestamp(now_ms / 1000, tz=timezone.utc).strftime(
        "%Y-%m-%d %H:%M UTC"
    )


def _token_keys(entry: dict[str, Any]) -> set[str]:
    """Normalized symbol/name keys; SOL variants collapse to one token."""
    keys = set()
    for value in (entry.get("symbol"), entry.get("name")):
        key = re.sub(r"[^a-z0-9 ]+", " ", str(value or "").lower())
        key = " ".join(key.split())
        if key.startswith("wrapped "):
            key = key[len("wrapped "):]
        key = _TOKEN_ALIASES.get(key, key)
        if key:
            keys.add(key)
    return keys


def _dedupe_scored(scored: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep the highest-scored pool per token (input must be score-sorted)."""
    seen: set[str] = set()
    unique = []
    for entry in scored:
        keys = _token_keys(entry)
        if keys & seen:
            continue
        seen |= keys
        unique.append(entry)
    return unique


def fmt_age(hours: float) -> str:
    if hours < 1:
        return f"{max(1, round(hours * 60))}m"
    if hours < 24:
        return f"{round(hours)}h"
    return f"{hours / 24:.1f}d"


def score_pool(pool: dict[str, Any], now_ms: int) -> dict[str, Any]:
    """Score one normalized pool. Returns total, breakdown, and inputs."""
    # Effective (exit-able) liquidity, not the headline: a pool whose
    # quote reserve contradicts its headline must not score as deep.
    reserve = _effective_liquidity(pool)
    vol24 = float(pool.get("volume24_usd") or 0)
    chg24 = float(pool.get("price_change24") or 0)
    txns = int(pool.get("buys24") or 0) + int(pool.get("sells24") or 0)
    created_ms = int(pool.get("pair_created_ms") or now_ms)
    age_hours = max(0.0, (now_ms - created_ms) / 3_600_000)

    # Calm-first weights: depth and age dominate; momentum is a minor
    # signal and parabolic moves are penalized, not rewarded.
    liquidity = min(30.0, 30 * _log10(reserve) / _log10(1_000_000))
    volume = min(20.0, 20 * _log10(vol24) / _log10(1_000_000))
    momentum = (min(50.0, max(-50.0, chg24)) + 50) / 100 * 10
    if chg24 > 50:  # parabolic: reversal risk eats the momentum credit
        momentum = max(0.0, momentum - min(6.0, (chg24 - 50) / 25))
    activity = min(15.0, 15 * _log10(txns) / _log10(5_000))
    if age_hours < 1:
        maturity = 2.0
    elif age_hours < 6:
        maturity = 5.0
    elif age_hours < 24:
        maturity = 9.0
    elif age_hours < 72:
        maturity = 14.0
    elif age_hours < 168:
        maturity = 19.0
    elif age_hours < 720:
        maturity = 22.0
    else:
        maturity = 25.0

    total = liquidity + volume + momentum + activity + maturity
    return {
        "total": _round1(total),
        "breakdown": {
            "liquidity": _round1(liquidity),
            "volume": _round1(volume),
            "momentum": _round1(momentum),
            "activity": _round1(activity),
            "maturity": maturity,
        },
        "inputs": {
            "reserve": reserve, "vol24": vol24, "chg24": chg24,
            "txns": txns, "age_hours": _round1(age_hours),
            "headline_reserve": float(pool.get("liquidity_usd") or 0),
            "quote_reserve": float(pool.get("quote_reserve_usd") or 0),
        },
    }


# --------------------------------------------------------------------------
# Contract security (v10): mint/freeze authority, holder concentration,
# honeypot / transfer tax, creator share, locked LP. Free no-key
# sources only; a field no source supplies stays None and is listed in
# "unavailable" — never guessed, never treated as safe.
# --------------------------------------------------------------------------

_SECURITY_FIELDS = (
    "mint_authority_active", "freeze_authority_active", "non_transferable",
    "transfer_fee_pct", "top10_holder_pct", "creator_pct", "lp_locked_pct",
)


def _status_bool(value: Any) -> Optional[bool]:
    """GoPlus authority status: "1" active, "0" renounced, else unknown."""
    if isinstance(value, dict):
        value = value.get("status")
    if str(value) == "1":
        return True
    if str(value) == "0":
        return False
    return None


def _pct_sum(entries: Any) -> Optional[float]:
    """Sum GoPlus percent fractions (0.1094 = 10.94%) into a percentage."""
    if not isinstance(entries, list) or not entries:
        return None
    total = 0.0
    seen = False
    for entry in entries:
        if isinstance(entry, dict) and entry.get("percent") is not None:
            try:
                total += float(entry["percent"])
                seen = True
            except (TypeError, ValueError):
                continue
    return round(total * 100, 1) if seen else None


def parse_goplus_security(payload: Any, address: str) -> Optional[dict[str, Any]]:
    """Normalize a GoPlus Solana token-security payload; None if absent."""
    if not isinstance(payload, dict):
        return None
    result = (payload.get("result") or {}).get(address)
    if not isinstance(result, dict) or not result:
        return None
    transfer_fee_pct: Optional[float] = None
    fee = result.get("transfer_fee")
    if isinstance(fee, dict) and fee:
        if fee.get("transfer_fee_basis_points") is not None:
            transfer_fee_pct = float(fee["transfer_fee_basis_points"]) / 100
        elif fee.get("fee_rate") is not None:
            transfer_fee_pct = float(fee["fee_rate"]) * 100
        elif fee.get("percent") is not None:
            transfer_fee_pct = float(fee["percent"]) * 100
    elif isinstance(fee, dict):
        transfer_fee_pct = 0.0  # checked: no transfer fee configured
    holder_count = result.get("holder_count")
    return {
        "mint_authority_active": _status_bool(result.get("mintable")),
        "freeze_authority_active": _status_bool(result.get("freezable")),
        "non_transferable": _status_bool(result.get("non_transferable")),
        "transfer_fee_pct": transfer_fee_pct,
        "top10_holder_pct": _pct_sum(result.get("holders")),
        "creator_pct": _pct_sum(result.get("creators")),
        "holder_count": int(holder_count) if str(holder_count).isdigit() else None,
        "metadata_mutable": _status_bool(result.get("metadata_mutable")),
    }


def parse_rugcheck_summary(payload: Any) -> Optional[dict[str, Any]]:
    """Normalize a RugCheck report summary; None if absent."""
    if not isinstance(payload, dict) or "lpLockedPct" not in payload:
        return None
    risks = []
    for risk in payload.get("risks") or []:
        if isinstance(risk, dict) and risk.get("name"):
            risks.append({
                "name": str(risk["name"]),
                "level": str(risk.get("level") or ""),
                "value": str(risk.get("value") or ""),
            })
    lp_locked = payload.get("lpLockedPct")
    return {
        "lp_locked_pct": round(float(lp_locked), 1) if lp_locked is not None else None,
        "rugcheck_risks": risks,
        "rugcheck_score_normalised": payload.get("score_normalised"),
    }


def merge_security(
    goplus: Optional[dict[str, Any]], rugcheck: Optional[dict[str, Any]]
) -> Optional[dict[str, Any]]:
    """Merge security sources; None when neither answered."""
    if goplus is None and rugcheck is None:
        return None
    merged: dict[str, Any] = {field: None for field in _SECURITY_FIELDS}
    merged.update({
        "holder_count": None, "metadata_mutable": None,
        "rugcheck_risks": [], "rugcheck_score_normalised": None,
        "sources": [],
    })
    if goplus is not None:
        merged.update(goplus)
        merged["sources"].append("GoPlus")
    if rugcheck is not None:
        merged.update(rugcheck)
        merged["sources"].append("RugCheck")
    merged["unavailable"] = [
        field for field in _SECURITY_FIELDS if merged.get(field) is None
    ]
    return merged


def fetch_security(
    address: str, timeout: float = SECURITY_TIMEOUT_SECONDS
) -> Optional[dict[str, Any]]:
    """Live security check for one mint; None when no source answers."""
    from concurrent.futures import ThreadPoolExecutor

    def _safe(url: str) -> Any:
        try:
            return _dex_get_json(url, timeout)
        except Exception:
            return None

    urls = [
        GOPLUS_SOLANA_SECURITY_URL.format(address=address),
        RUGCHECK_SUMMARY_URL.format(address=address),
    ]
    with ThreadPoolExecutor(max_workers=2) as executor:
        goplus_payload, rugcheck_payload = executor.map(_safe, urls)
    return merge_security(
        parse_goplus_security(goplus_payload, address),
        parse_rugcheck_summary(rugcheck_payload),
    )


def enrich_security(
    pools: list[dict[str, Any]],
    *,
    limit: int = 8,
    security_fetcher: Optional[Callable[[str], Optional[dict[str, Any]]]] = None,
) -> None:
    """
    Attach security data to the pools that could actually be picked.

    Only the deepest-liquidity candidates are checked (bounded calls,
    inside the agent's latency guard); a pool without security data is
    judged on the other checks and never assumed safe.
    """
    from concurrent.futures import ThreadPoolExecutor

    candidates = [
        p for p in sorted(pools, key=_effective_liquidity, reverse=True)
        if len(str(p.get("address") or "")) >= 32
        and _effective_liquidity(p) >= 10_000
    ][:limit]
    if not candidates:
        return
    fetcher = security_fetcher or fetch_security

    def _one(pool: dict[str, Any]) -> None:
        try:
            security = fetcher(str(pool["address"]))
        except Exception:
            security = None
        if security is not None:
            pool["security"] = security

    with ThreadPoolExecutor(max_workers=min(8, len(candidates))) as executor:
        list(executor.map(_one, candidates))


def security_flags(
    security: Optional[dict[str, Any]], age_hours: float, txns: int
) -> tuple[list[str], list[str]]:
    """
    (hard trap flags, risk flags) from contract-security data (v10).

    Hard = never a pick/alternate, verdict avoid: non-transferable
    (honeypot), mint/freeze authority live on a young or thin pool,
    top-10 holders controlling half the supply, creator holding a
    fifth, transfer tax of 10%+, or a RugCheck danger naming a rugged
    creator / honeypot / scam. The same authority on an established,
    actively traded pool is a risk flag instead — stablecoin issuers
    legitimately keep mint authority, and flagging them as traps
    would be its own trust failure.
    """
    if not security:
        return [], []
    hard: list[str] = []
    risk: list[str] = []
    young_or_thin = age_hours < 30 * 24 or txns < 100
    if security.get("non_transferable"):
        hard.append(
            "Honeypot trap — token is non-transferable; buyers cannot "
            "move or sell it"
        )
    if security.get("freeze_authority_active"):
        if young_or_thin:
            hard.append(
                "Freeze-authority trap — issuer can freeze holder "
                f"accounts and the pool is {fmt_age(age_hours)} old with "
                f"{txns} trades in 24h"
            )
        else:
            risk.append(
                "Freeze authority still active — issuer can freeze "
                "holder accounts"
            )
    if security.get("mint_authority_active"):
        if young_or_thin:
            hard.append(
                "Mint-authority trap — issuer can mint unlimited new "
                f"supply and the pool is {fmt_age(age_hours)} old with "
                f"{txns} trades in 24h"
            )
        else:
            risk.append(
                "Mint authority still active — supply can be increased "
                "by the issuer"
            )
    top10 = security.get("top10_holder_pct")
    if top10 is not None and top10 >= 50:
        hard.append(
            f"Holder-concentration trap — top 10 holders control "
            f"{top10:.1f}% of supply"
        )
    elif top10 is not None and top10 >= 30:
        risk.append(f"Top 10 holders control {top10:.1f}% of supply")
    creator = security.get("creator_pct")
    if creator is not None and creator >= 20:
        hard.append(f"Creator-share trap — creator holds {creator:.1f}% of supply")
    elif creator is not None and creator >= 10:
        risk.append(f"Creator holds {creator:.1f}% of supply")
    fee = security.get("transfer_fee_pct")
    if fee is not None and fee >= 10:
        hard.append(
            f"Transfer-tax trap — {fee:.1f}% fee on every transfer"
        )
    elif fee is not None and fee > 0:
        risk.append(f"Transfer tax {fee:.1f}% on every transfer")
    lp_locked = security.get("lp_locked_pct")
    if lp_locked is not None and lp_locked < 50 and age_hours < 30 * 24:
        risk.append(
            f"Only {lp_locked:.1f}% of liquidity is locked/burned — "
            "the rest can be pulled"
        )
    if security.get("metadata_mutable") and young_or_thin:
        risk.append("Token metadata is mutable — name/symbol can be changed")
    for entry in security.get("rugcheck_risks") or []:
        name, level = entry["name"], entry["level"].lower()
        if "mutable metadata" in name.lower() and not young_or_thin:
            continue  # established tokens: noise, already gated above
        label = f"RugCheck: {name}" + (f" ({entry['value']})" if entry["value"] else "")
        lowered = name.lower()
        if level == "danger" and any(
            word in lowered for word in ("rugged", "honeypot", "scam")
        ):
            hard.append(f"{label} — danger")
        elif level in ("danger", "warn") and len(risk) < 8:
            risk.append(label)
    return hard, risk


def _security_line(security: Optional[dict[str, Any]]) -> str:
    """Compact one-line security receipt; unavailable fields named."""
    if not security:
        return (
            "Security: unavailable from free sources (GoPlus/RugCheck "
            "did not answer) — not checked, not assumed safe"
        )

    def _auth(value: Optional[bool]) -> str:
        return "active" if value else ("renounced" if value is False else "unknown")

    parts = [
        f"mint authority {_auth(security.get('mint_authority_active'))}",
        f"freeze authority {_auth(security.get('freeze_authority_active'))}",
    ]
    if security.get("top10_holder_pct") is not None:
        parts.append(f"top-10 holders {security['top10_holder_pct']:.1f}%")
    if security.get("creator_pct") is not None:
        parts.append(f"creator {security['creator_pct']:.1f}%")
    if security.get("lp_locked_pct") is not None:
        parts.append(f"LP locked/burned {security['lp_locked_pct']:.1f}%")
    if security.get("transfer_fee_pct") is not None:
        parts.append(f"transfer tax {security['transfer_fee_pct']:.1f}%")
    if security.get("holder_count") is not None:
        parts.append(f"{security['holder_count']:,} holders")
    line = "Security (" + "/".join(security.get("sources") or ["free sources"]) + "): "
    line += " · ".join(parts)
    if security.get("unavailable"):
        line += "; unavailable: " + ", ".join(
            field.replace("_", " ") for field in security["unavailable"]
        )
    return line


def trap_flags(pool: dict[str, Any], scored: dict[str, Any]) -> list[str]:
    """
    Hard trap flags (v9, judges' notes). A pool with any of these must
    never rank as a clean pick or alternate, whatever its score:

    - copycat name/symbol impersonating an established token while the
      pool is young (<30d) or thinly traded (<100 trades/24h);
    - fake depth: headline liquidity mostly the token itself, quote
      reserve under a quarter of the headline (judges: $1.18B headline,
      ~$7.1k USDC reserve, reported with no flags);
    - almost no trading (<25 buys+sells in 24h; judges: 7 traders/day).
    """
    inp = scored["inputs"]
    age, txns = inp["age_hours"], inp["txns"]
    headline, quote = inp["headline_reserve"], inp["quote_reserve"]
    flags: list[str] = []
    copycat = _copycat_of(pool)
    if copycat and (age < 30 * 24 or txns < 100):
        flags.append(
            f"Copycat trap — '{pool.get('name')} ({pool.get('symbol')})' "
            f"copies {copycat} but the mint is different, and the pool is "
            f"{fmt_age(age)} old with {txns} trades in 24h"
        )
    if headline > 0 and quote > 0 and 2 * quote < 0.5 * headline:
        quote_symbol = str(pool.get("quote_symbol") or "quote")
        flags.append(
            f"Fake depth — headline liquidity {fmt_usd(headline)} but only "
            f"{fmt_usd(quote)} {quote_symbol} reserve; effective liquidity "
            f"{fmt_usd(inp['reserve'])}"
        )
    if txns < 25:
        flags.append(
            f"Almost no trading — {txns} buys+sells in 24h; activity is "
            "too thin to trust the price"
        )
    # Contract-security hard flags (v10) are trap flags.
    hard_security, _ = security_flags(pool.get("security"), age, txns)
    flags.extend(hard_security)
    return flags


def risk_flags(pool: dict[str, Any], scored: dict[str, Any]) -> list[str]:
    """Plain-language risk flags, each with its trigger value.

    Trap flags come first so the first flag is always the deciding one.
    """
    inp = scored["inputs"]
    reserve, vol24, chg24, age = inp["reserve"], inp["vol24"], inp["chg24"], inp["age_hours"]
    txns = inp["txns"]
    buys = int(pool.get("buys24") or 0)
    sells = int(pool.get("sells24") or 0)
    fdv = float(pool.get("fdv_usd") or 0)
    flags: list[str] = trap_flags(pool, scored)
    _, security_risk = security_flags(pool.get("security"), age, txns)
    flags.extend(security_risk)
    copycat = _copycat_of(pool)
    if copycat and not any(f.startswith("Copycat trap") for f in flags):
        flags.append(
            f"Copycat name — '{pool.get('name')} ({pool.get('symbol')})' "
            f"copies {copycat} but the mint is different; verify before trusting"
        )
    if reserve < 10_000:
        flags.append(f"Low liquidity ({fmt_usd(reserve)} reserve) — price is easy to move")
    if age < 24:
        flags.append(f"Very new pool ({fmt_age(age)} old) — high rug / volatility risk")
    elif age < 14 * 24:
        flags.append(
            f"Young pool ({fmt_age(age)} old) — copycats and rugs cluster "
            "in the first two weeks"
        )
    if 25 <= txns < 50:
        flags.append(f"Very few trades in 24h ({txns} buys+sells) — thin activity")
    if chg24 < -20:
        flags.append(f"Down {abs(chg24):.1f}% in 24h — sharp fall")
    if chg24 > 80:
        flags.append(f"Up {chg24:.1f}% in 24h — parabolic move, reversal risk")
    if sells > buys * 1.5 and sells > 20:
        flags.append(f"More sellers than buyers in 24h ({sells} sells vs {buys} buys)")
    if 0 < fdv < 50_000:
        flags.append(f"Micro-cap (FDV {fmt_usd(fdv)})")
    if vol24 < 5_000:
        flags.append(f"Very low 24h volume ({fmt_usd(vol24)}) — hard to exit")
    return flags


def reason_line(pool: dict[str, Any], scored: dict[str, Any]) -> str:
    """One-line plain-language reason built from the strongest signals."""
    inp = scored["inputs"]
    reserve, vol24, chg24, age = inp["reserve"], inp["vol24"], inp["chg24"], inp["age_hours"]
    txns = inp["txns"]
    parts: list[str] = []
    if vol24 >= 100_000:
        parts.append(f"strong 24h volume ({fmt_usd(vol24)})")
    elif vol24 >= 10_000:
        parts.append(f"decent 24h volume ({fmt_usd(vol24)})")
    if reserve >= 50_000:
        parts.append(f"deep liquidity ({fmt_usd(reserve)} reserve)")
    elif reserve >= 10_000:
        parts.append(f"reasonable liquidity ({fmt_usd(reserve)})")
    if chg24 >= 5:
        parts.append(f"up {chg24:.1f}% in 24h")
    elif chg24 <= -20:
        parts.append(f"down {abs(chg24):.1f}% in 24h — falling, not rising")
    if txns >= 1_000:
        parts.append(f"{txns:,} transactions in 24h")
    if age < 6:
        parts.append(f"brand-new pool ({fmt_age(age)} old)")
    elif age >= 168:
        parts.append(f"established pool ({fmt_age(age)} old)")
    head = "; ".join(parts[:3])
    return (head[0].upper() + head[1:] + ".") if head else "No strong signal either way."


# --------------------------------------------------------------------------
# Live data: DexScreener public API (no key). Hard timeout; any failure
# raises, and the caller falls back to labeled sample data.
# --------------------------------------------------------------------------

def _normalize_dexscreener_pair(pair: dict[str, Any]) -> Optional[dict[str, Any]]:
    if pair.get("chainId") != "solana":
        return None
    base = pair.get("baseToken") or {}
    symbol = str(base.get("symbol") or "").strip()
    if not symbol:
        return None
    txns24 = (pair.get("txns") or {}).get("h24") or {}
    # Quote-side reserve in USD (v9): liquidity.quote is an amount of
    # quote tokens. Stables price at $1; otherwise priceUsd/priceNative
    # is the quote token's USD price. This is the reserve an exit
    # actually draws on, whatever the headline liquidity claims.
    liquidity = pair.get("liquidity") or {}
    quote_token = pair.get("quoteToken") or {}
    quote_symbol = str(quote_token.get("symbol") or "")
    quote_amount = float(liquidity.get("quote") or 0)
    price_usd = float(pair.get("priceUsd") or 0)
    price_native = float(pair.get("priceNative") or 0)
    if quote_amount > 0 and quote_symbol.upper() in ("USDC", "USDT"):
        quote_reserve_usd = quote_amount
    elif quote_amount > 0 and price_usd > 0 and price_native > 0:
        quote_reserve_usd = quote_amount * price_usd / price_native
    else:
        quote_reserve_usd = 0.0
    return {
        "symbol": symbol,
        "name": str(base.get("name") or symbol),
        "dex": str(pair.get("dexId") or ""),
        "address": str(base.get("address") or ""),
        "liquidity_usd": float(liquidity.get("usd") or 0),
        "quote_reserve_usd": quote_reserve_usd,
        "quote_symbol": quote_symbol,
        "volume24_usd": float((pair.get("volume") or {}).get("h24") or 0),
        "price_change24": float((pair.get("priceChange") or {}).get("h24") or 0),
        "buys24": int(txns24.get("buys") or 0),
        "sells24": int(txns24.get("sells") or 0),
        "fdv_usd": float(pair.get("fdv") or 0),
        "market_cap_usd": float(pair.get("marketCap") or 0),
        "price_usd": float(pair.get("priceUsd") or 0),
        "pair_created_ms": int(pair.get("pairCreatedAt") or 0),
        "url": str(pair.get("url") or ""),
    }


def _dex_get_json(url: str, timeout: float) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "TokenScout/1.0 (Merry Shipmas)"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _solana_token_addresses(payload: Any) -> list[str]:
    """Token addresses from a boosts/profiles payload, Solana only."""
    addresses = []
    if isinstance(payload, list):
        for item in payload:
            if isinstance(item, dict) and item.get("chainId") == "solana":
                address = str(item.get("tokenAddress") or "").strip()
                if address and address not in addresses:
                    addresses.append(address)
    return addresses


def fetch_live_pools(query: str = "solana", timeout: float = LIVE_TIMEOUT_SECONDS) -> list[dict[str, Any]]:
    """
    Fetch a diverse set of live Solana pools from DexScreener.

    A plain "solana" search returns almost only SOL-variant pools, so three
    sources are fetched in parallel: that search (keeps the SOL major),
    top token boosts, and latest token profiles. Boost/profile token
    addresses are resolved in one batch lookup. Any single source may fail
    without sinking the rest; raises only when nothing usable came back,
    and the caller then falls back to labeled sample data. Worst case is
    two sequential timeouts (parallel stage + batch), inside the 15s guard.
    """
    from concurrent.futures import ThreadPoolExecutor

    def _safe(url: str) -> Any:
        try:
            return _dex_get_json(url, timeout)
        except Exception:
            return None

    urls = [
        DEXSCREENER_SEARCH_URL.format(query=urllib.request.quote(query)),
        DEXSCREENER_BOOSTS_URL,
        DEXSCREENER_PROFILES_URL,
    ]
    with ThreadPoolExecutor(max_workers=3) as executor:
        search_payload, boosts_payload, profiles_payload = executor.map(_safe, urls)

    raw_pairs: list[dict[str, Any]] = []
    if isinstance(search_payload, dict):
        raw_pairs.extend(search_payload.get("pairs") or [])

    addresses: list[str] = []
    for payload in (boosts_payload, profiles_payload):
        for address in _solana_token_addresses(payload):
            if address not in addresses:
                addresses.append(address)
    if addresses:
        # DexScreener batch lookup accepts up to 30 addresses.
        batch = _safe(DEXSCREENER_TOKENS_URL.format(addresses=",".join(addresses[:30])))
        if isinstance(batch, dict):
            raw_pairs.extend(batch.get("pairs") or [])

    pools = [
        p for p in (_normalize_dexscreener_pair(x) for x in raw_pairs)
        if p and p["liquidity_usd"] > 0
    ]
    # One entry per token: keep the pool with the best depth + activity
    # (a deep but dead pool, e.g. $2.5B liquidity / $36 volume, must not
    # shadow the token's actually traded pool).
    def _depth_activity(p: dict[str, Any]) -> float:
        # Effective liquidity: a fake-depth pool must not shadow the
        # token's actually traded pool (v9).
        return _log10(_effective_liquidity(p)) + _log10(p["volume24_usd"] + 1)

    best: dict[str, dict[str, Any]] = {}
    for pool in pools:
        key = pool["address"] or pool["symbol"]
        if key not in best or _depth_activity(pool) > _depth_activity(best[key]):
            best[key] = pool
    # Collapse same-token variants (e.g. many SOL mints) to their best
    # pool so the candidate set itself is diverse, not just the picks.
    result: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    for pool in sorted(best.values(), key=_depth_activity, reverse=True):
        keys = _token_keys(pool)
        if keys & seen_keys:
            continue
        seen_keys |= keys
        result.append(pool)
    if not result:
        raise ValueError("DexScreener returned no usable Solana pools")
    return result[:40]


# --------------------------------------------------------------------------
# Request parsing + research run
# --------------------------------------------------------------------------

def parse_request(text: str) -> dict[str, Any]:
    """Extract simple constraints from the user's one-line prompt."""
    lower = (text or "").lower()
    top_n = DEFAULT_TOP_N
    m = re.search(r"top\s+(\d{1,2})", lower)
    if m:
        top_n = max(1, min(MAX_TOP_N, int(m.group(1))))
    min_liquidity = 0.0
    m = re.search(r"liquid\w*\s+(?:over|above|at least|>|min(?:imum)?)\s*\$?\s*([\d,.]+)\s*(k|m)?", lower)
    if m:
        value = float(m.group(1).replace(",", ""))
        if m.group(2) == "k":
            value *= 1_000
        elif m.group(2) == "m":
            value *= 1_000_000
        min_liquidity = value
    safer = any(word in lower for word in ("safe", "safer", "low risk", "conservative"))
    return {"top_n": top_n, "min_liquidity": min_liquidity, "safer": safer}


def rank_pools(
    pools: list[dict[str, Any]],
    *,
    top_n: int = DEFAULT_TOP_N,
    min_liquidity: float = 0.0,
    safer: bool = False,
    now_ms: Optional[int] = None,
) -> dict[str, Any]:
    """Score, filter, and rank pools.

    Trap-flagged pools (v9) are never picks or the alternate, whatever
    their score; they surface only in the excluded list with the trap
    reason. The alternate must clear the same eligibility floor as the
    picks — no below-floor suggestion (judges caught a $21k alternate
    under a $50k floor).
    """
    now_ms = now_ms if now_ms is not None else int(time.time() * 1000)
    scored = []
    for pool in pools:
        if _effective_liquidity(pool) < min_liquidity:
            continue
        s = score_pool(pool, now_ms)
        entry = {
            "symbol": pool["symbol"],
            "name": pool.get("name", pool["symbol"]),
            "dex": pool.get("dex", ""),
            "address": pool.get("address", ""),
            "url": pool.get("url", ""),
            "score": s["total"],
            "breakdown": s["breakdown"],
            "reason": reason_line(pool, s),
            "risk_flags": risk_flags(pool, s),
            "trap_flags": trap_flags(pool, s),
            "security": pool.get("security"),
            # Effective liquidity everywhere a threshold applies.
            "liquidity_usd": _effective_liquidity(pool),
            "headline_liquidity_usd": float(pool.get("liquidity_usd") or 0),
            "quote_reserve_usd": float(pool.get("quote_reserve_usd") or 0),
            "quote_symbol": str(pool.get("quote_symbol") or ""),
            "volume24_usd": float(pool.get("volume24_usd") or 0),
            "price_change24": float(pool.get("price_change24") or 0),
            "age_hours": s["inputs"]["age_hours"],
        }
        scored.append(entry)

    # Traps sink below every clean pool before dedupe, so a copycat can
    # never shadow the real token it impersonates.
    if safer:
        # Penalize each risk flag hard so calmer pools rise to the top.
        scored.sort(
            key=lambda e: (bool(e["trap_flags"]),
                           -(e["score"] - 10 * len(e["risk_flags"])))
        )
    else:
        scored.sort(key=lambda e: (bool(e["trap_flags"]), -e["score"]))

    # One pick per token: duplicate symbols/names (e.g. SOL variants from
    # different mints) collapse to their highest-scored pool, so the picks
    # and the alternate are always distinct tokens.
    unique = _dedupe_scored(scored)

    # Default picks must clear a calm-eligibility floor (established and
    # liquid); boosted parabolic memecoins may rank lower / as alternate,
    # not as the headline. "Safer picks" tightens the floor further. If
    # too few candidates clear it, relax stepwise — never return fewer
    # than top_n while candidates exist — and label the relaxation.
    tiers = (
        [(100_000, 168), (50_000, 24), (25_000, 6), (0, 0)]
        if safer
        else [(50_000, 24), (25_000, 6), (10_000, 1), (0, 0)]
    )
    picks: list[dict[str, Any]] = []
    eligibility_note: Optional[str] = None
    clean = [e for e in unique if not e["trap_flags"]]
    for tier_idx, (floor_liq, floor_age) in enumerate(tiers):
        eligible = [
            e for e in clean
            if e["liquidity_usd"] >= floor_liq and e["age_hours"] >= floor_age
        ]
        if len(eligible) >= top_n or tier_idx == len(tiers) - 1:
            picks = eligible[:top_n]
            if tier_idx > 0 and picks:
                eligibility_note = (
                    "Few established liquid pools in this scan, so the "
                    f"eligibility floor was relaxed to liquidity >= "
                    f"{fmt_usd(floor_liq)} and pool age >= {fmt_age(floor_age)}; "
                    "treat newer / thinner picks with extra caution."
                )
            break
    if len(picks) < top_n:  # fewer clean candidates than top_n overall
        picks = clean[:top_n]
    picked_ids = {id(e) for e in picks}
    rest = [e for e in unique if id(e) not in picked_ids]
    # Alternate = calmest distinct remaining token that clears the SAME
    # floor as the picks (tiers[0]) with no trap flags; if none does,
    # there is no alternate — never a below-floor suggestion (v9).
    floor_liq, floor_age = tiers[0]
    alternate_candidates = [
        e for e in rest
        if not e["trap_flags"]
        and e["liquidity_usd"] >= floor_liq
        and e["age_hours"] >= floor_age
    ]
    alternate = None
    if alternate_candidates:
        alternate = sorted(
            alternate_candidates,
            key=lambda e: (len(e["risk_flags"]), -e["score"]),
        )[0]
    # Excluded / near misses (v8, tester feedback): screened-out tokens
    # with the one-line reason each did not make the shortlist, so users
    # can see what was rejected and why instead of only the winners.
    floor_liq, floor_age = tiers[0]
    last_pick_score = picks[-1]["score"] if picks else None
    excluded = []
    screened = [e for e in rest if e is not alternate]
    # Traps first: the user must see what was rejected as a trap.
    screened.sort(key=lambda e: (not e["trap_flags"], -e["score"]))
    for entry in screened[:6]:
        if entry["trap_flags"]:
            reason = entry["trap_flags"][0]
        elif entry["liquidity_usd"] < floor_liq:
            reason = (
                f"liquidity {fmt_usd(entry['liquidity_usd'])} is below the "
                f"{fmt_usd(floor_liq)} eligibility floor"
            )
        elif entry["age_hours"] < floor_age:
            reason = (
                f"pool is only {fmt_age(entry['age_hours'])} old "
                f"(floor {fmt_age(floor_age)})"
            )
        elif entry["risk_flags"]:
            reason = entry["risk_flags"][0]
        elif last_pick_score is not None:
            reason = (
                f"near miss \u2014 score {entry['score']:.1f} is below the last "
                f"pick's {last_pick_score:.1f}"
            )
        else:
            reason = "screened out by the ranking"
        excluded.append({
            "symbol": entry["symbol"], "score": entry["score"],
            "reason": reason,
        })
    return {
        "picks": picks,
        "alternate": alternate,
        "excluded": excluded,
        "considered": len(scored),
        "eligibility_note": eligibility_note,
        "floor_liquidity_usd": tiers[0][0],
        "floor_age_hours": tiers[0][1],
    }


def run_research(
    request_text: str,
    *,
    live: bool = True,
    fetcher: Optional[Callable[[], list[dict[str, Any]]]] = None,
    pair_fetcher: Optional[Callable[[str], list[dict[str, Any]]]] = None,
    search_fetcher: Optional[Callable[[str], list[dict[str, Any]]]] = None,
    security_fetcher: Optional[Callable[[str], Optional[dict[str, Any]]]] = None,
    now_ms: Optional[int] = None,
) -> dict[str, Any]:
    """
    Run one research job. One Solana mint address routes to a one-token
    deep-dive, two route to a head-to-head compare (both live only, never
    sample data). A symbol/name ("BONK", "compare BONK vs WIF") resolves
    via the established-token registry or DexScreener search (v7);
    "help" returns the menu. Otherwise
    tries the live DexScreener scan first; on any failure falls back to
    sample data and labels the result simulated.
    """
    started = time.perf_counter()
    lang = detect_language(request_text)
    addresses = extract_mint_addresses(request_text)
    if addresses:
        if live or pair_fetcher is not None:
            if len(addresses) >= 2:
                result = compare_tokens(
                    addresses[0], addresses[1],
                    pair_fetcher=pair_fetcher,
                    security_fetcher=security_fetcher, now_ms=now_ms,
                )
            else:
                result = deep_dive(
                    addresses[0], pair_fetcher=pair_fetcher,
                    security_fetcher=security_fetcher, now_ms=now_ms,
                )
        elif len(addresses) >= 2:
            stub = lambda a: {  # noqa: E731
                "kind": "deep_dive", "address": a, "found": False,
                "error": "live data is disabled for this run",
            }
            result = {
                "kind": "compare", "addresses": addresses[:2],
                "left": stub(addresses[0]), "right": stub(addresses[1]),
                "found": False, "winner": None, "winner_reasons": [],
            }
        else:
            result = {
                "kind": "deep_dive", "address": addresses[0], "found": False,
                "error": "live data is disabled for this run",
            }
        result["agent"] = AGENT_NAME
        result["request"] = request_text
        result["lang"] = lang
        result["source"] = "dexscreener-live"
        result["simulated"] = False
        result.setdefault("data_as_of", _data_as_of(now_ms))
        result["extra_addresses"] = max(0, len(addresses) - (2 if len(addresses) >= 2 else 1))
        result["latency_ms"] = int((time.perf_counter() - started) * 1000)
        return result

    def _finish(result: dict[str, Any]) -> dict[str, Any]:
        result["agent"] = AGENT_NAME
        result["request"] = request_text
        result["lang"] = lang
        result.setdefault("source", "dexscreener-live")
        result.setdefault("simulated", False)
        result.setdefault("data_as_of", _data_as_of(now_ms))
        result["latency_ms"] = int((time.perf_counter() - started) * 1000)
        return result

    if is_help_request(request_text):
        return _finish({"kind": "help", "source": "menu"})

    symbol_request = parse_symbol_request(request_text)
    if symbol_request:
        symbols = symbol_request["symbols"]
        if not live and search_fetcher is None and pair_fetcher is None:
            return _finish({
                "kind": "symbol_lookup", "found": False,
                "lookups": [{
                    "query": s, "status": "error",
                    "error": "live data is disabled for this run",
                    "candidates": [],
                } for s in symbols],
            })
        if len(symbols) == 2:
            from concurrent.futures import ThreadPoolExecutor

            with ThreadPoolExecutor(max_workers=2) as executor:
                lookups = list(executor.map(
                    lambda s: resolve_symbol(
                        s, search_fetcher=search_fetcher,
                        pair_fetcher=pair_fetcher, now_ms=now_ms),
                    symbols,
                ))
        else:
            lookups = [resolve_symbol(
                symbols[0], search_fetcher=search_fetcher,
                pair_fetcher=pair_fetcher, now_ms=now_ms)]
        if any(lookup["status"] != "resolved" for lookup in lookups):
            return _finish({
                "kind": "symbol_lookup", "found": False, "lookups": lookups,
            })
        resolved = [lookup["address"] for lookup in lookups]
        if symbol_request["action"] == "compare":
            result = compare_tokens(
                resolved[0], resolved[1],
                pair_fetcher=pair_fetcher,
                security_fetcher=security_fetcher, now_ms=now_ms,
            )
            result["extra_addresses"] = 0
        else:
            result = deep_dive(
                resolved[0], pair_fetcher=pair_fetcher,
                security_fetcher=security_fetcher, now_ms=now_ms,
            )
            result["extra_addresses"] = 0
        result["resolved_from"] = symbols
        return _finish(result)

    # "safest new tokens" and friends: calmer scan, top 3 by default.
    lower = (request_text or "").lower()
    if any(p in lower for p in ("safest", "امن‌ترین", "امن ترین")) or (
        "new token" in lower and "safe" in lower
    ):
        request_text = "top 3, safer picks"

    params = parse_request(request_text)
    now_ms = now_ms if now_ms is not None else int(time.time() * 1000)

    pools: Optional[list[dict[str, Any]]] = None
    source = "sample"
    simulated = True
    live_error: Optional[str] = None
    if live:
        try:
            pools = (fetcher or fetch_live_pools)()
            if pools:
                source = "dexscreener-live"
                simulated = False
        except Exception as exc:  # network, timeout, bad payload -> fallback
            live_error = f"{type(exc).__name__}: {exc}"
            pools = None
    if not pools:
        pools = _sample_pools(now_ms)
        source = "sample"
        simulated = True

    if not simulated:
        # Contract-security hard flags (v10) on the pickable candidates
        # only; sample data is never enriched with live security data.
        enrich_security(pools, security_fetcher=security_fetcher)

    ranked = rank_pools(
        pools,
        top_n=params["top_n"],
        min_liquidity=params["min_liquidity"],
        safer=params["safer"],
        now_ms=now_ms,
    )
    return {
        "agent": AGENT_NAME,
        "request": request_text,
        "lang": lang,
        "params": params,
        "source": source,
        "simulated": simulated,
        "live_error": live_error,
        "picks": ranked["picks"],
        "alternate": ranked["alternate"],
        "excluded": ranked.get("excluded", []),
        "considered": ranked["considered"],
        "eligibility_note": ranked.get("eligibility_note"),
        "floor_liquidity_usd": ranked.get("floor_liquidity_usd", 50_000),
        "data_as_of": _data_as_of(now_ms),
        "latency_ms": int((time.perf_counter() - started) * 1000),
    }


# --------------------------------------------------------------------------
# Deep-dive by token address (v5): paste a Solana mint address, get a
# structured report on that one token instead of a market scan.
# --------------------------------------------------------------------------

# Base58 alphabet (no 0, O, I, l); Solana mint addresses are 32-44 chars.
_MINT_RE = re.compile(r"(?<![A-Za-z0-9])[1-9A-HJ-NP-Za-km-z]{32,44}(?![A-Za-z0-9])")


def extract_mint_addresses(text: str) -> list[str]:
    """Solana mint-address candidates in a chat message, in order."""
    found: list[str] = []
    for match in _MINT_RE.finditer(text or ""):
        address = match.group(0)
        if address not in found:
            found.append(address)
    return found


def fetch_token_pairs(address: str, timeout: float = LIVE_TIMEOUT_SECONDS) -> list[dict[str, Any]]:
    """Raw DexScreener pairs for one token address. Raises on failure."""
    payload = _dex_get_json(DEXSCREENER_TOKENS_URL.format(addresses=address), timeout)
    if isinstance(payload, dict):
        return payload.get("pairs") or []
    return []


def _verdict(pool: dict[str, Any], scored: dict[str, Any], flags: list[str]) -> tuple[str, str]:
    """avoid / watch / calm candidate, with the deciding reason."""
    inp = scored["inputs"]
    reserve, age, score = inp["reserve"], inp["age_hours"], scored["total"]
    traps = trap_flags(pool, scored)
    if traps:
        return "avoid", traps[0]
    if reserve < 10_000:
        return "avoid", f"liquidity is only {fmt_usd(reserve)} — exits can move the price hard"
    if age < 24:
        return "avoid", f"the deepest pool is only {fmt_age(age)} old — too new to trust"
    if score >= 70 and reserve >= 50_000 and not flags:
        return "calm candidate", "deep liquidity, established pool, no major risk flags"
    if flags:
        return "watch", "it trades, but the risk flags above need to clear first"
    return "watch", f"score {score:.1f}/100 is mid-range — neither clearly calm nor clearly dangerous"


def deep_dive(
    address: str,
    *,
    pair_fetcher: Optional[Callable[[str], list[dict[str, Any]]]] = None,
    security_fetcher: Optional[Callable[[str], Optional[dict[str, Any]]]] = None,
    now_ms: Optional[int] = None,
) -> dict[str, Any]:
    """
    Structured report on one token mint. Never fabricates: a failed fetch
    or a token with no Solana base pair returns an honest error result.
    """
    now_ms = now_ms if now_ms is not None else int(time.time() * 1000)
    try:
        raw_pairs = (pair_fetcher or fetch_token_pairs)(address)
    except Exception as exc:  # network, timeout, bad payload
        return {
            "kind": "deep_dive", "address": address, "found": False,
            "error": f"{type(exc).__name__}: {exc}",
        }
    pools = []
    for pair in raw_pairs or []:
        pool = _normalize_dexscreener_pair(pair)
        # Only pairs where the queried mint is the base token; a pair that
        # merely quotes it (e.g. SOL as quote) describes a different token.
        if pool and pool["address"] == address:
            pools.append(pool)
    if not pools:
        return {"kind": "deep_dive", "address": address, "found": False, "error": None}
    pool = max(pools, key=_effective_liquidity)  # deepest effective liquidity
    # Contract security (v10). Live by default; injected pair fixtures
    # stay offline unless a security fetcher is injected too.
    if "security" not in pool and (security_fetcher is not None or pair_fetcher is None):
        try:
            security = (security_fetcher or fetch_security)(address)
        except Exception:
            security = None
        if security is not None:
            pool["security"] = security
    scored = score_pool(pool, now_ms)
    flags = risk_flags(pool, scored)
    verdict, verdict_reason = _verdict(pool, scored, flags)
    return {
        "kind": "deep_dive",
        "address": address,
        "found": True,
        "error": None,
        "data_as_of": _data_as_of(now_ms),
        "pairs_considered": len(pools),
        "pool": pool,
        "score": scored["total"],
        "breakdown": scored["breakdown"],
        "age_hours": scored["inputs"]["age_hours"],
        "reason": reason_line(pool, scored),
        "risk_flags": flags,
        "trap_flags": trap_flags(pool, scored),
        "security": pool.get("security"),
        "verdict": verdict,
        "verdict_reason": verdict_reason,
    }


def _fmt_price(price: float) -> str:
    if price <= 0:
        return "not reported"
    if price >= 1:
        return f"${price:,.4f}".rstrip("0").rstrip(".")
    return f"${price:.8f}".rstrip("0").rstrip(".")


def format_deep_dive(result: dict[str, Any]) -> str:
    """Structured one-token report; honest empty/error states, no invented data."""
    address = result["address"]
    lines = [f"### {AGENT_NAME} — token deep-dive", ""]
    if not result["found"]:
        if result.get("error"):
            lines.append(
                f"I could not fetch live data for `{address}` "
                f"({result['error']}). Nothing was estimated or filled in."
            )
        else:
            lines.append(
                f"DexScreener returned no Solana pair with `{address}` as the "
                "base token. The address may be wrong, not yet trading, or "
                "only quoted against other tokens."
            )
        lines.append("")
        lines.append(
            "Check the mint address and ask again, or send `top 3` for a "
            "market scan instead. Research only — not financial advice."
        )
        lines.append("")
        lines.append(
            f"`agent: {AGENT_NAME} | source: dexscreener-live | "
            f"latency: {result.get('latency_ms', 0)} ms`"
        )
        return "\n".join(lines)

    pool = result["pool"]
    b = result["breakdown"]
    # Short verdict first, receipts below (v9, judges: "concise").
    lines.append(
        f"**Verdict: {result['verdict']}** — {result['verdict_reason']}. "
        f"Data as of {result.get('data_as_of', _data_as_of())}."
    )
    lines.append("")
    lines.append(f"**{pool['name']} ({pool['symbol']}) — score {result['score']:.1f}/100** "
                 f"(liquidity {b['liquidity']:.0f} · volume {b['volume']:.0f} · "
                 f"momentum {b['momentum']:.0f} · activity {b['activity']:.0f} · "
                 f"maturity {b['maturity']:.0f})")
    lines.append(f"   Mint: `{address}`")
    lines.append(f"   {result['reason']}")
    effective = _effective_liquidity(pool)
    liquidity_fact = f"liquidity {fmt_usd(effective)}"
    if effective < 0.9 * float(pool["liquidity_usd"]):
        liquidity_fact += (
            f" effective (headline {fmt_usd(pool['liquidity_usd'])}, only "
            f"{fmt_usd(float(pool.get('quote_reserve_usd') or 0))} "
            f"{pool.get('quote_symbol') or 'quote'} reserve)"
        )
    facts = [
        f"Price {_fmt_price(float(pool.get('price_usd') or 0))}",
        liquidity_fact,
        f"24h volume {fmt_usd(pool['volume24_usd'])}",
        f"24h change {pool['price_change24']:+.1f}%",
        f"pool age {fmt_age(result['age_hours'])}",
    ]
    if pool.get("fdv_usd"):
        facts.append(f"FDV {fmt_usd(pool['fdv_usd'])}")
    if pool.get("market_cap_usd"):
        facts.append(f"market cap {fmt_usd(pool['market_cap_usd'])}")
    lines.append("   " + " · ".join(facts))
    lines.append(
        f"   Deepest of {result['pairs_considered']} Solana pair(s)"
        + (f" on {pool['dex']}" if pool.get("dex") else "")
        + "."
    )
    lines.append("   " + _security_line(result.get("security")) + ".")
    if result["risk_flags"]:
        lines.append("   ⚠️ " + " · ".join(result["risk_flags"]))
    else:
        lines.append("   No major risk flags from the checks I run.")
    if pool.get("url"):
        lines.append(f"   {pool['url']}")
    lines.append("")
    lines.append(
        "Paste another mint for a deep-dive, two mints to compare, or `top 3` / "
        "`safer picks` for a market scan. Research only — not financial advice."
    )
    lines.append("")
    lines.append(
        f"`agent: {AGENT_NAME} | source: dexscreener-live | "
        f"latency: {result.get('latency_ms', 0)} ms`"
    )
    return "\n".join(lines)



# --------------------------------------------------------------------------
# Compare mode (v6): two mint addresses -> side-by-side table + winner.
# Reuses the v5 deep-dive fetch/score for each side; never fabricates.
# --------------------------------------------------------------------------

_VERDICT_RANK = {"avoid": 0, "watch": 1, "calm candidate": 2}


def _compare_winner(left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
    """Clear winner by verdict tier, then score; near-ties are called ties."""
    reasons: list[str] = []
    lv, rv = _VERDICT_RANK[left["verdict"]], _VERDICT_RANK[right["verdict"]]
    ls, rs = left["score"], right["score"]
    if lv != rv:
        winner, loser = (left, right) if lv > rv else (right, left)
        reasons.append(
            f"verdict {winner['verdict']} beats {loser['verdict']}"
        )
    elif abs(ls - rs) < 2.0:
        return {"winner": None, "reasons": [
            f"scores {ls:.1f} vs {rs:.1f} are within 2 points and both "
            f"verdicts are {left['verdict']} — too close to call"
        ]}
    else:
        winner, loser = (left, right) if ls > rs else (right, left)
        reasons.append(f"higher score ({winner['score']:.1f} vs {loser['score']:.1f})")
    wp, lp = winner["pool"], loser["pool"]
    if wp["liquidity_usd"] > lp["liquidity_usd"]:
        reasons.append(
            f"deeper liquidity ({fmt_usd(wp['liquidity_usd'])} vs "
            f"{fmt_usd(lp['liquidity_usd'])})"
        )
    if winner["age_hours"] > loser["age_hours"]:
        reasons.append(
            f"older pool ({fmt_age(winner['age_hours'])} vs "
            f"{fmt_age(loser['age_hours'])})"
        )
    if len(winner["risk_flags"]) < len(loser["risk_flags"]):
        reasons.append(
            f"fewer risk flags ({len(winner['risk_flags'])} vs "
            f"{len(loser['risk_flags'])})"
        )
    return {"winner": winner, "reasons": reasons}


def compare_tokens(
    address_a: str,
    address_b: str,
    *,
    pair_fetcher: Optional[Callable[[str], list[dict[str, Any]]]] = None,
    security_fetcher: Optional[Callable[[str], Optional[dict[str, Any]]]] = None,
    now_ms: Optional[int] = None,
) -> dict[str, Any]:
    """Head-to-head report on two mints. Honest failure if either is unknown."""
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=2) as executor:
        left, right = executor.map(
            lambda a: deep_dive(
                a, pair_fetcher=pair_fetcher,
                security_fetcher=security_fetcher, now_ms=now_ms,
            ),
            (address_a, address_b),
        )
    result: dict[str, Any] = {
        "kind": "compare",
        "addresses": [address_a, address_b],
        "left": left,
        "right": right,
        "found": bool(left["found"] and right["found"]),
        "winner": None,
        "winner_reasons": [],
        "data_as_of": _data_as_of(now_ms),
    }
    if result["found"]:
        outcome = _compare_winner(left, right)
        result["winner"] = outcome["winner"]
        result["winner_reasons"] = outcome["reasons"]
    return result


def _compare_cell(result: dict[str, Any], key: str) -> str:
    pool = result["pool"]
    if key == "price":
        return _fmt_price(float(pool.get("price_usd") or 0))
    if key == "liquidity":
        return fmt_usd(_effective_liquidity(pool))
    if key == "fdv":
        return fmt_usd(pool["fdv_usd"]) if pool.get("fdv_usd") else "not reported"
    if key == "volume":
        return fmt_usd(pool["volume24_usd"])
    if key == "change":
        return f"{pool['price_change24']:+.1f}%"
    if key == "age":
        return fmt_age(result["age_hours"])
    if key == "score":
        return f"{result['score']:.1f}/100"
    if key == "verdict":
        return result["verdict"]
    if key == "flags":
        return " · ".join(result["risk_flags"]) if result["risk_flags"] else "none"
    if key == "security":
        return _security_line(result.get("security"))
    return ""


def format_compare(result: dict[str, Any]) -> str:
    """Side-by-side table + winner verdict; honest empty/error states."""
    left, right = result["left"], result["right"]
    lines = [f"### {AGENT_NAME} — token compare", ""]
    if not result["found"]:
        for side in (left, right):
            if side["found"]:
                pool = side["pool"]
                lines.append(
                    f"**{pool['name']} ({pool['symbol']})** — score "
                    f"{side['score']:.1f}/100, verdict {side['verdict']}."
                )
            elif side.get("error"):
                lines.append(
                    f"I could not fetch live data for `{side['address']}` "
                    f"({side['error']})."
                )
            else:
                lines.append(
                    f"DexScreener returned no Solana pair with "
                    f"`{side['address']}` as the base token."
                )
        lines.append("")
        lines.append(
            "No winner declared — a comparison needs live data for both "
            "tokens, and nothing was estimated or filled in. Check both "
            "mint addresses and ask again. Research only — not financial advice."
        )
        lines.append("")
        lines.append(
            f"`agent: {AGENT_NAME} | source: dexscreener-live | "
            f"latency: {result.get('latency_ms', 0)} ms`"
        )
        return "\n".join(lines)

    lp, rp = left["pool"], right["pool"]
    winner = result["winner"]
    # Short verdict first, table receipts below (v9).
    if winner is None:
        lines.append(
            "**Verdict: too close to call** — "
            + "; ".join(result["winner_reasons"])
            + f". Data as of {result.get('data_as_of', _data_as_of())}."
        )
    else:
        wp = winner["pool"]
        lines.append(
            f"**Verdict: {wp['name']} ({wp['symbol']}) wins** — "
            + "; ".join(result["winner_reasons"])
            + f". Data as of {result.get('data_as_of', _data_as_of())}."
        )
    lines.append("")
    lines.append(f"**{lp['name']} ({lp['symbol']}) vs {rp['name']} ({rp['symbol']})**")
    lines.append(f"   `{left['address']}` vs `{right['address']}`")
    lines.append("")
    lines.append(f"| Metric | {lp['symbol']} | {rp['symbol']} |")
    lines.append("|---|---|---|")
    for label, key in (
        ("Price", "price"), ("Liquidity", "liquidity"), ("FDV", "fdv"),
        ("24h volume", "volume"), ("24h change", "change"),
        ("Pool age", "age"), ("Score", "score"), ("Verdict", "verdict"),
        ("Security", "security"), ("Risk flags", "flags"),
    ):
        lines.append(
            f"| {label} | {_compare_cell(left, key)} | {_compare_cell(right, key)} |"
        )
    lines.append("")
    winner = result["winner"]
    if winner is None:
        lines.append(
            "**Winner: too close to call** — " + "; ".join(result["winner_reasons"]) + "."
        )
    else:
        wp = winner["pool"]
        lines.append(
            f"**Winner: {wp['name']} ({wp['symbol']})** — "
            + "; ".join(result["winner_reasons"]) + "."
        )
    if winner is not None:
        loser = right if winner is left else left
        loser_pool = loser["pool"]
        if loser["risk_flags"]:
            why = loser["risk_flags"][0]
        elif loser["verdict"] != winner["verdict"]:
            why = f"verdict {loser['verdict']} vs {winner['verdict']}"
        else:
            why = f"score {loser['score']:.1f} vs {winner['score']:.1f}"
        lines.append(
            f"**Excluded:** {loser_pool['name']} ({loser_pool['symbol']})"
            f" \u2014 {why}."
        )
    for side in (left, right):
        if side["pool"].get("url"):
            lines.append(f"   {side['pool']['symbol']}: {side['pool']['url']}")
    lines.append("")
    lines.append(
        "Paste two mint addresses to compare another pair, one mint for a "
        "deep-dive, or `top 3` for a market scan. "
        "Research only — not financial advice."
    )
    lines.append("")
    lines.append(
        f"`agent: {AGENT_NAME} | source: dexscreener-live | "
        f"latency: {result.get('latency_ms', 0)} ms`"
    )
    return "\n".join(lines)

# --------------------------------------------------------------------------
# Talk like a human (v7): symbol/name lookup, natural commands, help menu,
# Persian header. The tricky step for new users was needing a 44-char mint
# address; now "BONK", "check WIF" or "compare BONK vs WIF" just works.
# Resolution is live-only and honest: close matches are listed, not guessed.
# --------------------------------------------------------------------------

_PERSIAN_RE = re.compile(r"[؀-ۿ]")


def detect_language(text: str) -> str:
    """'fa' when the message contains Persian/Arabic script, else 'en'."""
    return "fa" if _PERSIAN_RE.search(text or "") else "en"


# Words that belong to scan/help phrasing, never to a token symbol.
_NON_SYMBOL_WORDS = {
    "top", "safer", "safest", "safe", "new", "token", "tokens", "research",
    "solana", "pick", "picks", "liquidity", "help", "menu", "check",
    "price", "compare", "vs", "versus", "the", "a", "an", "me", "give",
    "show", "what", "can", "you", "do", "hi", "hello", "hey", "salam",
    "please", "now", "best", "good", "analyze", "analyse", "lookup",
    "look", "up", "how", "is", "about", "for", "of", "on", "in", "and",
    "risk", "low", "over", "above", "under", "with", "reasons", "flags",
    "ranked", "scan", "market", "today", "trending", "hot",
}

_SYMBOL_TOKEN_RE = re.compile(r"\$?([A-Za-z][A-Za-z0-9]{1,14})\b")


def _clean_symbol(word: str) -> Optional[str]:
    symbol = word.strip().strip("$").strip()
    if len(symbol) < 2 or symbol.lower() in _NON_SYMBOL_WORDS:
        return None
    return symbol


def parse_symbol_request(text: str) -> Optional[dict[str, Any]]:
    """
    Natural-language symbol intent, or None for scan/help phrasing.

    Returns {"action": "compare", "symbols": [a, b]} or
    {"action": "check", "symbols": [a]}.
    """
    raw = (text or "").strip()
    lower = raw.lower()

    # Compare: "compare BONK vs WIF", "BONK vs WIF", Persian "مقایسه BONK و WIF".
    m = re.search(
        r"(?:compare\s+)?\$?([A-Za-z][A-Za-z0-9]{1,14})\s+(?:vs\.?|versus|و)\s+"
        r"\$?([A-Za-z][A-Za-z0-9]{1,14})",
        raw,
    )
    if m and ("compare" in lower or " vs" in lower or "versus" in lower
              or "مقایسه" in raw):
        a, b = _clean_symbol(m.group(1)), _clean_symbol(m.group(2))
        if a and b:
            return {"action": "compare", "symbols": [a, b]}

    # Check: "check WIF", "bonk price", "price of BONK", "بررسی BONK".
    m = re.search(
        r"(?:check|analyze|analyse|lookup|look\s+up|price\s+of|بررسی|قیمت)\s+"
        r"\$?([A-Za-z][A-Za-z0-9]{1,14})",
        raw, re.IGNORECASE,
    ) or re.search(r"\$?([A-Za-z][A-Za-z0-9]{1,14})\s+price\b", raw, re.IGNORECASE)
    if m:
        symbol = _clean_symbol(m.group(1))
        if symbol:
            return {"action": "check", "symbols": [symbol]}

    # Bare symbol/name: "BONK", "$WIF", "popcat" — one word, nothing else.
    words = raw.strip("?.! ").split()
    if len(words) == 1:
        symbol = _clean_symbol(words[0])
        if symbol:
            return {"action": "check", "symbols": [symbol]}
    return None


def is_help_request(text: str) -> bool:
    lower = (text or "").strip().lower().strip("?.! ")
    if lower in {"help", "menu", "hi", "hello", "hey", "salam", "start",
                 "سلام", "راهنما", "کمک", "منو"}:
        return True
    return any(phrase in lower for phrase in (
        "what can you do", "what do you do", "how do i use", "how to use",
        "چه کاری می‌توانی", "چه کار می‌کنی", "چطور کار می‌کنی",
    ))


def fetch_search_pairs(query: str, timeout: float = LIVE_TIMEOUT_SECONDS) -> list[dict[str, Any]]:
    """Raw DexScreener search pairs for a symbol/name query. Raises on failure."""
    payload = _dex_get_json(
        DEXSCREENER_SEARCH_URL.format(query=urllib.request.quote(query)), timeout
    )
    if isinstance(payload, dict):
        return payload.get("pairs") or []
    return []


# Established-token registry: major Solana symbols -> canonical mint.
# DexScreener *search* cannot be trusted for these: live 2026-12-16,
# searching "WIF" (and "WIF solana") returned only copycats ($0-2.2k
# liquidity) and never the real dogwifhat pool ($2.98M), so search-based
# resolution could only list copycats. For registry symbols we skip
# search, fetch the canonical mint's pairs directly from the token
# endpoint, and resolve to it. Every mint below was verified live
# against api.dexscreener.com on 2026-12-16 (base-token symbol/name,
# deep liquidity, old pool) before hardcoding. A pasted mint address
# still wins over the registry (run_research routes addresses first),
# and non-registry symbols keep the search + copycat-list behaviour.
ESTABLISHED_TOKENS: dict[str, str] = {
    "BONK": "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263",
    "WIF": "EKpQGSJtjMFqKZ9KQanSqYXRcF8fBopzLHYxdM65zcjm",
    "POPCAT": "7GCihgDB8fe6KNjn2MYtkzZcRjQy3t9GHdC8uHYmW2hr",
    "MEW": "MEW1gQWJ3nEXg2qgERiKu7FAFj79PHvQVREQUzScPP5",
    "JUP": "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN",
    "RAY": "4k3Dyjzvzp8eMZWUXbBCjEvwSkkk59S5iCNLY3QrkX6R",
    "PYTH": "HZ1JovNiVvGrGNiiYvEozEVgZ58xaU3RKwX8eACQBCt3",
    "JTO": "jtojtomepa8beP8AuQc6eXt5FriJwfFMwQx2v2f9mCL",
    "ORCA": "orcaEKTdK7LKz57vaAYr9QeNsVEPfiu6QeMU1kektZE",
    "SAMO": "7xKXtg2CW87d97TXJSDpbD5jBkheTqA83TZRuJosgAsU",
    "FARTCOIN": "9BB6NFEcjBCtnNLFko2FqVQBq8HHM13kCyYcdQbgpump",
    "TRUMP": "6p6xgHyF7AeE6TZkSmFsko444wqoP15icUSqi2jfGiPN",
    "PENGU": "2zMMhcVQEXDtdE6vsFS7S7D5oUodfJHE8vd1gnBouauv",
    "AI16Z": "HeLp6NuQkmYB4pYWo2zYs22mESHXPQYzXbB8n4V98jwC",
    "ELIZAOS": "DuMbhu7mvQvqQHGcnikDgb4XegXJRyhUBfdU22uELiZA",
}


def resolve_symbol(
    query: str,
    *,
    search_fetcher: Optional[Callable[[str], list[dict[str, Any]]]] = None,
    pair_fetcher: Optional[Callable[[str], list[dict[str, Any]]]] = None,
    now_ms: Optional[int] = None,
) -> dict[str, Any]:
    """
    Resolve a symbol/name to one Solana mint.

    Registry symbols (ESTABLISHED_TOKENS) resolve straight to their
    canonical mint: its pairs are fetched from the DexScreener token
    endpoint, never via search, because search omits the real pool for
    some majors (WIF, live 2026-12-16) and returns only copycats.

    Other symbols resolve via DexScreener search. Exact symbol matches
    beat name matches; within a tier, liquidity ranks first — never FDV
    or 24h volume. A fresh copycat can churn huge volume on a $1.4k
    pool (live 2026-12-16: 5h-old pump.fun "Shiba Wif Hat"), so volume
    is only a final tie-breaker and young pools are age-discounted: an
    established pool leads unless a newcomer's liquidity is
    overwhelming. If a second distinct token is close, the result is
    ambiguous and lists the top matches instead of guessing — copycat
    tokens share symbols. Two searches are merged: plain symbol search
    alone returns junk for some symbols, while "<symbol> solana"
    surfaces other pairs.
    """
    now = now_ms if now_ms is not None else int(time.time() * 1000)

    def _age_hours(p: dict[str, Any]) -> float:
        created = int(p.get("pair_created_ms") or 0)
        if not created:
            return 0.0
        return max(0.0, (now - created) / 3_600_000)

    def _established_liquidity(p: dict[str, Any]) -> float:
        """Liquidity discounted for pool youth; FDV/volume never rank."""
        age = _age_hours(p)
        if not int(p.get("pair_created_ms") or 0):
            factor = 0.5  # unknown age: neither trusted nor dismissed
        elif age >= 720:  # 30d+
            factor = 1.0
        elif age >= 168:  # 7d+
            factor = 0.75
        elif age >= 24:
            factor = 0.5
        else:  # brand-new pool: copycat territory
            factor = 0.25
        return _effective_liquidity(p) * factor

    def _rank_key(p: dict[str, Any]) -> tuple[float, float, float, float]:
        return (
            _established_liquidity(p),
            _effective_liquidity(p),
            _age_hours(p),
            float(p["volume24_usd"]),  # tie-breaker only, never a driver
        )

    registry_mint = ESTABLISHED_TOKENS.get(query.strip().strip("$").upper())
    if registry_mint:
        try:
            raw_pairs = (pair_fetcher or fetch_token_pairs)(registry_mint)
        except Exception as exc:
            return {"query": query, "status": "error", "via": "registry",
                    "error": f"{type(exc).__name__}: {exc}", "candidates": []}
        pools = [
            p for p in (_normalize_dexscreener_pair(x) for x in raw_pairs or [])
            if p and p["address"] == registry_mint
        ]
        if not pools:
            return {"query": query, "status": "error", "via": "registry",
                    "error": "DexScreener returned no Solana pair with the "
                             f"canonical {query.strip().strip('$').upper()} "
                             f"mint `{registry_mint}` as base token",
                    "candidates": []}
        leader = max(pools, key=_rank_key)
        return {"query": query, "status": "resolved", "error": None,
                "via": "registry", "address": registry_mint,
                "pool": leader, "candidates": [leader]}

    from concurrent.futures import ThreadPoolExecutor

    fetch = search_fetcher or fetch_search_pairs
    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            payloads = list(executor.map(fetch, (query, f"{query} solana")))
    except Exception as exc:
        return {"query": query, "status": "error",
                "error": f"{type(exc).__name__}: {exc}", "candidates": []}
    pools = [
        p for payload in payloads
        for p in (_normalize_dexscreener_pair(x) for x in payload or [])
        if p and p["address"]
    ]

    # One candidate per mint: its deepest established pool.
    best: dict[str, dict[str, Any]] = {}
    for pool in pools:
        if pool["address"] not in best or (
            _rank_key(pool) > _rank_key(best[pool["address"]])
        ):
            best[pool["address"]] = pool
    candidates = list(best.values())
    q = query.strip().strip("$").lower()
    exact_symbol = [
        p for p in candidates if p["symbol"].strip().strip("$").lower() == q
    ]
    exact_name = [
        p for p in candidates
        if " ".join(p["name"].lower().split()) == q
    ]
    # Exact-match or not-found (v9, judges' notes): a made-up symbol
    # must return not-found, never unrelated candidates. Search engines
    # happily return SOL pools for nonsense queries; only exact symbol
    # or exact name matches may resolve or be listed as ambiguous.
    tier = exact_symbol or exact_name
    tier.sort(key=_rank_key, reverse=True)
    if not tier:
        return {"query": query, "status": "not_found", "error": None,
                "candidates": []}
    leader = tier[0]
    leader_depth = _established_liquidity(leader)
    close = [
        p for p in tier[1:]
        if p["liquidity_usd"] >= 1_000
        and leader_depth < 4 * _established_liquidity(p)
    ]
    if leader_depth <= 0 and len(tier) > 1:
        close = tier[1:]  # no liquidity signal at all: do not guess
    if close:
        return {"query": query, "status": "ambiguous", "error": None,
                "candidates": tier[:5]}
    return {"query": query, "status": "resolved", "error": None,
            "address": leader["address"], "pool": leader,
            "candidates": tier[:5]}


def _short_mint(address: str) -> str:
    return f"{address[:6]}…{address[-4:]}" if len(address) > 12 else address


def format_symbol_lookup(result: dict[str, Any]) -> str:
    """Honest not-found / ambiguous / error reply for a symbol lookup."""
    lang = result.get("lang", "en")
    lines = [f"### {AGENT_NAME} — symbol lookup", ""]
    for lookup in result["lookups"]:
        query = lookup["query"]
        if lookup["status"] == "error":
            verb = "fetch" if lookup.get("via") == "registry" else "search"
            lines.append(
                f"I could not {verb} live data for `{query}` "
                f"({lookup['error']}). Nothing was estimated or filled in."
            )
        elif lookup["status"] == "not_found":
            lines.append(
                f"**Not found** — no Solana token with exact symbol or "
                f"name `{query}`. I do not substitute unrelated tokens. "
                "Check the spelling, or paste the mint address instead. "
                f"Data as of {result.get('data_as_of', _data_as_of())}."
            )
        elif lookup["status"] == "ambiguous":
            if lang == "fa":
                lines.append(
                    f"چند توکن با نام یا نماد `{query}` پیدا شد؛ کدام را می‌خواهی؟ "
                    "آدرس کامل (mint) یکی را بفرست:"
                )
            else:
                lines.append(
                    f"Several Solana tokens match `{query}` — which one did "
                    "you mean? Paste the full mint address of your pick:"
                )
            lines.append("")
            lines.append("| Symbol | Name | Liquidity | Mint |")
            lines.append("|---|---|---|---|")
            for cand in lookup["candidates"]:
                lines.append(
                    f"| {cand['symbol']} | {cand['name']} | "
                    f"{fmt_usd(_effective_liquidity(cand))} | `{cand['address']}` |"
                )
            lines.append("")
            lines.append(
                "Copycat tokens reuse popular symbols; the deepest-liquidity "
                "row is usually the original, but I will not guess for you. "
                f"Data as of {result.get('data_as_of', _data_as_of())}."
            )
    lines.append("")
    lines.append(
        "Try `BONK`, `check WIF`, `compare BONK vs WIF`, or `top 3`. "
        "Research only — not financial advice."
    )
    lines.append("")
    lines.append(
        f"`agent: {AGENT_NAME} | source: dexscreener-live | "
        f"latency: {result.get('latency_ms', 0)} ms`"
    )
    return "\n".join(lines)


def format_help(result: dict[str, Any]) -> str:
    """Friendly menu with example prompts; Persian when the user wrote Persian."""
    if result.get("lang") == "fa":
        lines = [
            f"### {AGENT_NAME} — سلام! 👋",
            "",
            "من توکن‌های سولانا را با داده‌ی زنده بررسی و از ۱۰۰ امتیاز می‌دهم؛ "
            "بدون نیاز به آدرس طولانی. یکی از این‌ها را بفرست:",
            "",
            "- `BONK` — بررسی یک توکن با نماد یا نامش",
            "- `check WIF` — گزارش کامل یک توکن",
            "- `compare BONK vs WIF` — مقایسه‌ی رو‌در‌رو و برنده",
            "- `top 3` — سه انتخاب برتر بازار الان",
            "- `safest new tokens` — انتخاب‌های امن‌تر و آرام‌تر",
            "- یا آدرس mint یک توکن (یا دو تا برای مقایسه) را بچسبان",
            "",
            "فقط پژوهش است، توصیه‌ی مالی نیست.",
        ]
    else:
        lines = [
            f"### {AGENT_NAME} — hi! 👋",
            "",
            "I research Solana tokens with live data and score them 0–100 — "
            "no 44-character address needed. Try one of these:",
            "",
            "- `BONK` — deep-dive a token by symbol or name",
            "- `check WIF` — full one-token report",
            "- `compare BONK vs WIF` — head-to-head table + winner",
            "- `top 3` — my top ranked picks right now",
            "- `safest new tokens` — calmer, safer picks",
            "- or paste a token mint address (two to compare)",
            "",
            "Research only — not financial advice.",
        ]
    lines.append("")
    lines.append(f"`agent: {AGENT_NAME} | latency: {result.get('latency_ms', 0)} ms`")
    return "\n".join(lines)


_FA_HEADER = (
    "سلام! نتیجه‌ی بررسی با داده‌ی زنده‌ی DexScreener اینجاست "
    "(جدول و برچسب‌ها انگلیسی‌اند):"
)


# --------------------------------------------------------------------------
# Reply formatting (ASI:One chat card friendly)
# --------------------------------------------------------------------------

def _pick_lines(label: str, pick: dict[str, Any]) -> list[str]:
    b = pick["breakdown"]
    lines = [
        f"**{label} {pick['symbol']} — score {pick['score']:.1f}/100** "
        f"(liquidity {b['liquidity']:.0f} · volume {b['volume']:.0f} · "
        f"momentum {b['momentum']:.0f} · activity {b['activity']:.0f} · "
        f"maturity {b['maturity']:.0f})",
        f"   {pick['reason']}",
        f"   Liquidity {fmt_usd(pick['liquidity_usd'])}"
        + (
            f" effective (headline {fmt_usd(pick['headline_liquidity_usd'])}, "
            f"only {fmt_usd(pick['quote_reserve_usd'])} "
            f"{pick.get('quote_symbol') or 'quote'} reserve)"
            if pick.get("headline_liquidity_usd", 0) > pick["liquidity_usd"] / 0.9
            else ""
        )
        + f" · 24h volume "
        f"{fmt_usd(pick['volume24_usd'])} · 24h change {pick['price_change24']:+.1f}% · "
        f"pool age {fmt_age(pick['age_hours'])}",
    ]
    if pick.get("security"):
        lines.append("   " + _security_line(pick["security"]) + ".")
    if pick["risk_flags"]:
        lines.append("   ⚠️ " + " · ".join(pick["risk_flags"]))
    else:
        lines.append("   No major risk flags from the checks I run.")
    if pick.get("url"):
        lines.append(f"   {pick['url']}")
    return lines


def format_reply(result: dict[str, Any]) -> str:
    """Structured reply with the agent name printed, per the playbook."""
    if result.get("kind") == "help":
        return format_help(result)
    if result.get("kind") == "symbol_lookup":
        return format_symbol_lookup(result)
    body: Optional[str] = None
    if result.get("kind") == "deep_dive":
        body = format_deep_dive(result)
    elif result.get("kind") == "compare":
        body = format_compare(result)
    if body is not None:
        if result.get("lang") == "fa":
            head, _, rest = body.partition("\n")
            return f"{head}\n\n{_FA_HEADER}\n{rest}"
        return body
    lines = [f"### {AGENT_NAME} — Solana token research", ""]
    # Short verdict first, receipts below (v9, judges: "concise").
    if result["picks"]:
        top = result["picks"][0]
        alt = result.get("alternate")
        alt_text = (
            f"alternate {alt['symbol']}" if alt
            else "no alternate clears the eligibility floor"
        )
        lines.append(
            f"**Verdict:** top pick {top['symbol']} "
            f"({top['score']:.1f}/100); {alt_text}. "
            f"Data as of {result.get('data_as_of', _data_as_of())}."
        )
        lines.append("")
    if result["simulated"]:
        lines.append(
            "⚠️ **Simulated result** — live data was unavailable, so this run "
            "used bundled sample pools. Treat the numbers as a demo, not market data."
        )
        lines.append("")
    else:
        lines.append(
            f"Live scan via DexScreener: scored {result['considered']} Solana pools "
            f"on liquidity, volume, momentum, activity, and pool maturity."
        )
        lines.append("")

    if result.get("eligibility_note"):
        lines.append(f"⚠️ {result['eligibility_note']}")
        lines.append("")
    if not result["picks"]:
        lines.append("No pools matched your filters. Try lowering the minimum liquidity.")
    for idx, pick in enumerate(result["picks"], start=1):
        lines.extend(_pick_lines(f"{idx}.", pick))
        lines.append("")

    alt = result.get("alternate")
    if alt:
        lines.append("**Alternate if the top pick feels too risky:**")
        alt_lines = _pick_lines("Alternate pick:", alt)
        lines.extend(alt_lines[0:2])
        if alt["risk_flags"]:
            lines.append("   ⚠️ " + " · ".join(alt["risk_flags"]))
        lines.append("")
    elif result["picks"]:
        floor = fmt_usd(float(result.get("floor_liquidity_usd") or 50_000))
        lines.append(
            f"**No alternate** — nothing else clears the {floor} "
            "eligibility floor with no trap flags, so nothing "
            "below-floor is suggested."
        )
        lines.append("")

    excluded = result.get("excluded") or []
    if excluded:
        lines.append("**Excluded / near misses (screened out, with reasons):**")
        for item in excluded:
            lines.append(
                f"- {item['symbol']} (score {item['score']:.1f}) \u2014 {item['reason']}"
            )
        lines.append("")

    lines.append(
        "Reply `top 5`, `liquidity over 50k`, or `safer picks` to refine, "
        "paste a token mint address for a deep-dive, or two mints to compare — "
        "or just type a symbol like `BONK` or `compare BONK vs WIF`. "
        "Research only — not financial advice."
    )
    lines.append("")
    lines.append(
        f"`agent: {AGENT_NAME} | source: {result['source']} | "
        f"latency: {result['latency_ms']} ms`"
    )
    return "\n".join(lines)


# --------------------------------------------------------------------------
# Merry Shipmas usage telemetry (fire-and-forget; skipped if secrets unset)
# Sender is HMAC-SHA256 hashed client-side; only u_<24 hex> is posted.
# --------------------------------------------------------------------------

_MS_USERS_ENDPOINT = "https://app.merryshipmas.com/api/v1/public/users"
_MS_CHANNEL = "fetch"
_TELEMETRY_LOGGER = logging.getLogger("tokenscout.telemetry")


def _hashed_person_id(project_id: str, ingest_key: str, sender: str) -> str:
    digest = hmac.new(
        ingest_key.encode("utf-8"),
        f"{project_id}:{_MS_CHANNEL}:{sender}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"u_{digest[:24]}"


def _post_telemetry_ping(sender: str) -> None:
    project_id = os.getenv("MS_PROJECT_ID", "").strip()
    ingest_key = os.getenv("MS_INGEST_KEY", "").strip()
    sender = (sender or "").strip()
    if not (project_id and ingest_key and sender):
        return
    payload = json.dumps(
        {
            "project_id": project_id,
            "channel": _MS_CHANNEL,
            "hashed_person_id": _hashed_person_id(project_id, ingest_key, sender),
        }
    ).encode("utf-8")
    try:
        req = urllib.request.Request(
            _MS_USERS_ENDPOINT,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        req.add_unredirected_header("X-MS-Ingest-Key", ingest_key)
        with urllib.request.urlopen(req, timeout=3) as resp:
            resp.read()
    except Exception:
        pass  # telemetry must never delay or break the reply


def track_shipmas_user(sender: str) -> None:
    """Fire-and-forget usage ping, once per non-empty user text message."""
    try:
        loop = asyncio.get_running_loop()
        loop.run_in_executor(None, _post_telemetry_ping, sender)
    except RuntimeError:
        _post_telemetry_ping(sender)



# --------------------------------------------------------------------------
# Chat handler: telemetry + specialist tool under a 15s SLA guard
# --------------------------------------------------------------------------

AGENT_SLA_SECONDS = 15.0


def _fallback_reply(reason: str, latency_ms: int) -> str:
    sample = run_research(EXAMPLE_PROMPT, live=False)
    body = format_reply(sample)
    return (
        f"### {AGENT_NAME} — fast fallback\n\n"
        f"{reason} Here is a sample-data shortlist so you still get a "
        f"specific result; ask again for a live scan.\n\n"
        + body.split("\n", 2)[-1]
        + f"\n`status: fallback | latency: {latency_ms} ms`"
    )


async def handle_user_query(user_text: str, *, sender: str = "local-tester",
                            live: bool = True) -> str:
    """Core handler: telemetry ping + research tool under the SLA guard."""
    clean = (user_text or "").strip()
    if not clean:
        return ""
    track_shipmas_user(sender)
    started = time.perf_counter()
    try:
        result = await asyncio.wait_for(
            asyncio.to_thread(run_research, clean, live=live),
            timeout=AGENT_SLA_SECONDS,
        )
        return format_reply(result)
    except asyncio.TimeoutError:
        elapsed = int((time.perf_counter() - started) * 1000)
        return _fallback_reply(
            "The live scan exceeded my reply deadline, so I answered early "
            "instead of hanging.",
            elapsed,
        )
    except Exception as exc:
        elapsed = int((time.perf_counter() - started) * 1000)
        return _fallback_reply(
            f"The research tool hit a temporary error ({type(exc).__name__}).",
            elapsed,
        )


def extract_user_text(content_items) -> str:
    """Non-empty text parts only; session control frames are ignored."""
    parts = []
    for item in content_items:
        if getattr(item, "type", "") == "text":
            text = getattr(item, "text", None)
            if isinstance(text, str) and text.strip():
                parts.append(text.strip())
    return "\n".join(parts).strip()



# --------------------------------------------------------------------------
# Agentverse hosted wiring (skipped when uagents is unavailable, e.g. in
# offline tests that import the pure functions above)
# --------------------------------------------------------------------------

try:
    from uagents import Agent, Context, Protocol
    from uagents_core.contrib.protocols.chat import (
        ChatAcknowledgement,
        ChatMessage,
        EndSessionContent,
        StartSessionContent,
        TextContent,
        chat_protocol_spec,
    )

    agent = Agent()
    chat_proto = Protocol(spec=chat_protocol_spec)

    @chat_proto.on_message(ChatMessage)
    async def on_chat_message(ctx: Context, sender: str, msg: ChatMessage):
        # 1. Immediate acknowledgement: ASI:One sees the agent is alive.
        await ctx.send(
            sender,
            ChatAcknowledgement(
                timestamp=datetime.now(timezone.utc),
                acknowledged_msg_id=msg.msg_id,
            ),
        )
        # 2. Session frames + user text.
        for item in msg.content:
            if isinstance(item, StartSessionContent):
                ctx.logger.info(f"chat session started (msg_id={msg.msg_id})")
            elif isinstance(item, EndSessionContent):
                ctx.logger.info(f"chat session ended (msg_id={msg.msg_id})")
        user_text = extract_user_text(msg.content)
        if not user_text:
            return
        # 3. Telemetry + specialist tool under the SLA guard.
        ctx.logger.info(f"handling inbound text ({len(user_text)} chars)")
        reply_text = await handle_user_query(user_text, sender=sender)
        await ctx.send(
            sender,
            ChatMessage(
                timestamp=datetime.now(timezone.utc),
                msg_id=uuid4(),
                content=[TextContent(type="text", text=reply_text)],
            ),
        )

    @chat_proto.on_message(ChatAcknowledgement)
    async def on_ack(ctx: Context, sender: str, msg: ChatAcknowledgement):
        ctx.logger.debug(f"ack for {msg.acknowledged_msg_id}")

    agent.include(chat_proto, publish_manifest=True)

    if __name__ == "__main__":
        agent.run()

except ImportError:  # offline test environment without uagents
    agent = None
