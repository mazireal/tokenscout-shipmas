"""
The job that runs INSIDE the Luxor sandbox VM (and, in mock mode, in an
isolated local subprocess with fixed safe inputs).

Contract:
  stdin : one JSON object {"request": "top 3 ...", "pools": [...]?}
          "pools" is optional; without it the bundled sample pools are used.
  stdout: one JSON object, the ranked report (see scout.run_research),
          plus "ran_in": "sandbox-job" and the guest uname when available.

It only ever runs this fixed scoring code on validated JSON data. It never
executes arbitrary user code.
"""

from __future__ import annotations

import json
import os
import platform
import sys

import scout


def main() -> int:
    raw = sys.stdin.read()
    try:
        payload = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError as exc:
        print(json.dumps({"ok": False, "error": f"invalid JSON input: {exc}"}))
        return 2
    if not isinstance(payload, dict):
        print(json.dumps({"ok": False, "error": "input must be a JSON object"}))
        return 2

    request = str(payload.get("request") or scout.EXAMPLE_PROMPT)[:500]
    pools = payload.get("pools")
    if pools is not None and not isinstance(pools, list):
        print(json.dumps({"ok": False, "error": "pools must be a list"}))
        return 2

    if pools:
        params = scout.parse_request(request)
        ranked = scout.rank_pools(
            pools,
            top_n=params["top_n"],
            min_liquidity=params["min_liquidity"],
            safer=params["safer"],
        )
        report = {
            "agent": scout.AGENT_NAME,
            "request": request,
            "params": params,
            "source": "sandbox-input",
            "simulated": True,
            "picks": ranked["picks"],
            "alternate": ranked["alternate"],
            "excluded": ranked["excluded"],
            "considered": ranked["considered"],
            "data_as_of": scout._data_as_of(),
        }
    else:
        # Sample-data run: deterministic, labeled simulated by scout itself.
        report = scout.run_research(request, live=False)

    report["ok"] = True
    report["ran_in"] = "sandbox-job"
    report["guest"] = {
        "system": platform.system(),
        "release": platform.release(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "cwd": os.getcwd(),
    }
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
