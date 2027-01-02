/**
 * CAELUS — Memory, Knowledge Graph & Saved Workflows
 */

import React, { useEffect, useState } from "react";
import { SaturaCharacter } from "../../characters/CelestialCharacters";
import { IconRefresh, IconSpark } from "../../ui/Icons";
import { MarkdownText } from "../../common/MarkdownText";

interface MemoryItem {
  id: string;
  content: string;
  category?: string;
  memory_type?: string;
  salience?: number;
  confidence?: number;
  source?: string;
  created_at?: number;
}

interface KgNode {
  id: string;
  name?: string;
  title?: string;
  entity_type?: string;
  node_type?: string;
}

interface KgEdge {
  source?: string;
  target?: string;
  source_id?: string;
  target_id?: string;
  relation?: string;
}

interface ProceduralSkillItem {
  id: string;
  trigger_pattern: string;
  steps: Array<{ title?: string; tool_name?: string }>;
  success_count: number;
  failure_count?: number;
  last_error?: string;
  version?: number;
  verified: boolean;
}

interface LearningItem {
  id: string;
  kind: string;
  summary: string;
  source_tool?: string;
  error_text?: string;
  resolution?: string;
}

interface MemoryPageProps {
  daemonConnected: boolean;
}

const MEMORY_QUERY_LIMIT = 40;

