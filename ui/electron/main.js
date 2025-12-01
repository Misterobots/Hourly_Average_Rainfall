// ui/electron/main.js
const { app, BrowserWindow, ipcMain, dialog, shell } = require("electron");
const path = require("path");
const fs = require("fs");
const { spawn, spawnSync, execFile } = require("child_process");
const url = require("url");

const isDev = !app.isPackaged;

// Window references
let mainWindow = null;
let splashWindow = null;
let progressWindow = null;
let docsWindow = null;

let cachedCaps = null;
let childProc = null;
let lastStatus = { status: "idle", code: 0 };

// Try to resolve an icon, but don't fail if it's missing
let iconPath = null;
try {
  const candidate = path.join(__dirname, "..", "build", "Energía-Rojo-Masa.ico");
  if (fs.existsSync(candidate)) {
    iconPath = candidate;
  }
} catch {
  // ignore
}

// ---------- Splash Window ----------

function createSplashWindow() {
  if (splashWindow) return;

  splashWindow = new BrowserWindow({
    width: 420,
    height: 260,
    frame: false,
    transparent: true,
    resizable: false,
    alwaysOnTop: true,
    center: true,
    show: false, // show after content is ready
  });

  // Keep splash HTML as simple as possible
  splashWindow
    .loadFile(path.join(__dirname, "splash.html"))
    .catch((err) => console.error("[electron] splash loadFile error:", err));

  splashWindow.once("ready-to-show", () => {
    if (splashWindow) {
      splashWindow.show();
    }
  });

  splashWindow.on("closed", () => {
    splashWindow = null;
  });
}

// ---------- Main / Progress / Docs Windows ----------

function createMainWindow() {
  if (mainWindow) return;

  mainWindow = new BrowserWindow({
    width: 1200,
    height: 800,
    show: false, // start hidden; we show it only when ready
    icon: iconPath || undefined,
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      sandbox: false,
    },
  });

  const startUrl =
    process.env.VITE_DEV_SERVER_URL ||
    url.format({
      pathname: path.join(__dirname, "..", "dist", "index.html"),
      protocol: "file:",
      slashes: true,
    });

  if (process.env.VITE_DEV_SERVER_URL) {
    mainWindow
      .loadURL(startUrl)
      .catch((err) => console.error("[electron] main loadURL error:", err));
  } else {
    mainWindow
      .loadURL(startUrl)
      .catch((err) => console.error("[electron] main loadFile error:", err));
  }

  mainWindow.once("ready-to-show", () => {
    // First, hide/close the splash if it's still around
    if (splashWindow) {
      splashWindow.close();
      splashWindow = null;
    }

    mainWindow.show();
  });

  mainWindow.on("closed", () => {
    mainWindow = null;
  });
}

function createProgressWindow() {
  const pwin = new BrowserWindow({
    width: 900,
    height: 600,
    minWidth: 700,
    minHeight: 420,
    title: "Run Progress",
    autoHideMenuBar: true,
    icon: iconPath || undefined,
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      sandbox: false,
    },
  });

  if (isDev) {
    const devUrl = "http://localhost:5173/?progress=1";
    pwin
      .loadURL(devUrl)
      .catch((err) => console.error("[electron] progress loadURL error:", err));
    pwin.webContents.openDevTools({ mode: "detach" });
  } else {
    const filePath = path.join(__dirname, "../dist/index.html");
    pwin
      .loadFile(filePath, { query: { progress: "1" } })
      .catch((err) => console.error("[electron] progress loadFile error:", err));
  }

  return pwin;
}

function createDocsWindow() {
  if (docsWindow && !docsWindow.isDestroyed()) {
    docsWindow.focus();
    return docsWindow;
  }

  docsWindow = new BrowserWindow({
    width: 900,
    height: 700,
    minWidth: 700,
    minHeight: 500,
    title: "Documentation",
    autoHideMenuBar: true,
    icon: iconPath || undefined,
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      sandbox: false,
    },
  });

  if (isDev) {
    const devUrl = "http://localhost:5173/?docs=1";
    docsWindow
      .loadURL(devUrl)
      .catch((err) => console.error("[electron] docs loadURL error:", err));
  } else {
    const filePath = path.join(__dirname, "../dist/index.html");
    docsWindow
      .loadFile(filePath, { query: { docs: "1" } })
      .catch((err) => console.error("[electron] docs loadFile error:", err));
  }

  docsWindow.on("closed", () => {
    docsWindow = null;
  });

  return docsWindow;
}

function resolveDocsDir() {
  if (isDev) {
    // in dev, assume docs/ sits at repo root (../.. from electron/)
    return path.resolve(__dirname, "..", "..", "docs");
  }
  // in production, bundle docs/ into the app’s resources
  return path.join(process.resourcesPath, "docs");
}

