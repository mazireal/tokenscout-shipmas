"""
TokenScout registration card.

Prints the agent1q... address derived from AGENT_SEED (once set), the
Agentverse profile URL, the direct ASI:One link for the claimed handle,
and readiness checks. Read-only: registers nothing, contacts no one.

    python3 register_stub.py
"""

from __future__ import annotations

import os
from urllib.parse import quote

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

from agent import is_placeholder_seed


def get_agent_address() -> str:
    seed = os.getenv("AGENT_SEED", "").strip()
    if is_placeholder_seed(seed):
        return "(set a unique AGENT_SEED in .env first)"
    name = os.getenv("AGENT_NAME", "tokenscout")
    try:
        from uagents import Agent

        return str(Agent(name=name, seed=seed).address)
    except ImportError:
        return "(install requirements.txt to derive your live agent1q... address)"


def main() -> None:
    seed = os.getenv("AGENT_SEED", "").strip()
    handle = os.getenv("NEXT_PUBLIC_FETCH_HANDLE", "").strip().lstrip("@")
    address = get_agent_address()
    has_live_address = address.startswith("agent1")
    profile_url = (
        f"https://agentverse.ai/agents/details/{address}/profile"
        if has_live_address
        else "(derived once AGENT_SEED is set and requirements.txt is installed)"
    )
    telemetry_ready = bool(
        os.getenv("MS_PROJECT_ID", "").strip() and os.getenv("MS_INGEST_KEY", "").strip()
    )

    print("=== TokenScout registration card ===")
    print(f"Agent name:         {os.getenv('AGENT_NAME', 'tokenscout')}")
    print(f"Agentverse address: {address}")
    print(f"Public profile URL: {profile_url}")
    if handle:
        print(f"ASI:One handle:     @{handle} (claim on Agentverse first)")
        print(f"Direct ASI:One URL: https://asi1.ai/ai/{quote(handle, safe='')}")
    else:
        print("ASI:One handle:     (claim on Agentverse, then set NEXT_PUBLIC_FETCH_HANDLE)")
        print("Direct ASI:One URL: https://asi1.ai/ai/<handle>")
    print(f"Shipmas telemetry:  {'READY' if telemetry_ready else 'MISSING MS_PROJECT_ID / MS_INGEST_KEY'}")
    print("")
    if is_placeholder_seed(seed):
        print("ACTION REQUIRED: generate a unique AGENT_SEED and keep it stable all week:")
        print('  python3 -c "import secrets; print(secrets.token_hex(24))"')
        print("Put it in .env as AGENT_SEED=... and never commit or share it.")
        print("")
    print("Next steps (Day 1 — indexing takes 8-24h, do not wait):")
    print("1. pip install -r requirements.txt, set AGENT_SEED in .env.")
    print("2. Run `python3 agent.py`; open the Agent Inspector URL it prints.")
    print("3. In Agentverse: Connect -> Mailbox; fill the profile README/description")
    print("   so ASI:One indexes the agent under your handle.")
    print("4. Verify https://asi1.ai/ai/<handle> answers the example prompt in <15s.")
    print("5. Paste the Agentverse profile URL + direct ASI:One link into")
    print("   https://app.merryshipmas.com/ms/build and copy MS_PROJECT_ID +")
    print("   MS_INGEST_KEY from 'Connect your app' into .env.")


if __name__ == "__main__":
    main()
