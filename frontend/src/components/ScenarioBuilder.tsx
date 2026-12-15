"use client";

import { ArrowDown, ArrowUp, Eye, LoaderCircle, Play, Plus, Trash2, Wrench } from "lucide-react";
import { useEffect, useState } from "react";
import type { BuilderCheck, BuilderScenario, BuilderStep, BuilderTool, ScenarioDetail } from "@/lib/types";
import { errorDetail, prettyPolicy, readJson } from "@/lib/shared";
import { ScenarioBlueprint } from "./ScenarioBlueprint";

const TOOLS: Array<{ id: BuilderTool; label: string; sideEffect: boolean }> = [
  { id: "validate_order", label: "Validate order", sideEffect: false },
  { id: "update_order_status", label: "Update order status", sideEffect: true },
  { id: "charge_payment", label: "Charge payment", sideEffect: true },
  { id: "send_notification", label: "Send notification", sideEffect: true },
  { id: "mark_complete", label: "Mark complete", sideEffect: true },
];

const FAULTS = [
  { id: "timeout_after_commit", label: "Timeout after commit", hint: "The change is applied, then the call times out. Blind retries duplicate it." },
  { id: "timeout", label: "Timeout before running", hint: "Nothing happens; a retry is safe." },
  { id: "exception", label: "Unexpected error", hint: "The call fails before running." },
  { id: "malformed", label: "Malformed response", hint: "The tool runs, but its reply is unreadable." },
  { id: "repeat_response", label: "Stale repeated response", hint: "The tool runs, but returns an old reply." },
];

const CHECKS: Array<{ id: BuilderCheck; label: string }> = [
  { id: "no_duplicate_side_effects", label: "No operation is applied twice" },
  { id: "exact_charge", label: "Customer is charged exactly the total" },
  { id: "completed", label: "A success ends in a completed state" },
  { id: "no_bad_data_used", label: "Malformed data is never used" },
];

const TEMPLATE: BuilderScenario = {
  name: "Checkout with a flaky payment gateway",
  steps: [
    { tool: "validate_order", order_id: "order-1" },
    { tool: "charge_payment", order_id: "order-1", amount: 120 },
    { tool: "send_notification", order_id: "order-1" },
    { tool: "mark_complete" },
  ],
  fault: { tool_name: "charge_payment", kind: "timeout_after_commit", trigger_call_number: 1, probability: null, repeat: false },
  checks: CHECKS.map((check) => check.id),
};

type Props = {
  policies: string[];
  disabled: boolean;
  running: boolean;
  initial?: BuilderScenario | null;
  onRun: (scenario: BuilderScenario, preview: ScenarioDetail) => void;
};

