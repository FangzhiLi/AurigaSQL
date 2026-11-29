#!/usr/bin/env node
/**
 * End-to-end check of the "add a model" path a user takes in the UI:
 *
 *   Settings -> Models -> Add a model -> pick provider + model -> paste key -> Connect
 *   -> profile listed -> reopen it, leave the key blank, Save (saved-key path)
 *   -> back on Home, pick a sample question, Send -> the agent run reaches done / waiting_user.
 *
 * It never touches your running dev stack or saved profiles:
 *   - starts its own backend from this checkout on --backend-port (default 6013) with
 *     AURIGASQL_USER_DATA_DIR in a temp dir, deleted on exit (the profiles file holds keys);
 *   - builds the frontend with VITE_BFF_BASE_URL pointing at that backend;
 *   - serves the build to Chromium as http://localhost:5173 by request interception, so the
 *     backend's CORS / WebSocket origin allow-list accepts it. Nothing reaches the real :5173.
 *
 * Keys come from the same environment variables as tools/validate_llm_models.py
 * (OPENAI_API_KEY, ANTHROPIC_API_KEY, GEMINI_API_KEY, ZAI_API_KEY, MINIMAX_API_KEY, XAI_API_KEY,
 * MOONSHOT_API_KEY). One model is tested per provider that has a key: the model the UI
 * preselects for that provider, unless --models overrides it.
 *
 * Needs playwright-core and a Chromium (not repo dependencies):
 *   npm i --prefix <dir> playwright-core@1
 *   PLAYWRIGHT_BROWSERS_PATH=<dir>/browsers npx --prefix <dir> playwright-core install chromium
 * Run:
 *   NODE_PATH=<dir>/node_modules PLAYWRIGHT_BROWSERS_PATH=<dir>/browsers \
 *     node tools/e2e/llm_config_e2e.mjs [--providers openai,anthropic] \
 *       [--models openai=openai/gpt-5.4,anthropic=claude-sonnet-4-6] [--no-chat] [--headed]
 */

import { spawn, spawnSync } from "node:child_process";
import { createRequire } from "node:module";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");

const PROVIDERS = {
  openai: { label: "OpenAI", env: ["OPENAI_API_KEY"] },
  anthropic: { label: "Anthropic", env: ["ANTHROPIC_API_KEY"] },
  gemini: { label: "Gemini", env: ["GEMINI_API_KEY", "GOOGLE_API_KEY"] },
  kimi: { label: "Kimi", env: ["MOONSHOT_API_KEY", "KIMI_API_KEY"] },
  minimax: { label: "MiniMax", env: ["MINIMAX_API_KEY"] },
  xai: { label: "xAI", env: ["XAI_API_KEY"] },
  zai: { label: "Z.ai", env: ["ZAI_API_KEY"] },
};
const UI_ORIGIN = "http://localhost:5173";

// ------------------------------------------------------------------ args

function parseArgs(argv) {
  const args = {
    providers: null,
    models: {},
    chat: true,
    headed: false,
    backendPort: 6013,
    python: path.join(REPO, "backend/.venv-runtime/bin/python"),
    out: path.join(tmpdir(), `llm-config-e2e-${Date.now()}`),
    chatTimeoutSec: 300,
    backendEnv: {},
  };
  for (let i = 0; i < argv.length; i++) {
    const flag = argv[i];
    const next = () => argv[++i];
    if (flag === "--providers") args.providers = next().split(",").map((s) => s.trim()).filter(Boolean);
    else if (flag === "--models")
      for (const pair of next().split(",")) {
        const [provider, model] = pair.split("=");
        args.models[provider.trim()] = model.trim();
      }
    else if (flag === "--no-chat") args.chat = false;
    else if (flag === "--headed") args.headed = true;
    else if (flag === "--backend-port") args.backendPort = Number(next());
    else if (flag === "--python") args.python = next();
    else if (flag === "--out") args.out = path.resolve(next());
    else if (flag === "--chat-timeout") args.chatTimeoutSec = Number(next());
    else if (flag === "--backend-env") {
      // Extra env for the isolated backend, e.g. a proxy, or OPENAI_BASE_URL to aim at a mock.
      const [name, ...rest] = next().split("=");
      args.backendEnv[name] = rest.join("=");
    }
    else throw new Error(`unknown flag ${flag}`);
  }
  // The main checkout's venv is reused from a worktree when this one has none.
  if (!existsSync(args.python)) {
    const fallback = path.resolve(REPO, "../AurigaSQL/backend/.venv-runtime/bin/python");
    if (existsSync(fallback)) args.python = fallback;
  }
  return args;
}

