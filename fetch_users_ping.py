"""
Merry Shipmas usage telemetry for the TokenScout Fetch.ai agent.

Counts unique users/messages for the Merry Shipmas dashboard without ever
sending a raw Fetch address off this machine: the sender is hashed with
HMAC-SHA256 keyed by the ingest secret, and only `u_<24 hex chars>` of the
digest is posted, on channel "fetch".

Configuration comes from the environment (copy the values from
app.merryshipmas.com/ms/build -> "Connect your app" into .env):

    MS_PROJECT_ID    your Merry Shipmas project id
    MS_INGEST_KEY    ingest secret (also the HMAC key); keep it private
    MS_USERS_ENDPOINT  optional override of the ingest URL

If either value is unset the ping is a no-op (local development). The ping
is fire-and-forget with a short timeout: telemetry must never delay or
break the agent's reply.

Wire format matches the official snippet from the Shipmas app ("Connect
your app" -> Copy snippet) exactly: digest message
"{project_id}:fetch:{sender}", payload {project_id, channel: "fetch",
hashed_person_id}, POST to the users endpoint with X-MS-Ingest-Key.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import urllib.request

DEFAULT_USERS_ENDPOINT = "https://app.merryshipmas.com/api/v1/public/users"
CHANNEL = "fetch"
_LOGGER = logging.getLogger("tokenscout.telemetry")


def hashed_person_id(project_id: str, ingest_key: str, sender: str) -> str:
    """Stable pseudonymous id for a sender: u_ + first 24 hex of HMAC-SHA256."""
    digest = hmac.new(
        ingest_key.encode("utf-8"),
        f"{project_id}:{CHANNEL}:{sender}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"u_{digest[:24]}"


def _post_ping(sender: str) -> None:
    project_id = os.getenv("MS_PROJECT_ID", "").strip()
    ingest_key = os.getenv("MS_INGEST_KEY", "").strip()
    endpoint = (os.getenv("MS_USERS_ENDPOINT") or DEFAULT_USERS_ENDPOINT).strip()
    debug = os.getenv("MS_TELEMETRY_DEBUG", "").strip().lower() in ("1", "true", "yes")
    sender = (sender or "").strip()
    if not (project_id and ingest_key and sender):
        if debug:
            _LOGGER.info("telemetry skipped: MS_PROJECT_ID/MS_INGEST_KEY not set")
        return
    payload = json.dumps(
        {
            "project_id": project_id,
            "channel": CHANNEL,
            "hashed_person_id": hashed_person_id(project_id, ingest_key, sender),
        }
    ).encode("utf-8")
    try:
        req = urllib.request.Request(
            endpoint,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        req.add_unredirected_header("X-MS-Ingest-Key", ingest_key)
        with urllib.request.urlopen(req, timeout=3) as resp:
            if debug:
                _LOGGER.info("telemetry ping HTTP %s", getattr(resp, "status", 200))
    except Exception as exc:  # never let telemetry break the reply
        if debug:
            _LOGGER.warning("telemetry ping failed: %s", type(exc).__name__)


def track_shipmas_user(sender: str) -> None:
    """Fire-and-forget usage ping. Call once per non-empty user text message."""
    try:
        loop = asyncio.get_running_loop()
        loop.run_in_executor(None, _post_ping, sender)
    except RuntimeError:
        _post_ping(sender)
