# TokenScout — Solana Token Research Agent

**Merry Shipmas main challenge:** Fetch.ai · *Get your agent hired* (USD 1,500)
**Power-Up:** Luxor Agent Cloud · *Give your agent a computer* (USD 400)

Hire TokenScout in ASI:One to research Solana tokens. It scans live pools
(DexScreener public API, no key), scores them on liquidity, volume,
momentum, activity, and pool maturity, and returns a ranked shortlist with
plain-language reasons, explicit risk flags, and an alternate pick — in one
turn, under 20 seconds. If live data is unavailable it answers from bundled
sample data and labels the result **simulated**. Research only, not
financial advice.

**One-line example prompt (for judges):**

> Research Solana tokens now: give me your top 3 ranked picks with reasons and risk flags.

Refinements it understands: `top 5`, `liquidity over 50k`, `safer picks`.

## v9 — judge fixes (2026-12-29)

Merry Shipmas judges praised the structure (name lookup, side-by-side
compare with mints/scores/source links, same-symbol disambiguation,
excluded candidates with reasons) and caught three trust failures.
v9 fixes them, in their order:

1. **Trap flags first.** Copycat names/symbols impersonating established
   tokens (canonical-mint registry; the judges' fake 8-day-old
   "SOLANA"), headline liquidity that is mostly the token itself
   ($1.18B headline vs ~$7.1k USDC quote reserve — scoring, floors and
   display now use *effective* liquidity = min(headline, 2 × quote
   reserve)), almost-no-trading pools (<25 trades/24h), and young pools
   (<14d) are flagged. A trap-flagged pool never ranks as a pick or
   alternate; it appears in Excluded with the trap reason, and its
   deep-dive verdict is `avoid`.
2. **Exact-match or not-found.** A made-up symbol returns a clear
   not-found, never unrelated candidates. The alternate must clear the
   same eligibility floor as the picks — no $21k suggestion under a
   $50k floor; if nothing clears it, the reply says so.
3. **Short verdicts.** Every reply leads with a one-line verdict and an
   explicit `Data as of … UTC` timestamp; receipts (table, breakdown,
   flags, links) follow.

Not yet covered (DexScreener does not expose them): mint/freeze
authority and holder concentration. Next step is a Solana RPC check
for mint authority plus a holder-concentration source, and the
judges' suggestion to have 5 traders audit picks for a week.

## v10 — contract-security hard flags (2026-12-30)

The v9 gap is closed without a paid key. GeckoTerminal's free
token-info endpoint was checked live and exposes no security fields,
and CoinGecko's onchain pools megafilter (honeypot/tax filters)
requires an API key, so v10 reads two free keyless sources instead:
**GoPlus** Solana token security (mint/freeze authority,
non-transferable, transfer fee, top-10 holder share, creator share,
holder count) and **RugCheck** report summary (locked/burned LP
percentage, named risks). Anything no source supplies is listed as
unavailable in the reply — never guessed, never assumed safe.

Hard flags are trap flags (never a pick or alternate, verdict
`avoid`, excluded with the reason): non-transferable (honeypot)
tokens; mint or freeze authority still active on a young (<30d) or
thin (<100 trades/24h) pool; top-10 holders controlling ≥50% of
supply; creator holding ≥20%; transfer tax ≥10%; RugCheck danger
naming a rugged creator, honeypot, or scam. The same authority on an
established, actively traded pool is a risk flag instead —
stablecoin issuers legitimately keep mint authority. Softer signals
(top-10 ≥30%, creator ≥10%, any transfer tax, <50% LP locked on a
young pool, mutable metadata on a young pool) are risk flags with
their trigger values. Every deep-dive, compare, and scan pick now
carries a one-line security receipt with its sources.

Live check 2026-12-30: BONK — mint/freeze renounced, top-10 holders
40.5%, LP locked/burned 37.6%, 1,012,279 holders, verdict `watch`;
a boosted pump.fun token whose creator has a history of rugged
tokens — verdict `avoid` with that danger as the deciding reason.
93 offline tests pass (81 from v9 + 12 new security tests).

## Assumptions

- Small local stack: Python 3.10+ stdlib for the tool, demo, and tests;
  `uagents` only for the live ASI:One adapter; Node + `@luxorai/sandbox`
  only for real Luxor execution. No LLM call — the specialist tool is
  deterministic, so replies are fast and reproducible.
- Live data source is DexScreener's public search API (no key, no account).
  Hard 6s fetch timeout; any failure falls back to labeled sample data.
- All secrets come from server environment variables. Nothing real is
  committed; `.env.example` contains blanks only.