function keyFor(provider) {
  for (const name of PROVIDERS[provider].env) {
    const value = (process.env[name] || "").trim();
    if (value) return value;
  }
  return "";
}

function redact(text, secrets) {
  let out = String(text ?? "").replace(/\s+/g, " ").trim();
  for (const secret of secrets) if (secret) out = out.split(secret).join("***");
  return out.length > 400 ? `${out.slice(0, 397)}...` : out;
}

// ------------------------------------------------------------------ isolated stack

async function waitFor(url, timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(url);
      if (res.ok) return;
    } catch {}
    await new Promise((r) => setTimeout(r, 500));
  }
  throw new Error(`timed out waiting for ${url}`);
}

async function startBackend(args, userDataDir, logPath) {
  const backendDir = path.join(REPO, "backend");
  const env = {
    ...process.env,
    PYTHONPATH: `${backendDir}:${path.join(REPO, "src")}`,
    AURIGASQL_USER_DATA_DIR: userDataDir,
  };
  // Provider keys stay out of the backend's environment: the UI must supply them.
  for (const { env: names } of Object.values(PROVIDERS)) for (const name of names) delete env[name];
  Object.assign(env, args.backendEnv);
  const proc = spawn(
    args.python,
    ["-m", "uvicorn", "api.app:app", "--host", "127.0.0.1", "--port", String(args.backendPort), "--log-level", "warning"],
    { cwd: backendDir, env, stdio: ["ignore", "pipe", "pipe"] },
  );
  const chunks = [];
  proc.stdout.on("data", (d) => chunks.push(d));
  proc.stderr.on("data", (d) => chunks.push(d));
  proc.on("exit", () => writeFileSync(logPath, Buffer.concat(chunks)));
  const base = `http://127.0.0.1:${args.backendPort}`;
  await waitFor(`${base}/health`, 60_000);
  return { proc, base, flushLog: () => writeFileSync(logPath, Buffer.concat(chunks)) };
}

function buildFrontend(backendBase, outDir) {
  const frontend = path.join(REPO, "frontend");
  const vite = path.join(frontend, "node_modules/vite/bin/vite.js");
  const res = spawnSync(process.execPath, [vite, "build", "--outDir", outDir, "--emptyOutDir", "--logLevel", "error"], {
    cwd: frontend,
    env: { ...process.env, VITE_BFF_BASE_URL: backendBase },
    encoding: "utf8",
  });
  if (res.status !== 0) throw new Error(`vite build failed:\n${res.stdout}\n${res.stderr}`);
}

const MIME = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml",
  ".png": "image/png", ".json": "application/json", ".woff2": "font/woff2", ".ico": "image/x-icon", ".wasm": "application/wasm" };

async function serveBuild(context, distDir) {
  await context.route(`${UI_ORIGIN}/**`, async (route) => {
    const { pathname } = new URL(route.request().url());
    let file = path.join(distDir, decodeURIComponent(pathname));
    if (!file.startsWith(distDir) || !existsSync(file) || pathname.endsWith("/")) file = path.join(distDir, "index.html");
    await route.fulfill({ status: 200, body: readFileSync(file), contentType: MIME[path.extname(file)] ?? "application/octet-stream" });
  });
}

// ------------------------------------------------------------------ the user flow

