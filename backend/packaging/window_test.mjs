// Opens the packed app as a person would and takes pictures: sign-in page, home page, an answer.
//
//     node backend/packaging/window_test.mjs <the app's program file> <folder for the pictures>
//
// Needs Node 22, and a screen (on a Linux server: xvfb-run). It uses a temporary data folder.
// ANSWER_SECONDS sets how long a question may take (900 by default).
import { spawn, execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

const [program, pictures] = process.argv.slice(2).map((file) => path.resolve(file));
const answerSeconds = Number(process.env.ANSWER_SECONDS ?? 900);
const question = process.env.QUESTION ?? "How many superheroes are associated with each publisher?";
fs.mkdirSync(pictures, { recursive: true });
const data = fs.mkdtempSync(path.join(os.tmpdir(), "aurigasql window "));
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function until(what, seconds, probe) {
  const deadline = Date.now() + seconds * 1000;
  for (;;) {
    const found = await probe();
    if (found) return found;
    if (Date.now() > deadline) throw new Error(`${what}: not after ${seconds} seconds`);
    await sleep(250);
  }
}

/** What runs from the app's own folder. */
function leftovers() {
  const folder = path.dirname(program);
  const list = process.platform === "win32"
    ? execFileSync("powershell", ["-NoProfile", "-Command", "Get-Process | ForEach-Object { $_.Path }"], { encoding: "utf8" })
    : execFileSync("ps", ["-axww", "-o", "args="], { encoding: "utf8", maxBuffer: 1 << 26 });
  const root = folder.replace(/\/Contents\/MacOS$/, "");
  // An AppImage runs from a folder it mounts for itself.
  return list.split("\n").filter((line) => line.startsWith(root + path.sep) || line.startsWith("/tmp/.mount_Auriga"));
}

const started = Date.now();
const seconds = () => `${((Date.now() - started) / 1000).toFixed(1)}s`;
const app = spawn(program, [`--user-data-dir=${data}`, "--remote-debugging-port=0", ...(process.env.APP_ARGS?.split(" ") ?? [])], {
  stdio: ["ignore", fs.openSync(path.join(pictures, "app.log"), "w"), "inherit"],
});
const ended = new Promise((resolve) => app.once("exit", resolve));

class Page {
  static async open(port) {
    const target = await until("a window", 30, async () =>
      (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find((item) => item.type === "page"));
    const page = new Page();
    page.socket = new WebSocket(target.webSocketDebuggerUrl);
    page.waiting = new Map();
    page.problems = [];
    page.socket.onmessage = ({ data: text }) => {
      const message = JSON.parse(text);
      if (message.id) page.waiting.get(message.id)?.(message);
      else if (message.method === "Runtime.exceptionThrown") page.problems.push(message.params.exceptionDetails.exception?.description);
      else if (message.method === "Log.entryAdded" && message.params.entry.level === "error") page.problems.push(`${message.params.entry.text} ${message.params.entry.url ?? ""}`);
    };
    await new Promise((resolve) => (page.socket.onopen = resolve));
    for (const part of ["Runtime", "Log", "Page"]) await page.send(`${part}.enable`);
    return page;
  }

  send(method, params = {}) {
    const id = (this.last = (this.last ?? 0) + 1);
    return new Promise((resolve) => {
      this.waiting.set(id, resolve);
      this.socket.send(JSON.stringify({ id, method, params }));
    });
  }

  async run(code) {
    const { result } = await this.send("Runtime.evaluate", { expression: code, awaitPromise: true, returnByValue: true });
    if (result?.exceptionDetails) throw new Error(`${code}: ${result.exceptionDetails.exception?.description}`);
    return result?.result.value;
  }

  shows(text, wait = 30) {
    return until(`"${text}" on the page`, wait, () => this.run(`document.body?.innerText.includes(${JSON.stringify(text)})`).catch(() => false));
  }

  async picture(name) {
    // A busy computer can't always take one at once.
    let problem;
    const result = await until(`picture ${name}`, 30, async () => {
      const answer = await this.send("Page.captureScreenshot", { format: "png" });
      problem = answer.error?.message;
      return answer.result;
    }).catch((error) => { throw new Error(`${error.message}: ${problem}`); });
    fs.writeFileSync(path.join(pictures, `${name}.png`), Buffer.from(result.data, "base64"));
  }

  async type(selector, text) {
    await until(selector, 20, () => this.run(`(() => { const box = document.querySelector(${JSON.stringify(selector)}); box?.focus(); return Boolean(box); })()`));
    await this.send("Input.insertText", { text });
  }

  async press(key, code) {
    for (const type of ["keyDown", "keyUp"]) {
      await this.send("Input.dispatchKeyEvent", { type, key, code: key, windowsVirtualKeyCode: code, text: type === "keyDown" && key === "Enter" ? "\r" : undefined });
    }
  }
}

const CLARIFICATION = '[placeholder^="Type your answer"], [placeholder^="Answer clarification"]';
let failed = null;
let page;
try {
  const portFile = path.join(data, "DevToolsActivePort");
  const port = await until("the app", 60, () => fs.existsSync(portFile) && fs.readFileSync(portFile, "utf8").split("\n")[0]);
  page = await Page.open(port);
  await page.shows("AURIGA", 1).catch(() => {});
  await page.picture("1-loading");
  await until("the sign-in page", 130, () => page.run(`location.protocol === "http:" && Boolean(document.querySelector("input"))`).catch(() => false));
  console.log(`sign-in page after ${seconds()}`);
  await sleep(1500);
  await page.picture("2-sign-in");

  await page.type("input", "Anna");
  await page.press("Enter", 13);
  await until("the home page", 30, () => page.run(`Boolean(document.querySelector("textarea"))`));
  await sleep(2000);
  await page.picture("3-home");
  console.log(`signed in after ${seconds()}`);

  if (question) {
    await page.type("textarea", question);
    await sleep(500);
    await page.picture("4-question");
    const asked = Date.now();
    await page.press("Enter", 13);
    // The model is small: it may ask back, or find no answer. Then go on as a person would. Any result
    // shows that the whole way works.
    let quiet = 0;
    for (let tries = 1; ;) {
      await sleep(500);
      const state = await page.run(`(() => {
        if (/Result\\s+SQL\\s+\\d+ rows?/.test(document.body.innerText)) return "result";
        if (document.querySelector(${JSON.stringify(CLARIFICATION)})) return "clarification";
        return document.querySelector('[aria-label="Pause"]') ? "working" : "quiet";
      })()`);
      if (state === "result") {
        console.log(`answered in ${((Date.now() - asked) / 1000).toFixed(0)}s (try ${tries})`);
        break;
      }
      if (Date.now() - asked > answerSeconds * 1000) throw new Error(`no result after ${answerSeconds} seconds (try ${tries}, ${state})`);
      if (state === "clarification") {
        await page.type(CLARIFICATION, "Count all superheroes of each publisher.");
        await page.press("Enter", 13);
        await sleep(2000);
      }
      quiet = state === "quiet" ? quiet + 1 : 0;
      if (quiet < 10) continue;
      await page.picture(`4-no-result-${tries}`);
      if (tries === 3) throw new Error("no result after three tries");
      tries += 1;
      quiet = 0;
      await page.type("textarea", question);
      await page.press("Enter", 13);
    }
    await sleep(3000);
    await page.picture("5-answer");
  }
  if (page.problems.length) console.log(`page errors:\n  ${page.problems.join("\n  ")}`);
  void page.send("Runtime.evaluate", { expression: "window.close()" }); // the window may be gone before it can reply
  // Closing the window ends the app, except on a Mac.
  if (process.platform === "darwin") app.kill("SIGTERM");
  await Promise.race([ended, sleep(20_000).then(() => { throw new Error("the app didn't quit"); })]);
  await until("no process left", 5, () => leftovers().length === 0);
  console.log("quit: nothing left running");
} catch (error) {
  failed = error;
  await Promise.race([page?.picture("6-failed").catch(() => {}), sleep(5000)]);
  app.kill("SIGKILL");
  for (const name of ["backend.log", "local-model.log"]) {
    const log = path.join(data, "logs", name);
    if (fs.existsSync(log)) console.error(`--- ${name}\n${fs.readFileSync(log, "utf8").slice(-3000)}`);
  }
}
await sleep(500);
try {
  fs.rmSync(data, { recursive: true, force: true, maxRetries: 10, retryDelay: 500 });
} catch (error) {
  failed ??= error;
}
if (failed) {
  console.error(failed);
  process.exit(1);
}
console.log("The window test passed.");
process.exit(0);
