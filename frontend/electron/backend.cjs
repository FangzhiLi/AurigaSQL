// Runs the bundled backend for as long as the app is open.
const { app } = require("electron");
const { spawn } = require("node:child_process");
const { randomUUID } = require("node:crypto");
const fs = require("node:fs");
const http = require("node:http");
const net = require("node:net");
const path = require("node:path");

const DEFAULT_PORT = 6013;
// The first start after installing can be slow: the system checks every new file.
const START_TIMEOUT_MS = 120_000;
// The backend gives open requests 4 seconds, then ends.
const STOP_TIMEOUT_MS = 10_000;
const MAX_CRASH_RESTARTS = 2;
const EXE = process.platform === "win32" ? ".exe" : "";

const userData = () => app.getPath("userData");
const logPath = () => path.join(userData(), "logs", "backend.log");
const portPath = () => path.join(userData(), "port.txt");

let child = null;
let starting = null;
let port = 0;
let crashRestarts = 0;

const baseUrl = () => `http://127.0.0.1:${port}`;

function tryPort(candidate) {
  return new Promise((resolve) => {
    const probe = net.createServer();
    probe.once("error", () => resolve(0));
    probe.listen(candidate, "127.0.0.1", () => {
      const found = probe.address().port;
      probe.close(() => resolve(found));
    });
  });
}

/** The same port every time if possible: what the page keeps in the browser belongs to its address. */
async function choosePort() {
  let remembered = DEFAULT_PORT;
  try {
    const saved = Number(fs.readFileSync(portPath(), "utf8"));
    if (Number.isInteger(saved) && saved >= 1024 && saved <= 65535) remembered = saved;
  } catch {
    // First start.
  }
  const chosen = (await tryPort(remembered)) || (await tryPort(0));
  if (!chosen) throw new Error("No free network port was found on this computer.");
  fs.writeFileSync(portPath(), String(chosen));
  return chosen;
}

function backendEnv(instance) {
  const resources = process.resourcesPath;
  // Settings meant for a development copy of AurigaSQL must not reach the installed app.
  const env = Object.fromEntries(Object.entries(process.env).filter(([name]) => !name.toUpperCase().startsWith("AURIGASQL_")));
  // An AppImage points this at its own libraries, which are meant for the window only.
  if (env.APPIMAGE) delete env.LD_LIBRARY_PATH;
  return {
    ...env,
    AURIGASQL_DESKTOP: "1",
    AURIGASQL_MULTI_USER: "true",
    AURIGASQL_STOP_WITH_STDIN: "1",
    AURIGASQL_INSTANCE_ID: instance,
    AURIGASQL_BFF_PORT: String(port),
    AURIGASQL_RESOURCES_DIR: resources,
    AURIGASQL_DATASETS_DIR: path.join(resources, "datasets"),
    AURIGASQL_FRONTEND_DIR: path.join(resources, "frontend"),
    AURIGASQL_LLAMA_SERVER_PATH: path.join(resources, "llama.cpp", `llama-server${EXE}`),
    AURIGASQL_LOCAL_MODEL_PATH: path.join(resources, "models", "Qwen3.5-2B-Q4_K_M.gguf"),
    AURIGASQL_USER_DATA_DIR: userData(),
    PYTHONUNBUFFERED: "1",
    PYTHONUTF8: "1",
  };
}

/** Whether the program on our port is the backend we just started, and not another one. */
function isReady(instance) {
  return new Promise((resolve) => {
    const request = http.get(`${baseUrl()}/health`, (response) => {
      let body = "";
      response.setEncoding("utf8");
      response.on("data", (chunk) => {
        body += chunk;
      });
      response.on("end", () => {
        try {
          resolve(JSON.parse(body).instance === instance);
        } catch {
          resolve(false);
        }
      });
    });
    request.setTimeout(1500, () => request.destroy());
    request.on("error", () => resolve(false));
  });
}

/** Returns the address of the page once the backend answers, starting it if it isn't running. */
function start() {
  starting ??= launch().finally(() => {
    starting = null;
  });
  return starting;
}

async function launch() {
  if (child) return baseUrl();
  fs.mkdirSync(path.dirname(logPath()), { recursive: true });
  port = (port && (await tryPort(port))) || (await choosePort());
  const instance = randomUUID();
  // Keeps the log from growing forever.
  if (fs.existsSync(logPath()) && fs.statSync(logPath()).size > 5_000_000) fs.renameSync(logPath(), `${logPath()}.old`);
  const log = fs.openSync(logPath(), "a");
  const proc = spawn(path.join(process.resourcesPath, "backend", `aurigasql-bff${EXE}`), [], {
    cwd: userData(),
    env: backendEnv(instance),
    // The backend stops when this end of its stdin closes, so it can't outlive the app.
    stdio: ["pipe", log, log],
    windowsHide: true,
  });
  fs.closeSync(log);
  proc.stdin.on("error", () => {});
  child = proc;
  let ended = "";
  let ready = false;
  const gone = (how) => {
    ended = how;
    if (child !== proc) return; // we stopped it ourselves
    child = null;
    if (ready && crashRestarts < MAX_CRASH_RESTARTS) {
      crashRestarts += 1;
      start().catch(() => {});
    }
  };
  proc.once("error", (error) => gone(error.message));
  proc.once("exit", (code, signal) => gone(`it ended with ${signal || `code ${code}`}`));

  const deadline = Date.now() + START_TIMEOUT_MS;
  while (!ended && Date.now() < deadline) {
    if (await isReady(instance)) {
      ready = true;
      return baseUrl();
    }
    await new Promise((resolve) => setTimeout(resolve, 250));
  }
  await stop();
  throw new Error(ended || "it took too long to start");
}

function stop() {
  const proc = child;
  child = null;
  if (!proc || proc.exitCode !== null || proc.signalCode !== null) return Promise.resolve();
  return new Promise((resolve) => {
    const timer = setTimeout(() => proc.kill("SIGKILL"), STOP_TIMEOUT_MS);
    proc.once("exit", () => {
      clearTimeout(timer);
      resolve();
    });
    proc.stdin.end();
  });
}

async function restart() {
  await stop();
  await starting?.catch(() => {});
  crashRestarts = 0;
  return start();
}

module.exports = { start, stop, restart, logPath };
