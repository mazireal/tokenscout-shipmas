// TokenScout — real Luxor sandbox execution (server-side only).
//
// Follows the official quickstart: https://luxor.ai/docs/sandbox/quickstart
//   npm install @luxorai/sandbox
//   export LUXOR_API_KEY=...        (server env only; never client-side)
//   node luxor_sandbox.mjs          (reads {"request": "..."} on stdin)
//
// It creates a disposable Linux VM, uploads scout.py + sandbox_job.py,
// runs the fixed token-scoring job inside the VM, prints exactly one JSON
// line (the ranked report) on stdout, and ALWAYS closes the session —
// success, failure, or error — so the VM never burns credits idle.
// Diagnostics go to stderr. The API key is never printed.

import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { LuxorSandbox, stdoutText } from "@luxorai/sandbox";

const HERE = dirname(fileURLToPath(import.meta.url));
const EXEC_TIMEOUT_MS = 45_000;

function readStdin() {
  try {
    return readFileSync(0, "utf8");
  } catch {
    return "";
  }
}

async function main() {
  const raw = readStdin();
  let request = "Research Solana tokens now: give me your top 3 ranked picks with reasons and risk flags.";
  try {
    const payload = JSON.parse(raw || "{}");
    if (typeof payload.request === "string" && payload.request.trim()) {
      request = payload.request.trim().slice(0, 500);
    }
  } catch {
    // Keep the default request; input is data only, never code.
  }

  const scoutPy = readFileSync(join(HERE, "scout.py"));
  const jobPy = readFileSync(join(HERE, "sandbox_job.py"));
  const jobInput = Buffer.from(JSON.stringify({ request }), "utf8").toString("base64");

  const sandbox = new LuxorSandbox(); // reads LUXOR_API_KEY from env
  let session;
  try {
    session = await sandbox.createAndWait({ name: "tokenscout-research" });
    console.error("[luxor] sandbox session created");

    // Upload the fixed job files (base64) and run them inside the VM.
    const script = [
      "set -e",
      "mkdir -p /tmp/tokenscout && cd /tmp/tokenscout",
      `printf %s '${scoutPy.toString("base64")}' | base64 -d > scout.py`,
      `printf %s '${jobPy.toString("base64")}' | base64 -d > sandbox_job.py`,
      `printf %s '${jobInput}' | base64 -d | timeout 20 python3 sandbox_job.py`,
    ].join("\n");

    const result = await session.exec("bash", {
      args: ["-lc", script],
      timeoutMs: EXEC_TIMEOUT_MS,
    });
    const out = stdoutText(result).trim();
    const lastLine = out.split("\n").filter(Boolean).pop() || "";
    let report;
    try {
      report = JSON.parse(lastLine);
    } catch {
      throw new Error(`sandbox job returned no JSON (exit=${result.exitCode})`);
    }
    console.log(
      JSON.stringify({
        ok: Boolean(report.ok),
        report,
        cleanup: "session closed in finally block",
      })
    );
  } finally {
    // Explicit teardown on every path so the VM never idles on credits.
    try {
      if (session && typeof session.close === "function") {
        await session.close();
        console.error("[luxor] sandbox session closed");
      }
    } catch (err) {
      console.error(`[luxor] session close failed: ${err?.message || err}`);
    }
  }
}

main().catch((err) => {
  console.log(
    JSON.stringify({
      ok: false,
      error: `Luxor sandbox run failed: ${err?.message || err}`,
      cleanup: "session close attempted in finally block",
    })
  );
  process.exitCode = 1;
});