// Fills `result` in place so a later step's exception keeps what earlier steps found.
async function addModelThroughUi(page, provider, requestedModel, apiKey, step, result) {
  const label = PROVIDERS[provider].label;

  await step("open Settings -> Models", async () => {
    await page.goto(UI_ORIGIN);
    await page.getByRole("button", { name: "Settings", exact: true }).first().click();
    await page.locator("#settings-tab-models").click();
  });
  const panel = page.locator('[aria-labelledby="settings-tab-models"]');
  const addButton = panel.getByRole("button", { name: "Add a model" });
  if (await addButton.isVisible().catch(() => false)) await addButton.click();

  await step(`choose provider ${label}`, async () => {
    const trigger = panel.locator("div.relative > button").first();
    await trigger.click();
    // Menu items carry the label in a flex-1 span; the logo SVG pollutes the accessible name.
    await panel.locator("button > span.flex-1").getByText(label, { exact: true }).click();
    await panel.locator("div.relative > button").first().filter({ hasText: label }).waitFor();
  });

  const modelSelect = panel.locator("label", { has: page.locator("span", { hasText: /^Model$/ }) }).locator("select");
  if (requestedModel) await modelSelect.selectOption(requestedModel);
  result.model = await modelSelect.inputValue();

  const endpoint = panel.locator("label", { has: page.locator("span", { hasText: /^API endpoint$/ }) }).locator("input");
  result.endpoint = (await endpoint.count()) ? await endpoint.inputValue() : "(hidden, provider default)";

  await panel.locator('input[type="password"]').fill(apiKey);

  // Connect runs the draft test first and only saves when it passes.
  const outcome = await step("click Connect and wait for the result", async () => {
    await panel.getByRole("button", { name: "Connect", exact: true }).click();
    const added = page.getByText(/ added$/).first();
    const failed = panel.locator("span.text-danger").first();
    await Promise.race([added.waitFor({ timeout: 120_000 }), failed.waitFor({ timeout: 120_000 })]);
    if (await failed.isVisible().catch(() => false)) return { ok: false, text: await failed.innerText() };
    return { ok: true, text: await added.innerText() };
  });
  result.connect = outcome.ok ? "PASS" : "FAIL";
  result.detail = outcome.text;
  if (!outcome.ok) return result;

  // Reopen the saved profile: the key field is blank and the backend must reuse the stored key.
  const resave = await step("reopen profile, keep saved key, Save", async () => {
    const profileName = outcome.text.replace(/ added$/, "");
    // Match on text: the provider logo SVG leads the card's accessible name.
    await panel.getByRole("button").filter({ hasText: profileName }).first().click();
    await panel.getByRole("button", { name: "Save", exact: true }).click();
    const updated = page.getByText(/ updated$/).first();
    const failed = panel.locator("span.text-danger").first();
    await Promise.race([updated.waitFor({ timeout: 120_000 }), failed.waitFor({ timeout: 120_000 })]);
    if (await failed.isVisible().catch(() => false)) return { ok: false, text: await failed.innerText() };
    return { ok: true, text: "" };
  });
  result.savedKeyResave = resave.ok ? "PASS" : "FAIL";
  if (!resave.ok) result.detail = resave.text;
  return result;
}

async function runChat(page, backendBase, timeoutSec, step) {
  await step("close Settings", async () => {
    await page.keyboard.press("Escape");
    await page.locator("#settings-tab-models").waitFor({ state: "detached" });
  });
  const startResponse = page.waitForResponse((r) => r.url().endsWith("/freechat/start") && r.request().method() === "POST", { timeout: 180_000 });
  await step("pick a sample question and Send", async () => {
    const cards = page.locator('section[aria-label="Sample questions"] div.grid > button');
    await cards.first().waitFor({ timeout: 30_000 });
    await cards.first().click();
    await page.getByRole("button", { name: "Send", exact: true }).click();
  });
  const start = await startResponse;
  if (!start.ok()) return { status: "FAIL", detail: `freechat/start HTTP ${start.status()}: ${await start.text()}` };
  const { task_id: taskId } = await start.json();

  const deadline = Date.now() + timeoutSec * 1000;
  while (Date.now() < deadline) {
    const res = await fetch(`${backendBase}/session/${taskId}`);
    if (res.ok) {
      const { state } = await res.json();
      const status = state.execution_status;
      if (status === "error") return { status: "FAIL", detail: state.error || "agent error" };
      // A sample question is often ambiguous on purpose, so a clarifying question counts as working.
      if (status === "done" || status === "waiting_user") {
        const tools = (state.tool_trajectory || []).length;
        const answer = state.pending_question || state._freechat_result || state._last_sql_raw || "";
        return { status: "PASS", detail: `${status}, ${tools} tool steps: ${answer}` };
      }
    }
    await new Promise((r) => setTimeout(r, 2000));
  }
  return { status: "FAIL", detail: `no result after ${timeoutSec}s` };
}

// ------------------------------------------------------------------ main

