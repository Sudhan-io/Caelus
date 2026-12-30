/**
 * CAELUS — Functional Specialist Roles & Bounded Subagent Delegation Topology
 */

import React, { useEffect, useState } from "react";
import {
  CharacterFamily,
  SaturaCharacter,
  LunaCharacter,
  OrbitaCharacter,
  ThenaCharacter,
} from "../../characters/CelestialCharacters";
import { IconRefresh, IconChevronRight } from "../../ui/Icons";

export type SpecialistRoleId = "companion" | "scholar" | "architect" | "advisor";

export interface SpecialistRoleMeta {
  id: SpecialistRoleId;
  title: string;
  summary: string;
  max_permission_tier: string;
  can_delegate: boolean;
  routing_preference: string;
  allowed_tools: string[] | null;
  denied_tools: string[];
}

export interface SubagentRunRecord {
  run_id: string;
  parent_session_id: string;
  child_session_id: string;
  parent_role: string;
  target_role: string;
  objective?: string;
  depth: number;
  status: string;
  output: string;
  validated: boolean;
  validation_note: string;
  tools_used: string[];
  duration_ms: number;
  error?: string | null;
  created_at: number;
}

const DEFAULT_ROLES: SpecialistRoleMeta[] = [
  {
    id: "companion",
    title: "COMPANION — Personal & Conversational Assistant",
    summary: "Natural conversation, personal organization, memory/vault queries, and everyday assistance.",
    max_permission_tier: "TIER_2_MUTATION",
    can_delegate: false,
    routing_preference: "conversational",
    allowed_tools: ["read_file", "list_directory", "search_local_history", "search_obsidian_vault", "query_knowledge_graph", "http_fetch"],
    denied_tools: ["powershell_exec", "delete_file", "kill_process", "write_file", "edit_file", "run_build_tests"],
  },
  {
    id: "scholar",
    title: "SCHOLAR — Research & Synthesis Specialist",
    summary: "Literature/web investigation, source verification, Obsidian research synthesis, without OS or codebase mutation.",
    max_permission_tier: "TIER_2_MUTATION",
    can_delegate: false,
    routing_preference: "reasoning",
    allowed_tools: ["read_file", "grep_search", "search_local_history", "search_obsidian_vault", "query_knowledge_graph", "http_fetch", "write_obsidian_note"],
    denied_tools: ["powershell_exec", "delete_file", "kill_process", "write_file", "edit_file", "apply_multi_file_patch", "run_build_tests"],
  },
  {
    id: "architect",
    title: "ARCHITECT — Engineering & Systems Specialist",
    summary: "Codebase analysis, multi-file editing, refactoring, sandboxed builds, and automated verification.",
    max_permission_tier: "TIER_3_HIGH_IMPACT",
    can_delegate: false,
    routing_preference: "coding",
    allowed_tools: null,
    denied_tools: [],
  },
  {
    id: "advisor",
    title: "ADVISOR — Strategy, Planning & Supervision Specialist",
    summary: "Project decomposition, prioritization, and bounded delegation to SCHOLAR and ARCHITECT subagents.",
    max_permission_tier: "TIER_2_MUTATION",
    can_delegate: true,
    routing_preference: "strategic",
    allowed_tools: ["read_file", "list_directory", "search_local_history", "search_obsidian_vault", "query_knowledge_graph", "find_symbols"],
    denied_tools: ["powershell_exec", "delete_file", "kill_process", "write_file", "edit_file", "run_build_tests"],
  },
];

interface AgentsPageProps {
  activeCompanion: CharacterFamily;
  activeRole: SpecialistRoleId;
  onSelectRole: (roleId: SpecialistRoleId) => void;
  sessionId: string;
  daemonConnected: boolean;
}

