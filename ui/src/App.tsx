import React, { useEffect, useMemo, useState } from "react";
import {
  Wand2,
  Play,
  RefreshCw,
  BookOpen,
  AlertTriangle,
  MapPin,
  FileSpreadsheet,
  Upload,
  MonitorPause,
  X,
  ExternalLink,
} from "lucide-react";
import { motion } from "framer-motion";

type HourlyMode = "interpolate" | "native";
type UnitsMode = "F" | "C" | "both";
type ExcelMode = "form" | "tidy";
type RunStatus = "idle" | "running" | "done" | "error";
type Caps = { [k: string]: boolean };

type DocEntry = {
  name: string;
  path: string;
};

declare global {
  interface Window {
    api?: {
      startRun: (opts: any) => Promise<void>;
      cancelRun: () => Promise<{ ok: boolean; message?: string }>;
      openProgressWindow: () => Promise<boolean>;
      getRunStatus: () => Promise<{ status: string; code?: number }>;
      onRunLog: (cb: (line: string) => void) => void;
      onRunError: (cb: (line: string) => void) => void;
      onRunProgress: (cb: () => void) => void;
      onRunProgressExact: (cb: (p: number) => void) => void;
      onRunStatus: (cb: (s: { status: string; code?: number }) => void) => void;
      onRunStatusText: (cb: (t: string) => void) => void;
      chooseFile?: (
        filters?: { name: string; extensions: string[] }[]
      ) => Promise<string | null>;
      getSupportedFlags?: () => Promise<Caps>;

      listDocs?: () => Promise<DocEntry[]>;
      openDoc?: (
        filePath: string
      ) => Promise<{ ok: boolean; message?: string }>;
      openDocsWindow?: () => Promise<boolean>;
    };
  }
}

const sanitizeYear4 = (v: string | number) =>
  String(v ?? "").replace(/\D/g, "").slice(-4);
const toIntYear = (v: string | number) => {
  const s = sanitizeYear4(v);
  return s ? parseInt(s, 10) : 0;
};
const toCliExcel = (m: ExcelMode) => (m === "tidy" ? "single" : m);
const baseName = (p: string) => p.replace(/^.*[\\/]/, "");

const DEFAULTS = {
  yearsStartStr: "2018",
  yearsEndStr: "2025",
  eiaYearStr: "2024",
  autoEIA860: true,
  eiaRefreshDays: 7,
  autoNERC: true,
  nercRefreshDays: 7,
  hourlyMode: "interpolate" as HourlyMode,
  interpLimitHours: 4,
  minHourlyCoverage: 0,
  excelMode: "form" as ExcelMode,
  units: "F" as UnitsMode,
  alwaysWrite: true,
  goNcr: "",
  goName: "",
  dataDir: ".",
  excelOut: "ECWT_Submission.xlsx",
  debugDir: "./debug",
};

function useRunWires(setters: {
  addLog: (l: string) => void;
  addErr: (e: string) => void;
  bump: () => void;
  setExact: (p: number) => void;
  setStatus: (s: RunStatus) => void;
  setStatusText: (t: string) => void;
}) {
  useEffect(() => {
    window.api?.onRunLog?.((line) =>
      setters.addLog(`${new Date().toLocaleTimeString()}  ${line}`)
    );
    window.api?.onRunError?.((line) => setters.addErr(line));
    window.api?.onRunProgress?.(() => setters.bump());
    window.api?.onRunProgressExact?.((p) => setters.setExact(p));
    window.api?.onRunStatus?.((s) => {
      if (s.status === "done") setters.setStatus("done");
      else if (s.status === "error") setters.setStatus("error");
      else if (s.status === "running") setters.setStatus("running");
    });
    window.api?.onRunStatusText?.((t) => setters.setStatusText(t));
  }, []);
}

function Card({
  children,
  title,
  subtitle,
  icon,
}: {
  children: React.ReactNode;
  title: string;
  subtitle?: string;
  icon?: React.ReactNode;
}) {
  return (
    <div className="rounded-2xl border border-neutral-200 dark:border-neutral-800 bg-white dark:bg-neutral-900">
      <div className="p-4 border-b border-neutral-200 dark:border-neutral-800 flex items-center gap-2">
        {icon}
        <div>
          <div className="text-lg font-semibold">{title}</div>
          {subtitle && (
            <div className="text-sm text-neutral-500 dark:text-neutral-400">
              {subtitle}
            </div>
          )}
        </div>
      </div>
      <div className="p-4">{children}</div>
    </div>
  );
}

