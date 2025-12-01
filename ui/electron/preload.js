// ui/electron/preload.js
const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("api", {
  // ---- RUN CONTROL ----
  startRun: (opts) => ipcRenderer.invoke("start-run", opts),
  cancelRun: () => ipcRenderer.invoke("cancel-run"),

  // ---- WINDOWS ----
  openProgressWindow: () => ipcRenderer.invoke("open-progress-window"),

  // NEW: open docs pop-out window
  openDocsWindow: () => ipcRenderer.invoke("open-docs-window"),

  // ---- STATUS / CAPABILITIES ----
  getRunStatus: () => ipcRenderer.invoke("get-run-status"),
  getSupportedFlags: () => ipcRenderer.invoke("get-supported-flags"),

  // ---- FILE PICKER ----
  chooseFile: (filters) => ipcRenderer.invoke("choose-file", filters),

  // ---- LOG / PROGRESS EVENT WIRES ----
  onRunLog: (cb) => {
    ipcRenderer.on("run-log", (_event, line) => cb(line));
  },
  onRunError: (cb) => {
    ipcRenderer.on("run-error", (_event, line) => cb(line));
  },
  onRunProgress: (cb) => {
    ipcRenderer.on("run-progress", () => cb());
  },
  onRunProgressExact: (cb) => {
    ipcRenderer.on("run-progress-exact", (_event, p) => cb(p));
  },
  onRunStatus: (cb) => {
    ipcRenderer.on("run-status", (_event, status) => cb(status));
  },
  onRunStatusText: (cb) => {
    ipcRenderer.on("run-status-text", (_event, text) => cb(text));
  },

  // ---- DOCS IPC (NEW) ----
  // Returns: Promise<DocEntry[]>
  listDocs: () => ipcRenderer.invoke("list-docs"),

  // Takes absolute file path, opens via OS
  // Returns: Promise<{ ok: boolean; message?: string }>
  openDoc: (filePath) => ipcRenderer.invoke("open-doc", filePath),
});
