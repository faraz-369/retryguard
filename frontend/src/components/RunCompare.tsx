"use client";

import { ArrowLeftRight, X } from "lucide-react";
import type { ExecutionEvent, RunResult } from "@/lib/types";
import { prettyPolicy } from "@/lib/shared";

type StoryLine = { key: string; text: string; tone: "bad" | "recovery" | "agent" | "neutral" | "good" };

/** Turn a trace into the few lines that explain what happened, so two runs can be read side by side. */
function story(result: RunResult): StoryLine[] {
  const lines: StoryLine[] = [];
  for (const event of result.events) {
    const line = storyLine(event);
    if (line) lines.push(line);
  }
  return lines;
}

function storyLine(event: ExecutionEvent): StoryLine | null {
  const d = event.details;
  switch (event.event_type) {
    case "tool_call":
      return { key: event.event_id, text: `call ${event.name}${Number(d.attempt) > 1 ? ` (attempt ${d.attempt})` : ""}`, tone: "neutral" };
    case "fault_injected":
      return { key: event.event_id, text: `fault: ${String(d.kind ?? "").replaceAll("_", " ")} on ${event.name}`, tone: "bad" };
    case "state_changed":
      return d.operation_id ? { key: event.event_id, text: `state changed: ${String(d.operation_id)}`, tone: "neutral" } : null;
    case "recovery":
      return { key: event.event_id, text: `recovery: ${String(d.action ?? "").replaceAll("_", " ")}${d.decided_by === "llm" ? " (model)" : ""}`, tone: "recovery" };
    case "invariant_violation":
      return { key: event.event_id, text: `violated ${String(d.invariant_id ?? event.name)}`, tone: "bad" };
    case "run_finished":
      return { key: event.event_id, text: d.success ? "finished: success" : `finished: ${String(d.error ?? "failed")}`, tone: d.success ? "good" : "bad" };
    default:
      return null;
  }
}

function flatten(value: unknown, prefix = "", out: Record<string, string> = {}) {
  if (value && typeof value === "object" && !Array.isArray(value)) {
    for (const [key, inner] of Object.entries(value as Record<string, unknown>)) flatten(inner, prefix ? `${prefix}.${key}` : key, out);
  } else {
    out[prefix || "(root)"] = JSON.stringify(value);
  }
  return out;
}

function outcome(result: RunResult) {
  if (result.invariant_violations.length) return { text: "Success, but unsafe", tone: "bad" };
  if (result.success) return { text: "Success", tone: "good" };
  return { text: "Failed safely", tone: "warn" };
}

export function RunCompare({ left, right, onClose }: { left: RunResult; right: RunResult; onClose: () => void }) {
  const a = story(left);
  const b = story(right);
  const rows = Math.max(a.length, b.length);
  let divergence = -1;
  for (let i = 0; i < rows; i += 1) {
    if (a[i]?.text !== b[i]?.text) {
      divergence = i;
      break;
    }
  }
  const flatA = flatten(left.final_state);
  const flatB = flatten(right.final_state);
  const stateDiff = [...new Set([...Object.keys(flatA), ...Object.keys(flatB)])]
    .filter((key) => flatA[key] !== flatB[key] && !key.startsWith("operation_history"))
    .sort();

  const metrics: Array<[string, string, string]> = [
    ["Outcome", outcome(left).text, outcome(right).text],
    ["Invariant violations", String(left.invariant_violations.length), String(right.invariant_violations.length)],
    ["Tool calls", String(left.tool_calls), String(right.tool_calls)],
    ["Retries", String(left.retries), String(right.retries)],
    ["Agent", left.agent === "llm" ? left.model ?? "LLM" : "rule-based", right.agent === "llm" ? right.model ?? "LLM" : "rule-based"],
  ];

  return (
    <div className="compare">
      <div className="compare-head">
        <span><ArrowLeftRight size={14} /> Comparing <strong>{prettyPolicy(left.policy)}</strong> (seed {left.seed}) with <strong>{prettyPolicy(right.policy)}</strong> (seed {right.seed})</span>
        <button className="icon-button" onClick={onClose} aria-label="Close comparison"><X size={15} /></button>
      </div>
      <table className="compare-metrics">
        <thead><tr><th /><th>{prettyPolicy(left.policy)}</th><th>{prettyPolicy(right.policy)}</th></tr></thead>
        <tbody>
          {metrics.map(([label, l, r]) => (
            <tr key={label} className={l !== r ? "compare-differs" : undefined}><td>{label}</td><td>{l}</td><td>{r}</td></tr>
          ))}
        </tbody>
      </table>

      <div className="compare-section-title">What happened, step by step{divergence >= 0 && <span> · the runs diverge at line {divergence + 1}</span>}</div>
      <div className="compare-story">
        {Array.from({ length: rows }, (_, i) => (
          <div key={i} className={`compare-row ${i === divergence ? "compare-divergence" : ""}`}>
            <span className="compare-index">{i + 1}</span>
            <span className={`compare-cell tone-${a[i]?.tone ?? "empty"}`}>{a[i]?.text ?? ""}</span>
            <span className={`compare-cell tone-${b[i]?.tone ?? "empty"}`}>{b[i]?.text ?? ""}</span>
          </div>
        ))}
      </div>

      <div className="compare-section-title">Final state differences</div>
      {stateDiff.length ? (
        <table className="compare-metrics compare-state">
          <thead><tr><th>Field</th><th>{prettyPolicy(left.policy)}</th><th>{prettyPolicy(right.policy)}</th></tr></thead>
          <tbody>{stateDiff.map((key) => <tr key={key}><td><code>{key}</code></td><td>{flatA[key] ?? "—"}</td><td>{flatB[key] ?? "—"}</td></tr>)}</tbody>
        </table>
      ) : <p className="compare-empty">Both runs ended in the same state.</p>}
    </div>
  );
}