## Run it locally (no accounts, no keys)

```bash
# Browser demo (simulated sample data, editable example, no login)
python3 serve_demo.py            # http://127.0.0.1:8765

# Offline tests (success, changed input, failure, handler, telemetry, mock)
python3 -m unittest discover -s tests -v

# The agent handler, one query, sample data only
python3 agent.py --local-test "Research Solana tokens now: top 3" --offline

# Same, with the live DexScreener tool call (falls back to labeled sample)
python3 agent.py --local-test "Research Solana tokens now: top 3"

# Luxor sandbox runner (labeled offline mock unless a real key is set)
python3 luxor_runner.py "Research Solana tokens now: top 3"

# Registration card (read-only; prints address/handle readiness)
python3 register_stub.py
```

## How it works

| File | Role |
| --- | --- |
| `scout.py` | The specialist tool: DexScreener live fetch (6s timeout), transparent 100-point scoring, risk flags, ranked picks + alternate, labeled sample fallback. |
| `agent.py` | Fetch.ai uAgents adapter: immediate `ChatAcknowledgement`, 15s `asyncio.wait_for` SLA guard (`AGENT_SLA_SECONDS`), structured reply with agent name, telemetry ping per request, mailbox + `publish_manifest=True`. |
| `fetch_users_ping.py` | Merry Shipmas telemetry: HMAC-SHA256 hashed sender (`u_<24 hex>`, channel `fetch`), fire-and-forget, no-op until `MS_PROJECT_ID`/`MS_INGEST_KEY` are set. Raw Fetch addresses never leave the machine. |
| `sandbox_job.py` | The fixed job that runs inside the Luxor VM: validated JSON in, ranked report JSON out. Never executes user code. |
| `luxor_runner.py` | Server-side Luxor adapter + deterministic labeled mock. Timeout enforced; sandbox/subprocess cleaned up on success, failure, and timeout. |
| `luxor_sandbox.mjs` | Real Luxor execution via `@luxorai/sandbox` (`createAndWait` → `session.exec("bash", …)` → session closed in `finally`). |
| `demo/index.html` + `serve_demo.py` | Browser demo: editable prompt + sample pools, visible ranked result, simulated/mock labels, no login. |
| `tests/` | Offline `unittest` suites for scoring, fallback, handler SLA, telemetry hashing, and the mock sandbox. |

Scoring (100 pts, breakdown shown in every reply): liquidity 25 (log,
full at $100k reserve) · volume 25 (log, full at $1M/24h) · momentum 20
(24h change clamped to [-50%, +100%]) · activity 15 (24h transactions,
log, full at 5,000) · maturity 15 (pool age).

## Agentverse registration (Day 1 — indexing takes 8–24h)

Do this on Sat 12 / Sun 13 Dec; do not wait until Friday. Keep the exact
same `AGENT_SEED` all week or the address changes and indexing restarts.

1. `cp .env.example .env`, generate a seed, put it in `.env` as `AGENT_SEED`
   (never commit or share it):
   `python3 -c "import secrets; print(secrets.token_hex(24))"`
2. `pip install -r requirements.txt`
3. `python3 register_stub.py` — confirm the `agent1q...` address prints.
4. `python3 agent.py` — open the Agent Inspector URL it prints.
5. In Agentverse: **Connect → Mailbox**; claim your handle; fill the
   profile README/description (use the example prompt above) so ASI:One
   indexes the agent.
6. Verify the direct link answers in <15s, then paste the profile URL +
   direct link into https://app.merryshipmas.com/ms/build.
7. In the Shipmas app, **Connect your app** → copy `MS_PROJECT_ID` +
   `MS_INGEST_KEY` into `.env` (telemetry starts counting real users).

Fill in after registration (leave blank until then):

- Agent address: `agent1qgyyydg27kckjmzc02kalm3zmzal7p7v9neftxsg6ezs7sy0hefuwjtu3r6`
- Agentverse profile URL: https://agentverse.ai/agents/details/agent1qgyyydg27kckjmzc02kalm3zmzal7p7v9neftxsg6ezs7sy0hefuwjtu3r6/profile
- ASI:One handle: @______________________
- Direct ASI:One link: https://asi1.ai/ai/<handle> → ______________________

Always submit the **direct** handle link, never generic `asi1.ai`
(about 1 in 10 peer tests misroute to the general assistant otherwise).

## Telemetry (`fetch_users_ping.py`)

Already wired: `agent.py` calls `track_shipmas_user(sender)` once per
non-empty user text message. To connect it, set in `.env`:

```
MS_PROJECT_ID=<from Shipmas app, Connect your app>
MS_INGEST_KEY=<from Shipmas app, Connect your app>
```

The sender address is HMAC-SHA256 hashed client-side with the ingest key;
only `project_id`, `channel: "fetch"`, and `hashed_person_id: u_<24 hex>`
are posted to `https://app.merryshipmas.com/api/v1/public/users`. Blank
values = no-op. Set `MS_TELEMETRY_DEBUG=1` to log ping status locally.
Wire format verified against the official snippet from the app ("Connect
your app" → Copy snippet); a test pins digest, payload, endpoint, and
`X-MS-Ingest-Key` header to it.

## Luxor Power-Up: demonstrating REAL execution

The mock in this repo is for offline development only and is labeled MOCK
everywhere; a mock or screenshot alone does **not** win the Luxor award.
To prove real isolated-VM execution to judges:

1. Create a Luxor workspace and API key (server-side secret; starts with
   `lx_` or `tk_`). Note: Luxor signup for the $100 credits may ask for a
   card — see "What remains unverified" below.
2. `npm install` (installs `@luxorai/sandbox`), set `LUXOR_API_KEY` in the
   **server** environment only — never in browser code or a public repo.
3. Run `python3 luxor_runner.py "Research Solana tokens now: top 3"`.
   With a valid key it creates a disposable Linux VM, uploads
   `scout.py` + `sandbox_job.py`, runs the job inside the VM, returns the
   ranked report with the guest kernel/Python info, and closes the session
   in a `finally` block (also on failure/timeout).
4. Publish the proof: a live URL where a judge can trigger the sandbox
   action with no login, **or** a public GitHub repo showing the real
   `createAndWait`/`session.exec` call (`luxor_sandbox.mjs`) plus a captured
   run log with guest `uname`/Python output. Keep the key out of both.

## 30-second judge walkthroughs

**Fetch.ai main challenge**

- 0–5s: Open the direct handle link `https://asi1.ai/ai/<handle>` — the
  TokenScout specialist opens directly, never general chat.
- 5–10s: Send the one-line example prompt above.
- 10–25s: Immediate acknowledgement, then a structured ranked shortlist
  (scores, reasons, risk flags, alternate) in under 20s.
- 25–30s: Reply `top 5, liquidity over 50k` — the list re-ranks from a
  real tool call; decide whether you'd hire it again.

**Luxor Power-Up**

- 0–10s: Open the live URL (or public repo) — no login, no key visible.
- 10–20s: Trigger the sandbox action with the example prompt.
- 20–30s: Verify the report came from an isolated VM (guest kernel/Python
  line, session created and closed), not hardcoded terminal output.

## What remains unverified

- **Agentverse registration + handle indexing (8–24h)** — not done yet;
  no `AGENT_SEED` has been generated, no account touched. This is the
  critical Day-1 step.
- **Live mailbox round-trip in ASI:One** — the handler is tested offline
  (including SLA-timeout fallback); the real Chat Protocol path needs the
  registered agent running with mailbox connected.
- **Live DexScreener call from the deployed agent** — implemented with a
  6s timeout and labeled fallback; verify once from the running agent.
- **Merry Shipmas MCP (`ms_next_step`)** — not connected in this build
  environment; connect at https://app.merryshipmas.com/mcp and check
  `ms_next_step` again before submission.
- **Luxor workspace/API key** — none yet. Signup for the $100 credits may
  require a card, which can be a blocker from Iran. Missing Luxor proof
  only affects the Luxor award; it never blocks the main Fetch.ai submit.
- **Feedback gate (2/2/1)** — give two reviews, receive two, log one
  change before submitting. Submit before **Sat 19 Dec 23:59 PT**
  (Sun 20 Dec 11:29 Tehran).

## Your next steps

1. Generate `AGENT_SEED`, `pip install -r requirements.txt`, run
   `python3 agent.py`, connect Mailbox on Agentverse, claim the handle
   (today — indexing clock).
2. Paste profile URL + direct ASI:One link into the Shipmas app; copy
   `MS_PROJECT_ID`/`MS_INGEST_KEY` into `.env`.
3. Test `https://asi1.ai/ai/<handle>` with the example prompt; confirm
   acknowledgement + structured reply in <15s.
4. Optional Luxor: create workspace/key if the card step is passable,
   `npm install`, run the real sandbox once, publish proof (live URL or
   public repo). Skip cleanly if blocked — main challenge is unaffected.
5. Daily quests Mon 14–Thu 17 Dec keep the agent warm; do the 2/2/1
   feedback gate; check `ms_next_step`; submit before the deadline.
