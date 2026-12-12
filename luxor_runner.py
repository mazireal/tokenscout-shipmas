"""
Luxor Agent Cloud Power-Up: TokenScout's token-research runner.

Idea: the agent spins up an isolated Luxor Linux sandbox, runs the
token-scoring job (sandbox_job.py + scout.py) inside the VM on pool data,
and returns the ranked report. The VM is always torn down — on success,
on failure, and on timeout — so it never burns credits idle.

Two modes, always labeled honestly in the result:

- "luxor-live": real sandbox execution via the official @luxorai/sandbox
  SDK (luxor_sandbox.mjs, following https://luxor.ai/docs/sandbox/quickstart).
  Requires LUXOR_API_KEY in the SERVER environment (starts with lx_ or
  tk_). The key is read here, server-side only, and is never sent to a
  browser, printed, or committed.
- "mock": deterministic offline stand-in used when no key/SDK is present.
  It runs the same fixed job in an isolated local subprocess with fixed
  safe sample inputs and a hard timeout. Mock output is labeled MOCK /
  simulated everywhere; it is never presented as a cloud VM.

User input is data only (a short request string parsed for top-N /
liquidity / safer). No user code ever runs on the host or in the sandbox.

CLI demo (mock unless a real key is configured):
    python3 luxor_runner.py "Research Solana tokens now: top 3"
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from typing import Any, Optional

import scout

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_TIMEOUT_SECONDS = 60.0  # VM boot + job; mock finishes in <1s
MOCK_TIMEOUT_SECONDS = 10.0


def _luxor_key() -> str:
    key = os.getenv("LUXOR_API_KEY", "").strip()
    # Per Luxor docs, only lx_/tk_ keys are honored; anything else is ignored.
    return key if key.startswith(("lx_", "tk_")) else ""


def luxor_live_available() -> bool:
    """True only when a real key, Node, and the SDK script are all present."""
    return bool(
        _luxor_key()
        and shutil.which("node")
        and os.path.exists(os.path.join(HERE, "luxor_sandbox.mjs"))
        and os.path.isdir(os.path.join(HERE, "node_modules", "@luxorai", "sandbox"))
    )


def _run_mock(request_text: str, timeout: float) -> dict[str, Any]:
    """Deterministic offline mock: fixed job, fixed safe sample inputs."""
    payload = json.dumps({"request": request_text[:500]})
    started = time.perf_counter()
    try:
        proc = subprocess.run(
            [sys.executable, os.path.join(HERE, "sandbox_job.py")],
            input=payload,
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=HERE,
        )
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "mode": "mock",
            "simulated": True,
            "error": f"mock sandbox job timed out after {timeout:.0f}s and was killed",
            "cleanup": "subprocess killed on timeout",
            "latency_ms": int((time.perf_counter() - started) * 1000),
        }
    latency_ms = int((time.perf_counter() - started) * 1000)
    try:
        report = json.loads(proc.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {
            "ok": False,
            "mode": "mock",
            "simulated": True,
            "error": f"mock job produced no JSON report (exit {proc.returncode})",
            "stderr": proc.stderr.strip()[-500:],
            "cleanup": "subprocess exited",
            "latency_ms": latency_ms,
        }
    return {
        "ok": bool(report.get("ok")),
        "mode": "mock",
        "simulated": True,
        "label": "MOCK sandbox run (offline, sample data) — not a Luxor VM",
        "report": report,
        "cleanup": "subprocess exited; nothing left running",
        "latency_ms": latency_ms,
    }


def _run_live(request_text: str, timeout: float) -> dict[str, Any]:
    """
    Real Luxor execution. The Node SDK script creates the sandbox, uploads
    scout.py + sandbox_job.py, runs the job, prints one JSON line, and
    closes the session in a finally block. The API key travels only via
    this process's environment to the child — never argv, never output.
    """
    env = dict(os.environ)
    env["LUXOR_API_KEY"] = _luxor_key()
    payload = json.dumps({"request": request_text[:500]})
    started = time.perf_counter()
    try:
        proc = subprocess.run(
            ["node", os.path.join(HERE, "luxor_sandbox.mjs")],
            input=payload,
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=HERE,
            env=env,
        )
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "mode": "luxor-live",
            "simulated": False,
            "error": f"Luxor sandbox run timed out after {timeout:.0f}s; "
                     "the SDK script closes the session on exit",
            "cleanup": "session close attempted by SDK script finally-block",
            "latency_ms": int((time.perf_counter() - started) * 1000),
        }
    latency_ms = int((time.perf_counter() - started) * 1000)
    try:
        result = json.loads(proc.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {
            "ok": False,
            "mode": "luxor-live",
            "simulated": False,
            "error": f"Luxor runner produced no JSON report (exit {proc.returncode})",
            "stderr": proc.stderr.strip()[-500:],
            "cleanup": "session close attempted by SDK script finally-block",
            "latency_ms": latency_ms,
        }
    result.update(
        {
            "mode": "luxor-live",
            "simulated": False,
            "label": "Real Luxor sandbox VM execution",
            "latency_ms": latency_ms,
        }
    )
    return result


def run_token_research_in_sandbox(
    request_text: str,
    *,
    timeout: Optional[float] = None,
    force_mock: bool = False,
) -> dict[str, Any]:
    """
    Run the token-research job in a sandbox (real Luxor VM when configured,
    labeled mock otherwise). Always returns a structured result; the
    sandbox/subprocess is cleaned up on every path.
    """
    request = (request_text or scout.EXAMPLE_PROMPT).strip()[:500]
    if not force_mock and luxor_live_available():
        return _run_live(request, timeout or DEFAULT_TIMEOUT_SECONDS)
    return _run_mock(request, timeout or MOCK_TIMEOUT_SECONDS)


def format_sandbox_result(result: dict[str, Any]) -> str:
    lines = [f"### {scout.AGENT_NAME} sandbox runner — {result.get('label', result['mode'])}", ""]
    if not result.get("ok"):
        lines.append(f"Run failed: {result.get('error', 'unknown error')}")
        lines.append(f"Cleanup: {result.get('cleanup', 'n/a')}")
        return "\n".join(lines)
    report = result["report"]
    guest = report.get("guest") or {}
    if guest:
        lines.append(
            f"Guest: {guest.get('system')} {guest.get('release')} "
            f"({guest.get('machine')}), Python {guest.get('python')}"
        )
        lines.append("")
    lines.append(scout.format_reply(report))
    lines.append("")
    lines.append(f"`mode: {result['mode']} | cleanup: {result.get('cleanup', 'n/a')} | "
                 f"latency: {result.get('latency_ms', 0)} ms`")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="TokenScout Luxor sandbox runner")
    parser.add_argument("request", nargs="?", default=scout.EXAMPLE_PROMPT)
    parser.add_argument("--mock", action="store_true", help="Force the offline mock")
    args = parser.parse_args()
    result = run_token_research_in_sandbox(args.request, force_mock=args.mock)
    print(format_sandbox_result(result))


if __name__ == "__main__":
    main()
