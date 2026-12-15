export type Scenario = {
  scenario_id: string;
  name: string;
  description: string;
  tags: string[];
  fault_kind?: string | null;
  action_count?: number;
};

export type ScenarioAction = { tool: string; args?: Record<string, unknown> };

export type ScenarioDetail = Scenario & {
  task: string;
  initial_state: { actions?: ScenarioAction[]; [key: string]: unknown };
  fault: {
    fault_id: string;
    kind: string;
    tool_name: string;
    trigger_call_number: number;
    message: string;
    repeat: boolean;
    probability: number | null;
  } | null;
  invariants: Array<{ invariant_id: string; description: string; kind: string }>;
  max_steps: number;
  max_tool_calls: number;
};

export type ExecutionEvent = {
  event_id: string;
  run_id: string;
  sequence: number;
  timestamp: string;
  event_type: string;
  step: number;
  name: string;
  details: Record<string, unknown>;
};

export type RunResult = {
  run_id: string;
  scenario_id: string;
  policy: string;
  seed: number;
  success: boolean;
  final_state: Record<string, unknown>;
  event_count: number;
  tool_calls: number;
  retries: number;
  invariant_violations: Array<Record<string, unknown>>;
  first_violation_sequence: number | null;
  fault_injected: boolean;
  fault_injections?: number;
  error: string | null;
  duration_ms: number;
  agent?: "simulated" | "llm";
  model?: string | null;
  llm_usage?: Record<string, number> | null;
  cached?: boolean;
  events: ExecutionEvent[];
};

export type PolicySummary = {
  runs: number;
  successes: number;
  success_rate: number;
  success_rate_ci95?: [number, number];
  invariant_violation_rate: number;
  mean_tool_calls: number;
  mean_retries: number;
  total_invariant_violations: number;
};

export type ExperimentReport = {
  experiment_id: string;
  methodology_note?: string;
  runs: number;
  by_policy?: Record<string, PolicySummary>;
};

export type ExperimentResponse = {
  report: ExperimentReport;
  run_count: number;
  runs: RunResult[];
};

export type HealthResponse = {
  status: string;
  service: string;
  version: string;
  llm?: { configured: boolean; provider?: string; model?: string; remaining_requests_today?: number };
  storage?: StorageInfo;
};

export type StorageInfo = { backend: "sqlite" | "postgres" | "unavailable"; persistent: boolean };

export type ExperimentSummary = {
  experiment_id: string;
  created_at: string | null;
  source: string;
  scenario_ids: string[];
  scenario_names: string[] | null;
  policies: string[];
  trials: number;
  seed: number;
  run_count: number;
  success_count: number;
  violation_count: number;
  uses_llm: boolean;
  custom: boolean;
};

export type BuilderTool = "validate_order" | "update_order_status" | "charge_payment" | "send_notification" | "mark_complete";
export type BuilderCheck = "no_duplicate_side_effects" | "exact_charge" | "completed" | "no_bad_data_used";

export type BuilderStep = { tool: BuilderTool; order_id?: string; amount?: number; status?: string };

export type BuilderScenario = {
  name: string;
  description?: string;
  steps: BuilderStep[];
  fault: { tool_name: BuilderTool; kind: string; trigger_call_number: number; probability?: number | null; repeat: boolean } | null;
  checks: BuilderCheck[];
};

export type SavedExperiment = ExperimentSummary & {
  report: ExperimentReport;
  custom_scenario: { builder: BuilderScenario; spec: ScenarioDetail; name: string } | null;
  runs: RunResult[];
};
