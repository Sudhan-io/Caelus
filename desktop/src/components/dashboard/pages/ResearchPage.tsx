/**
 * CAELUS — Scholar Research & Vault Health Workspace
 */

import React, { useEffect, useState } from "react";
import { LunaCharacter } from "../../characters/CelestialCharacters";
import { MarkdownText } from "../../common/MarkdownText";
import { IconResearch, IconRefresh } from "../../ui/Icons";

interface ResearchPageProps {
  daemonConnected: boolean;
  sessionId: string;
}

interface VaultAuditSummary {
  total_notes?: number;
  broken_links?: Array<Record<string, unknown> | string>;
  orphan_notes?: string[];
  duplicate_titles?: Array<string[] | string>;
  vault_path?: string;
}

const STARTER_TOPICS = [
  "Summarize key ideas across my recent Obsidian notes",
  "Check what open questions or gaps exist in my research",
  "Synthesize architecture decisions and trade-offs",
];

export const ResearchPage: React.FC<ResearchPageProps> = ({ daemonConnected, sessionId }) => {
  const isTauri = typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
  const [topic, setTopic] = useState("");
  const [graphResults, setGraphResults] = useState<string[]>([]);
  const [auditReport, setAuditReport] = useState<VaultAuditSummary | null>(null);
  const [scholarOutput, setScholarOutput] = useState("");
  const [errorMsg, setErrorMsg] = useState("");
  const [busy, setBusy] = useState(false);

  const loadVaultAudit = async () => {
    if (!isTauri || !daemonConnected) return;
    setErrorMsg("");
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const res = await invoke<VaultAuditSummary>("vault_audit");
      setAuditReport(res || null);
    } catch (err) {
      const msg = String(err).toLowerCase();
      if (
        msg.includes("not configured") ||
        msg.includes("disabled") ||
        msg.includes("no vault") ||
        msg.includes("vault path")
      ) {
        setAuditReport(null);
      } else {
        setErrorMsg(`Vault audit failed: ${String(err)}`);
      }
    }
  };

  useEffect(() => {
    if (daemonConnected) {
      void loadVaultAudit();
    }
  }, [daemonConnected]);

  const handleRunResearch = async (overrideTopic?: string) => {
    const cleanTopic = (overrideTopic ?? topic).trim();
    if (!isTauri || !daemonConnected || !cleanTopic) return;
    if (overrideTopic) setTopic(overrideTopic);
    setBusy(true);
    setErrorMsg("");
    setScholarOutput("");
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const [kgResult, delResult] = await Promise.allSettled([
        invoke<{ evidence?: Array<string | { text?: string; content?: string }> }>("query_knowledge_graph", {
          query: cleanTopic,
          maxHops: 2,
          limit: 10,
        }),
        invoke<{
          results?: Array<{ output?: string; error?: string }>;
          aggregated_summary?: string;
        }>("delegate_subtasks", {
          specs: [
            {
              target_role: "scholar",
              objective: `Research and synthesize grounded findings on: ${cleanTopic}`,
              max_tool_turns: 4,
            },
          ],
          parentSessionId: sessionId || "desktop-research",
          parentRoleId: "advisor",
        }),
      ]);
      if (kgResult.status === "fulfilled") {
        const ev = (kgResult.value?.evidence || [])
          .map((item) => (typeof item === "string" ? item : item.text || item.content || ""))
          .filter(Boolean);
        setGraphResults(ev);
      } else {
        setGraphResults([]);
      }
      if (delResult.status === "fulfilled") {
        const first = (delResult.value?.results || [])[0];
        setScholarOutput(
          first?.output || delResult.value?.aggregated_summary || first?.error || "Research complete."
        );
      } else {
        setErrorMsg(`Research could not complete: ${String(delResult.reason)}`);
      }
    } catch (e) {
      setErrorMsg(`Research could not complete: ${String(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const brokenCount = Array.isArray(auditReport?.broken_links) ? auditReport.broken_links.length : 0;
  const orphanCount = Array.isArray(auditReport?.orphan_notes) ? auditReport.orphan_notes.length : 0;

  return (
    <div className="page-container">
      <div className="page-header-block flex-between" style={{ gap: "16px", flexWrap: "wrap" }}>
        <div style={{ display: "flex", alignItems: "center", gap: "14px" }}>
          <LunaCharacter size={48} state={busy ? "THINKING" : "IDLE"} />
          <div>
            <h2 className="page-title">Scholar Research</h2>
            <p className="page-subtitle">
              Ask Scholar to investigate a topic across your Obsidian vault and Knowledge Graph without modifying your files.
            </p>
          </div>
        </div>
        <button className="noir-btn-secondary" onClick={() => void loadVaultAudit()} disabled={!daemonConnected || busy}>
          <IconRefresh size={14} /> Check Vault Health
        </button>
      </div>

      {/* Research Input Card */}
      <div className="card-cockpit" style={{ padding: "16px", marginBottom: "16px" }}>
        <div style={{ display: "flex", gap: "8px", marginBottom: "10px" }}>
          <input
            type="text"
            className="onboarding-input"
            placeholder="What would you like Scholar to research or synthesize?"
            value={topic}
            onChange={(e) => setTopic(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && void handleRunResearch()}
            style={{ flex: 1 }}
          />
          <button className="noir-btn-primary" onClick={() => void handleRunResearch()} disabled={!daemonConnected || busy || !topic.trim()}>
            <IconResearch size={14} /> {busy ? "Investigating..." : "Research Topic"}
          </button>
        </div>

        <div style={{ display: "flex", gap: "6px", flexWrap: "wrap", alignItems: "center" }}>
          <span style={{ fontSize: "var(--text-xs)", color: "var(--text-dim)", marginRight: "4px" }}>Quick ideas:</span>
          {STARTER_TOPICS.map((prompt) => (
            <button
              key={prompt}
              type="button"
              className="caelus-chip"
              onClick={() => void handleRunResearch(prompt)}
              disabled={!daemonConnected || busy}
            >
              {prompt}
            </button>
          ))}
        </div>
      </div>

      {errorMsg && (
        <div className="card-cockpit" style={{ marginBottom: "14px", padding: "10px 14px", borderColor: "rgba(244, 63, 94, 0.4)", fontSize: "var(--text-sm)" }}>
          {errorMsg}
        </div>
      )}

      <div style={{ display: "grid", gridTemplateColumns: "1.35fr 1fr", gap: "16px" }}>
        <div className="card-cockpit" style={{ padding: "16px" }}>
          <div className="card-badge" style={{ marginBottom: "10px" }}>Research brief</div>
          {scholarOutput ? (
            <div style={{ fontFamily: "var(--font-display)", fontSize: "var(--text-reply)", lineHeight: "var(--leading-reply)", color: "var(--text-primary)" }}>
              <MarkdownText content={scholarOutput} />
            </div>
          ) : (
            <div className="caelus-empty-state">
              {busy
                ? "Scholar is gathering sources and checking your Knowledge Graph..."
                : "Enter a topic above or click a starter prompt to get a grounded synthesis."}
            </div>
          )}

          {graphResults.length > 0 && (
            <div style={{ marginTop: "16px", paddingTop: "12px", borderTop: "1px solid var(--border-subtle)" }}>
              <div className="card-badge" style={{ marginBottom: "8px" }}>Supporting sources ({graphResults.length})</div>
              <div style={{ display: "flex", flexDirection: "column", gap: "6px" }}>
                {graphResults.map((ev, idx) => (
                  <div key={idx} className="caelus-list-row" style={{ fontSize: "var(--text-sm)", padding: "8px 10px" }}>
                    {ev}
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>

        <div className="card-cockpit" style={{ padding: "16px" }}>
          <div className="card-badge" style={{ marginBottom: "12px" }}>Vault health check</div>
          {auditReport ? (
            <>
              <div className="caelus-kpi-grid" style={{ gridTemplateColumns: "repeat(2, minmax(110px, 1fr))", marginBottom: "12px" }}>
                <div className="caelus-kpi-card">
                  <div className="caelus-kpi-label">Total Notes</div>
                  <div className="caelus-kpi-value">{auditReport.total_notes ?? "—"}</div>
                </div>
                <div className="caelus-kpi-card">
                  <div className="caelus-kpi-label">Broken Links</div>
                  <div className="caelus-kpi-value" style={{ color: brokenCount > 0 ? "var(--status-amber)" : "var(--status-emerald)" }}>
                    {brokenCount}
                  </div>
                </div>
                <div className="caelus-kpi-card">
                  <div className="caelus-kpi-label">Orphan Notes</div>
                  <div className="caelus-kpi-value" style={{ color: orphanCount > 0 ? "var(--status-amber)" : "var(--status-emerald)" }}>
                    {orphanCount}
                  </div>
                </div>
              </div>

              {brokenCount > 0 && (
                <div style={{ marginBottom: "10px" }}>
                  <div style={{ fontSize: "12px", fontWeight: 600, marginBottom: "6px", color: "var(--text-secondary)" }}>
                    Unlinked References
                  </div>
                  <div style={{ display: "flex", flexDirection: "column", gap: "4px", maxHeight: "140px", overflowY: "auto" }}>
                    {(auditReport.broken_links || []).slice(0, 8).map((item, idx) => (
                      <div key={idx} className="caelus-list-row" style={{ fontSize: "12px", padding: "6px 10px" }}>
                        {typeof item === "string" ? item : `${String(item.source || "")} → [[${String(item.target || "")}]]`}
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {orphanCount > 0 && (
                <div>
                  <div style={{ fontSize: "12px", fontWeight: 600, marginBottom: "6px", color: "var(--text-secondary)" }}>
                    Unconnected Notes
                  </div>
                  <div style={{ display: "flex", flexWrap: "wrap", gap: "5px" }}>
                    {(auditReport.orphan_notes || []).slice(0, 10).map((note) => (
                      <span key={note} className="caelus-chip" style={{ cursor: "default" }}>
                        {note}
                      </span>
                    ))}
                  </div>
                </div>
              )}
            </>
          ) : (
            <div className="caelus-empty-state">
              {daemonConnected ? "No vault connected yet. Configure your Obsidian Vault in Vault or Settings." : "Connect background service to view vault health."}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