// ---------- CLI Resolution & Capabilities ----------

function resolveCli() {
  if (isDev) {
    const py = process.env.PYTHON || "python";
    const script = path.resolve(__dirname, "..", "..", "djf_avg_hourly.py");
    console.log("[electron] dev CLI:", py, script);
    return { cmd: py, baseArgs: ["-u", script], isPython: true };
  }
  const exe =
    process.platform === "win32" ? "djf_avg_hourly.exe" : "djf_avg_hourly";
  const full = path.join(process.resourcesPath, "bin", exe);
  console.log("[electron] prod CLI:", full);
  return { cmd: full, baseArgs: [], isPython: false };
}

function parseUsageFlags(text) {
  const set = new Set();
  const re = /--[a-z0-9-]+/gi;
  let m;
  while ((m = re.exec(text)) !== null) set.add(m[0]);
  return set;
}

function buildCapsFromSet(flagSet) {
  const has = (f) => flagSet.has(f);
  return {
    units: has("--units"),
    excelMode: has("--excel-mode"),
    hourlyMode: has("--hourly-mode"),
    fillMissing: has("--fill-missing"),
    interpLimit: has("--interp-limit-hours"),
    minHourlyCoverage: has("--min-hourly-coverage"),
    sitesCsv: has("--sites-csv"),
    excelOut: has("--excel-out"),
    alwaysWrite: has("--always-write"),

    maxSearchRadiusKm: has("--max-search-radius-km"),
    forceAnyDistance: has("--force-any-distance"),
    maxCandidates: has("--max-candidates"),
    suggestTop: has("--suggest-top"),

    autoEIA: has("--auto-eia860"),
    eiaYear: has("--eia860-year"),
    eiaRefreshDays: has("--eia-refresh-days"),
    autoNERC: has("--auto-nerc"),
    nercRefreshDays: has("--nerc-refresh-days"),
    nercMatrixPath: has("--nerc-matrix-path"),
    nercMatrixUrl: has("--nerc-matrix-url"),
    eiaPlantUrl: has("--eia-plant-url"),

    dataDir: has("--data-dir"),
    debugDir: has("--debug-dir"),

    goNcr: has("--go-ncr"),
    goName: has("--go-name"),

    promptOnNoStation: has("--prompt-on-no-station"),
    autoChooseBest: has("--auto-choose-best"),
    emitSuggestionsCsv: has("--emit-suggestions-csv"),
    emitSuggestionsJsonl: has("--emit-suggestions-jsonl"),
  };
}

function detectCapabilities() {
  if (cachedCaps) return cachedCaps;
  const { cmd, baseArgs } = resolveCli();

  const tryHelp = (flag) => {
    const out = spawnSync(cmd, [...baseArgs, flag], { encoding: "utf8" });
    const text = `${out.stdout || ""}\n${out.stderr || ""}`;
    return text;
  };

  let text = tryHelp("--help");
  if (!text.trim()) text = tryHelp("-h");

  let flags = parseUsageFlags(text);
  if (flags.size === 0) {
    [
      "--years-start",
      "--years-end",
      "--sites-csv",
      "--excel-out",
      "--excel-mode",
      "--units",
      "--hourly-mode",
      "--fill-missing",
      "--interp-limit-hours",
      "--min-hourly-coverage",
      "--max-search-radius-km",
      "--force-any-distance",
      "--max-candidates",
      "--suggest-top",
      "--nerc-matrix-path",
      "--nerc-matrix-url",
      "--eia-plant-url",
      "--always-write",
    ].forEach((f) => flags.add(f));
  }

  cachedCaps = buildCapsFromSet(flags);
  console.log("[electron] CLI capabilities detected:", cachedCaps);
  return cachedCaps;
}

function sanitizeYear4(v) {
  return String(v ?? "").replace(/\D/g, "").slice(-4);
}
function toYear(v) {
  const s = sanitizeYear4(v);
  return s ? parseInt(s, 10) : 0;
}

