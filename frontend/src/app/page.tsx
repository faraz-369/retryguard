"use client";

import {
  Activity,
  ArrowRight,
  ArrowLeftRight,
  ArrowUpRight,
  Atom,
  BookOpen,
  Bot,
  Braces,
  Check,
  ChevronDown,
  ChevronRight,
  CircleHelp,
  Clock3,
  CreditCard,
  Download,
  ExternalLink,
  FileCode2,
  FlaskConical,
  Gauge,
  GitBranch,
  History,
  Layers3,
  Link2,
  LoaderCircle,
  LockKeyhole,
  Menu,
  Play,
  Radio,
  RefreshCw,
  Search,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Terminal,
  Wand2,
  Wrench,
  X,
  Zap,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";
import type {
  BuilderScenario,
  ExecutionEvent,
  ExperimentReport,
  ExperimentResponse,
  ExperimentSummary,
  HealthResponse,
  RunResult,
  SavedExperiment,
  Scenario,
  ScenarioDetail,
  StorageInfo,
} from "@/lib/types";
import { POLICIES, errorDetail, prettyPolicy, readJson, timeAgo } from "@/lib/shared";
import { HistoryPanel } from "@/components/HistoryPanel";
import { RunCompare } from "@/components/RunCompare";
import { ScenarioBlueprint } from "@/components/ScenarioBlueprint";
import { ScenarioBuilder } from "@/components/ScenarioBuilder";

const REPO_URL = "https://github.com/faraz-369/retryguard";
const DEMO_SCENARIO = "payment_timeout_after_commit";
const MAX_TRIALS = 25;

const SIMULATED_POLICIES = POLICIES.filter((policy) => policy.agent === "simulated").map((policy) => policy.id as string);
const LLM_POLICIES = POLICIES.filter((policy) => policy.agent === "llm").map((policy) => policy.id as string);
// Mirrors RETRYGUARD_LLM_MAX_RUNS_PER_JOB on the API (free LLM tiers are rate limited).
const LLM_MAX_RUNS_PER_JOB = 4;

function isLlmPolicy(policy: string) {
  return LLM_POLICIES.includes(policy);
}

type ApiStatus = "checking" | "waking" | "online" | "offline" | "not_configured";
type Notice = { tone: "error" | "success"; text: string } | null;
type RunConfig = { scenarioId: string; policies: string[]; trials: number; seed: number; custom?: BuilderScenario; customDetail?: ScenarioDetail };
type LlmInfo = { configured: boolean; provider?: string; model?: string; remaining_requests_today?: number } | null;
type JobView = {
  job_id: string;
  status: "queued" | "running" | "succeeded" | "failed";
  progress: { completed: number; total: number };
  result: ExperimentResponse | null;
  error: string | null;
};

const STATUS_COPY: Record<ApiStatus, { label: string; tone: "good" | "warn" | "bad" }> = {
  checking: { label: "CHECKING", tone: "warn" },
  waking: { label: "WAKING UP", tone: "warn" },
  online: { label: "ONLINE", tone: "good" },
  offline: { label: "OFFLINE", tone: "bad" },
  not_configured: { label: "NOT CONFIGURED", tone: "bad" },
};

function formatDuration(value: number) {
  return value < 1 ? `${value.toFixed(2)} ms` : `${value.toFixed(1)} ms`;
}

function percent(value: number) {
  return `${Math.round(value * 100)}%`;
}

function downloadJson(filename: string, data: unknown) {
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.click();
  URL.revokeObjectURL(url);
}

/** Polls /health until the backend answers. Free hosts can take ~1 minute to wake. */
function useApiHealth() {
  const [status, setStatus] = useState<ApiStatus>("checking");
  const [version, setVersion] = useState<string | null>(null);
  const [llm, setLlm] = useState<LlmInfo>(null);
  const [storage, setStorage] = useState<StorageInfo | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let cancelled = false;
    async function probe() {
      const deadline = Date.now() + 120_000;
      while (!cancelled) {
        const slow = window.setTimeout(() => {
          if (!cancelled) setStatus("waking");
        }, 3_000);
        try {
          const response = await fetch("/api/backend/health", { cache: "no-store" });
          const payload = await readJson(response);
          if (cancelled) return;
          if (response.ok && payload.status === "ok") {
            setVersion((payload as unknown as HealthResponse).version ?? null);
            setLlm((payload.llm as LlmInfo) ?? null);
            setStorage((payload as unknown as HealthResponse).storage ?? null);
            setStatus("online");
            return;
          }
          if (payload.code === "not_configured") {
            setStatus("not_configured");
            return;
          }
        } catch {
          // Network error: keep waiting until the deadline.
        } finally {
          window.clearTimeout(slow);
        }
        if (cancelled) return;
        if (Date.now() > deadline) {
          setStatus("offline");
          return;
        }
        setStatus("waking");
        await new Promise((resolve) => window.setTimeout(resolve, 4_000));
      }
    }
    void probe();
    return () => {
      cancelled = true;
    };
  }, [attempt]);

  const retry = useCallback(() => {
    setStatus("checking");
    setAttempt((value) => value + 1);
  }, []);

  return { status, version, llm, storage, retry };
}

