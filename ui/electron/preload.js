// ui/electron/preload.js
const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("api", {
  getSupportedFlags: () => ipcRenderer.invoke("get-supported-flags"),
  chooseFile: (filters) => ipcRenderer.invoke("choose-file", filters),
  startRun: (opts) => ipcRenderer.invoke("start-run", opts),
  cancelRun: () => ipcRenderer.invoke("cancel-run"),
  openProgressWindow: () => ipcRenderer.invoke("open-progress-window"),
  getRunStatus: () => ipcRenderer.invoke("get-run-status"),

  onRunLog: (cb) => ipcRenderer.on("run-log", (_e, line) => cb(line)),
  onRunError: (cb) => ipcRenderer.on("run-error", (_e, line) => cb(line)),
  onRunProgress: (cb) => ipcRenderer.on("run-progress", () => cb()),
  onRunProgressExact: (cb) => ipcRenderer.on("run-progress-exact", (_e, p) => cb(p)),
  onRunStatus: (cb) => ipcRenderer.on("run-status", (_e, s) => cb(s)),
  onRunStatusText: (cb) => ipcRenderer.on("run-status-text", (_e, t) => cb(t)),
});
