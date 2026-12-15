"use client";

import { Bot, Check, Database, History, Link2, LoaderCircle, RefreshCw, Wrench } from "lucide-react";
import { useState } from "react";
import type { ExperimentSummary, StorageInfo } from "@/lib/types";
import { prettyPolicy, timeAgo } from "@/lib/shared";

type Props = {
  items: ExperimentSummary[];
  total: number;
  loading: boolean;
  storage: StorageInfo | null;
  activeId: string | null;
  scenarioName: (id: string) => string;
  onOpen: (id: string) => void;
  onRefresh: () => void;
};

export function shareUrl(experimentId: string) {
  const url = new URL(window.location.href);
  url.search = "";
  url.hash = "";
  url.searchParams.set("experiment", experimentId);
  return url.toString();
}

export function HistoryPanel({ items, total, loading, storage, activeId, scenarioName, onOpen, onRefresh }: Props) {
  const [copied, setCopied] = useState<string | null>(null);

  async function copy(id: string) {
    try {
      await navigator.clipboard.writeText(shareUrl(id));
      setCopied(id);
      window.setTimeout(() => setCopied((current) => (current === id ? null : current)), 1800);
    } catch {
      window.prompt("Copy this link", shareUrl(id));
    }
  }

  return (
    <section className="panel scenarios-panel" id="history">
      <div className="panel-heading scenario-heading">
        <div>
          <div className="section-kicker"><History size={13} /> EXPERIMENT HISTORY</div>
          <h2>Saved experiments</h2>
          <p>Every experiment is stored with its traces. Open one to inspect it again, or copy a link to share the exact result.</p>
        </div>
        <div className="scenario-heading-actions">
          {storage && (
            <span className={`storage-badge ${storage.persistent ? "storage-good" : "storage-warn"}`} title={storage.persistent ? "Stored in Postgres: survives restarts and redeploys." : "Stored in a local SQLite file. On free hosts this resets on redeploy; set DATABASE_URL to keep history."}>
              <Database size={12} /> {storage.backend === "postgres" ? "POSTGRES" : storage.backend === "sqlite" ? "SQLITE" : "NO DATABASE"}
            </span>
          )}
          <button className="icon-button" onClick={onRefresh} disabled={loading} title="Refresh history" aria-label="Refresh history"><RefreshCw size={15} className={loading ? "spin" : ""} /></button>
        </div>
      </div>
      {loading && !items.length ? (
        <div className="empty-state"><LoaderCircle size={20} className="spin" /> Loading history…</div>
      ) : !items.length ? (
        <div className="empty-state"><History size={18} /> No saved experiments yet. Run one and it appears here.</div>
      ) : (
        <div className="history-list">
          {items.map((item) => {
            const names = item.scenario_names ?? item.scenario_ids.map(scenarioName);
            return (
              <div key={item.experiment_id} className={`history-row ${activeId === item.experiment_id ? "history-active" : ""}`}>
                <button className="history-main" onClick={() => onOpen(item.experiment_id)}>
                  <span className={`run-chip-dot ${item.violation_count ? "dot-bad" : item.success_count === item.run_count ? "dot-good" : "dot-warn"}`} />
                  <span className="history-text">
                    <strong>{names.join(", ")}</strong>
                    <small>
                      {item.policies.map(prettyPolicy).join(" · ")} · {item.run_count} run{item.run_count === 1 ? "" : "s"} · seed {item.seed}
                    </small>
                  </span>
                  <span className="history-tags">
                    {item.uses_llm && <span className="tag tag-llm"><Bot size={10} /> LLM</span>}
                    {item.custom && <span className="tag"><Wrench size={10} /> custom</span>}
                    <span className={`tag ${item.violation_count ? "tag-fault" : ""}`}>{item.violation_count} violation{item.violation_count === 1 ? "" : "s"}</span>
                  </span>
                  <span className="history-time">{timeAgo(item.created_at)}</span>
                </button>
                <button className="secondary-button history-copy" onClick={() => void copy(item.experiment_id)} title="Copy a shareable link to this experiment">
                  {copied === item.experiment_id ? <Check size={13} /> : <Link2 size={13} />} {copied === item.experiment_id ? "Copied" : "Share"}
                </button>
              </div>
            );
          })}
        </div>
      )}
      <div className="scenario-footer"><span><span className="tiny-status" /> Showing {items.length} of {total} saved experiments</span><span>Links open the saved result, not a re-run</span></div>
    </section>
  );
}