export default function Home() {
  const { status: apiStatus, version, llm, storage, retry: retryHealth } = useApiHealth();
  const [policyAvailability, setPolicyAvailability] = useState<Record<string, boolean>>({});
  const [jobProgress, setJobProgress] = useState<{ completed: number; total: number; status: string } | null>(null);
  const [scenarios, setScenarios] = useState<Scenario[]>([]);
  const [scenarioDetails, setScenarioDetails] = useState<Record<string, ScenarioDetail>>({});
  const [selectedScenario, setSelectedScenario] = useState("");
  const [selectedPolicies, setSelectedPolicies] = useState<string[]>(["none", "retry", "state_aware"]);
  const [trials, setTrials] = useState(3);
  const [seed, setSeed] = useState(7);
  const [results, setResults] = useState<RunResult[]>([]);
  const [report, setReport] = useState<ExperimentReport | null>(null);
  const [lastConfig, setLastConfig] = useState<RunConfig | null>(null);
  const [activeRunId, setActiveRunId] = useState<string | null>(null);
  const [expandedEvent, setExpandedEvent] = useState<string | null>(null);
  const [experimentCount, setExperimentCount] = useState(0);
  const [loadingScenarios, setLoadingScenarios] = useState(true);
  const [running, setRunning] = useState(false);
  const [notice, setNotice] = useState<Notice>(null);
  const [activeNav, setActiveNav] = useState("Overview");
  const [mobileNav, setMobileNav] = useState(false);
  const [search, setSearch] = useState("");
  const [history, setHistory] = useState<ExperimentSummary[]>([]);
  const [historyTotal, setHistoryTotal] = useState(0);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [activeExperimentId, setActiveExperimentId] = useState<string | null>(null);
  const [savedAt, setSavedAt] = useState<string | null>(null);
  const [compareRunId, setCompareRunId] = useState<string | null>(null);
  const [builderInitial, setBuilderInitial] = useState<BuilderScenario | null>(null);
  const [savedCustom, setSavedCustom] = useState<BuilderScenario | null>(null);
  const [traceLoading, setTraceLoading] = useState<string | null>(null);
  const [linkCopied, setLinkCopied] = useState(false);
  const [sharedChecked, setSharedChecked] = useState(false);

  const loadHistory = useCallback(async () => {
    setHistoryLoading(true);
    try {
      const response = await fetch("/api/backend/experiments?limit=12", { cache: "no-store" });
      if (!response.ok) return;
      const payload = (await response.json()) as { items: ExperimentSummary[]; total: number };
      setHistory(payload.items);
      setHistoryTotal(payload.total);
    } catch {
      // History is optional; the rest of the dashboard keeps working.
    } finally {
      setHistoryLoading(false);
    }
  }, []);

  const loadScenarios = useCallback(async () => {
    setLoadingScenarios(true);
    try {
      const response = await fetch("/api/backend/scenarios", { cache: "no-store" });
      const payload = await readJson(response);
      if (!response.ok) throw new Error(errorDetail(payload, "Could not load scenarios."));
      const items = payload as unknown as Scenario[];
      setScenarios(items);
      const policyResponse = await fetch("/api/backend/policies", { cache: "no-store" });
      if (policyResponse.ok) {
        const list = (await policyResponse.json()) as Array<{ policy_id: string; available: boolean }>;
        setPolicyAvailability(Object.fromEntries(list.map((item) => [item.policy_id, item.available])));
      }
      setSelectedScenario((current) => current || items.find((item) => item.scenario_id === DEMO_SCENARIO)?.scenario_id || items[0]?.scenario_id || "");
      setNotice(null);
    } catch (error) {
      setNotice({ tone: "error", text: error instanceof Error ? error.message : "Could not connect to the API." });
    } finally {
      setLoadingScenarios(false);
    }
  }, []);

  useEffect(() => {
    if (apiStatus === "online") {
      void loadScenarios();
      void loadHistory();
    }
  }, [apiStatus, loadScenarios, loadHistory]);

  useEffect(() => {
    if (!selectedScenario || apiStatus !== "online" || scenarioDetails[selectedScenario]) return;
    let cancelled = false;
    async function loadDetail(id: string) {
      const response = await fetch(`/api/backend/scenarios/${encodeURIComponent(id)}`, { cache: "no-store" });
      if (!response.ok || cancelled) return;
      const detail = (await response.json()) as ScenarioDetail;
      if (!cancelled) setScenarioDetails((current) => ({ ...current, [id]: detail }));
    }
    void loadDetail(selectedScenario);
    return () => {
      cancelled = true;
    };
  }, [selectedScenario, apiStatus, scenarioDetails]);

  const selectedScenarioSummary = scenarios.find((item) => item.scenario_id === selectedScenario);
  const selectedDetail = scenarioDetails[selectedScenario];
  const filteredScenarios = scenarios.filter((scenario) => {
    const searchable = `${scenario.name} ${scenario.description} ${scenario.tags.join(" ")}`.toLowerCase();
    return searchable.includes(search.toLowerCase());
  });

  const activeResult = results.find((result) => result.run_id === activeRunId) ?? null;
  const compareResult = compareRunId ? results.find((result) => result.run_id === compareRunId) ?? null : null;
  const needsTrace = (run: RunResult | null) => !!run && run.event_count > 0 && run.events.length === 0;
  const successCount = results.filter((result) => result.success).length;
  const successRate = results.length ? Math.round((successCount / results.length) * 100) : 0;
  const violations = results.reduce((sum, result) => sum + result.invariant_violations.length, 0);
  const retries = results.reduce((sum, result) => sum + result.retries, 0);
  const totalEvents = results.reduce((sum, result) => sum + result.event_count, 0);
  const lastWasProbabilistic = lastConfig ? scenarioDetails[lastConfig.scenarioId]?.fault?.probability != null : false;

  const llmAvailable = LLM_POLICIES.every((policy) => policyAvailability[policy]);
  const selectedLlmCount = selectedPolicies.filter(isLlmPolicy).length;
  const llmRunsRequested = selectedLlmCount * trials;
  const llmOverLimit = llmRunsRequested > LLM_MAX_RUNS_PER_JOB;
  const shownPolicies = useMemo(
    () => POLICIES.filter((policy) => policy.agent === "simulated" || llmAvailable || results.some((row) => row.policy === policy.id)),
    [llmAvailable, results],
  );

  const policyStats = useMemo(() => shownPolicies.map((policy) => {
    const rows = results.filter((result) => result.policy === policy.id);
    const success = rows.length ? Math.round((rows.filter((row) => row.success).length / rows.length) * 100) : 0;
    const violationCount = rows.reduce((sum, row) => sum + row.invariant_violations.length, 0);
    const ci = report?.by_policy?.[policy.id]?.success_rate_ci95;
    return { ...policy, count: rows.length, success, violationCount, ci };
  }), [results, report, shownPolicies]);

  const insight = useMemo(() => {
    if (!results.length) return null;
    const retryStats = policyStats.find((item) => item.id === "retry");
    const stateStats = policyStats.find((item) => item.id === "state_aware");
    const llmStats = policyStats.find((item) => item.id === "llm");
    const llmLedgerStats = policyStats.find((item) => item.id === "llm_state_aware");
    if (llmStats?.count && llmLedgerStats?.count) {
      if (llmStats.violationCount > 0 && llmLedgerStats.violationCount === 0) {
        return `The real LLM agent broke ${llmStats.violationCount} invariant check${llmStats.violationCount === 1 ? "" : "s"} on its own. Given a ledger tool and idempotency guidance, it kept every invariant.`;
      }
      if (llmStats.violationCount === 0 && llmLedgerStats.violationCount === 0) {
        return "Both LLM agents kept every invariant in this run. Re-run with another seed, or compare with the simulated blind retry, to see how often that holds.";
      }
    }
    if (retryStats?.count && stateStats?.count && retryStats.violationCount > 0 && stateStats.violationCount === 0) {
      return `Blind retry "succeeded" but broke ${retryStats.violationCount} invariant check${retryStats.violationCount === 1 ? "" : "s"}. State-aware recovery reached the same goal with zero violations.`;
    }
    if (violations === 0 && successCount === results.length) return "Every run succeeded without breaking an invariant.";
    if (violations === 0) return "No invariants were broken. Failed runs stopped safely instead of corrupting state.";
    return `${violations} invariant violation${violations === 1 ? "" : "s"} recorded. Open a run below to see the exact event where it happened.`;
  }, [results, policyStats, violations, successCount]);

  async function runExperiment(config: RunConfig) {
    if (!config.scenarioId && !config.custom) {
      setNotice({ tone: "error", text: "Choose a scenario before running an experiment." });
      return;
    }
    if (!config.policies.length) {
      setNotice({ tone: "error", text: "Select at least one recovery policy." });
      return;
    }
    setRunning(true);
    setNotice(null);
    const body = JSON.stringify({
      ...(config.custom ? { custom_scenario: config.custom } : { scenario_ids: [config.scenarioId] }),
      policies: config.policies,
      trials: config.trials,
      seed: config.seed,
      include_events: true,
    });
    try {
      let experiment: ExperimentResponse;
      if (config.policies.some(isLlmPolicy)) {
        // LLM runs are rate limited, so they run as a background job that we poll.
        const created = await fetch("/api/backend/jobs", { method: "POST", headers: { "Content-Type": "application/json" }, body });
        const createdPayload = await readJson(created);
        if (!created.ok) throw new Error(errorDetail(createdPayload, "Could not start the LLM experiment."));
        experiment = await pollJob(createdPayload as unknown as JobView);
      } else {
        const response = await fetch("/api/backend/experiments", { method: "POST", headers: { "Content-Type": "application/json" }, body });
        const payload = await readJson(response);
        if (!response.ok) throw new Error(errorDetail(payload, "Experiment failed to run."));
        experiment = payload as unknown as ExperimentResponse;
      }
      if (config.customDetail) {
        const detail = config.customDetail;
        setScenarioDetails((current) => ({ ...current, [detail.scenario_id]: detail }));
      }
      setResults(experiment.runs);
      setReport(experiment.report);
      setLastConfig({ ...config, scenarioId: config.customDetail?.scenario_id ?? config.scenarioId });
      setActiveExperimentId(experiment.report.experiment_id);
      setSavedAt(null);
      setSavedCustom(null);
      setCompareRunId(null);
      void loadHistory();
      setExperimentCount((count) => count + 1);
      // Open the most interesting run first: the first one that broke an invariant.
      const firstInteresting = experiment.runs.find((run) => run.invariant_violations.length) ?? experiment.runs[0];
      setActiveRunId(firstInteresting?.run_id ?? null);
      setExpandedEvent(null);
      const cachedCount = experiment.runs.filter((run) => run.cached).length;
      setNotice({ tone: "success", text: `Experiment ${experiment.report.experiment_id.slice(0, 8)} completed: ${experiment.run_count} runs${cachedCount ? ` (${cachedCount} LLM run${cachedCount === 1 ? "" : "s"} replayed from cache to save free-tier quota)` : ""}.` });
    } catch (error) {
      setNotice({ tone: "error", text: error instanceof Error ? error.message : "Experiment failed." });
    } finally {
      setRunning(false);
      setJobProgress(null);
    }
  }

  async function pollJob(job: JobView): Promise<ExperimentResponse> {
    const deadline = Date.now() + 6 * 60_000;
    let current = job;
    while (Date.now() < deadline) {
      setJobProgress({ ...current.progress, status: current.status });
      if (current.status === "succeeded" && current.result) return current.result;
      if (current.status === "failed") throw new Error(current.error ?? "The LLM experiment failed.");
      await new Promise((resolve) => window.setTimeout(resolve, 1_500));
      const response = await fetch(`/api/backend/jobs/${encodeURIComponent(job.job_id)}`, { cache: "no-store" });
      const payload = await readJson(response);
      if (!response.ok) throw new Error(errorDetail(payload, "Lost track of the LLM experiment."));
      current = payload as unknown as JobView;
    }
    throw new Error("The LLM experiment is taking longer than expected. Free-tier rate limits may be slowing it down.");
  }

  const openExperiment = useCallback(async (experimentId: string, scroll = true, focus?: { run?: string | null; compare?: string | null }) => {
    setNotice(null);
    try {
      const response = await fetch(`/api/backend/experiments/${encodeURIComponent(experimentId)}`, { cache: "no-store" });
      const payload = await readJson(response);
      if (!response.ok) throw new Error(errorDetail(payload, "Could not open that experiment."));
      const saved = payload as unknown as SavedExperiment;
      const runs = saved.runs.map((run) => ({ ...run, events: run.events ?? [] }));
      const spec = saved.custom_scenario?.spec;
      if (spec) setScenarioDetails((current) => ({ ...current, [spec.scenario_id]: spec }));
      setResults(runs);
      setReport(saved.report);
      setLastConfig({ scenarioId: runs[0]?.scenario_id ?? "", policies: saved.policies, trials: saved.trials, seed: saved.seed });
      setActiveExperimentId(saved.experiment_id);
      setSavedAt(saved.created_at);
      setSavedCustom(saved.custom_scenario?.builder ?? null);
      setCompareRunId(null);
      setExpandedEvent(null);
      const firstInteresting = runs.find((run) => run.invariant_violations.length) ?? runs[0];
      const requested = runs.find((run) => run.run_id === focus?.run);
      const compare = runs.find((run) => run.run_id === focus?.compare && run.run_id !== (requested ?? firstInteresting)?.run_id);
      setActiveRunId((requested ?? firstInteresting)?.run_id ?? null);
      setCompareRunId(compare?.run_id ?? null);
      if (scroll) document.getElementById("trace-explorer")?.scrollIntoView({ behavior: "smooth" });
    } catch (error) {
      setNotice({ tone: "error", text: error instanceof Error ? error.message : "Could not open that experiment." });
    }
  }, []);

  // Shared links: /?experiment=<id> opens the saved result once the API is awake.
  useEffect(() => {
    if (apiStatus !== "online" || sharedChecked) return;
    setSharedChecked(true);
    const params = new URLSearchParams(window.location.search);
    const id = params.get("experiment");
    if (id) void openExperiment(id, true, { run: params.get("run"), compare: params.get("compare") });
  }, [apiStatus, sharedChecked, openExperiment]);

  // Saved experiments list runs without traces; fetch a trace when a run is opened.
  useEffect(() => {
    const missing = [activeResult, compareResult].find((run) => needsTrace(run));
    if (!missing || traceLoading === missing.run_id) return;
    const runId = missing.run_id;
    setTraceLoading(runId);
    void (async () => {
      try {
        const response = await fetch(`/api/backend/runs/${encodeURIComponent(runId)}`, { cache: "no-store" });
        if (!response.ok) return;
        const full = (await response.json()) as RunResult;
        setResults((current) => current.map((run) => (run.run_id === runId ? full : run)));
      } finally {
        setTraceLoading(null);
      }
    })();
  }, [activeResult, compareResult, traceLoading]);

  function loadSavedSettings() {
    if (!lastConfig) return;
    setSelectedPolicies(lastConfig.policies);
    setTrials(lastConfig.trials);
    setSeed(lastConfig.seed);
    if (savedCustom) {
      setBuilderInitial({ ...savedCustom });
      document.getElementById("scenario-builder")?.scrollIntoView({ behavior: "smooth" });
    } else {
      setSelectedScenario(lastConfig.scenarioId);
      document.getElementById("experiment-builder")?.scrollIntoView({ behavior: "smooth", block: "center" });
    }
  }

  // Keep the address bar in sync so the current view (experiment, run, comparison) is shareable.
  useEffect(() => {
    if (!activeExperimentId) return;
    const params = new URLSearchParams({ experiment: activeExperimentId });
    if (activeRunId) params.set("run", activeRunId);
    if (compareRunId) params.set("compare", compareRunId);
    window.history.replaceState(null, "", `?${params.toString()}`);
  }, [activeExperimentId, activeRunId, compareRunId]);

  async function copyShareLink() {
    if (!activeExperimentId) return;
    try {
      await navigator.clipboard.writeText(window.location.href);
      setLinkCopied(true);
      window.setTimeout(() => setLinkCopied(false), 1800);
    } catch {
      window.prompt("Copy this link", window.location.href);
    }
  }

  async function runLlmDemo() {
    const demoId = scenarios.some((item) => item.scenario_id === DEMO_SCENARIO) ? DEMO_SCENARIO : selectedScenario;
    const policies = ["retry", "state_aware", ...LLM_POLICIES];
    setSelectedScenario(demoId);
    setSelectedPolicies(policies);
    setTrials(1);
    await runExperiment({ scenarioId: demoId, policies, trials: 1, seed });
    document.getElementById("trace-explorer")?.scrollIntoView({ behavior: "smooth" });
  }

  async function runGuidedDemo() {
    const demoId = scenarios.some((item) => item.scenario_id === DEMO_SCENARIO) ? DEMO_SCENARIO : selectedScenario;
    const policies = SIMULATED_POLICIES;
    setSelectedScenario(demoId);
    setSelectedPolicies(policies);
    setTrials(1);
    await runExperiment({ scenarioId: demoId, policies, trials: 1, seed });
    document.getElementById("trace-explorer")?.scrollIntoView({ behavior: "smooth" });
  }

  const navItems = [
    { label: "Overview", icon: Layers3, target: null },
    { label: "Experiments", icon: FlaskConical, target: "experiment-builder" },
    { label: "Trace explorer", icon: Activity, target: "trace-explorer" },
    { label: "Scenarios", icon: Braces, target: "scenario-library" },
    { label: "Scenario builder", icon: Wrench, target: "scenario-builder" },
    { label: "History", icon: History, target: "history" },
  ];

  function navigate(label: string, target: string | null) {
    setActiveNav(label);
    setMobileNav(false);
    if (target) document.getElementById(target)?.scrollIntoView({ behavior: "smooth" });
    else window.scrollTo({ top: 0, behavior: "smooth" });
  }

  const statusCopy = STATUS_COPY[apiStatus];
  const apiReady = apiStatus === "online";

  return (
    <main className="app-shell">
      <a className="skip-link" href="#content">Skip to content</a>
      <aside className={`sidebar ${mobileNav ? "sidebar-open" : ""}`}>
        <div className="brand-lockup">
          <div className="brand-mark"><Atom size={23} strokeWidth={1.8} /></div>
          <div><div className="brand-name">retryguard<span>.</span></div><div className="brand-caption">RELIABILITY LAB</div></div>
          <button className="icon-button mobile-close" onClick={() => setMobileNav(false)} aria-label="Close navigation"><X size={18} /></button>
        </div>

        <div className="nav-label">WORKSPACE</div>
        <nav className="main-nav" aria-label="Main navigation">
          {navItems.map(({ label, icon: Icon, target }) => (
            <button key={label} className={`nav-item ${activeNav === label ? "active" : ""}`} onClick={() => navigate(label, target)}>
              <Icon size={17} strokeWidth={1.8} /><span>{label}</span>
              {label === "Experiments" && experimentCount > 0 && <span className="nav-count">{experimentCount}</span>}
              {label === "History" && historyTotal > 0 && <span className="nav-count">{historyTotal}</span>}
            </button>
          ))}
        </nav>

        <div className="nav-label nav-label-spaced">TOOLS</div>
        <div className="main-nav">
          <a className="nav-item" href="/api/backend/health" target="_blank" rel="noreferrer"><Radio size={17} /><span>API health</span><ExternalLink size={12} className="nav-external" /></a>
          <a className="nav-item" href={REPO_URL} target="_blank" rel="noreferrer"><GitBranch size={17} /><span>GitHub repository</span><ExternalLink size={12} className="nav-external" /></a>
          <a className="nav-item" href={`${REPO_URL}#api`} target="_blank" rel="noreferrer"><BookOpen size={17} /><span>API documentation</span><ExternalLink size={12} className="nav-external" /></a>
        </div>

        <div className="sidebar-bottom">
          <div className="sidebar-status">
            <span className={`status-dot status-${statusCopy.tone}`} />
            <span>Simulation API</span>
            <span className={`status-live status-text-${statusCopy.tone}`}>{statusCopy.label}</span>
          </div>
          {apiReady && (
            <div className="sidebar-status sidebar-llm" title={llm?.configured ? "Real LLM agent available" : "Set GROQ_API_KEY on the API server to enable LLM policies"}>
              <Bot size={13} />
              <span>{llm?.configured ? `${llm.provider}/${llm.model}` : "LLM agent off"}</span>
              <span className={`status-live ${llm?.configured ? "" : "status-text-warn"}`}>{llm?.configured ? (llm.remaining_requests_today != null ? `${llm.remaining_requests_today} LEFT` : "READY") : "NO KEY"}</span>
            </div>
          )}
        </div>
      </aside>

      {mobileNav && <button className="mobile-backdrop" onClick={() => setMobileNav(false)} aria-label="Close navigation overlay" />}

      <section className="main-panel">
        <header className="topbar">
          <div className="topbar-left"><button className="icon-button mobile-menu" onClick={() => setMobileNav(true)} aria-label="Open navigation"><Menu size={20} /></button><span className="breadcrumb">Workspace</span><span className="breadcrumb-slash">/</span><strong>{activeNav}</strong></div>
          <div className="topbar-right">
            <a className="text-link" href={REPO_URL} target="_blank" rel="noreferrer"><GitBranch size={15} /> Source <ArrowUpRight size={14} /></a>
          </div>
        </header>

        <div className="content-wrap" id="content" tabIndex={-1}>
          <section className="welcome-row">
            <div>
              <div className="eyebrow"><span className="eyebrow-line" /> RETRYGUARD / AGENT RELIABILITY LAB</div>
              <h1>Make failure <span>measurable.</span></h1>
              <p className="welcome-copy">Inject real-world failures into agent workflows (timeouts after a commit, malformed or stale responses), then prove which recovery strategy keeps your invariants intact.</p>
            </div>
            <div className="welcome-actions">
              <div className={`build-badge badge-${statusCopy.tone}`}>
                {apiStatus === "checking" || apiStatus === "waking" ? <LoaderCircle size={11} className="spin" /> : <span className={`status-dot status-${statusCopy.tone}`} />}
                API {statusCopy.label}
                {version && <><span className="badge-divider" /> v{version}</>}
              </div>
              <div className="demo-buttons">
                <button className="primary-button demo-button" onClick={runGuidedDemo} disabled={!apiReady || running || loadingScenarios}>
                  <Wand2 size={15} /> Run guided demo
                </button>
                {llmAvailable && (
                  <button className="secondary-button demo-button" onClick={runLlmDemo} disabled={!apiReady || running || loadingScenarios}>
                    <Bot size={15} /> Test a real LLM
                  </button>
                )}
              </div>
            </div>
          </section>

          {(apiStatus === "waking" || apiStatus === "checking") && (
            <div className="notice waking" role="status">
              <div className="notice-icon"><LoaderCircle size={16} className="spin" /></div>
              <div>Connecting to the simulation API. The free-tier server sleeps when idle, so the first request can take up to a minute.</div>
            </div>
          )}
          {(apiStatus === "offline" || apiStatus === "not_configured") && (
            <div className="notice error" role="alert">
              <div className="notice-icon"><ShieldAlert size={16} /></div>
              <div>{apiStatus === "not_configured" ? "The frontend is not connected to an API. Set RETRYGUARD_API_URL and RETRYGUARD_API_KEY in the hosting environment." : "The simulation API did not respond. It may be redeploying."}</div>
              <button className="secondary-button" onClick={retryHealth}><RefreshCw size={13} /> Retry</button>
            </div>
          )}
          {notice && <div className={`notice ${notice.tone}`} role="status"><div className="notice-icon">{notice.tone === "success" ? <Check size={16} /> : <ShieldAlert size={16} />}</div><div>{notice.text}</div><button className="icon-button" onClick={() => setNotice(null)} aria-label="Dismiss message"><X size={16} /></button></div>}

          <section className="metrics-grid" aria-label="Experiment metrics">
            <MetricCard label="TASK SUCCESS RATE" value={`${successRate}%`} caption={results.length ? `${successCount} of ${results.length} runs reached the goal` : "Waiting for first experiment"} icon={<Gauge size={17} />} trend={results.length ? "LIVE DATA" : "NO DATA YET"} trendUp={results.length > 0} />
            <MetricCard label="INVARIANT VIOLATIONS" value={String(violations)} caption="Broken guarantees across runs" icon={<ShieldAlert size={17} />} trend={!results.length ? "NO DATA YET" : violations ? "NEEDS ATTENTION" : "ALL HELD"} trendUp={!violations} />
            <MetricCard label="RECOVERY ACTIONS" value={String(retries)} caption="Retries and resumes across runs" icon={<RefreshCw size={17} />} trend={results.length ? "RUN COMPLETE" : "AWAITING RUN"} trendUp={results.length > 0} />
            <MetricCard label="TRACE EVENTS" value={String(totalEvents)} caption="Recorded execution events" icon={<Activity size={17} />} trend={activeResult ? "TRACE AVAILABLE" : "NO TRACE YET"} trendUp={!!activeResult} />
          </section>

          <HowItWorks />

          <section className="workspace-grid">
            <div className="panel experiment-panel" id="experiment-builder">
              <div className="panel-heading"><div><div className="section-kicker"><Sparkles size={13} /> EXPERIMENT STUDIO</div><h2>Configure a run</h2><p>Choose a fault scenario and put recovery policies to the test.</p></div><div className="panel-icon"><FlaskConical size={19} /></div></div>
              <div className="form-divider" />
              <label className="field-label" htmlFor="scenario-select">SCENARIO</label>
              <div className="select-wrap"><select id="scenario-select" value={selectedScenario} onChange={(event) => setSelectedScenario(event.target.value)} disabled={loadingScenarios || !scenarios.length}><option value="">{loadingScenarios ? "Loading scenarios…" : "Select a scenario"}</option>{scenarios.map((scenario) => <option value={scenario.scenario_id} key={scenario.scenario_id}>{scenario.name}</option>)}</select><ChevronDown size={16} /></div>
              <div className="selected-scenario-note">{selectedScenarioSummary?.description ?? (loadingScenarios ? "Fetching scenarios from the API…" : "Choose one of the available scenarios.")}</div>
              {selectedDetail && <ScenarioBlueprint detail={selectedDetail} />}
              <div className="field-label policy-label">RECOVERY POLICIES <span>Select one or more</span></div>
              <div className="policy-options">{POLICIES.map((policy, index) => { const unavailable = policy.agent === "llm" && !llmAvailable; return <button key={policy.id} disabled={unavailable} title={unavailable ? "LLM policies need GROQ_API_KEY (or GEMINI_API_KEY / OPENROUTER_API_KEY) on the API server." : policy.note} className={`policy-option ${policy.agent === "llm" ? "policy-llm" : ""} ${selectedPolicies.includes(policy.id) ? "selected" : ""}`} onClick={() => setSelectedPolicies((current) => current.includes(policy.id) ? current.filter((item) => item !== policy.id) : [...current, policy.id])} aria-pressed={selectedPolicies.includes(policy.id)}><span className={`policy-symbol symbol-${index}`}>{index === 0 ? <X size={15} /> : index === 1 ? <RefreshCw size={15} /> : index === 2 ? <ShieldCheck size={15} /> : <Bot size={15} />}</span><span className="policy-text"><strong>{policy.label}</strong><small>{policy.note}</small></span><span className="policy-check">{selectedPolicies.includes(policy.id) && <Check size={12} />}</span></button>; })}</div>
              {!llmAvailable && apiReady && <div className="llm-hint"><Bot size={12} /> Real LLM policies are off: add a free <code>GROQ_API_KEY</code> to the API server to enable them.</div>}
              {llmOverLimit && <div className="llm-hint llm-hint-warn"><ShieldAlert size={12} /> {llmRunsRequested} LLM runs selected; the free-tier demo allows {LLM_MAX_RUNS_PER_JOB} per experiment. Lower the trials or LLM policies.</div>}
              <div className="trial-row">
                <div><label className="field-label" htmlFor="trial-count">TRIALS PER POLICY</label><p>{selectedDetail?.fault?.probability != null ? "This scenario is probabilistic: more trials give a tighter estimate." : "This scenario is deterministic: one trial is enough."}</p></div>
                <div className="stepper" id="trial-count"><button onClick={() => setTrials((value) => Math.max(1, value - 1))} disabled={trials <= 1} aria-label="Decrease trials">−</button><span>{trials}</span><button onClick={() => setTrials((value) => Math.min(MAX_TRIALS, value + 1))} disabled={trials >= MAX_TRIALS} aria-label="Increase trials">+</button></div>
              </div>
              <div className="trial-row">
                <div><label className="field-label" htmlFor="seed-input">BASE SEED</label><p>Trial n uses seed + n, so every result is reproducible.</p></div>
                <input id="seed-input" className="seed-input" type="number" min={0} value={seed} onChange={(event) => setSeed(Math.max(0, Number.parseInt(event.target.value || "0", 10)))} />
              </div>
              <button className="primary-button run-button" onClick={() => runExperiment({ scenarioId: selectedScenario, policies: selectedPolicies, trials, seed })} disabled={running || loadingScenarios || !scenarios.length || !apiReady || llmOverLimit}><span>{running ? <LoaderCircle size={17} className="spin" /> : <Play size={16} fill="currentColor" />}</span>{running ? (jobProgress ? `${jobProgress.status === "queued" ? "Queued" : "Running LLM agents"}… ${jobProgress.completed}/${jobProgress.total} runs` : "Running experiment…") : "Run experiment"}<ArrowRight size={16} className="button-arrow" /></button>
              {jobProgress && <div className="llm-hint"><LoaderCircle size={12} className="spin" /> Free LLM tiers allow about 10 requests a minute, so a larger experiment pauses to stay inside the limit. It keeps running in the background.</div>}
              <div className="run-footnote"><LockKeyhole size={12} /> Runs execute on the RetryGuard API; the API key never reaches your browser.</div>
            </div>

            <div className="panel performance-panel">
              <div className="panel-heading compact"><div><div className="section-kicker"><Activity size={13} /> PERFORMANCE SNAPSHOT</div><h2>Policy comparison</h2><p>Success and invariant health by strategy.</p></div><button className="icon-button" onClick={() => { setResults([]); setReport(null); setActiveRunId(null); }} title="Clear displayed results" aria-label="Clear displayed results"><RefreshCw size={15} /></button></div>
              <div className="comparison-legend"><span><i className="legend-success" /> Task success</span><span><i className="legend-violation" /> Invariant violations</span></div>
              <div className="policy-chart">{policyStats.map((policy, index) => <div className="chart-row" key={policy.id}><div className="chart-label"><span className={`chart-dot chart-dot-${index}`} /><span>{policy.label}</span><small>{policy.count ? `${policy.count} runs` : "No runs"}</small></div><div className="chart-bars"><div className="bar-track"><div className={`bar-fill fill-${index}`} style={{ width: `${policy.count ? policy.success : 0}%` }} /></div><div className="bar-meta"><strong>{policy.count ? `${policy.success}%` : "—"}</strong><span className={policy.violationCount ? "violation-text" : undefined}>{policy.count ? `${policy.violationCount} violations` : "Awaiting data"}</span>{lastWasProbabilistic && policy.ci && <span className="ci-text">95% CI {percent(policy.ci[0])}–{percent(policy.ci[1])}</span>}</div></div></div>)}</div>
              <div className="chart-insight"><div className="insight-icon"><Zap size={15} /></div><div><strong>{insight ? "What this experiment shows" : "Your next insight starts here"}</strong><p>{insight ?? "Tip: run the guided demo. It shows a payment being charged twice by a blind retry, and how state-aware recovery prevents it."}</p></div></div>
              <div className="panel-bottom-meta"><span><span className="tiny-status" /> {lastWasProbabilistic ? "Seeded probabilistic faults" : "Deterministic simulator"}</span><span>Trials: {lastConfig?.trials ?? "—"}</span><span>Seed: {lastConfig?.seed ?? seed}</span></div>
            </div>
          </section>

          <section className="panel scenarios-panel" id="scenario-library">
            <div className="panel-heading scenario-heading"><div><div className="section-kicker"><Braces size={13} /> SCENARIO LIBRARY</div><h2>Fault scenarios</h2><p>Controlled failure modes shipped with RetryGuard.</p></div><div className="scenario-heading-actions"><div className="search-box"><Search size={15} /><input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Filter scenarios" aria-label="Filter scenarios" /></div><button className="icon-button" onClick={() => void loadScenarios()} disabled={loadingScenarios || !apiReady} title="Refresh scenarios" aria-label="Refresh scenarios"><RefreshCw size={15} className={loadingScenarios && apiReady ? "spin" : ""} /></button></div></div>
            {!apiReady ? <div className="empty-state"><LoaderCircle size={20} className={apiStatus === "offline" || apiStatus === "not_configured" ? "" : "spin"} /> Waiting for the API…</div> : loadingScenarios ? <div className="empty-state"><LoaderCircle size={20} className="spin" /> Loading scenarios from your API…</div> : filteredScenarios.length ? <div className="scenario-list">{filteredScenarios.map((scenario) => <button className={`scenario-row ${selectedScenario === scenario.scenario_id ? "scenario-selected" : ""}`} key={scenario.scenario_id} onClick={() => { setSelectedScenario(scenario.scenario_id); document.getElementById("experiment-builder")?.scrollIntoView({ behavior: "smooth", block: "center" }); }}><div className={`scenario-icon scenario-icon-${iconIndex(scenario)}`}>{scenarioIcon(scenario)}</div><div className="scenario-info"><div className="scenario-title-line"><strong>{scenario.name}</strong><span className="scenario-id">{scenario.scenario_id}</span></div><p>{scenario.description}</p><div className="tag-row">{scenario.fault_kind && <span className="tag tag-fault">{scenario.fault_kind.replaceAll("_", " ")}</span>}{scenario.tags.map((tag) => <span className="tag" key={tag}>{tag}</span>)}</div></div><div className="scenario-state"><span className="scenario-ready"><span /> {scenario.action_count ?? "?"} STEPS</span><ArrowRight size={16} /></div></button>)}</div> : <div className="empty-state"><Search size={18} /> No scenarios match “{search}”.</div>}
            <div className="scenario-footer"><span><span className="tiny-status" /> {scenarios.length} scenarios available from API</span><span>Click a scenario to configure it <ArrowRight size={13} /></span></div>
          </section>

          <ScenarioBuilder
            policies={selectedPolicies}
            disabled={!apiReady}
            running={running}
            initial={builderInitial}
            onRun={(custom, detail) => {
              void runExperiment({ scenarioId: "", custom, customDetail: detail, policies: selectedPolicies, trials, seed }).then(() => document.getElementById("trace-explorer")?.scrollIntoView({ behavior: "smooth" }));
            }}
          />

          <section className="panel trace-panel" id="trace-explorer">
            <div className="panel-heading scenario-heading"><div><div className="section-kicker"><Terminal size={13} /> EXECUTION TELEMETRY</div><h2>Trace explorer</h2><p>Pick any run to inspect its recorded events. Click an event to see its full payload.</p></div><div className="trace-actions">{activeExperimentId && <button className="secondary-button" onClick={() => void copyShareLink()} title="Copy a link that opens this saved experiment">{linkCopied ? <Check size={14} /> : <Link2 size={14} />} {linkCopied ? "Link copied" : "Share experiment"}</button>}{activeResult && !needsTrace(activeResult) && <button className="secondary-button" onClick={() => downloadJson(`retryguard-trace-${activeResult.run_id}.json`, activeResult)}><Download size={14} /> Export trace</button>}</div></div>
            {savedAt && <div className="saved-banner"><History size={13} /> Viewing a saved experiment from {timeAgo(savedAt)}. <button className="text-link-button" onClick={loadSavedSettings}>Load its settings <ArrowRight size={12} /></button></div>}
            {!results.length ? <div className="trace-empty"><div className="trace-empty-icon"><Activity size={21} /></div><div><strong>No trace selected</strong><p>Run an experiment to inspect tool calls, fault injection, recovery and invariant events.</p></div><button className="text-link-button" onClick={() => document.getElementById("experiment-builder")?.scrollIntoView({ behavior: "smooth", block: "center" })}>Configure a run <ArrowRight size={14} /></button></div> : (
              <>
                <div className="run-picker" role="listbox" aria-label="Runs in this experiment">
                  {results.map((run) => (
                    <button key={run.run_id} role="option" aria-selected={run.run_id === activeRunId} className={`run-chip ${run.run_id === activeRunId ? "run-chip-active" : ""}`} onClick={() => { setActiveRunId(run.run_id); setExpandedEvent(null); if (run.run_id === compareRunId) setCompareRunId(null); }}>
                      <span className={`run-chip-dot ${run.invariant_violations.length ? "dot-bad" : run.success ? "dot-good" : "dot-warn"}`} />
                      <strong>{prettyPolicy(run.policy)}</strong>
                      <small>seed {run.seed}{run.agent === "llm" ? " · LLM" : ""}{run.cached ? " · cached" : ""}</small>
                      <small>{run.invariant_violations.length ? `${run.invariant_violations.length} violation${run.invariant_violations.length === 1 ? "" : "s"}` : run.success ? "success" : "failed safely"}</small>
                    </button>
                  ))}
                </div>
                {results.length > 1 && activeResult && (
                  <div className="compare-picker">
                    <ArrowLeftRight size={13} />
                    <label htmlFor="compare-select">Compare this run with</label>
                    <select id="compare-select" value={compareRunId ?? ""} onChange={(event) => setCompareRunId(event.target.value || null)}>
                      <option value="">— choose a run —</option>
                      {results.filter((run) => run.run_id !== activeRunId).map((run) => <option key={run.run_id} value={run.run_id}>{prettyPolicy(run.policy)} · seed {run.seed}{run.invariant_violations.length ? ` · ${run.invariant_violations.length} violations` : run.success ? " · success" : " · failed safely"}</option>)}
                    </select>
                  </div>
                )}
                {activeResult && compareResult && !needsTrace(activeResult) && !needsTrace(compareResult) && <RunCompare left={activeResult} right={compareResult} onClose={() => setCompareRunId(null)} />}
                {activeResult && (needsTrace(activeResult) ? <div className="empty-state"><LoaderCircle size={18} className="spin" /> Loading the saved trace…</div> : !compareResult && <TraceView result={activeResult} expandedEvent={expandedEvent} onToggle={(id) => setExpandedEvent((current) => current === id ? null : id)} />)}
              </>
            )}
          </section>

          <HistoryPanel
            items={history}
            total={historyTotal}
            loading={historyLoading}
            storage={storage}
            activeId={activeExperimentId}
            scenarioName={(id) => scenarios.find((item) => item.scenario_id === id)?.name ?? id}
            onOpen={(id) => void openExperiment(id)}
            onRefresh={() => void loadHistory()}
          />

          <footer className="app-footer"><div className="footer-brand"><div className="brand-mark small"><Atom size={16} /></div><span>retryguard<span className="brand-period">.</span></span><span className="footer-version">{version ? `v${version}` : ""} · Open source</span></div><div className="footer-links"><span><ShieldCheck size={13} /> Built for reproducibility</span><a href={REPO_URL} target="_blank" rel="noreferrer">Source <ArrowUpRight size={12} /></a><a href={`${REPO_URL}/issues`} target="_blank" rel="noreferrer"><CircleHelp size={13} /> Feedback</a></div></footer>
        </div>
      </section>
    </main>
  );
}