function normalizeArgs(args) {
  let units = args.units;
  if (!["F", "C", "both"].includes(units)) units = "F";

  let hourlyMode = args.hourlyMode;
  if (hourlyMode === "observed") hourlyMode = "native";
  if (!["interpolate", "native"].includes(hourlyMode)) hourlyMode = "interpolate";

  let excelMode = args.excelMode;
  if (excelMode === "tidy") excelMode = "single";
  if (!["tabs", "single", "form"].includes(excelMode)) excelMode = "form";

  return {
    yearsStart: toYear(args.yearsStart),
    yearsEnd: toYear(args.yearsEnd),
    units,
    hourlyMode,
    excelMode,

    autoEIA860: !!args.autoEIA860,
    eiaYear: toYear(args.eiaYear),
    eiaRefreshDays: Number(args.eiaRefreshDays) || 7,

    autoNERC: !!args.autoNERC,
    nercRefreshDays: Number(args.nercRefreshDays) || 7,

    dataDir: args.dataDir || process.cwd(),
    interpLimitHours: Number(args.interpLimitHours) || 4,
    minHourlyCoverage: Number(args.minHourlyCoverage) || 0,
    excelOut: args.excelOut || "ECWT_Submission.xlsx",
    alwaysWrite: !!args.alwaysWrite,
    debugDir: args.debugDir || "./debug",

    goNcr: args.goNcr || "",
    goName: args.goName || "",

    sitesCsvPath: args.sitesCsvPath || "",

    siteName: args.siteName || "",
    siteLat: args.siteLat || "",
    siteLon: args.siteLon || "",
    sitePlantId: args.sitePlantId || "",
  };
}

function buildCliArgs(baseArgs, a, caps) {
  const v = [];

  v.push("--years-start", String(a.yearsStart));
  v.push("--years-end", String(a.yearsEnd));

  if (caps.sitesCsv && a.sitesCsvPath) v.push("--sites-csv", a.sitesCsvPath);
  if (caps.excelOut && a.excelOut) v.push("--excel-out", a.excelOut);
  if (caps.excelMode && a.excelMode) v.push("--excel-mode", a.excelMode);
  if (caps.units && a.units) v.push("--units", a.units);
  if (caps.hourlyMode && a.hourlyMode) v.push("--hourly-mode", a.hourlyMode);
  if (caps.interpLimit) v.push("--interp-limit-hours", String(a.interpLimitHours));
  if (caps.minHourlyCoverage)
    v.push("--min-hourly-coverage", String(a.minHourlyCoverage));
  if (caps.alwaysWrite && a.alwaysWrite) v.push("--always-write");

  if (caps.autoEIA && a.autoEIA860) v.push("--auto-eia860");
  if (caps.eiaYear && a.eiaYear) v.push("--eia860-year", String(a.eiaYear));
  if (caps.eiaRefreshDays)
    v.push("--eia-refresh-days", String(a.eiaRefreshDays));

  if (caps.autoNERC && a.autoNERC) v.push("--auto-nerc");
  if (caps.nercRefreshDays)
    v.push("--nerc-refresh-days", String(a.nercRefreshDays));

  if (caps.dataDir && a.dataDir) v.push("--data-dir", a.dataDir);
  if (caps.debugDir && a.debugDir) v.push("--debug-dir", a.debugDir);

  if (caps.goNcr && a.goNcr) v.push("--go-ncr", a.goNcr);
  if (caps.goName && a.goName) v.push("--go-name", a.goName);

  if (a.siteName) v.push("--site-name", a.siteName);
  if (a.siteLat) v.push("--site-lat", a.siteLat);
  if (a.siteLon) v.push("--site-lon", a.siteLon);
  if (a.sitePlantId) v.push("--site-plant-id", a.sitePlantId);

  return [...baseArgs, ...v];
}

function broadcast(channel, payload) {
  BrowserWindow.getAllWindows().forEach((w) => {
    try {
      w.webContents.send(channel, payload);
    } catch {
      // ignore
    }
  });
}

// ---------- IPC Handlers ----------

ipcMain.handle("get-supported-flags", async () => detectCapabilities());

ipcMain.handle("open-progress-window", async () => {
  createProgressWindow();
  return true;
});

ipcMain.handle("get-run-status", async () => lastStatus);

ipcMain.handle("choose-file", async (_evt, filters = []) => {
  const res = await dialog.showOpenDialog({ properties: ["openFile"], filters });
  return res.canceled ? null : res.filePaths[0];
});

// List docs from the docs/ folder
ipcMain.handle("list-docs", async () => {
  try {
    const docsDir = resolveDocsDir();
    const entries = await fs.promises.readdir(docsDir, { withFileTypes: true });

    const allowedExt = new Set([
      ".pdf",
      ".docx",
      ".doc",
      ".xlsx",
      ".xls",
      ".pptx",
      ".ppt",
      ".txt",
      ".md",
    ]);

    const docs = entries
      .filter((ent) => ent.isFile())
      .map((ent) => {
        const full = path.join(docsDir, ent.name);
        const ext = path.extname(ent.name).toLowerCase();
        if (!allowedExt.has(ext)) return null;
        return {
          name: ent.name,
          path: full,
        };
      })
      .filter(Boolean);

    return docs;
  } catch (e) {
    console.error("[electron] list-docs error:", e);
    throw e;
  }
});

