import React, { useEffect, useState } from "react";
import { IconRefresh, IconSpark } from "../../ui/Icons";

interface MemoryItem {
  id: string;
  content: string;
  category?: string;
  salience?: number;
  confidence?: number;
  provenance?: string;
  created_at?: number;
}

interface KgNode {
  id: string;
  name?: string;
  entity_type?: string;
}

interface KgEdge {
  source?: string;
  target?: string;
  relation?: string;
}

interface ProceduralSkillItem {
  id: string;
  trigger_pattern: string;
  steps: Array<{ title?: string; tool_name?: string }>;
  success_count: number;
  verified: boolean;
}

interface MemoryPageProps {
  daemonConnected: boolean;
}

export const MemoryPage: React.FC<MemoryPageProps> = ({ daemonConnected }) => {
  const [query, setQuery] = useState("");
  const [memories, setMemories] = useState<MemoryItem[]>([]);
  const [kgQuery, setKgQuery] = useState("");
  const [kgNodes, setKgNodes] = useState<KgNode[]>([]);
  const [kgEdges, setKgEdges] = useState<KgEdge[]>([]);
  const [kgEvidence, setKgEvidence] = useState<string[]>([]);
  const [skills, setSkills] = useState<ProceduralSkillItem[]>([]);
  const [busy, setBusy] = useState(false);
  const [statusMsg, setStatusMsg] = useState("");

  const searchMemories = async (q: string) => {
    if (!daemonConnected) return;
    setBusy(true);
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const res = await invoke<{ memories?: MemoryItem[] } | MemoryItem[]>("query_memory", {
        query: q,
        limit: 30,
      });
      const list = Array.isArray(res) ? res : (res.memories || []);
      setMemories(list);
    } catch (e) {
      setStatusMsg(`Memory query failed: ${String(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const loadSubgraph = async () => {
    if (!daemonConnected) return;
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const res = await invoke<{ nodes?: KgNode[]; edges?: KgEdge[] }>("get_kg_subgraph", {
        limit: 40,
      });
      setKgNodes(res.nodes || []);
      setKgEdges(res.edges || []);
    } catch {}
  };

  useEffect(() => {
    if (daemonConnected) {
      void searchMemories("");
      void loadSubgraph();
      void loadSkills();
    }
  }, [daemonConnected]);

  const loadSkills = async () => {
    if (!daemonConnected) return;
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const res = await invoke<{ skills?: ProceduralSkillItem[] }>("list_procedural_skills", { limit: 30 });
      setSkills(res.skills || []);
    } catch {}
  };

  const handleReplaySkill = async (skillId: string) => {
    if (!daemonConnected) return;
    setBusy(true);
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const res = await invoke<{ replayed_steps?: number }>("replay_procedural_skill", { skillId });
      setStatusMsg(`Replayed procedural skill ${skillId} (${res.replayed_steps ?? 0} step(s)) via ExecutionFirewall.`);
      await loadSkills();
    } catch (e) {
      setStatusMsg(`Skill replay blocked/failed: ${String(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const handleGraphSearch = async () => {
    if (!daemonConnected || !kgQuery.trim()) return;
    setBusy(true);
    setStatusMsg("");
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const res = await invoke<{
        entities?: KgNode[];
        edges?: KgEdge[];
        evidence?: Array<string | { text?: string; content?: string }>;
      }>("query_knowledge_graph", {
        query: kgQuery.trim(),
        maxHops: 2,
        limit: 12,
      });
      if (res.entities) setKgNodes(res.entities);
      if (res.edges) setKgEdges(res.edges);
      const evList = (res.evidence || []).map((ev) =>
        typeof ev === "string" ? ev : (ev.text || ev.content || JSON.stringify(ev))
      );
      setKgEvidence(evList);
    } catch (e) {
      setStatusMsg(`GraphRAG query failed: ${String(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteMemory = async (id: string) => {
    if (!daemonConnected) return;
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      await invoke("delete_memory", { memoryId: id });
      setMemories((prev) => prev.filter((m) => m.id !== id));
      setStatusMsg(`Deleted memory ${id} with cryptographic tombstone.`);
    } catch (e) {
      setStatusMsg(`Delete failed: ${String(e)}`);
    }
  };

  const handleConsolidate = async () => {
    if (!daemonConnected) return;
    setBusy(true);
    setStatusMsg("Running autoDream consolidation...");
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const res = await invoke<Record<string, unknown>>("run_memory_consolidation");
      setStatusMsg(`Consolidation complete: ${JSON.stringify(res)}`);
      await loadSubgraph();
    } catch (e) {
      setStatusMsg(`Consolidation failed: ${String(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const handleExport = async () => {
    if (!daemonConnected) return;
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const res = await invoke<{ path?: string; count?: number }>("export_memories");
      setStatusMsg(`Exported ${res.count ?? memories.length} memories to ${res.path || "data directory"}.`);
    } catch (e) {
      setStatusMsg(`Export failed: ${String(e)}`);
    }
  };

  return (
    <div className="page-container">
      <div className="page-header">
        <div>
          <h1 className="page-title">Continuum Memory &amp; Knowledge Graph</h1>
          <p className="page-subtitle">
            Inspect hybrid SQLite/FTS5/vector memories, traverse GraphRAG entities, and trigger autoDream consolidation.
          </p>
        </div>
        <div style={{ display: "flex", gap: "8px" }}>
          <button className="btn-secondary" onClick={handleExport} disabled={!daemonConnected || busy}>
            Export JSON
          </button>
          <button className="btn-primary" onClick={handleConsolidate} disabled={!daemonConnected || busy}>
            <IconSpark size={14} /> Run Consolidation
          </button>
        </div>
      </div>

      {statusMsg && (
        <div className="glass-card" style={{ marginBottom: "14px", padding: "10px 14px", fontSize: "0.85rem" }}>
          {statusMsg}
        </div>
      )}

      <div style={{ display: "grid", gridTemplateColumns: "1.2fr 1fr", gap: "16px" }}>
        <div className="glass-card" style={{ padding: "16px" }}>
          <div style={{ display: "flex", gap: "8px", marginBottom: "12px" }}>
            <input
              type="text"
              className="settings-input"
              placeholder="Search persistent memories (FTS5 + semantic)..."
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && void searchMemories(query)}
              style={{ flex: 1 }}
            />
            <button className="btn-secondary" onClick={() => void searchMemories(query)} disabled={!daemonConnected || busy}>
              <IconRefresh size={14} /> Search
            </button>
          </div>

          <div style={{ display: "flex", flexDirection: "column", gap: "8px", maxHeight: "460px", overflowY: "auto" }}>
            {memories.length === 0 ? (
              <div style={{ opacity: 0.7, fontSize: "0.85rem" }}>
                {daemonConnected ? "No matching memories found." : "Connect daemon to inspect Continuum Memory."}
              </div>
            ) : (
              memories.map((m) => (
                <div
                  key={m.id}
                  style={{
                    border: "1px solid rgba(255,255,255,0.08)",
                    borderRadius: "10px",
                    padding: "10px 12px",
                    display: "flex",
                    justifyContent: "space-between",
                    gap: "10px",
                  }}
                >
                  <div style={{ flex: 1 }}>
                    <div style={{ fontSize: "0.88rem", lineHeight: 1.4 }}>{m.content}</div>
                    <div style={{ fontSize: "0.75rem", opacity: 0.65, marginTop: "4px" }}>
                      {m.category || "fact"} · salience {(m.salience ?? 0.5).toFixed(2)} · conf {(m.confidence ?? 0.8).toFixed(2)}
                    </div>
                  </div>
                  <button
                    className="btn-secondary"
                    title="Delete memory (cryptographic tombstone)"
                    onClick={() => void handleDeleteMemory(m.id)}
                  >
                    Delete
                  </button>
                </div>
              ))
            )}
          </div>
        </div>

        <div className="glass-card" style={{ padding: "16px" }}>
          <div style={{ display: "flex", gap: "8px", marginBottom: "12px" }}>
            <input
              type="text"
              className="settings-input"
              placeholder="Query GraphRAG (2-hop entity traversal)..."
              value={kgQuery}
              onChange={(e) => setKgQuery(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && void handleGraphSearch()}
              style={{ flex: 1 }}
            />
            <button className="btn-secondary" onClick={() => void handleGraphSearch()} disabled={!daemonConnected || busy}>
              Traverse
            </button>
          </div>

          <div style={{ fontSize: "0.8rem", opacity: 0.75, marginBottom: "8px" }}>
            Entities ({kgNodes.length}) · Relations ({kgEdges.length})
          </div>
          <div style={{ display: "flex", flexWrap: "wrap", gap: "6px", marginBottom: "12px" }}>
            {kgNodes.slice(0, 20).map((n) => (
              <span key={n.id} className="badge" style={{ fontSize: "0.75rem" }}>
                {n.name || n.id}
              </span>
            ))}
          </div>

          {kgEvidence.length > 0 && (
            <div style={{ display: "flex", flexDirection: "column", gap: "6px", marginBottom: "10px" }}>
              <strong style={{ fontSize: "0.8rem" }}>GraphRAG Evidence</strong>
              {kgEvidence.map((ev, idx) => (
                <div key={idx} style={{ fontSize: "0.8rem", opacity: 0.88, padding: "6px 8px", background: "rgba(255,255,255,0.04)", borderRadius: "8px" }}>
                  {ev}
                </div>
              ))}
            </div>
          )}

          <div style={{ maxHeight: "220px", overflowY: "auto", fontSize: "0.78rem", opacity: 0.8 }}>
            {kgEdges.slice(0, 25).map((e, i) => (
              <div key={i} style={{ padding: "3px 0" }}>
                {e.source} —[{e.relation || "related_to"}]→ {e.target}
              </div>
            ))}
          </div>
        </div>
      </div>

      <div className="glass-card" style={{ padding: "16px", marginTop: "16px" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "10px" }}>
          <h3 style={{ margin: 0, fontSize: "0.95rem" }}>Induced Procedural Skills ({skills.length})</h3>
          <button className="btn-secondary" onClick={() => void loadSkills()} disabled={!daemonConnected || busy}>
            <IconRefresh size={13} /> Refresh
          </button>
        </div>
        <div style={{ display: "flex", flexDirection: "column", gap: "8px" }}>
          {skills.length === 0 ? (
            <div style={{ fontSize: "0.83rem", opacity: 0.7 }}>
              No induced procedural skills yet. Successful multi-step task plans are automatically captured here.
            </div>
          ) : (
            skills.map((sk) => (
              <div
                key={sk.id}
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  padding: "8px 12px",
                  borderRadius: "8px",
                  border: "1px solid rgba(255,255,255,0.08)",
                }}
              >
                <div>
                  <div style={{ fontSize: "0.86rem", fontWeight: 500 }}>{sk.trigger_pattern}</div>
                  <div style={{ fontSize: "0.75rem", opacity: 0.7 }}>
                    {sk.steps.length} step(s) · {sk.success_count} run(s) · {sk.verified ? "Verified" : "Unverified"}
                  </div>
                </div>
                <button
                  className="btn-secondary"
                  onClick={() => void handleReplaySkill(sk.id)}
                  disabled={!daemonConnected || busy}
                >
                  Replay (Firewall-Gated)
                </button>
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
};