function iconIndex(scenario: Scenario) {
  if (scenario.tags.includes("payments")) return 0;
  if (scenario.fault_kind?.includes("timeout")) return 2;
  return 1;
}

function scenarioIcon(scenario: Scenario) {
  if (scenario.tags.includes("payments")) return <CreditCard size={18} />;
  if (scenario.fault_kind?.includes("timeout")) return <Clock3 size={18} />;
  return <FileCode2 size={18} />;
}

function TraceView({ result, expandedEvent, onToggle }: { result: RunResult; expandedEvent: string | null; onToggle: (id: string) => void }) {
  return (
    <>
      <div className="trace-summary">
        <div><span>POLICY · SEED</span><strong>{prettyPolicy(result.policy)} · {result.seed}</strong></div>
        <div><span>DURATION</span><strong>{formatDuration(result.duration_ms)}</strong></div>
        <div><span>OUTCOME</span><strong className={result.invariant_violations.length ? "outcome-bad" : result.success ? "outcome-good" : "outcome-warn"}>{result.invariant_violations.length ? "SUCCESS, BUT UNSAFE" : result.success ? "SUCCESS" : "FAILED SAFELY"}</strong></div>
        <div><span>CALLS · RETRIES</span><strong>{result.tool_calls} · {result.retries}</strong></div>
      </div>
      {result.agent === "llm" && (
        <div className="trace-callout trace-callout-agent">
          <Bot size={14} /> Real model <strong>{result.model}</strong> · {result.llm_usage?.llm_calls ?? 0} LLM calls · {result.llm_usage?.total_tokens ?? "?"} tokens{result.cached ? " · replayed from cache" : ""}
        </div>
      )}
      {result.error && <div className="trace-callout trace-callout-warn"><ShieldAlert size={14} /> Stopped with: {result.error}</div>}
      {result.invariant_violations.map((violation, index) => (
        <div className="trace-callout trace-callout-bad" key={`${String(violation.invariant_id)}-${index}`}>
          <ShieldAlert size={14} /> Violated <strong>{String(violation.invariant_id)}</strong>: {String(violation.description ?? "")}
          {typeof violation.sequence === "number" && <span className="callout-seq">at event #{String(violation.sequence).padStart(3, "0")}</span>}
        </div>
      ))}
      <div className="trace-table-wrap trace-scroll">
        <table className="trace-table">
          <thead><tr><th>SEQ</th><th>EVENT</th><th>NAME</th><th>DETAILS</th><th>TIME</th></tr></thead>
          <tbody>
            {result.events.map((event) => {
              const isFirstViolation = event.sequence === result.first_violation_sequence;
              const open = expandedEvent === event.event_id;
              return (
                <EventRows key={event.event_id} event={event} open={open} highlight={isFirstViolation} onToggle={() => onToggle(event.event_id)} />
              );
            })}
          </tbody>
        </table>
      </div>
      <div className="trace-footer"><span>{result.events.length} events recorded</span><details className="final-state"><summary>Final state</summary><pre>{JSON.stringify(result.final_state, null, 2)}</pre></details></div>
    </>
  );
}

function EventRows({ event, open, highlight, onToggle }: { event: ExecutionEvent; open: boolean; highlight: boolean; onToggle: () => void }) {
  const tone = ["fault_injected", "invariant_violation", "tool_error"].includes(event.event_type) ? "row-bad" : event.event_type === "recovery" ? "row-recovery" : event.event_type === "agent_decision" ? "row-agent" : "";
  const summary = event.event_type === "agent_decision" ? agentDecisionSummary(event) : JSON.stringify(event.details);
  return (
    <>
      <tr
        className={`trace-row ${tone} ${highlight ? "row-first-violation" : ""}`}
        onClick={onToggle}
        onKeyDown={(keyEvent) => {
          if (keyEvent.key === "Enter" || keyEvent.key === " ") {
            keyEvent.preventDefault();
            onToggle();
          }
        }}
        tabIndex={0}
        aria-expanded={open}
        aria-label={`Event ${event.sequence}: ${event.event_type.replaceAll("_", " ")} ${event.name}. Press Enter to ${open ? "hide" : "show"} details.`}
      >
        <td className="sequence-cell">{open ? <ChevronDown size={11} /> : <ChevronRight size={11} />} {String(event.sequence).padStart(3, "0")}</td>
        <td><EventBadge type={event.event_type} /></td>
        <td className="trace-name">{event.name || "—"}</td>
        <td className="trace-details">{summary.length > 90 ? `${summary.slice(0, 90)}…` : summary}</td>
        <td className="trace-time">{new Date(event.timestamp).toLocaleTimeString()}</td>
      </tr>
      {open && <tr className="trace-expanded"><td colSpan={5}><pre>{JSON.stringify(event.details, null, 2)}</pre></td></tr>}
    </>
  );
}

function agentDecisionSummary(event: ExecutionEvent) {
  const calls = (event.details.tool_calls as Array<{ name: string; arguments: string }> | undefined) ?? [];
  const content = String(event.details.content ?? "").trim();
  const callText = calls.map((call) => `${call.name}(${call.arguments})`).join(", ");
  return [content && `“${content}”`, callText && `→ ${callText}`].filter(Boolean).join(" ") || "(no output)";
}

const HOW_IT_WORKS = [
  { icon: Braces, title: "Scenario", text: "A workflow (validate, charge, notify, complete), one fault, and the invariants that must hold." },
  { icon: Zap, title: "Fault injector", text: "Breaks one tool call at a precise moment: a timeout after the charge commits, a malformed or stale reply." },
  { icon: Bot, title: "Agent recovers", text: "A rule-based policy or a real LLM sees only the error and decides: retry, stop, or check the ledger first." },
  { icon: ShieldCheck, title: "Invariant checker", text: "Replays the recorded trace and flags the exact event where a guarantee broke, such as a double charge." },
];

function HowItWorks() {
  return (
    <section className="how-it-works" aria-labelledby="how-it-works-title">
      <h2 id="how-it-works-title" className="sr-only">How it works</h2>
      <ol className="how-steps">
        {HOW_IT_WORKS.map(({ icon: Icon, title, text }, index) => (
          <li key={title} className="how-step">
            <span className="how-icon"><Icon size={15} /></span>
            <div><strong><span className="how-index">{index + 1}</span> {title}</strong><p>{text}</p></div>
            {index < HOW_IT_WORKS.length - 1 && <ChevronRight size={14} className="how-arrow" aria-hidden="true" />}
          </li>
        ))}
      </ol>
      <p className="how-why"><strong>Why it matters:</strong> a retry that &ldquo;succeeds&rdquo; can still charge a customer twice. Success rate alone hides that; invariants catch it.</p>
    </section>
  );
}

function MetricCard({ label, value, caption, icon, trend, trendUp }: { label: string; value: string; caption: string; icon: ReactNode; trend: string; trendUp: boolean }) {
  return <article className="metric-card"><div className="metric-top"><span>{label}</span><div className="metric-icon">{icon}</div></div><div className="metric-value-row"><strong>{value}</strong><span className={`metric-trend ${trendUp ? "trend-positive" : "trend-neutral"}`}>{trend}</span></div><p>{caption}</p></article>;
}

function EventBadge({ type }: { type: string }) {
  const isGood = ["run_started", "run_finished", "tool_result", "state_changed"].includes(type);
  const isBad = ["tool_error", "invariant_violation", "fault_injected"].includes(type);
  const isAgent = type === "agent_decision";
  return <span className={`event-badge ${isGood ? "event-good" : isBad ? "event-bad" : isAgent ? "event-agent" : "event-neutral"}`}><span />{type.replaceAll("_", " ")}</span>;
}