function ProgressPanel(props: {
  status: RunStatus;
  statusText: string;
  progress: number;
  logs: string[];
  errors: string[];
  onCancel: () => void;
  detachable?: boolean;
}) {
  const pct =
    props.status === "running"
      ? props.progress
      : props.status === "done"
      ? 100
      : props.progress;
  return (
    <div className="rounded-2xl border border-neutral-200 dark:border-neutral-800 bg-white dark:bg-neutral-900">
      <div className="p-4 border-b border-neutral-200 dark:border-neutral-800 flex items-center justify-between">
        <div>
          <div className="text-lg font-semibold">Results & Export</div>
          <div className="text-sm text-neutral-500 dark:text-neutral-400">
            Progress and logs.
          </div>
        </div>
        {props.detachable && (
          <button
            className="px-3 py-1.5 rounded-lg border border-neutral-200 dark:border-neutral-800 bg-white dark:bg-neutral-900 hover:bg-neutral-50 dark:hover:bg-neutral-800"
            onClick={() => window.api?.openProgressWindow()}
            title="Open as separate window"
          >
            <ExternalLink className="inline h-4 w-4 mr-1" />
            Pop out
          </button>
        )}
      </div>
      <div className="p-4 space-y-3">
        <div className="w-full h-3 bg-neutral-200 dark:bg-neutral-800 rounded-full overflow-hidden">
          <div
            className="h-3 bg-neutral-900 dark:bg-neutral-100 transition-all"
            style={{ width: `${pct}%` }}
          />
        </div>
        <div className="text-xs text-neutral-500 dark:text-neutral-400 flex items-center gap-2">
          <span className="inline-block px-2 py-0.5 rounded-full border border-neutral-300 dark:border-neutral-700">
            {props.status.toUpperCase()}
          </span>
          {props.statusText && (
            <span className="truncate">• {props.statusText}</span>
          )}
          <span className="ml-auto">{pct}%</span>
        </div>

        <div className="flex gap-3">
          <button
            className="px-3 py-1.5 rounded-lg border border-neutral-200 dark:border-neutral-800 bg-white dark:bg-neutral-900 hover:bg-neutral-50 dark:hover:bg-neutral-800 disabled:opacity-50"
            onClick={props.onCancel}
            disabled={props.status !== "running"}
            title="Cancel run"
          >
            <MonitorPause className="inline h-4 w-4 mr-1" />
            Cancel
          </button>
        </div>

        <div className="max-h-56 overflow-auto rounded border border-neutral-200 dark:border-neutral-800 bg-neutral-50 dark:bg-neutral-950 p-3 text-xs text-neutral-800 dark:text-neutral-200">
          {props.logs.length === 0 ? (
            <div className="text-neutral-500 dark:text-neutral-500">
              Run logs will appear here …
            </div>
          ) : (
            props.logs.map((l, i) => <div key={i}>{l}</div>)
          )}
        </div>

        {props.errors.length > 0 && (
          <div className="rounded border border-red-300 dark:border-red-800 bg-red-50 dark:bg-red-950 p-3 text-red-800 dark:text-red-300 text-xs">
            {props.errors.map((e, i) => (
              <div key={i}>• {e}</div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

export default function App() {
  const [caps, setCaps] = useState<Caps>({});
  const [yearsStartStr, setYearsStartStr] = useState(DEFAULTS.yearsStartStr);
  const [yearsEndStr, setYearsEndStr] = useState(DEFAULTS.yearsEndStr);
  const [autoEIA860, setAutoEIA860] = useState(DEFAULTS.autoEIA860);
  const [eiaYearStr, setEiaYearStr] = useState(DEFAULTS.eiaYearStr);
  const [eiaRefreshDays, setEiaRefreshDays] = useState(DEFAULTS.eiaRefreshDays);
  const [autoNERC, setAutoNERC] = useState(DEFAULTS.autoNERC);
  const [nercRefreshDays, setNercRefreshDays] = useState(
    DEFAULTS.nercRefreshDays
  );
  const [hourlyMode, setHourlyMode] = useState<HourlyMode>(
    DEFAULTS.hourlyMode
  );
  const [interpLimitHours, setInterpLimitHours] = useState(
    DEFAULTS.interpLimitHours
  );
  const [minHourlyCoverage, setMinHourlyCoverage] = useState(
    DEFAULTS.minHourlyCoverage
  );
  const [excelMode, setExcelMode] = useState<ExcelMode>(DEFAULTS.excelMode);
  const [units, setUnits] = useState<UnitsMode>(DEFAULTS.units);
  const [alwaysWrite, setAlwaysWrite] = useState(DEFAULTS.alwaysWrite);
  const [goNcr, setGoNcr] = useState(DEFAULTS.goNcr);
  const [goName, setGoName] = useState(DEFAULTS.goName);
  const [dataDir, setDataDir] = useState(DEFAULTS.dataDir);
  const [excelOut, setExcelOut] = useState(DEFAULTS.excelOut);
  const [debugDir, setDebugDir] = useState(DEFAULTS.debugDir);
  const [sitesCsvPath, setSitesCsvPath] = useState<string | null>(null);

  // Manual single-site fields
  const [siteName, setSiteName] = useState("");
  const [siteLat, setSiteLat] = useState("");
  const [siteLon, setSiteLon] = useState("");
  const [sitePlantId, setSitePlantId] = useState("");

  const [status, setStatus] = useState<RunStatus>("idle");
  const [statusText, setStatusText] = useState<string>("");
  const [progress, setProgress] = useState(0);
  const [logs, setLogs] = useState<string[]>([]);
  const [errors, setErrors] = useState<string[]>([]);

  // App boot/loading state for initial IPC + UI spin-up
  const [booting, setBooting] = useState(true);

  // Docs data (used in docs pop-out window)
  const [docs, setDocs] = useState<DocEntry[]>([]);
  const [docsLoading, setDocsLoading] = useState(false);
  const [docsError, setDocsError] = useState<string | null>(null);

  const isProgressWindow =
    typeof window !== "undefined" &&
    new URLSearchParams(window.location.search).get("progress") === "1";

  const isDocsWindow =
    typeof window !== "undefined" &&
    new URLSearchParams(window.location.search).get("docs") === "1";

  useEffect(() => {
    // Initialize capabilities + last-known status, then mark app as ready
    const init = async () => {
      try {
        const capsPromise = window.api?.getSupportedFlags?.();
        const statusPromise = window.api?.getRunStatus?.();

        const [capsResult, statusResult] = await Promise.all([
          capsPromise,
          statusPromise,
        ]);

        if (capsResult) setCaps(capsResult);
        if (statusResult?.status) {
          setStatus((statusResult.status as RunStatus) || "idle");
        }
      } catch {
        setCaps({});
      } finally {
        setBooting(false);
      }
    };

    init();
  }, []);

    // Load docs automatically for the docs pop-out window
  useEffect(() => {
    if (!isDocsWindow) return;

    const api = window.api;
    if (!api) return;

    const load = async () => {
      setDocsLoading(true);
      setDocsError(null);
      try {
        const listDocs = api.listDocs;
        if (!listDocs) {
          // No docs support wired up; just stop cleanly
          setDocs([]);
          return;
        }

        const result = await listDocs();
        setDocs(result || []);
      } catch (e: any) {
        setDocsError(e?.message || "Unable to load docs.");
      } finally {
        setDocsLoading(false);
      }
    };

    void load();
  }, [isDocsWindow]);

  useRunWires({
    addLog: (l) => setLogs((prev) => [...prev, l]),
    addErr: (e) => setErrors((prev) => [...prev, e]),
    bump: () => setProgress((p) => Math.min(99, p + 5)),
    setExact: (p) => setProgress(Math.max(0, Math.min(100, p))),
    setStatus: (s) => setStatus(s),
    setStatusText: (t) => setStatusText(t),
  });

  const yearsStart = toIntYear(yearsStartStr);
  const yearsEnd = toIntYear(yearsEndStr);
  const eiaYear = toIntYear(eiaYearStr);

  const issues = useMemo(() => {
    const out: string[] = [];

    if (!yearsStart || !yearsEnd) {
      out.push("Enter 4-digit years (e.g., 2018, 2025).");
    }
    if (yearsStart > yearsEnd) {
      out.push("Start year must be ≤ End year.");
    }

    // Allow either Sites CSV OR manual site input
    const hasCsv = !!sitesCsvPath;
    const hasManual =
      siteName.trim() !== "" &&
      siteLat.trim() !== "" &&
      siteLon.trim() !== "";

    if (!hasCsv && !hasManual && !isProgressWindow) {
      out.push(
        "Either a Sites CSV must be selected, or manual site info (Name, Lat, Lon) must be entered."
      );
    }

    return out;
  }, [
    yearsStart,
    yearsEnd,
    sitesCsvPath,
    siteName,
    siteLat,
    siteLon,
    isProgressWindow,
  ]);

  async function pickSitesCsv() {
    const picked = await window.api?.chooseFile?.([
      { name: "CSV", extensions: ["csv"] },
    ]);
    if (picked) setSitesCsvPath(picked);
  }

  const previewCommand = () => {
    const bits: string[] = [];
    bits.push(
      `djf_avg_hourly --years-start ${yearsStart} --years-end ${yearsEnd}`
    );
    if (caps.sitesCsv && sitesCsvPath)
      bits.push(`--sites-csv "${sitesCsvPath}"`);
    if (caps.excelOut) bits.push(`--excel-out "${excelOut}"`);
    if (caps.excelMode) bits.push(`--excel-mode ${toCliExcel(excelMode)}`);
    if (caps.units) bits.push(`--units ${units}`);
    if (caps.hourlyMode) bits.push(`--hourly-mode ${hourlyMode}`);
    if (caps.interpLimit)
      bits.push(`--interp-limit-hours ${interpLimitHours}`);
    if (caps.minHourlyCoverage)
      bits.push(`--min-hourly-coverage ${minHourlyCoverage}`);
    if (caps.alwaysWrite && alwaysWrite) bits.push(`--always-write`);

    if (caps.autoEIA && autoEIA860) bits.push(`--auto-eia860`);
    if (caps.eiaYear && eiaYear) bits.push(`--eia860-year ${eiaYear}`);
    if (caps.eiaRefreshDays)
      bits.push(`--eia-refresh-days ${eiaRefreshDays}`);

    if (caps.autoNERC && autoNERC) bits.push(`--auto-nerc`);
    if (caps.nercRefreshDays)
      bits.push(`--nerc-refresh-days ${nercRefreshDays}`);

    if (caps.dataDir) bits.push(`--data-dir "${dataDir}"`);
    if (caps.debugDir) bits.push(`--debug-dir "${debugDir}"`);

    if (caps.goNcr && goNcr) bits.push(`--go-ncr "${goNcr}"`);
    if (caps.goName && goName) bits.push(`--go-name "${goName}"`);
    return bits.join(" ");
  };

  async function startRun() {
    if (isProgressWindow) return; // pop-out is view-only
    setStatus("running");
    setProgress(0);
    setLogs([]);
    setErrors([]);
    setStatusText("");

    if (!yearsStart || !yearsEnd) {
      setErrors((p) => [
        ...p,
        "Invalid year(s). Please enter 4-digit years.",
      ]);
      setStatus("error");
      return;
    }

    const hasCsv = !!sitesCsvPath;
    const hasManual =
      siteName.trim() !== "" &&
      siteLat.trim() !== "" &&
      siteLon.trim() !== "";

    if (!hasCsv && !hasManual) {
      setErrors((prev) => [
        ...prev,
        "Either a Sites CSV must be selected, or manual site info (Name, Lat, Lon) must be entered.",
      ]);
      setStatus("error");
      return;
    }

    setLogs((p) => [...p, `RUN: ${previewCommand()}`]);

    await window.api?.startRun?.({
      yearsStart,
      yearsEnd,
      autoEIA860,
      eiaYear,
      eiaRefreshDays,
      autoNERC,
      nercRefreshDays,
      hourlyMode,
      interpLimitHours,
      minHourlyCoverage,
      excelMode: toCliExcel(excelMode),
      units,
      alwaysWrite,
      goNcr,
      goName,
      dataDir,
      excelOut,
      debugDir,
      sitesCsvPath,
      siteName,
      siteLat,
      siteLon,
      sitePlantId,
    });
  }

  async function cancelRun() {
    await window.api?.cancelRun?.();
  }

  const canRun = issues.length === 0 && status !== "running";

  // ---------- Window variants ----------

  if (isProgressWindow) {
    return (
      <div className="min-h-screen bg-neutral-50 dark:bg-neutral-950 text-neutral-900 dark:text-neutral-100 p-4">
        <div className="mx-auto max-w-5xl">
          <div className="flex items-center justify-between mb-3">
            <div className="flex items-center gap-3">
              <div className="grid h-10 w-10 place-content-center rounded-2xl bg-neutral-900 dark:bg-neutral-100 text-white dark:text-neutral-900">
                <Wand2 className="h-5 w-5" />
              </div>
              <div>
                <h1 className="text-xl font-semibold">Run Progress</h1>
                <p className="text-sm text-neutral-500 dark:text-neutral-400">
                  Detached window
                </p>
              </div>
            </div>
            <button
              className="px-3 py-1.5 rounded-lg border border-neutral-200 dark:border-neutral-800 bg-white dark:bg-neutral-900"
              onClick={() => window.close()}
            >
              <X className="inline h-4 w-4 mr-1" />
              Close
            </button>
          </div>
          <ProgressPanel
            status={status}
            statusText={statusText}
            progress={progress}
            logs={logs}
            errors={errors}
            onCancel={cancelRun}
          />
        </div>
      </div>
    );
  }

  if (isDocsWindow) {
    return (
      <div className="min-h-screen bg-neutral-50 dark:bg-neutral-950 text-neutral-900 dark:text-neutral-100 p-4">
        <div className="mx-auto max-w-4xl space-y-4">
          <div className="flex items-center justify-between mb-2">
            <div className="flex items-center gap-3">
              <div className="grid h-10 w-10 place-content-center rounded-2xl bg-neutral-900 dark:bg-neutral-100 text-white dark:text-neutral-900">
                <BookOpen className="h-5 w-5" />
              </div>
              <div>
                <h1 className="text-xl font-semibold">Documentation</h1>
                <p className="text-sm text-neutral-500 dark:text-neutral-400">
                  Local ECWT / EOP-012 supporting documents
                </p>
              </div>
            </div>
            <button
              className="px-3 py-1.5 rounded-lg border border-neutral-200 dark:border-neutral-800 bg-white dark:bg-neutral-900"
              onClick={() => window.close()}
            >
              <X className="inline h-4 w-4 mr-1" />
              Close
            </button>
          </div>

          <Card
            title="Docs"
            subtitle="Open local documentation files"
            icon={<BookOpen className="h-5 w-5" />}
          >
            <div className="space-y-3 text-sm">
              {docsLoading && (
                <div className="text-xs text-neutral-500 dark:text-neutral-400">
                  Loading documents…
                </div>
              )}
              {docsError && (
                <div className="text-xs text-red-600 dark:text-red-400">
                  {docsError}
                </div>
              )}
              {!docsLoading && !docsError && docs.length === 0 && (
                <div className="text-xs text-neutral-500 dark:text-neutral-400">
                  No documents found in the local <code>docs</code> folder.
                </div>
              )}
              {docs.length > 0 && (
                <ul className="space-y-1 text-xs">
                  {docs.map((doc) => (
                    <li
                      key={doc.path}
                      className="flex items-center justify-between gap-2"
                    >
                      <span className="truncate">{doc.name}</span>
                      <button
                        className="px-2 py-1 rounded border border-neutral-200 dark:border-neutral-700 text-xs bg-white dark:bg-neutral-900 hover:bg-neutral-50 dark:hover:bg-neutral-800"
                        onClick={async () => {
                          if (!window.api?.openDoc) return;
                          const res = await window.api.openDoc(doc.path);
                          if (!res?.ok && res?.message) {
                            console.error("openDoc error:", res.message);
                          }
                        }}
                      >
                        Open
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </Card>
        </div>
      </div>
    );
  }

  // ---------- Main window ----------

  return (
    <div className="min-h-screen bg-neutral-50 dark:bg-neutral-950 text-neutral-900 dark:text-neutral-100 relative">
      {/* Top app bar */}
      <header className="sticky top-0 z-30 border-b border-neutral-200 dark:border-neutral-800 bg-white/80 dark:bg-neutral-900/80 backdrop-blur">
        <div className="mx-auto max-w-7xl px-4 py-3 flex items-center justify-between">
          <div className="flex items-center gap-3">
            <motion.div
              initial={{ scale: 0.9, opacity: 0 }}
              animate={{ scale: 1, opacity: 1 }}
            >
              <div className="h-10 w-10 rounded-2xl overflow-hidden bg-white dark:bg-neutral-900 flex items-center justify-center border border-neutral-200 dark:border-neutral-800">
                <img
                  src="/ecwt-logo.png"
                  alt="ECWT"
                  className="max-h-8 max-w-8 object-contain"
                />
              </div>
            </motion.div>
            <div>
              <h1 className="text-xl font-semibold">
                Average Hourly Weather Tool
              </h1>
              <p className="text-sm text-neutral-500 dark:text-neutral-400">
                Technician &amp; Compliance UI
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <button
              className="px-3 py-1.5 rounded-lg border border-neutral-200 dark:border-neutral-800 bg-white dark:bg-neutral-900"
              onClick={() => window.api?.openDocsWindow?.()}
              title="Open documentation window"
            >
              <BookOpen className="inline h-4 w-4 mr-1" />
              Docs
            </button>
            <button
              className="px-3 py-1.5 rounded-lg border border-neutral-200 dark:border-neutral-800 bg-white dark:bg-neutral-900"
              onClick={() => {
                setYearsStartStr(DEFAULTS.yearsStartStr);
                setYearsEndStr(DEFAULTS.yearsEndStr);
                setAutoEIA860(DEFAULTS.autoEIA860);
                setEiaYearStr(DEFAULTS.eiaYearStr);
                setEiaRefreshDays(DEFAULTS.eiaRefreshDays);
                setAutoNERC(DEFAULTS.autoNERC);
                setNercRefreshDays(DEFAULTS.nercRefreshDays);
                setHourlyMode(DEFAULTS.hourlyMode);
                setInterpLimitHours(DEFAULTS.interpLimitHours);
                setMinHourlyCoverage(DEFAULTS.minHourlyCoverage);
                setExcelMode(DEFAULTS.excelMode);
                setUnits(DEFAULTS.units);
                setAlwaysWrite(DEFAULTS.alwaysWrite);
                setGoNcr("");
                setGoName("");
                setDataDir(".");
                setExcelOut(DEFAULTS.excelOut);
                setDebugDir(DEFAULTS.debugDir);
                setSitesCsvPath(null);
                setSiteName("");
                setSiteLat("");
                setSiteLon("");
                setSitePlantId("");
                setLogs([]);
                setErrors([]);
                setProgress(0);
                setStatus("idle");
                setStatusText("");
              }}
            >
              <RefreshCw className="inline h-4 w-4 mr-1" />
              Reset
            </button>
          </div>
        </div>
      </header>

      {/* Main layout */}
      <main className="mx-auto grid max-w-7xl grid-cols-1 gap-6 px-4 py-6 lg:grid-cols-3">
        <section className="lg:col-span-2 space-y-6">
          <Card title="Setup" subtitle="Fill in the basics.">
            <div className="space-y-4">
              <div className="grid md:grid-cols-2 gap-4">
                <div>
                  <label className="text-sm">GO NCR</label>
                  <input
                    className="mt-1 w-full border border-neutral-200 dark:border-neutral-800 rounded-lg px-3 py-2 bg-white dark:bg-neutral-900"
                    value={goNcr}
                    onChange={(e) => setGoNcr(e.target.value)}
                    placeholder="NCR-12345"
                  />
                </div>
                <div>
                  <label className="text-sm">GO Name</label>
                  <input
                    className="mt-1 w-full border border-neutral-200 dark:border-neutral-800 rounded-lg px-3 py-2 bg-white dark:bg-neutral-900"
                    value={goName}
                    onChange={(e) => setGoName(e.target.value)}
                    placeholder="Acciona Energy US Global LLC"
                  />
                </div>
              </div>

              {/* Sites CSV + manual single-site */}
              <div className="space-y-3">
                {/* Row: Sites CSV + buttons */}
                <div className="grid md:grid-cols-[1fr_auto_auto] gap-3 items-end">
                  <div>
                    <label className="text-sm">Sites CSV</label>
                    <input
                      className="mt-1 w-full border border-neutral-200 dark:border-neutral-800 rounded-lg px-3 py-2 bg-white dark:bg-neutral-900"
                      value={sitesCsvPath ? sitesCsvPath : ""}
                      placeholder="Select a sites.csv file…"
                      readOnly
                      title={sitesCsvPath || ""}
                    />
                    {sitesCsvPath && (
                      <div className="text-xs text-neutral-500 dark:text-neutral-400 mt-1">
                        Selected:{" "}
                        <span className="font-medium">
                          {baseName(sitesCsvPath)}
                        </span>
                      </div>
                    )}
                  </div>
                  <button
                    type="button"
                    className="h-10 px-3 rounded-lg border border-neutral-200 dark:border-neutral-800 bg-white dark:bg-neutral-900 hover:bg-neutral-50 dark:hover:bg-neutral-800"
                    onClick={pickSitesCsv}
                  >
                    <Upload className="inline h-4 w-4 mr-1" />
                    Browse…
                  </button>
                  <button
                    type="button"
                    className="h-10 px-3 rounded-lg border border-neutral-200 dark:border-neutral-800 bg-white dark:bg-neutral-900 hover:bg-neutral-50 dark:hoverbg-neutral-800 disabled:opacity-50"
                    disabled={!sitesCsvPath}
                    onClick={() => setSitesCsvPath(null)}
                  >
                    Clear
                  </button>
                </div>

                <div className="border-t border-neutral-200 dark:border-neutral-800" />

                {/* Full-width manual site entry */}
                <div className="grid gap-2">
                  <div className="text-sm font-medium">
                    Or enter a single site manually
                  </div>
                  <div className="grid md:grid-cols-4 gap-3">
                    <div>
                      <label className="text-xs text-neutral-600 dark:text-neutral-400">
                        Site Name
                      </label>
                      <input
                        className="w-full rounded-lg border border-neutral-200 dark:border-neutral-800 bg-white dark:bg-neutral-900 px-2 py-1 text-sm"
                        value={siteName}
                        onChange={(e) => setSiteName(e.target.value)}
                        placeholder="e.g., Palmas Wind"
                      />
                    </div>
                    <div>
                      <label className="text-xs text-neutral-600 dark:text-neutral-400">
                        Latitude
                      </label>
                      <input
                        className="w-full rounded-lg border border-neutral-200 dark:border-neutral-800 bg-white dark:bg-neutral-900 px-2 py-1 text-sm"
                        value={siteLat}
                        onChange={(e) => setSiteLat(e.target.value)}
                        placeholder="26.1656"
                      />
                    </div>
                    <div>
                      <label className="text-xs text-neutral-600 dark:text-neutral-400">
                        Longitude
                      </label>
                      <input
                        className="w-full rounded-lg border border-neutral-200 dark:border-neutral-800 bg-white dark:bg-neutral-900 px-2 py-1 text-sm"
                        value={siteLon}
                        onChange={(e) => setSiteLon(e.target.value)}
                        placeholder="-97.7548"
                      />
                    </div>
                    <div>
                      <label className="text-xs text-neutral-600 dark:text-neutral-400">
                        Plant ID (optional)
                      </label>
                      <input
                        className="w-full rounded-lg border border-neutral-200 dark:border-neutral-800 bg-white dark:bg-neutral-900 px-2 py-1 text-sm"
                        value={sitePlantId}
                        onChange={(e) => setSitePlantId(e.target.value)}
                        placeholder="EIA Plant ID"
                      />
                    </div>
                  </div>
                  <p className="text-xs text-neutral-500 dark:text-neutral-400">
                    If a Sites CSV is not selected, the tool will run using the
                    manual site information above.
                  </p>
                </div>
              </div>

              <div className="grid md:grid-cols-3 gap-4">
                <div>
                  <label className="text-sm">Start Year</label>
                  <input
                    inputMode="numeric"
                    pattern="\d*"
                    maxLength={4}
                    className="mt-1 w-full border border-neutral-200 dark:border-neutral-800 rounded-lg px-3 py-2 bg-white dark:bg-neutral-900"
                    value={yearsStartStr}
                    onChange={(e) =>
                      setYearsStartStr(sanitizeYear4(e.target.value))
                    }
                  />
                </div>
                <div>
                  <label className="text-sm">End Year</label>
                  <input
                    inputMode="numeric"
                    pattern="\d*"
                    maxLength={4}
                    className="mt-1 w-full border border-neutral-200 dark:border-neutral-800 rounded-lg px-3 py-2 bg-white dark:bg-neutral-900"
                    value={yearsEndStr}
                    onChange={(e) =>
                      setYearsEndStr(sanitizeYear4(e.target.value))
                    }
                  />
                </div>
                <div>
                  <label className="text-sm">Units</label>
                  <select
                    className="mt-1 w-full border border-neutral-200 dark:border-neutral-800 rounded-lg px-3 py-2 bg-white dark:bg-neutral-900"
                    value={units}
                    onChange={(e) => setUnits(e.target.value as UnitsMode)}
                  >
                    <option value="F">Imperial (°F)</option>
                    <option value="C">Metric (°C)</option>
                    <option value="both">Both</option>
                  </select>
                </div>
              </div>

              <div className="grid md:grid-cols-3 gap-4">
                <div>
                  <label className="text-sm">Hourly Mode</label>
                  <select
                    className="mt-1 w-full border border-neutral-200 dark:border-neutral-800 rounded-lg px-3 py-2 bg-white dark:bg-neutral-900"
                    value={hourlyMode}
                    onChange={(e) =>
                      setHourlyMode(e.target.value as HourlyMode)
                    }
                  >
                    <option value="interpolate">Interpolate (fill gaps)</option>
                    <option value="native">Observed (native)</option>
                  </select>
                </div>
                <div>
                  <label className="text-sm">Interpolation Limit (h)</label>
                  <input
                    type="number"
                    className="mt-1 w-full border border-neutral-200 dark:border-neutral-800 rounded-lg px-3 py-2 bg-white dark:bg-neutral-900"
                    value={interpLimitHours}
                    onChange={(e) =>
                      setInterpLimitHours(parseInt(e.target.value || "0"))
                    }
                  />
                </div>
                <div>
                  <label className="text-sm">Min Hourly Coverage (%)</label>
                  <input
                    type="number"
                    className="mt-1 w-full border border-neutral-200 dark:border-neutral-800 rounded-lg px-3 py-2 bg-white dark:bg-neutral-900"
                    value={minHourlyCoverage}
                    onChange={(e) =>
                      setMinHourlyCoverage(parseInt(e.target.value || "0"))
                    }
                  />
                </div>
              </div>

              <div className="grid md:grid-cols-3 gap-4">
                <div>
                  <label className="text-sm">Excel Mode</label>
                  <select
                    className="mt-1 w-full border border-neutral-200 dark:border-neutral-800 rounded-lg px-3 py-2 bg-white dark:bg-neutral-900"
                    value={excelMode}
                    onChange={(e) =>
                      setExcelMode(e.target.value as ExcelMode)
                    }
                  >
                    <option value="form">NERC ECWT Form</option>
                    <option value="tidy">Tidy (CLI: single)</option>
                  </select>
                </div>
                <div>
                  <label className="text-sm">Excel Filename</label>
                  <input
                    className="mt-1 w-full border border-neutral-200 dark:border-neutral-800 rounded-lg px-3 py-2 bg-white dark:bg-neutral-900"
                    value={excelOut}
                    onChange={(e) => setExcelOut(e.target.value)}
                  />
                </div>
                <div className="flex items-center gap-2 pt-6">
                  <input
                    id="alwaysWrite"
                    type="checkbox"
                    checked={alwaysWrite}
                    onChange={(e) => setAlwaysWrite(e.target.checked)}
                    disabled={!caps.alwaysWrite}
                  />
                  <label htmlFor="alwaysWrite" className="text-sm">
                    Always overwrite
                  </label>
                </div>
              </div>

              {issues.length > 0 && (
                <div className="rounded-xl border border-amber-300 dark:border-amber-800 bg-amber-50 dark:bg-amber-950 p-3 text-amber-800 dark:text-amber-300">
                  <div className="font-medium text-sm flex items-center gap-2">
                    <AlertTriangle className="h-4 w-4" /> Please review
                  </div>
                  <ul className="mt-1 list-disc list-inside text-sm">
                    {issues.map((i, k) => (
                      <li key={k}>{i}</li>
                    ))}
                  </ul>
                </div>
              )}

              <div className="flex items-center justify-between">
                <div className="text-xs text-neutral-500 dark:text-neutral-400">
                  Outputs: {excelMode === "form" ? excelOut : "tidy.csv"}
                </div>
                <div className="flex gap-2">
                  <button
                    className="px-3 py-1.5 rounded-lg border border-neutral-200 dark:border-neutral-800 bg-white dark:bg-neutral-900"
                    onClick={() => window.api?.openProgressWindow()}
                    title="Open detached progress window"
                  >
                    <ExternalLink className="inline h-4 w-4 mr-1" />
                    Progress Window
                  </button>
                  <button
                    disabled={!canRun}
                    className={`px-3 py-1.5 rounded-lg text-white ${
                      canRun
                        ? "bg-neutral-900 dark:bg-neutral-100 dark:text-neutral-900"
                        : "bg-neutral-400 cursor-not-allowed"
                    }`}
                    onClick={startRun}
                  >
                    <Play className="inline h-4 w-4 mr-1" />
                    Run
                  </button>
                </div>
              </div>
            </div>
          </Card>

          <ProgressPanel
            status={status}
            statusText={statusText}
            progress={progress}
            logs={logs}
            errors={errors}
            onCancel={async () => cancelRun()}
            detachable
          />

          <Card
            title="Site & Plant Reconciliation"
            subtitle="Quick sanity snapshot."
            icon={<MapPin className="h-5 w-5" />}
          >
            <div className="grid md:grid-cols-3 gap-3 text-sm">
              <div className="border border-neutral-200 dark:border-neutral-800 rounded-xl p-3">
                <div className="font-medium">Sites.csv</div>
                <div className="text-xs text-neutral-500 dark:text-neutral-400">
                  {sitesCsvPath ? "Selected" : "Not provided"}
                </div>
              </div>
              <div className="border border-neutral-200 dark:border-neutral-800 rounded-xl p-3">
                <div className="font-medium">EIA-860</div>
                <div className="text-xs text-neutral-500 dark:text-neutral-400">
                  {autoEIA860 ? `Auto (Year ${eiaYear || "—"})` : "Manual"}
                </div>
              </div>
              <div className="border border-neutral-200 dark:border-neutral-800 rounded-xl p-3">
                <div className="font-medium">NERC Registry</div>
                <div className="text-xs text-neutral-500 dark:text-neutral-400">
                  {autoNERC ? `Auto (≤ ${nercRefreshDays}d)` : "Manual"}
                </div>
              </div>
            </div>
          </Card>
        </section>

        <aside className="space-y-6">
          <Card
            title="Quick Start"
            subtitle=""
            icon={<BookOpen className="h-5 w-5" />}
          >
            <ol className="list-decimal list-inside mt-2 space-y-1 text-sm">
              <li>Enter GO NCR/Name (optional)</li>
              <li>Pick Start/End Years (4 digits)</li>
              <li>Pick Sites CSV or enter a single site</li>
              <li>Use Interpolate (4h) for gaps</li>
              <li>Run, then open Excel</li>
            </ol>
            <div className="mt-3 text-sm text-neutral-600 dark:text-neutral-400">
              <div className="font-medium">Notes</div>
              <ul className="list-disc list-inside text-xs">
                <li>UI only passes flags your CLI supports.</li>
                <li>
                  If your CLI prints <code>PROGRESS:0..100</code> we’ll use it
                  for exact progress.
                </li>
              </ul>
            </div>
          </Card>

          <Card
            title="CLI Preview"
            subtitle=""
            icon={<FileSpreadsheet className="h-5 w-5" />}
          >
            <pre className="mt-2 text-xs bg-neutral-50 dark:bg-neutral-950 border border-neutral-200 dark:border-neutral-800 rounded p-2 overflow-auto">
              {`${previewCommand()}`}
            </pre>
          </Card>

          {/* Overview always visible */}
          <Card
            title="Overview"
            subtitle="ECWT / EOP-012 workflow"
            icon={<BookOpen className="h-5 w-5" />}
          >
            <div className="space-y-2 text-sm">
              <p className="text-neutral-600 dark:text-neutral-300">
                This tool automates the ECWT climate data portion of the EOP-012
                cold-weather assessment:
              </p>
              <ul className="list-disc list-inside text-xs space-y-1 text-neutral-600 dark:text-neutral-300">
                <li>
                  Uses NOAA ISD hourly data to compute DJF hourly temperature
                  distributions.
                </li>
                <li>
                  Selects the nearest suitable station per site (with gap
                  filling / interpolation as configured).
                </li>
                <li>
                  Computes the Extreme Cold Weather Temperature (ECWT) for each
                  site.
                </li>
                <li>
                  Recreates the NERC ECWT worksheet structure and populates it
                  with calculated values for submission.
                </li>
                <li>
                  Supports both CSV-driven multi-site runs and single-site
                  manual entry.
                </li>
              </ul>
              <p className="mt-2 text-xs text-neutral-500 dark:text-neutral-400">
                For detailed procedure and RSAW narrative, refer to the
                supporting documents in the Docs window and the Instructions
                sheet in the generated workbook.
              </p>
            </div>
          </Card>
        </aside>
      </main>

      {/* Initial loading overlay */}
      {booting && (
        <div className="fixed inset-0 z-40 flex items-center justify-center bg-neutral-50/80 dark:bg-neutral-950/80">
          <div className="flex flex-col items-center gap-3 p-4 rounded-2xl border border-neutral-200 dark:border-neutral-800 bg-white dark:bg-neutral-900 shadow-lg">
            <div className="h-10 w-10 border-4 border-neutral-300 border-t-neutral-900 dark:border-neutral-700 dark:border-t-neutral-100 rounded-full animate-spin" />
            <div className="text-sm text-neutral-600 dark:text-neutral-300">
              Initializing ECWT tool…
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
