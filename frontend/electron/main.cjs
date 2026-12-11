const { app, BrowserWindow, Menu, dialog, ipcMain, shell } = require("electron");
const path = require("node:path");
const backend = require("./backend.cjs");
const { RETRY_URL, loadingPage, errorPage } = require("./pages.cjs");
const { commit } = require("../package.json");

// In development the page comes from Vite and the backend runs by itself.
const DEV_SERVER_URL = process.env.ELECTRON_RENDERER_URL || "http://127.0.0.1:5173";
const isMac = process.platform === "darwin";

// Without a paid signature every update looks like another app to the system's password store, which
// would then ask for the computer's password. All it protects here is a sign-in that has no password.
if (isMac) app.commandLine.appendSwitch("use-mock-keychain");
else if (process.platform === "linux") app.commandLine.appendSwitch("password-store", "basic");

let win = null;
let pageUrl = app.isPackaged ? "" : DEV_SERVER_URL;
let quitting = false;

ipcMain.handle("app:restart-backend", async () => {
  if (!app.isPackaged) return { ok: false, message: "Only the installed app can restart its backend." };
  pageUrl = await backend.restart();
  return { ok: true };
});

// Used in development only: the installed app uploads the file, as any signed-in page does.
ipcMain.handle("database:select-file", async (_event, engine) => {
  const filter = engine === "duckdb"
    ? { name: "DuckDB databases", extensions: ["duckdb", "db"] }
    : { name: "SQLite databases", extensions: ["sqlite", "sqlite3", "db"] };
  const result = await dialog.showOpenDialog({
    title: "Select database file",
    properties: ["openFile"],
    filters: [filter, { name: "All files", extensions: ["*"] }],
  });
  return result.canceled ? "" : result.filePaths[0] ?? "";
});

function sameOrigin(url) {
  try {
    return Boolean(pageUrl) && new URL(url).origin === new URL(pageUrl).origin;
  } catch {
    return false;
  }
}

/** Links go to the person's browser. Other kinds of link could start a program, so they do nothing. */
function openOutside(url) {
  if (/^(https?|mailto):/i.test(url)) void shell.openExternal(url);
}

/** Shows the loading page, then the app's own page, or what went wrong. */
async function openPage(getUrl, message) {
  if (!win) return;
  win.loadURL(loadingPage(message)).catch(() => {}); // replaced by the next page before it finished
  try {
    pageUrl = await getUrl();
    if (!quitting) await win?.loadURL(pageUrl);
  } catch (error) {
    if (!quitting) await win?.loadURL(errorPage(error, backend.logPath()));
  }
}

function createWindow() {
  win = new BrowserWindow({
    width: 1440,
    height: 960,
    minWidth: 1100,
    minHeight: 720,
    title: "AurigaSQL",
    backgroundColor: "#f7f4ee",
    autoHideMenuBar: true,
    icon: isMac ? undefined : path.join(__dirname, "assets", "icon.png"),
    webPreferences: {
      preload: path.join(__dirname, "preload.cjs"),
      additionalArguments: app.isPackaged ? [] : [`--aurigasql-bff-base=${process.env.AURIGASQL_BFF_BASE || ""}`],
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  win.on("closed", () => {
    win = null;
  });
  win.webContents.setWindowOpenHandler(({ url }) => {
    openOutside(url);
    return { action: "deny" };
  });
  win.webContents.on("will-navigate", (event, url) => {
    if (sameOrigin(url)) return;
    event.preventDefault();
    if (url === RETRY_URL) void openPage(backend.restart);
    else openOutside(url);
  });
  if (app.isPackaged) void openPage(backend.start);
  else void win.loadURL(DEV_SERVER_URL);
}

function showTroubleshooting() {
  const key = isMac ? "Command" : "Ctrl";
  const options = {
    type: "info",
    title: "AurigaSQL Troubleshooting",
    message: "If AurigaSQL gets stuck",
    detail:
      "1. Use Pause in the canvas toolbar to stop the current run.\n" +
      `2. Press ${key}+R to reload the window.\n` +
      `3. Press ${key}+${isMac ? "Option" : "Alt"}+R to restart AurigaSQL's background service.\n\n` +
      `Logs are in ${path.dirname(backend.logPath())}.`,
    buttons: ["OK", "Open Logs Folder"],
    cancelId: 0,
  };
  void dialog.showMessageBox(win ?? undefined, options).then(({ response }) => {
    if (response === 1) void shell.openPath(path.dirname(backend.logPath()));
  });
}

function installMenu() {
  const restart = {
    label: "Restart Background Service",
    accelerator: "CmdOrCtrl+Alt+R",
    enabled: app.isPackaged,
    click: () => void openPage(backend.restart, "Restarting AurigaSQL…"),
  };
  const separator = { type: "separator" };
  Menu.setApplicationMenu(Menu.buildFromTemplate([
    isMac
      ? {
          label: app.name,
          submenu: [
            { role: "about" }, separator, restart, separator,
            { role: "hide" }, { role: "hideOthers" }, { role: "unhide" }, separator, { role: "quit" },
          ],
        }
      : { label: "File", submenu: [restart, separator, { role: "quit" }] },
    { role: "editMenu" }, // without it, copy and paste don't work on a Mac
    {
      label: "View",
      submenu: [
        { role: "reload" }, { role: "forceReload" }, { role: "toggleDevTools" }, separator,
        { role: "resetZoom" }, { role: "zoomIn" }, { role: "zoomOut" }, separator, { role: "togglefullscreen" },
      ],
    },
    { role: "windowMenu" },
    {
      label: "Help",
      submenu: [{ label: "Troubleshooting", click: showTroubleshooting }, ...(isMac ? [] : [{ role: "about" }])],
    },
  ]));
}

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on("second-instance", () => {
    if (!win) return;
    if (win.isMinimized()) win.restore();
    win.focus();
  });

  app.setAboutPanelOptions({
    applicationName: "AurigaSQL",
    applicationVersion: app.getVersion(),
    version: commit || "development",
    copyright: "Apache License 2.0",
  });

  app.whenReady().then(() => {
    installMenu();
    createWindow();
    app.on("activate", () => {
      if (!win) createWindow();
    });
  });

  app.on("window-all-closed", () => {
    if (!isMac) app.quit();
  });

  // Wait for the backend, so that nothing is left running and what it was saving is on disk.
  app.on("before-quit", (event) => {
    if (quitting) return;
    quitting = true;
    event.preventDefault();
    win?.hide();
    void backend.stop().finally(() => app.quit());
  });
}
