"""
TokenScout — ASI:One specialist agent (Fetch.ai uAgents adapter).

Hire TokenScout in ASI:One to research Solana tokens: it scans live pools
(DexScreener public API), scores them on liquidity / volume / momentum /
activity / maturity, and returns a ranked shortlist with plain-language
reasons, risk flags, and an alternate pick. If live data is unavailable it
answers from bundled sample data and labels the result simulated.

Playbook compliance built in:
- Immediate ChatAcknowledgement on every inbound ChatMessage.
- Hard reply guard: asyncio.wait_for at AGENT_SLA_SECONDS (default 15s),
  with a structured fallback reply instead of a silent hang.
- The specialist tool itself has a 6s live-fetch timeout and a
  deterministic sample-data fallback, so a normal reply lands in <20s.
- Agent name printed in every reply; telemetry ping per served request
  (fetch_users_ping.track_shipmas_user, no-op until MS_* env is set).
- AGENT_SEED comes from the environment only. No seed is invented or
  committed; a placeholder seed refuses to start outside local tests.

Local use (no uAgents install needed):
    python3 agent.py --local-test "Research Solana tokens now: top 3"
    python3 agent.py --local-test "..." --offline   # sample data only

Live use (after Agentverse registration, see README):
    python3 agent.py
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import time
from datetime import datetime, timezone
from typing import Awaitable, Callable, Optional, Sequence
from uuid import uuid4

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # python-dotenv is optional for local tests
    pass

import scout
from fetch_users_ping import track_shipmas_user

logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(name)s: %(message)s")
LOGGER = logging.getLogger("tokenscout.agent")

_PLACEHOLDER_SEEDS = {
    "",
    "replace-with-a-unique-random-seed-phrase",
    "replace-with-a-random-seed-phrase",
    "shipmas-dev-seed-change-me",
}


def _float_env(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
        return value if value > 0 else default
    except ValueError:
        return default


def _int_env(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
        return value if value > 0 else default
    except ValueError:
        return default


_PROXY_ENV_VARS = (
    "http_proxy",
    "https_proxy",
    "all_proxy",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
)


def trust_env_proxies() -> bool:
    """Make aiohttp sessions honor proxy env vars.

    uagents creates aiohttp.ClientSession() without trust_env=True, so on
    hosts whose egress requires a proxy (http_proxy/https_proxy set) its
    mailbox and manifest calls bypass the proxy and fail TLS. When proxy
    env is present, wrap ClientSession so trust_env defaults to True.
    No-op otherwise, so normal deployments behave identically.
    Returns True if the patch is in place.
    """
    if not any(os.getenv(name) for name in _PROXY_ENV_VARS):
        return False
    # httpx (used by uagents_core) cannot parse bracketed IPv6 entries in
    # NO_PROXY and raises InvalidURL; drop those entries for this process.
    for name in ("NO_PROXY", "no_proxy"):
        raw = os.getenv(name)
        if raw and "[" in raw:
            kept = [p for p in raw.split(",") if "[" not in p]
            os.environ[name] = ",".join(kept)
    try:
        import aiohttp
    except ImportError:
        return False
    if getattr(aiohttp.ClientSession, "_tokenscout_trust_env", False):
        return True
    original = aiohttp.ClientSession

    class _TrustEnvSession(original):  # type: ignore[valid-type,misc]
        def __init__(self, *args, **kwargs):
            kwargs.setdefault("trust_env", True)
            super().__init__(*args, **kwargs)

    _TrustEnvSession._tokenscout_trust_env = True  # type: ignore[attr-defined]
    aiohttp.ClientSession = _TrustEnvSession  # type: ignore[misc]
    LOGGER.info("proxy env detected: aiohttp sessions will trust env proxies")
    return True


def is_placeholder_seed(seed: str) -> bool:
    cleaned = (seed or "").strip()
    return cleaned in _PLACEHOLDER_SEEDS or cleaned.startswith("replace-with-")


def extract_user_text(content_items: Sequence[object]) -> str:
    """Non-empty text parts only; session control frames are ignored."""
    parts: list[str] = []
    for item in content_items:
        if getattr(item, "type", "") == "text":
            text = getattr(item, "text", None)
            if isinstance(text, str) and text.strip():
                parts.append(text.strip())
    return "\n".join(parts).strip()


async def run_specialist_task(user_text: str, *, live: bool = True) -> dict:
    """The real tool call: live DexScreener scan + deterministic scoring."""
    return await asyncio.to_thread(scout.run_research, user_text, live=live)


def _fallback_reply(reason: str, latency_ms: int) -> str:
    """Structured fallback that still gives the user a specific result."""
    sample = scout.run_research(scout.EXAMPLE_PROMPT, live=False)
    body = scout.format_reply(sample)
    return (
        f"### {scout.AGENT_NAME} — fast fallback\n\n"
        f"{reason} Here is a sample-data shortlist so you still get a "
        f"specific result; ask again for a live scan.\n\n"
        + body.split("\n", 2)[-1]
        + f"\n`status: fallback | latency: {latency_ms} ms`"
    )


async def handle_user_query(
    user_text: str,
    *,
    sender: str = "local-tester",
    sla_seconds: Optional[float] = None,
    live: bool = True,
    worker: Optional[Callable[[str], Awaitable[dict]]] = None,
    track_usage: bool = True,
) -> str:
    """Core handler: telemetry ping + specialist tool under the SLA guard."""
    clean = (user_text or "").strip()
    if not clean:
        return ""
    if track_usage:
        track_shipmas_user(sender)

    deadline = _float_env("AGENT_SLA_SECONDS", 15.0) if sla_seconds is None else sla_seconds
    started = time.perf_counter()
    try:
        if worker is not None:
            result = await asyncio.wait_for(worker(clean), timeout=deadline)
        else:
            result = await asyncio.wait_for(
                run_specialist_task(clean, live=live), timeout=deadline
            )
        return scout.format_reply(result)
    except asyncio.TimeoutError:
        elapsed = int((time.perf_counter() - started) * 1000)
        LOGGER.warning("SLA timeout after %d ms (deadline=%.1fs)", elapsed, deadline)
        return _fallback_reply(
            "The live scan exceeded my reply deadline, so I answered early "
            "instead of hanging.",
            elapsed,
        )
    except Exception as exc:
        elapsed = int((time.perf_counter() - started) * 1000)
        LOGGER.error("specialist task failed after %d ms: %s", elapsed, type(exc).__name__)
        return _fallback_reply(
            f"The research tool hit a temporary error ({type(exc).__name__}).",
            elapsed,
        )


def create_uagent():
    """Construct the uAgents Agent + Chat Protocol (mailbox, manifest on)."""
    trust_env_proxies()
    from uagents import Agent, Context, Protocol
    from uagents_core.contrib.protocols.chat import (
        ChatAcknowledgement,
        ChatMessage,
        EndSessionContent,
        StartSessionContent,
        TextContent,
        chat_protocol_spec,
    )

    seed = os.getenv("AGENT_SEED", "").strip()
    if is_placeholder_seed(seed) and os.getenv("ALLOW_DEV_SEED", "").lower() != "true":
        raise ValueError(
            "Set a unique AGENT_SEED in .env so your agent does not collide "
            "on Agentverse. Generate one with: "
            'python3 -c "import secrets; print(secrets.token_hex(24))"'
        )

    agent = Agent(
        name=os.getenv("AGENT_NAME", "tokenscout"),
        seed=seed or "shipmas-dev-seed-change-me",
        port=_int_env("AGENT_PORT", 8001),
        mailbox=os.getenv("AGENT_MAILBOX", "true").lower() == "true",
    )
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
                ctx.logger.info("chat session started (msg_id=%s)", msg.msg_id)
            elif isinstance(item, EndSessionContent):
                ctx.logger.info("chat session ended (msg_id=%s)", msg.msg_id)
        user_text = extract_user_text(msg.content)
        if not user_text:
            return
        # 3. Telemetry + specialist tool under the SLA guard.
        track_shipmas_user(sender)
        ctx.logger.info("handling inbound text (%d chars)", len(user_text))
        reply_text = await handle_user_query(user_text, sender=sender, track_usage=False)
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
        ctx.logger.debug("ack for %s", msg.acknowledged_msg_id)

    agent.include(chat_proto, publish_manifest=True)
    return agent


def main() -> None:
    parser = argparse.ArgumentParser(description="TokenScout Fetch.ai agent")
    parser.add_argument(
        "--local-test",
        type=str,
        default=None,
        help="Run one query locally and print the structured reply (no uAgents).",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="With --local-test: use bundled sample data only (simulated).",
    )
    args = parser.parse_args()

    if args.local_test is not None:
        output = asyncio.run(
            handle_user_query(args.local_test, live=not args.offline, track_usage=False)
        )
        print(output)
        return

    agent = create_uagent()
    print(f"Starting {scout.AGENT_NAME} agent: {agent.name}")
    print(f"Agentverse address: {agent.address}")
    print(f"Agentverse profile: https://agentverse.ai/agents/details/{agent.address}/profile")
    agent.run()


if __name__ == "__main__":
    main()
