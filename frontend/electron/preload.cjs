const { contextBridge, ipcRenderer } = require("electron");

const BASE_FLAG = "--aurigasql-bff-base=";
const base = process.argv.find((arg) => arg.startsWith(BASE_FLAG))?.slice(BASE_FLAG.length);

contextBridge.exposeInMainWorld("aurigaDesktop", {
  platform: process.platform,
  // Only in development. The installed app's page comes from the backend, so it already knows the address.
  backendBase: base || undefined,
  selectDatabaseFile: (engine) => ipcRenderer.invoke("database:select-file", engine),
  restartBackend: () => ipcRenderer.invoke("app:restart-backend"),
});