export const MemoryPage: React.FC<MemoryPageProps> = ({ daemonConnected }) => {
  const isTauri = typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
  const [activeTab, setActiveTab] = useState<"memories" | "graph" | "workflows" | "scratchpad">("memories");
  const [query, setQuery] = useState("");
  const [memories, setMemories] = useState<MemoryItem[]>([]);
  const [kgQuery, setKgQuery] = useState("");
  const [kgNodes, setKgNodes] = useState<KgNode[]>([]);
  const [kgEdges, setKgEdges] = useState<KgEdge[]>([]);
  const [kgEvidence, setKgEvidence] = useState<string[]>([]);
  const [skills, setSkills] = useState<ProceduralSkillItem[]>([]);
  const [learnings, setLearnings] = useState<LearningItem[]>([]);
  const [userMd, setUserMd] = useState("");
  const [memoryMd, setMemoryMd] = useState("");
  const [busy, setBusy] = useState(false);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState("");
  const [errorMsg, setErrorMsg] = useState("");

  const searchMemories = async (q: string) => {
    if (!isTauri || !daemonConnected) return;
    setBusy(true);
    setErrorMsg("");
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const res = await invoke<{ memories?: MemoryItem[] } | MemoryItem[]>("query_memory", {
        query: q,
        limit: MEMORY_QUERY_LIMIT,
      });
      setMemories(Array.isArray(res) ? res : res?.memories || []);
    } catch (e) {
      setErrorMsg(`Could not search memories: ${String(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const loadSubgraph = async () => {
    if (!isTauri || !daemonConnected) return;
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const res = await invoke<{ nodes?: KgNode[]; edges?: KgEdge[] }>("get_kg_subgraph", {
        nodeId: "",
        limit: 50,
      });
      setKgNodes(res?.nodes || []);
      setKgEdges(res?.edges || []);
    } catch (e) {
      setErrorMsg(`Could not load Knowledge Graph: ${String(e)}`);
    }
  };

  const loadSkills = async () => {
    if (!isTauri || !daemonConnected) return;
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const [skRes, lrRes] = await Promise.all([
        invoke<{ skills?: ProceduralSkillItem[] }>("list_procedural_skills", { limit: 30 }),
        invoke<{ learnings?: LearningItem[] }>("list_learnings", { limit: 20 }),
      ]);
      setSkills(skRes?.skills || []);
      setLearnings(lrRes?.learnings || []);
    } catch (e) {
      setErrorMsg(`Could not load saved workflows: ${String(e)}`);
    }
  };

  const handleExportTrajectories = async () => {
    if (!isTauri || !daemonConnected) return;
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const res = await invoke<{ skills?: unknown[]; learnings?: unknown[] }>("export_trajectories", { limit: 50 });
      const blob = new Blob([JSON.stringify(res ?? {}, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `caelus-trajectories-${new Date().toISOString().slice(0, 10)}.json`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      setStatusMsg(
        `Downloaded ${res?.skills?.length ?? 0} skill trajectories & ${res?.learnings?.length ?? 0} Reflexion learnings.`
      );
    } catch (e) {
      setErrorMsg(`Trajectory export failed: ${String(e)}`);
    }
  };

  const loadScratchpad = async () => {
    if (!isTauri || !daemonConnected) return;
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const res = await invoke<{ user_md?: string; memory_md?: string }>("get_core_scratchpad");
      setUserMd(res?.user_md || "");
      setMemoryMd(res?.memory_md || "");
    } catch (e) {
      setErrorMsg(`Could not load core scratchpad: ${String(e)}`);
    }
  };

  const handleSaveScratchpad = async () => {
    if (!isTauri || !daemonConnected) return;
    setBusy(true);
    setErrorMsg("");
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      await invoke("update_core_scratchpad", { userMd, memoryMd });
      setStatusMsg("Saved USER.md & MEMORY.md core scratchpad.");
    } catch (e) {
      setErrorMsg(`Could not save scratchpad: ${String(e)}`);
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    if (daemonConnected) {
      void searchMemories("");
      void loadSubgraph();
      void loadSkills();
      void loadScratchpad();
    }
  }, [daemonConnected]);

  const handleGraphSearch = async () => {
    if (!isTauri || !daemonConnected || !kgQuery.trim()) return;
    setBusy(true);
    setErrorMsg("");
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
      if (res?.entities) setKgNodes(res.entities);
      if (res?.edges) setKgEdges(res.edges);
      const evList = (res?.evidence || []).map((ev) =>
        typeof ev === "string" ? ev : ev.text || ev.content || ""
      ).filter(Boolean);
      setKgEvidence(evList);
    } catch (e) {
      setErrorMsg(`Knowledge Graph query failed: ${String(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteMemory = async (id: string) => {
    if (!isTauri || !daemonConnected || deletingId === id) return;
    setDeletingId(id);
    setErrorMsg("");
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      await invoke("delete_memory", { recordId: id });
      setMemories((prev) => prev.filter((m) => m.id !== id));
      setStatusMsg("Memory permanently forgotten and recorded in deletion ledger.");
    } catch (e) {
      setErrorMsg(`Could not delete memory: ${String(e)}`);
    } finally {
      setDeletingId((prev) => (prev === id ? null : prev));
    }
  };

  const handleConsolidate = async () => {
    if (!isTauri || !daemonConnected) return;
    setBusy(true);
    setErrorMsg("");
    setStatusMsg("Organizing and merging duplicate memories...");
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const res = await invoke<{
        result?: { merged?: number; decayed?: number };
        merged?: number;
        consolidated?: number;
        decayed?: number;
      }>("run_memory_consolidation");
      const merged = Number(res?.result?.merged ?? res?.merged ?? res?.consolidated ?? 0);
      const decayed = Number(res?.result?.decayed ?? res?.decayed ?? 0);
      setStatusMsg(
        `Memory cleanup finished (${merged} merged, ${decayed} expired entries tidied).`
      );
      await Promise.all([searchMemories(query), loadSubgraph()]);
    } catch (e) {
      setErrorMsg(`Consolidation failed: ${String(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const handleExport = async () => {
    if (!isTauri || !daemonConnected) return;
    setErrorMsg("");
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const exported = await invoke<Record<string, unknown>>("export_memories");
      const blob = new Blob([JSON.stringify(exported, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `caelus-memories-${new Date().toISOString().slice(0, 10)}.json`;
      a.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      setStatusMsg("Downloaded your memories export file.");
    } catch (e) {
      setErrorMsg(`Export failed: ${String(e)}`);
    }
  };

  const handleReplaySkill = async (skillId: string) => {
    if (!isTauri || !daemonConnected) return;
    setBusy(true);
    setErrorMsg("");
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const res = await invoke<{ replayed_steps?: number }>("replay_procedural_skill", { skillId });
      setStatusMsg(
        `Completed workflow replay (${res?.replayed_steps ?? 0} step${res?.replayed_steps === 1 ? "" : "s"} verified).`
      );
      await loadSkills();
    } catch (e) {
      setErrorMsg(`Workflow paused or blocked by security check: ${String(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const loadedMemoryCountLabel =
    memories.length >= MEMORY_QUERY_LIMIT ? `${memories.length}+` : `${memories.length}`;

  return (
    <div className="page-container">
      <div className="page-header-block flex-between" style={{ gap: "16px", flexWrap: "wrap" }}>
        <div style={{ display: "flex", alignItems: "center", gap: "14px" }}>
          <SaturaCharacter size={48} state={busy ? "THINKING" : "IDLE"} />
          <div>
            <h2 className="page-title">Memory &amp; Knowledge</h2>
            <p className="page-subtitle">
              What Caelus remembers about your preferences, connected concepts, and repeatable workflows — stored privately on your PC.
            </p>
          </div>
        </div>
        <div style={{ display: "flex", gap: "8px", flexWrap: "wrap" }}>
          <button className="noir-btn-secondary" onClick={() => void handleExport()} disabled={!daemonConnected || busy}>
            Export Memories
          </button>
          <button className="noir-btn-primary" onClick={() => void handleConsolidate()} disabled={!daemonConnected || busy}>
            <IconSpark size={14} /> Organize &amp; Deduplicate
          </button>
        </div>
      </div>

      {/* Calm Overview KPIs */}
      <div className="caelus-kpi-grid">
        <div className="caelus-kpi-card">
          <div className="caelus-kpi-label">Loaded Memories</div>
          <div className="caelus-kpi-value">{loadedMemoryCountLabel}</div>
        </div>
        <div className="caelus-kpi-card">
          <div className="caelus-kpi-label">Knowledge Entities</div>
          <div className="caelus-kpi-value">{kgNodes.length}</div>
        </div>
        <div className="caelus-kpi-card">
          <div className="caelus-kpi-label">Connected Links</div>
          <div className="caelus-kpi-value">{kgEdges.length}</div>
        </div>
        <div className="caelus-kpi-card">
          <div className="caelus-kpi-label">Learned Workflows</div>
          <div className="caelus-kpi-value">{skills.length}</div>
        </div>
      </div>

      {statusMsg && (
        <div className="card-cockpit" style={{ marginBottom: "14px", padding: "10px 14px", borderColor: "rgba(16, 185, 129, 0.35)", fontSize: "13px" }}>
          {statusMsg}
        </div>
      )}
      {errorMsg && (
        <div className="card-cockpit" style={{ marginBottom: "14px", padding: "10px 14px", borderColor: "rgba(244, 63, 94, 0.4)", fontSize: "13px" }}>
          {errorMsg}
        </div>
      )}

      {/* Clean Tab Strip */}
      <div style={{ marginBottom: "14px" }}>
        <div className="caelus-tab-strip" role="tablist">
          <button
            className={`caelus-tab-btn ${activeTab === "memories" ? "active" : ""}`}
            onClick={() => setActiveTab("memories")}
          >
            Saved Memories ({loadedMemoryCountLabel})
          </button>
          <button
            className={`caelus-tab-btn ${activeTab === "graph" ? "active" : ""}`}
            onClick={() => setActiveTab("graph")}
          >
            Knowledge Graph ({kgNodes.length})
          </button>
          <button
            className={`caelus-tab-btn ${activeTab === "workflows" ? "active" : ""}`}
            onClick={() => setActiveTab("workflows")}
          >
            Saved Workflows ({skills.length})
          </button>
          <button
            className={`caelus-tab-btn ${activeTab === "scratchpad" ? "active" : ""}`}
            onClick={() => setActiveTab("scratchpad")}
          >
            Core Scratchpad
          </button>
        </div>
      </div>

      {activeTab === "memories" && (
        <div className="card-cockpit" style={{ padding: "16px" }}>
          <div style={{ display: "flex", gap: "8px", marginBottom: "14px" }}>
            <input
              type="text"
              className="onboarding-input"
              placeholder="Search facts, preferences, and past learnings..."
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && void searchMemories(query)}
              style={{ flex: 1 }}
            />
            <button className="noir-btn-secondary" onClick={() => void searchMemories(query)} disabled={!daemonConnected || busy}>
              <IconRefresh size={14} /> Search
            </button>
          </div>

          <div style={{ display: "flex", flexDirection: "column", gap: "8px", maxHeight: "480px", overflowY: "auto" }}>
            {memories.length === 0 ? (
              <div className="caelus-empty-state">
                {daemonConnected
                  ? "No matching memories found yet. As you chat or sync your Obsidian vault, important facts appear here."
                  : "Start or connect the Caelus background service to inspect your private memory."}
              </div>
            ) : (
              memories.map((m) => (
                <div key={m.id} className="caelus-list-row">
                  <div style={{ flex: 1 }}>
                    <div style={{ fontSize: "var(--text-sm)", lineHeight: 1.5, color: "var(--text-primary)" }}><MarkdownText content={m.content} compact /></div>
                    <div style={{ display: "flex", gap: "10px", marginTop: "6px", fontSize: "var(--text-xs)", color: "var(--text-muted)" }}>
                      <span className="card-badge" style={{ margin: 0 }}>{m.memory_type || m.category || "fact"}</span>
                      <span>Confidence: {Math.round((m.confidence ?? 0.9) * 100)}%</span>
                      <span>Importance: {Math.round((m.salience ?? 0.5) * 100)}%</span>
                    </div>
                  </div>
                  <button
                    className="noir-btn-secondary"
                    title="Forget this memory permanently"
                    disabled={deletingId === m.id}
                    onClick={() => void handleDeleteMemory(m.id)}
                  >
                    {deletingId === m.id ? "Forgetting..." : "Forget"}
                  </button>
                </div>
              ))
            )}
          </div>
        </div>
      )}

      {activeTab === "graph" && (
        <div className="card-cockpit" style={{ padding: "16px" }}>
          <div style={{ display: "flex", gap: "8px", marginBottom: "14px" }}>
            <input
              type="text"
              className="onboarding-input"
              placeholder="Ask how topics or notes connect (multi-hop Knowledge Graph search)..."
              value={kgQuery}
              onChange={(e) => setKgQuery(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && void handleGraphSearch()}
              style={{ flex: 1 }}
            />
            <button className="noir-btn-primary" onClick={() => void handleGraphSearch()} disabled={!daemonConnected || busy}>
              Explore Connections
            </button>
            <button className="noir-btn-secondary" onClick={() => void loadSubgraph()} disabled={!daemonConnected || busy}>
              Reset
            </button>
          </div>

          {kgEvidence.length > 0 && (
            <div style={{ marginBottom: "16px" }}>
              <div className="card-badge" style={{ marginBottom: "8px" }}>Grounded evidence</div>
              <div style={{ display: "flex", flexDirection: "column", gap: "6px" }}>
                {kgEvidence.map((ev, idx) => (
                  <div key={idx} className="caelus-list-row" style={{ fontSize: "var(--text-sm)" }}>
                    {ev}
                  </div>
                ))}
              </div>
            </div>
          )}

          <div style={{ marginBottom: "14px" }}>
            <div className="card-badge" style={{ marginBottom: "8px" }}>Concepts ({kgNodes.length})</div>
            <div style={{ display: "flex", flexWrap: "wrap", gap: "6px" }}>
              {kgNodes.slice(0, 30).map((n) => (
                <button
                  key={n.id}
                  className="caelus-chip"
                  onClick={() => {
                    const label = n.title || n.name || n.id;
                    setKgQuery(label);
                    setStatusMsg("");
                  }}
                >
                  {n.title || n.name || n.id}
                </button>
              ))}
              {kgNodes.length === 0 && (
                <span style={{ fontSize: "var(--text-sm)", color: "var(--text-muted)" }}>
                  Connect your Obsidian Vault or run consolidation to populate concepts.
                </span>
              )}
            </div>
          </div>

          <div>
            <div className="card-badge" style={{ marginBottom: "8px" }}>Relationships ({kgEdges.length})</div>
            <div style={{ display: "flex", flexDirection: "column", gap: "6px", maxHeight: "260px", overflowY: "auto" }}>
              {kgEdges.slice(0, 30).map((e, i) => (
                <div key={i} className="caelus-list-row" style={{ fontSize: "var(--text-sm)", padding: "8px 12px" }}>
                  <span>
                    <strong>{e.source || e.source_id}</strong>
                    <span style={{ margin: "0 8px", color: "var(--accent-cyan)" }}>— {e.relation || "relates to"} →</span>
                    <strong>{e.target || e.target_id}</strong>
                  </span>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {activeTab === "workflows" && (
        <div className="card-cockpit" style={{ padding: "16px" }}>
          <div className="flex-between" style={{ marginBottom: "12px" }}>
            <div style={{ fontSize: "13px", color: "var(--text-secondary)" }}>
              Completed multi-step plans are saved here as reusable workflows. Replaying a workflow always respects your security approvals.
            </div>
            <div style={{ display: "flex", gap: "8px" }}>
              <button className="noir-btn-secondary" onClick={() => void handleExportTrajectories()} disabled={!daemonConnected || busy}>
                Export Trajectories
              </button>
              <button className="noir-btn-secondary" onClick={() => void loadSkills()} disabled={!daemonConnected || busy}>
                <IconRefresh size={13} /> Refresh
              </button>
            </div>
          </div>

          <div style={{ display: "flex", flexDirection: "column", gap: "8px" }}>
            {skills.length === 0 ? (
              <div className="caelus-empty-state">
                No learned workflows yet. Run a multi-step plan in <strong>Tasks</strong> and Caelus will save repeatable steps here automatically.
              </div>
            ) : (
              skills.map((sk) => (
                <div key={sk.id} className="caelus-list-row">
                  <div style={{ flex: 1 }}>
                    <div style={{ fontSize: "var(--text-sm)", fontWeight: 600, marginBottom: "4px" }}>
                      {sk.trigger_pattern}{" "}
                      <span style={{ fontSize: "var(--text-xs)", color: "var(--text-muted)", fontWeight: 400 }}>
                        v{sk.version ?? 1}
                      </span>
                    </div>
                    <div style={{ display: "flex", gap: "6px", flexWrap: "wrap", alignItems: "center" }}>
                      {sk.steps.map((st, idx) => (
                        <span key={idx} className="caelus-chip" style={{ cursor: "default" }}>
                          {idx + 1}. {st.tool_name || st.title || "step"}
                        </span>
                      ))}
                      <span style={{ fontSize: "var(--text-xs)", color: "var(--text-muted)", marginLeft: "4px" }}>
                        · Run {sk.success_count} time{sk.success_count === 1 ? "" : "s"}
                        {(sk.failure_count ?? 0) > 0 ? ` · ${sk.failure_count} failed` : ""}
                      </span>
                    </div>
                    {sk.last_error && (
                      <div style={{ fontSize: "var(--text-xs)", color: "#fda4af", marginTop: "4px" }}>
                        Last error: {sk.last_error}
                      </div>
                    )}
                  </div>
                  <button
                    className="noir-btn-primary"
                    onClick={() => void handleReplaySkill(sk.id)}
                    disabled={!daemonConnected || busy}
                  >
                    Replay Safely
                  </button>
                </div>
              ))
            )}
          </div>

          {learnings.length > 0 && (
            <div style={{ marginTop: "18px", paddingTop: "14px", borderTop: "1px solid var(--border-subtle)" }}>
              <div style={{ fontSize: "13px", fontWeight: 600, marginBottom: "8px" }}>
                Reflexion Learnings (.learnings)
              </div>
              <div style={{ display: "flex", flexDirection: "column", gap: "6px" }}>
                {learnings.slice(0, 8).map((lr) => (
                  <div key={lr.id} style={{ fontSize: "12.5px", color: "var(--text-secondary)" }}>
                    <span className="caelus-chip" style={{ marginRight: "6px" }}>{lr.kind}</span>
                    {lr.summary}
                    {lr.resolution ? ` → ${lr.resolution}` : ""}
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}

      {activeTab === "scratchpad" && (
        <div className="card-cockpit" style={{ padding: "16px", display: "flex", flexDirection: "column", gap: "14px" }}>
          <div className="flex-between">
            <div style={{ fontSize: "13px", color: "var(--text-secondary)" }}>
              Bounded core memory injected into every turn&apos;s private system context (redacted from cloud unless vault consent is enabled).
            </div>
            <button className="noir-btn-primary" onClick={() => void handleSaveScratchpad()} disabled={!daemonConnected || busy}>
              Save Scratchpad
            </button>
          </div>
          <div>
            <div className="flex-between" style={{ fontSize: "12px", marginBottom: "4px", color: "var(--text-muted)" }}>
              <span>USER.md (Preferences &amp; Identity)</span>
              <span>{userMd.length} / 2000</span>
            </div>
            <textarea
              className="onboarding-input"
              rows={5}
              maxLength={2000}
              value={userMd}
              onChange={(e) => setUserMd(e.target.value)}
              placeholder="Write concise user preferences (e.g., preferred editor, timezone, style)..."
              style={{ width: "100%", fontFamily: "var(--font-ui)", fontSize: "var(--text-sm)" }}
            />
          </div>
          <div>
            <div className="flex-between" style={{ fontSize: "var(--text-xs)", marginBottom: "4px", color: "var(--text-muted)" }}>
              <span>MEMORY.md (Durable Working Notes)</span>
              <span>{memoryMd.length} / 3000</span>
            </div>
            <textarea
              className="onboarding-input"
              rows={7}
              maxLength={3000}
              value={memoryMd}
              onChange={(e) => setMemoryMd(e.target.value)}
              placeholder="Write durable high-signal facts CAELUS should always remember..."
              style={{ width: "100%", fontFamily: "var(--font-ui)", fontSize: "var(--text-sm)" }}
            />
          </div>
        </div>
      )}
    </div>
  );
};
