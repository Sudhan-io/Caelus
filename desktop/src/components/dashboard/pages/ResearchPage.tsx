import React, { useEffect, useState } from "react";
import { IconResearch, IconRefresh } from "../../ui/Icons";

interface ResearchPageProps {
  daemonConnected: boolean;
  sessionId: string;
}

export const ResearchPage: React.FC<ResearchPageProps> = ({ daemonConnected, sessionId }) => {
  const [topic, setTopic] = useState("");
  const [graphResults, setGraphResults] = useState<string[]>([]);
  const [auditReport, setAuditReport] = useState<Record<string, unknown> | null>(null);
  const [scholarOutput, setScholarOutput] = useState("");
  const [busy, setBusy] = useState(false);

  const loadVaultAudit = async () => {
    if (!daemonConnected) return;
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const res = await invoke<Record<string, unknown>>("vault_audit");
      setAuditReport(res);
    } catch {}
  };

  useEffect(() => {
    if (daemonConnected) {
      void loadVaultAudit();
    }
  }, [daemonConnected]);

  const handleRunResearch = async () => {
    if (!daemonConnected || !topic.trim()) return;
    setBusy(true);
    setScholarOutput("");
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const [kg, delRes] = await Promise.all([
        invoke<{ evidence?: Array<string | { text?: string; content?: string }> }>("query_knowledge_graph", {
          query: topic.trim(),
          maxHops: 2,
          limit: 10,
        }),
        invoke<{ results?: Array<{ output?: string; error?: string }> }>("delegate_subtasks", {
          sessionId,
          tasks: [
            {
              target_role: "scholar",
              objective: `Research and synthesize grounded findings on: ${topic.trim()}`,
            },
          ],
        }),
      ]);
      const ev = (kg.evidence || []).map((item) =>
        typeof item === "string" ? item : (item.text || item.content || JSON.stringify(item))
      );
      setGraphResults(ev);
      const first = (delRes.results || [])[0];
      setScholarOutput(first?.output || first?.error || "Scholar task completed.");
    } catch (e) {
      setScholarOutput(`Research error: ${String(e)}`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="page-container">
      <div className="page-header">
        <div>
          <h1 className="page-title">Scholar Research &amp; Vault Synthesis</h1>
          <p className="page-subtitle">
            Bounded SCHOLAR synthesis, GraphRAG multi-hop evidence lookup, and Obsidian vault health diagnostics.
          </p>
        </div>
        <button className="btn-secondary" onClick={() => void loadVaultAudit()} disabled={!daemonConnected || busy}>
          <IconRefresh size={14} /> Refresh Vault Audit
        </button>
      </div>

      <div className="glass-card" style={{ padding: "16px", marginBottom: "16px" }}>
        <div style={{ display: "flex", gap: "8px" }}>
          <input
            type="text"
            className="settings-input"
            placeholder="Enter a research topic or question for SCHOLAR + GraphRAG..."
            value={topic}
            onChange={(e) => setTopic(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && void handleRunResearch()}
            style={{ flex: 1 }}
          />
          <button className="btn-primary" onClick={() => void handleRunResearch()} disabled={!daemonConnected || busy}>
            <IconResearch size={14} /> {busy ? "Researching..." : "Synthesize"}
          </button>
        </div>
      </div>

      <div style={{ display: "grid", gridTemplateColumns: "1.3fr 1fr", gap: "16px" }}>
        <div className="glass-card" style={{ padding: "16px" }}>
          <h3 style={{ marginTop: 0, fontSize: "0.95rem" }}>Scholar Synthesis</h3>
          <pre style={{ whiteSpace: "pre-wrap", fontFamily: "inherit", fontSize: "0.86rem", opacity: 0.9 }}>
            {scholarOutput || "Run a research query to invoke SCHOLAR with GraphRAG grounding."}
          </pre>
          {graphResults.length > 0 && (
            <div style={{ marginTop: "12px" }}>
              <strong style={{ fontSize: "0.8rem" }}>Supporting Graph Evidence</strong>
              {graphResults.map((ev, idx) => (
                <div key={idx} style={{ fontSize: "0.8rem", marginTop: "6px", opacity: 0.8 }}>
                  • {ev}
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="glass-card" style={{ padding: "16px" }}>
          <h3 style={{ marginTop: 0, fontSize: "0.95rem" }}>Obsidian Vault Audit</h3>
          {auditReport ? (
            <pre style={{ whiteSpace: "pre-wrap", fontSize: "0.78rem", opacity: 0.85 }}>
              {JSON.stringify(auditReport, null, 2)}
            </pre>
          ) : (
            <div style={{ fontSize: "0.84rem", opacity: 0.7 }}>
              {daemonConnected ? "No vault audit data yet." : "Connect daemon to inspect vault health."}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