// Open a specific doc via OS
ipcMain.handle("open-doc", async (_evt, filePath) => {
  if (!filePath) return { ok: false, message: "No filePath provided." };
  try {
    const res = await shell.openPath(filePath);
    if (res) {
      // non-empty string -> error message from Electron
      console.error("[electron] open-doc error:", res);
      return { ok: false, message: res };
    }
    return { ok: true };
  } catch (e) {
    console.error("[electron] open-doc exception:", e);
    return { ok: false, message: String(e) };
  }
});

// Open docs pop-out window
ipcMain.handle("open-docs-window", async () => {
  createDocsWindow();
  return true;
});

ipcMain.handle("start-run", async (_evt, rawArgs) => {
  const { cmd, baseArgs } = resolveCli();
  const caps = detectCapabilities();
  const args = normalizeArgs(rawArgs);
  const cliArgs = buildCliArgs(baseArgs, args, caps);

  const pretty = [cmd, ...cliArgs.map((a) => (/\s/.test(a) ? `"${a}"` : a))].join(
    " "
  );
  broadcast("run-log", `RUN: ${pretty}`);

  console.log("[electron] start-run -> spawning:");
  console.log("  CMD:", cmd);
  console.log("  ARGS:", cliArgs.join(" "));

  lastStatus = { status: "running" };
  broadcast("run-status", lastStatus);

  const env = {
    ...process.env,
    PYTHONUNBUFFERED: "1",
    DJF_UI: "electron",
    DJF_FORCE_FLUSH: "1",
    FORCE_COLOR: "1",
  };

  childProc = spawn(cmd, cliArgs, {
    cwd: process.cwd(),
    shell: false,
    windowsHide: true,
    stdio: ["ignore", "pipe", "pipe"],
    env,
  });

  childProc.stdout.setEncoding("utf8");
  childProc.stderr.setEncoding("utf8");

  const push = (buf, channel) => {
    const s = typeof buf === "string" ? buf : buf.toString("utf8");
    s.split(/\r?\n/).forEach((line) => {
      if (!line) return;
      broadcast(channel, line);

      const m = line.match(/PROGRESS:(\d{1,3})/);
      if (m) {
        broadcast(
          "run-progress-exact",
          Math.max(0, Math.min(100, parseInt(m[1], 10)))
        );
      }
      if (
        /(Validating|Loading|Downloaded|Fetching|Parsing|Reconciling|Querying|Interpolating|Computing|Building|Finalizing|Writing|Exporting)/i.test(
          line
        )
      ) {
        broadcast("run-progress");
        broadcast("run-status-text", line);
      }
    });
  };

  childProc.stdout.on("data", (b) => push(b, "run-log"));
  childProc.stderr.on("data", (b) => push(b, "run-error"));

  childProc.on("error", (err) => {
    console.error("[electron] spawn error:", err);
    broadcast("run-error", String(err));
    lastStatus = { status: "error", code: -1 };
    broadcast("run-status", lastStatus);
    childProc = null;
  });

  childProc.on("close", (code) => {
    console.log("[electron] process closed with code", code);
    lastStatus = { status: code === 0 ? "done" : "error", code };
    broadcast("run-status", lastStatus);
    childProc = null;
  });
});

ipcMain.handle("cancel-run", async () => {
  if (!childProc) return { ok: false, message: "No active run." };
  try {
    childProc.kill();
    if (process.platform === "win32" && childProc.pid) {
      execFile("taskkill", ["/PID", String(childProc.pid), "/T", "/F"], (err) => {
        if (err) console.warn("[electron] taskkill warning:", err.message);
      });
    }
    lastStatus = { status: "error", code: -2 };
    broadcast("run-status", lastStatus);
    broadcast("run-error", "Run cancelled by user.");
    childProc = null;
    return { ok: true };
  } catch (e) {
    return { ok: false, message: String(e) };
  }
});

// ---------- App Lifecycle ----------

app.whenReady().then(() => {
  // 1) Show splash ASAP
  createSplashWindow();

  // 2) Let the event loop breathe, then create the main window
  //    This small delay is just to stagger them; it doesn't add to the big startup cost.
  setTimeout(() => {
    createMainWindow();
  }, 150);

  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) {
      // On macOS, re-create main window only (no splash on re-activate)
      createMainWindow();
    }
  });
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") app.quit();
});

process.on("uncaughtException", (e) =>
  console.error("[electron] uncaughtException:", e)
);
process.on("unhandledRejection", (e) =>
  console.error("[electron] unhandledRejection:", e)
);