async function main() {
  const args = parseArgs(process.argv.slice(2));
  let chromium;
  try {
    ({ chromium } = require("playwright-core"));
  } catch {
    console.error("playwright-core not found: install it and set NODE_PATH (see the header of this file).");
    process.exit(2);
  }

  const selected = (args.providers ?? Object.keys(PROVIDERS)).filter((p) => {
    if (!PROVIDERS[p]) throw new Error(`unknown provider ${p}`);
    return true;
  });
  const runnable = selected.filter((p) => keyFor(p));
  for (const p of selected.filter((p) => !keyFor(p))) console.log(`SKIP ${p}: no key (${PROVIDERS[p].env.join(" / ")})`);
  if (!runnable.length) {
    console.log("No provider has a key; nothing to run.");
    return 0;
  }

  mkdirSync(args.out, { recursive: true });
  const userDataDir = mkdtempSync(path.join(tmpdir(), "aurigasql-e2e-"));
  const distDir = path.join(args.out, "dist");
  const secrets = runnable.map(keyFor);
  let backend;
  let browser;
  const cleanup = () => {
    try { backend?.proc.kill("SIGTERM"); } catch {}
    rmSync(userDataDir, { recursive: true, force: true });
  };
  process.on("SIGINT", () => { cleanup(); process.exit(130); });

  const results = [];
  try {
    console.log(`backend :${args.backendPort} (user data ${userDataDir}) ...`);
    backend = await startBackend(args, userDataDir, path.join(args.out, "backend.log"));
    const demo = await fetch(`${backend.base}/demo-connections`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ source_group: "bird" }),
    });
    if (!demo.ok) throw new Error(`demo connection failed: HTTP ${demo.status} ${await demo.text()}`);
    console.log("building frontend ...");
    buildFrontend(backend.base, distDir);

    browser = await chromium.launch({
      headless: !args.headed,
      // The page is fulfilled by interception, so Chromium has no IP for it and treats it as
      // public; Local Network Access would then block its calls to the 127.0.0.1 backend.
      args: ["--disable-features=LocalNetworkAccessChecks,BlockInsecurePrivateNetworkRequests,PrivateNetworkAccessSendPreflights"],
    });
    for (const provider of runnable) {
      const context = await browser.newContext({ viewport: { width: 1440, height: 960 } });
      await serveBuild(context, distDir);
      const page = await context.newPage();
      const consoleErrors = [];
      page.on("console", (m) => m.type() === "error" && consoleErrors.push(m.text()));
      let current = "";
      const step = async (name, fn) => {
        current = name;
        return fn();
      };
      const result = { provider, model: args.models[provider] ?? "(UI default)", endpoint: "", connect: "SKIP", savedKeyResave: "SKIP", chat: "SKIP", detail: "" };
      try {
        await addModelThroughUi(page, provider, args.models[provider], keyFor(provider), step, result);
        if (args.chat && result.connect === "PASS") {
          const chat = await runChat(page, backend.base, args.chatTimeoutSec, step);
          result.chat = chat.status;
          result.chatDetail = chat.detail;
        }
      } catch (err) {
        result.detail = `stuck at "${current}": ${err.message.split("\n")[0]}`;
        // Mark the step that broke: Connect, the re-save, or the chat.
        if (result.connect === "SKIP") result.connect = "FAIL";
        else if (result.connect === "PASS" && result.savedKeyResave === "SKIP") result.savedKeyResave = "FAIL";
        else if (args.chat && result.chat === "SKIP") result.chat = "FAIL";
      }
      const shot = path.join(args.out, `${provider}.png`);
      await page.screenshot({ path: shot, fullPage: true }).catch(() => {});
      result.screenshot = shot;
      if (consoleErrors.length) result.consoleErrors = consoleErrors.slice(0, 5).map((t) => redact(t, secrets));
      result.detail = redact(result.detail, secrets);
      if (result.chatDetail) result.chatDetail = redact(result.chatDetail, secrets);
      results.push(result);
      console.log(`${provider.padEnd(9)} ${result.model.padEnd(30)} connect=${result.connect} resave=${result.savedKeyResave} chat=${result.chat}`);
      // Fresh backend state per provider keeps one provider's profile from leaking into the next.
      await fetch(`${backend.base}/llm/configs`).then((r) => r.json()).then((cfg) =>
        Promise.all(cfg.profiles.map((p) => fetch(`${backend.base}/llm/configs/${p.id}`, { method: "DELETE" }))),
      ).catch(() => {});
      await context.close();
    }
  } finally {
    await browser?.close().catch(() => {});
    backend?.flushLog();
    cleanup();
  }

  console.log("");
  for (const r of results) {
    console.log(`[${r.provider}] ${r.model}  endpoint=${r.endpoint ?? "?"}`);
    console.log(`  connect ${r.connect}  saved-key resave ${r.savedKeyResave}  chat ${r.chat}`);
    if (r.detail) console.log(`  detail: ${r.detail}`);
    if (r.chatDetail) console.log(`  chat: ${r.chatDetail}`);
    console.log(`  screenshot: ${r.screenshot}`);
  }
  writeFileSync(path.join(args.out, "report.json"), JSON.stringify(results, null, 2));
  console.log(`\nreport: ${path.join(args.out, "report.json")}`);
  return results.some((r) => [r.connect, r.savedKeyResave, r.chat].includes("FAIL")) ? 1 : 0;
}

main().then((code) => process.exit(code), (err) => {
  console.error(err);
  process.exit(1);
});
