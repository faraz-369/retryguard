import { ChevronRight } from "lucide-react";
import type { ScenarioDetail } from "@/lib/types";

export function ScenarioBlueprint({ detail }: { detail: ScenarioDetail }) {
  const actions = detail.initial_state.actions ?? [];
  const fault = detail.fault;
  return (
    <div className="blueprint">
      <div className="blueprint-row">
        <span className="blueprint-label">WORKFLOW</span>
        <div className="blueprint-steps">
          {actions.map((action, index) => (
            <span key={`${action.tool}-${index}`} className={`blueprint-step ${fault?.tool_name === action.tool ? "blueprint-step-fault" : ""}`}>
              {index > 0 && <ChevronRight size={11} />}
              {action.tool}
            </span>
          ))}
        </div>
      </div>
      {fault && (
        <div className="blueprint-row">
          <span className="blueprint-label">FAULT</span>
          <span className="blueprint-text"><strong>{fault.kind.replaceAll("_", " ")}</strong> on <code>{fault.tool_name}</code> {fault.probability != null ? `· ${Math.round(fault.probability * 100)}% of calls` : `· call #${fault.trigger_call_number}`}{fault.repeat ? " · repeats" : ""}</span>
        </div>
      )}
      <div className="blueprint-row">
        <span className="blueprint-label">INVARIANTS</span>
        {detail.invariants.length ? (
          <ul className="blueprint-list">{detail.invariants.map((invariant) => <li key={invariant.invariant_id}>{invariant.description}</li>)}</ul>
        ) : <span className="blueprint-text">None: every outcome counts as safe.</span>}
      </div>
    </div>
  );
}