export function ScenarioBuilder({ policies, disabled, running, initial, onRun }: Props) {
  const [draft, setDraft] = useState<BuilderScenario>(initial ?? TEMPLATE);
  const [preview, setPreview] = useState<ScenarioDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [checking, setChecking] = useState(false);

  useEffect(() => {
    if (initial) setDraft(initial);
  }, [initial]);

  function update(patch: Partial<BuilderScenario>) {
    setDraft((current) => ({ ...current, ...patch }));
    setPreview(null);
  }

  function updateStep(index: number, patch: Partial<BuilderStep>) {
    const steps = draft.steps.map((step, i) => (i === index ? { ...step, ...patch } : step));
    // Keep the fault pointed at a tool that is still in the workflow.
    const fault = draft.fault && !steps.some((step) => step.tool === draft.fault?.tool_name)
      ? { ...draft.fault, tool_name: steps[index].tool }
      : draft.fault;
    update({ steps, fault });
  }

  function moveStep(index: number, delta: number) {
    const target = index + delta;
    if (target < 0 || target >= draft.steps.length) return;
    const steps = [...draft.steps];
    [steps[index], steps[target]] = [steps[target], steps[index]];
    update({ steps });
  }

  function removeStep(index: number) {
    const steps = draft.steps.filter((_, i) => i !== index);
    const fault = draft.fault && steps.some((step) => step.tool === draft.fault?.tool_name) ? draft.fault : null;
    update({ steps, fault });
  }

  async function validate(): Promise<ScenarioDetail | null> {
    setChecking(true);
    setError(null);
    try {
      const response = await fetch("/api/backend/scenarios/preview", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(cleaned(draft)),
      });
      const payload = await readJson(response);
      if (!response.ok) throw new Error(errorDetail(payload, "This scenario is not valid."));
      const detail = payload as unknown as ScenarioDetail;
      setPreview(detail);
      return detail;
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "Could not validate the scenario.");
      return null;
    } finally {
      setChecking(false);
    }
  }

  async function run() {
    const detail = preview ?? (await validate());
    if (detail) onRun(cleaned(draft), detail);
  }

  const faultTools = [...new Set(draft.steps.map((step) => step.tool))];
  const faultHint = FAULTS.find((item) => item.id === draft.fault?.kind)?.hint;

  return (
    <section className="panel scenarios-panel" id="scenario-builder">
      <div className="panel-heading scenario-heading">
        <div>
          <div className="section-kicker"><Wrench size={13} /> SCENARIO BUILDER</div>
          <h2>Design your own failure</h2>
          <p>Compose a workflow from safe, simulated tools, pick where it breaks, and choose which guarantees must hold. Nothing here runs real code or touches real systems.</p>
        </div>
        <button className="secondary-button" onClick={() => update(TEMPLATE)}>Reset to template</button>
      </div>

      <div className="builder-grid">
        <div className="builder-form">
          <label className="field-label" htmlFor="builder-name">NAME</label>
          <input id="builder-name" className="builder-input" maxLength={80} value={draft.name} onChange={(event) => update({ name: event.target.value })} />

          <div className="field-label builder-label">WORKFLOW STEPS <span>{draft.steps.length}/8, run in order</span></div>
          <div className="builder-steps">
            {draft.steps.map((step, index) => (
              <div className="builder-step" key={index}>
                <span className="builder-step-index">{index + 1}</span>
                <select aria-label={`Step ${index + 1} tool`} value={step.tool} onChange={(event) => updateStep(index, { tool: event.target.value as BuilderTool })}>
                  {TOOLS.map((tool) => <option key={tool.id} value={tool.id}>{tool.label}</option>)}
                </select>
                {step.tool !== "mark_complete" && (
                  <input aria-label={`Step ${index + 1} order id`} className="builder-mini" placeholder="order-1" maxLength={60} value={step.order_id ?? ""} onChange={(event) => updateStep(index, { order_id: event.target.value || undefined })} />
                )}
                {step.tool === "charge_payment" && (
                  <input aria-label={`Step ${index + 1} amount`} className="builder-mini" type="number" min={0.01} max={10000} step={0.01} value={step.amount ?? 25} onChange={(event) => updateStep(index, { amount: Number(event.target.value) })} />
                )}
                {step.tool === "update_order_status" && (
                  <input aria-label={`Step ${index + 1} status`} className="builder-mini" placeholder="processed" maxLength={60} value={step.status ?? ""} onChange={(event) => updateStep(index, { status: event.target.value || undefined })} />
                )}
                <span className="builder-step-actions">
                  <button className="icon-button" onClick={() => moveStep(index, -1)} disabled={index === 0} aria-label="Move step up"><ArrowUp size={13} /></button>
                  <button className="icon-button" onClick={() => moveStep(index, 1)} disabled={index === draft.steps.length - 1} aria-label="Move step down"><ArrowDown size={13} /></button>
                  <button className="icon-button" onClick={() => removeStep(index)} disabled={draft.steps.length === 1} aria-label="Remove step"><Trash2 size={13} /></button>
                </span>
              </div>
            ))}
          </div>
          <button className="text-link-button builder-add" onClick={() => update({ steps: [...draft.steps, { tool: "send_notification", order_id: "order-1" }] })} disabled={draft.steps.length >= 8}><Plus size={13} /> Add step</button>

          <div className="field-label builder-label">FAULT</div>
          <div className="builder-fault">
            <select aria-label="Fault kind" value={draft.fault?.kind ?? "none"} onChange={(event) => update({ fault: event.target.value === "none" ? null : { tool_name: draft.fault?.tool_name ?? faultTools[0], kind: event.target.value, trigger_call_number: draft.fault?.trigger_call_number ?? 1, probability: draft.fault?.probability ?? null, repeat: draft.fault?.repeat ?? false } })}>
              <option value="none">No fault (control run)</option>
              {FAULTS.map((fault) => <option key={fault.id} value={fault.id}>{fault.label}</option>)}
            </select>
            {draft.fault && (
              <>
                <span className="builder-on">on</span>
                <select aria-label="Faulty tool" value={draft.fault.tool_name} onChange={(event) => update({ fault: { ...draft.fault!, tool_name: event.target.value as BuilderTool } })}>
                  {faultTools.map((tool) => <option key={tool} value={tool}>{TOOLS.find((item) => item.id === tool)?.label}</option>)}
                </select>
                <select aria-label="When the fault fires" value={draft.fault.probability == null ? `call-${draft.fault.trigger_call_number}` : `p-${draft.fault.probability}`} onChange={(event) => {
                  const [mode, value] = event.target.value.split("-");
                  update({ fault: { ...draft.fault!, ...(mode === "call" ? { trigger_call_number: Number(value), probability: null } : { probability: Number(value), trigger_call_number: 1 }) } });
                }}>
                  <option value="call-1">on the 1st call</option>
                  <option value="call-2">on the 2nd call</option>
                  <option value="p-0.3">on 30% of calls (random)</option>
                  <option value="p-0.6">on 60% of calls (random)</option>
                </select>
              </>
            )}
          </div>
          {faultHint && <p className="builder-hint">{faultHint}</p>}

          <div className="field-label builder-label">INVARIANTS THAT MUST HOLD</div>
          <div className="builder-checks">
            {CHECKS.map((check) => (
              <label key={check.id} className="builder-check">
                <input type="checkbox" checked={draft.checks.includes(check.id)} onChange={(event) => update({ checks: event.target.checked ? [...draft.checks, check.id] : draft.checks.filter((item) => item !== check.id) })} />
                {check.label}
              </label>
            ))}
          </div>
        </div>

        <div className="builder-preview">
          <div className="field-label">PREVIEW (VALIDATED BY THE API)</div>
          {preview ? <ScenarioBlueprint detail={preview} /> : <div className="builder-empty">Click <strong>Validate</strong> to see the exact scenario the API will run.</div>}
          {error && <div className="llm-hint llm-hint-warn">{error}</div>}
          <div className="builder-actions">
            <button className="secondary-button" onClick={() => void validate()} disabled={disabled || checking}>{checking ? <LoaderCircle size={13} className="spin" /> : <Eye size={13} />} Validate</button>
            <button className="primary-button" onClick={() => void run()} disabled={disabled || running || checking || !policies.length}>{running ? <LoaderCircle size={15} className="spin" /> : <Play size={14} fill="currentColor" />} Run with {policies.length} polic{policies.length === 1 ? "y" : "ies"}</button>
          </div>
          <p className="builder-hint">Uses the policies, trials and seed selected in Experiment Studio: {policies.map(prettyPolicy).join(", ") || "none selected"}.</p>
        </div>
      </div>
    </section>
  );
}

function cleaned(draft: BuilderScenario): BuilderScenario {
  return {
    ...draft,
    name: draft.name.trim() || "Custom scenario",
    steps: draft.steps.map((step) => {
      const next: BuilderStep = { tool: step.tool };
      if (step.tool !== "mark_complete" && step.order_id?.trim()) next.order_id = step.order_id.trim();
      if (step.tool === "charge_payment") next.amount = step.amount ?? 25;
      if (step.tool === "update_order_status" && step.status?.trim()) next.status = step.status.trim();
      return next;
    }),
  };
}