export const AgentsPage: React.FC<AgentsPageProps> = ({
  activeCompanion,
  activeRole,
  onSelectRole,
  sessionId,
  daemonConnected,
}) => {
  const isTauri = typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
  const [roles, setRoles] = useState<SpecialistRoleMeta[]>(DEFAULT_ROLES);
  const [runs, setRuns] = useState<SubagentRunRecord[]>([]);
  const [delegateTarget, setDelegateTarget] = useState<"scholar" | "architect">("scholar");
  const [delegateObjective, setDelegateObjective] = useState("");
  const [isDelegating, setIsDelegating] = useState(false);
  const [statusMsg, setStatusMsg] = useState("");
  const [errorMsg, setErrorMsg] = useState("");

  const refreshData = async () => {
    if (!isTauri || !daemonConnected) return;
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const [rolesRes, runsRes] = await Promise.all([
        invoke<{ roles?: SpecialistRoleMeta[] }>("list_specialist_roles"),
        invoke<{ runs?: SubagentRunRecord[] }>("list_subagent_runs", { limit: 30, parentSessionId: null }),
      ]);
      if (rolesRes && Array.isArray(rolesRes.roles) && rolesRes.roles.length > 0) {
        setRoles(rolesRes.roles);
      }
      if (runsRes && Array.isArray(runsRes.runs)) {
        setRuns(runsRes.runs);
      }
    } catch (err) {
      setErrorMsg(String(err));
    }
  };

  useEffect(() => {
    void refreshData();
  }, [daemonConnected, sessionId]);

  const handleRoleSelect = async (nextRole: SpecialistRoleId) => {
    setErrorMsg("");
    onSelectRole(nextRole);
    if (isTauri && daemonConnected) {
      try {
        const { invoke } = await import("@tauri-apps/api/core");
        await invoke("set_active_role", { roleId: nextRole, sessionId });
        setStatusMsg(`Active specialist role set to ${nextRole.toUpperCase()} (voice stays ${activeCompanion.toUpperCase()}).`);
      } catch (err) {
        setErrorMsg(String(err));
      }
    } else {
      setStatusMsg(`Preview specialist role set to ${nextRole.toUpperCase()}.`);
    }
  };

  const handleDelegate = async () => {
    const obj = delegateObjective.trim();
    if (!obj || !isTauri || !daemonConnected) return;
    setIsDelegating(true);
    setErrorMsg("");
    setStatusMsg("");
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const res = await invoke<{ all_validated?: boolean; aggregated_summary?: string }>("delegate_subtasks", {
        specs: [{ target_role: delegateTarget, objective: obj, max_tool_turns: 4 }],
        parentSessionId: sessionId,
        parentRoleId: activeRole,
      });
      setDelegateObjective("");
      setStatusMsg(
        res?.all_validated
          ? `Delegated to ${delegateTarget.toUpperCase()} and verified output.`
          : `Delegation finished with validation note.`
      );
      await refreshData();
    } catch (err) {
      setErrorMsg(String(err));
    } finally {
      setIsDelegating(false);
    }
  };

  const renderCompanionBadge = () => {
    switch (activeCompanion) {
      case "satura":
        return <SaturaCharacter size={56} />;
      case "luna":
        return <LunaCharacter size={56} />;
      case "orbita":
        return <OrbitaCharacter size={56} />;
      case "thena":
        return <ThenaCharacter size={56} />;
    }
  };

  const currentRoleMeta = roles.find((r) => r.id === activeRole) || roles[0];

  const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

  return (
    <div className="page-container">
      <div className="page-header-block">
        <div className="milestone-pill-tag">Phase 4 · Role RBAC &amp; Bounded Supervisor</div>
        <h2 className="page-title">Specialist Roles &amp; Subagent Topology</h2>
        <p className="page-subtitle">
          Identity (personality/voice) is decoupled from functional Specialist Role (tool permissions, routing tier, and bounded delegation).
        </p>
      </div>

      <div className="card-cockpit" style={{ marginBottom: "16px", display: "flex", alignItems: "center", justifyContent: "space-between", gap: "16px", flexWrap: "wrap" }}>
        <div style={{ display: "flex", alignItems: "center", gap: "14px" }}>
          {renderCompanionBadge()}
          <div>
            <div className="card-badge" style={{ marginBottom: "4px" }}>Active persona pair</div>
            <div style={{ fontFamily: "var(--font-ui)", fontSize: "var(--text-sm)", fontWeight: 500 }}>
              Voice identity: <strong>{cap(activeCompanion)}</strong> &nbsp;·&nbsp;
              Specialist role: <strong>{cap(activeRole)}</strong>
            </div>
            <div className="page-subtitle" style={{ margin: "2px 0 0", fontSize: "var(--text-xs)" }}>
              Max permission tier: <code>{currentRoleMeta.max_permission_tier}</code> ·
              Delegation: <code>{currentRoleMeta.can_delegate ? "enabled (max depth 2)" : "disabled"}</code> ·
              Local subagent cap: <code>1 active</code>
            </div>
          </div>
        </div>
        <button className="provider-action-btn" onClick={() => void refreshData()} title="Refresh role & subagent runs">
          <IconRefresh size={14} /> Refresh
        </button>
      </div>

      {statusMsg && (
        <div className="truthful-banner" style={{ marginBottom: "12px" }}>
          <span>{statusMsg}</span>
        </div>
      )}
      {errorMsg && (
        <div className="truthful-banner" style={{ marginBottom: "12px", borderColor: "rgba(239,68,68,0.5)" }}>
          <span style={{ color: "#f87171" }}>{errorMsg}</span>
        </div>
      )}

      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))", gap: "14px", marginBottom: "18px" }}>
        {roles.map((r) => {
          const isSelected = r.id === activeRole;
          return (
            <div
              key={r.id}
              className="card-cockpit"
              style={{
                borderColor: isSelected ? "rgba(34, 211, 238, 0.7)" : undefined,
                cursor: "pointer",
                display: "flex",
                flexDirection: "column",
                justifyContent: "space-between",
                gap: "10px",
              }}
              onClick={() => void handleRoleSelect(r.id)}
            >
              <div>
                <div className="card-header" style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <span className="card-badge">{cap(r.id)}</span>
                  <span className={`status-pill ${isSelected ? "online" : ""}`}>
                    {isSelected ? "Active" : r.max_permission_tier}
                  </span>
                </div>
                <p style={{ fontFamily: "var(--font-ui)", fontSize: "var(--text-sm)", margin: "8px 0", lineHeight: 1.5 }}>{r.summary}</p>
                <div style={{ fontFamily: "var(--font-ui)", fontSize: "var(--text-xs)", color: "var(--text-secondary)" }}>
                  <div><strong>Routing:</strong> <code>{r.routing_preference}</code> · <strong>Delegate:</strong> <code>{r.can_delegate ? "Yes" : "No"}</code></div>
                  <div style={{ marginTop: "4px" }}>
                    <strong>Denied:</strong>{" "}
                    {r.denied_tools.length === 0 ? (
                      <span>none (full engineering)</span>
                    ) : (
                      <code>{r.denied_tools.slice(0, 5).join(", ")}{r.denied_tools.length > 5 ? ` +${r.denied_tools.length - 5}` : ""}</code>
                    )}
                  </div>
                </div>
              </div>
              <button
                className="dag-simulate-btn"
                style={{ alignSelf: "flex-start" }}
                onClick={(e) => {
                  e.stopPropagation();
                  void handleRoleSelect(r.id);
                }}
              >
                {isSelected ? "Selected role" : `Activate ${cap(r.id)}`}
              </button>
            </div>
          );
        })}
      </div>

      <div className="card-cockpit" style={{ marginBottom: "18px" }}>
        <div className="card-header">
          <span className="card-badge">Bounded subagent supervisor</span>
        </div>
        <p className="page-subtitle" style={{ marginBottom: "10px", fontSize: "var(--text-xs)" }}>
          Supervisor enforces max delegation depth <code>2</code>, inherited permission ceiling <code>&lt;= parent</code>, isolated denial trackers, and parent cancel cascades.
          Switch role to <strong>Advisor</strong> to dispatch bounded subtasks.
        </p>
        <div style={{ display: "flex", gap: "8px", flexWrap: "wrap", alignItems: "center" }}>
          <select
            value={delegateTarget}
            onChange={(e) => setDelegateTarget(e.target.value as "scholar" | "architect")}
            className="provider-action-btn"
          >
            <option value="scholar">Target: Scholar</option>
            <option value="architect">Target: Architect</option>
          </select>
          <input
            type="text"
            value={delegateObjective}
            onChange={(e) => setDelegateObjective(e.target.value)}
            placeholder="Scoped objective for specialist subagent..."
            style={{
              flex: "1 1 280px",
              padding: "8px 12px",
              borderRadius: "8px",
              border: "1px solid rgba(255,255,255,0.14)",
              background: "rgba(15, 23, 42, 0.55)",
              color: "var(--text-primary)",
              fontFamily: "var(--font-ui)",
              fontSize: "var(--text-sm)",
            }}
          />
          <button
            className="dag-simulate-btn"
            disabled={!daemonConnected || isDelegating || activeRole !== "advisor" || !delegateObjective.trim()}
            onClick={() => void handleDelegate()}
          >
            {isDelegating ? "Delegating..." : "Delegate subtask"} <IconChevronRight size={13} />
          </button>
        </div>
      </div>

      <div className="card-cockpit">
        <div className="card-header">
          <span className="card-badge">Subagent run audit trace ({runs.length})</span>
        </div>
        {runs.length === 0 ? (
          <p className="page-subtitle" style={{ margin: "8px 0 0" }}>
            No subagent delegations recorded yet. Activate <strong>Advisor</strong> and delegate a subtask above to view isolated execution traces.
          </p>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: "10px", marginTop: "8px" }}>
            {runs.map((run) => (
              <div
                key={run.run_id}
                style={{
                  padding: "10px 12px",
                  borderRadius: "8px",
                  border: "1px solid rgba(255,255,255,0.1)",
                  background: "rgba(15, 23, 42, 0.35)",
                }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "8px", flexWrap: "wrap" }}>
                  <span style={{ fontFamily: "var(--font-ui)", fontSize: "var(--text-xs)", fontWeight: 500 }}>
                    {run.run_id} · {cap(run.parent_role)} -&gt; {cap(run.target_role)} (depth {run.depth})
                  </span>
                  <span className={`status-badge ${run.status === "completed" ? "operational" : run.status === "running" ? "partial" : "error"}`}>
                    {run.status} · {run.validated ? "validated" : "unvalidated"} · {Math.round(run.duration_ms)}ms
                  </span>
                </div>
                {run.objective && (
                  <div style={{ fontFamily: "var(--font-ui)", fontSize: "var(--text-xs)", marginTop: "4px", color: "var(--text-secondary)" }}>
                    <strong>Objective:</strong> {run.objective}
                  </div>
                )}
                {run.error ? (
                  <div style={{ fontFamily: "var(--font-ui)", fontSize: "var(--text-xs)", marginTop: "4px", color: "#f87171" }}>{run.error}</div>
                ) : run.output ? (
                  <div style={{ fontFamily: "var(--font-ui)", fontSize: "var(--text-xs)", marginTop: "4px", color: "var(--text-secondary)", whiteSpace: "pre-wrap" }}>
                    {run.output.slice(0, 320)}{run.output.length > 320 ? "..." : ""}
                  </div>
                ) : null}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
};
