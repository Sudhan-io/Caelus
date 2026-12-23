/**
 * CAELUS — Live Hierarchical Task DAG Execution Viewport
 */

import React, { useEffect, useRef, useState } from "react";
import { OrbitaCharacter } from "../../characters/CelestialCharacters";
import { IconCheck, IconRefresh, IconFile, IconChevronRight } from "../../ui/Icons";

interface StepVerification {
  type: string;
  target: string;
  expected?: string | null;
  passed?: boolean | null;
  message?: string | null;
}

interface TaskStepRecord {
  id: string;
  title: string;
  description: string;
  tool_name?: string | null;
  arguments?: Record<string, unknown>;
  dependencies: string[];
  status: string;
  result?: string | null;
  error?: string | null;
  retry_count?: number;
  dead_letter_reason?: string | null;
  verification?: StepVerification | null;
}

interface TaskPlanRecord {
  id: string;
  objective: string;
  parent_plan_id?: string | null;
  replan_count?: number;
  status: string;
  approved: boolean;
  steps: TaskStepRecord[];
  execution_log: string[];
  final_summary?: string | null;
  created_at?: number;
  updated_at?: number;
}

export const TasksPage: React.FC = () => {
  const isTauri = typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
  const [plans, setPlans] = useState<TaskPlanRecord[]>([]);
  const [selectedPlanId, setSelectedPlanId] = useState<string>("");
  const [selectedStepId, setSelectedStepId] = useState<string>("");
  const [filter, setFilter] = useState<"ALL" | "COMPLETED" | "RUNNING" | "PENDING" | "FAILED" | "INTERRUPTED" | "DEAD_LETTER">("ALL");
  const [objectiveInput, setObjectiveInput] = useState("");
  const [isPlanning, setIsPlanning] = useState(false);
  const [isExecuting, setIsExecuting] = useState(false);
  const [isCancelling, setIsCancelling] = useState(false);
  const [errorMsg, setErrorMsg] = useState("");
  const selectedPlanIdRef = useRef<string>(selectedPlanId);
  selectedPlanIdRef.current = selectedPlanId;

  const upsertPlan = (plan: TaskPlanRecord) => {
    setPlans((prev) => {
      const idx = prev.findIndex((p) => p.id === plan.id);
      if (idx === -1) return [plan, ...prev];
      const next = [...prev];
      next[idx] = plan;
      return next;
    });
  };

  const refreshPlans = async () => {
    if (!isTauri) return;
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const raw = await invoke<TaskPlanRecord[] | { plans?: TaskPlanRecord[] }>("list_task_plans", { limit: 50 });
      const list = Array.isArray(raw) ? raw : Array.isArray(raw?.plans) ? raw.plans : [];
      setErrorMsg("");
      setPlans(list);
      const currentId = selectedPlanIdRef.current;
      const stillExists = currentId ? list.some((p) => p.id === currentId) : false;
      if (list.length > 0 && (!currentId || !stillExists)) {
        setSelectedPlanId(list[0].id);
        if (list[0].steps.length > 0) setSelectedStepId(list[0].steps[0].id);
      }
    } catch (err) {
      setErrorMsg(String(err));
    }
  };

  useEffect(() => {
    void refreshPlans();
    if (!isTauri) return;
    let cancelled = false;
    let unlisten: (() => void) | undefined;
    import("@tauri-apps/api/event").then(({ listen }) => {
      listen<{ plan?: TaskPlanRecord }>("caelus://task-event", (ev) => {
        if (cancelled) return;
        const p = ev.payload?.plan;
        if (p && p.id) {
          upsertPlan(p);
        } else {
          void refreshPlans();
        }
      }).then((fn) => {
        if (cancelled) fn();
        else unlisten = fn;
      });
    });
    return () => {
      cancelled = true;
      if (unlisten) unlisten();
    };
  }, []);

  const selectedPlan = plans.find((p) => p.id === selectedPlanId) || plans[0] || null;
  const steps = selectedPlan?.steps || [];

  const normStatus = (
    raw: string
  ): "COMPLETED" | "RUNNING" | "PENDING" | "FAILED" | "INTERRUPTED" | "DEAD_LETTER" => {
    const s = (raw || "").toUpperCase();
    if (s === "COMPLETED") return "COMPLETED";
    if (s === "RUNNING" || s === "IN_PROGRESS" || s === "ACTIVE" || s === "WAITING_APPROVAL") return "RUNNING";
    if (s === "DEAD_LETTER") return "DEAD_LETTER";
    if (s === "INTERRUPTED") return "INTERRUPTED";
    if (s === "FAILED" || s === "CANCELLED" || s === "SKIPPED") return "FAILED";
    return "PENDING";
  };

  const filteredSteps = steps.filter((st) => (filter === "ALL" ? true : normStatus(st.status) === filter));
  const selectedStep = steps.find((st) => st.id === selectedStepId) || filteredSteps[0] || steps[0] || null;

  const handleCreatePlan = async (e: React.FormEvent) => {
    e.preventDefault();
    const obj = objectiveInput.trim();
    if (!obj || isPlanning) return;
    setErrorMsg("");
    setIsPlanning(true);
    try {
      if (isTauri) {
        const { invoke } = await import("@tauri-apps/api/core");
        const rawCreated = await invoke<TaskPlanRecord | { plan?: TaskPlanRecord }>("create_task_plan", { objective: obj });
        const created =
          rawCreated && "plan" in rawCreated && rawCreated.plan
            ? rawCreated.plan
            : (rawCreated as TaskPlanRecord);
        if (created && created.id) {
          upsertPlan(created);
          setSelectedPlanId(created.id);
          setSelectedStepId(created.steps?.[0]?.id || "");
          setObjectiveInput("");
        } else {
          setErrorMsg("Plan creation failed: daemon returned an unexpected response.");
        }
      }
    } catch (err) {
      setErrorMsg(`Plan creation failed: ${String(err)}`);
    } finally {
      setIsPlanning(false);
    }
  };

  const handleExecutePlan = async () => {
    if (!selectedPlan || isExecuting || !isTauri) return;
    setErrorMsg("");
    setIsExecuting(true);
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const res = await invoke<{ plan?: TaskPlanRecord }>("execute_task_plan", {
        planId: selectedPlan.id,
        sessionId: `task:${selectedPlan.id}`,
      });
      if (res?.plan) upsertPlan(res.plan);
    } catch (err) {
      setErrorMsg(`Plan execution error: ${String(err)}`);
    } finally {
      setIsExecuting(false);
      void refreshPlans();
    }
  };

  const handleCancelPlan = async () => {
    if (!selectedPlan || isCancelling || !isTauri) return;
    setIsCancelling(true);
    setErrorMsg("");
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      await invoke("cancel_task_plan", { planId: selectedPlan.id });
      await refreshPlans();
    } catch (err) {
      setErrorMsg(`Cancel error: ${String(err)}`);
    } finally {
      setIsCancelling(false);
    }
  };

  const filterLabels: Record<typeof filter, string> = {
    ALL: "All",
    COMPLETED: "Completed",
    RUNNING: "Running",
    PENDING: "Pending",
    FAILED: "Failed",
    INTERRUPTED: "Interrupted",
    DEAD_LETTER: "Dead Letter",
  };

  const planIsRunning =
    isExecuting || (selectedPlan ? normStatus(selectedPlan.status) === "RUNNING" : false);

  return (
    <div className="page-container tasks-page">
      <div className="page-header-block flex-between" style={{ gap: "16px", flexWrap: "wrap" }}>
        <div>
          <h2 className="page-title">Task Planner</h2>
          <p className="page-subtitle">
            Break goals into step-by-step plans you can review, approve, and run safely
          </p>
        </div>

        <div className="dag-filter-strip">
          {(["ALL", "COMPLETED", "RUNNING", "PENDING", "FAILED", "INTERRUPTED", "DEAD_LETTER"] as const).map((tab) => (
            <button
              key={tab}
              className={`dag-filter-pill tabular-nums ${filter === tab ? "active" : ""}`}
              onClick={() => setFilter(tab)}
            >
              {filterLabels[tab]} ({steps.filter((s) => (tab === "ALL" ? true : normStatus(s.status) === tab)).length})
            </button>
          ))}
        </div>
      </div>

      <form
        onSubmit={(e) => void handleCreatePlan(e)}
        className="card-cockpit"
        style={{ padding: "12px 16px", display: "flex", gap: "10px", alignItems: "center" }}
      >
        <input
          type="text"
          className="onboarding-input"
          value={objectiveInput}
          onChange={(e) => setObjectiveInput(e.target.value)}
          placeholder="What would you like Caelus to plan step-by-step? (e.g. 'Summarize docs and run tests')"
          style={{ flex: 1 }}
        />
        <button type="submit" className="dag-simulate-btn" disabled={isPlanning || !objectiveInput.trim()}>
          {isPlanning ? "Creating Plan..." : "Create Plan"}
        </button>
        <button type="button" className="provider-action-btn" onClick={() => void refreshPlans()}>
          Refresh
        </button>
      </form>

      {errorMsg && (
        <div className="onboarding-error" style={{ marginTop: "4px" }}>
          {errorMsg}
        </div>
      )}

      {plans.length > 0 && (
        <div style={{ display: "flex", gap: "8px", flexWrap: "wrap" }}>
          {plans.map((p) => (
            <button
              key={p.id}
              type="button"
              className={`dag-filter-pill ${selectedPlan?.id === p.id ? "active" : ""}`}
              onClick={() => {
                setSelectedPlanId(p.id);
                setSelectedStepId(p.steps?.[0]?.id || "");
              }}
              title={p.objective}
            >
              <span className="font-mono" style={{ marginRight: "6px" }}>[{p.status.toUpperCase()}]</span>
              {p.objective.length > 42 ? `${p.objective.slice(0, 42)}...` : p.objective}
            </button>
          ))}
        </div>
      )}

      {!selectedPlan ? (
        <div className="card-cockpit" style={{ padding: "32px", textAlign: "center" }}>
          <h3 style={{ margin: "0 0 6px" }}>No task plans recorded yet</h3>
          <p className="page-subtitle" style={{ margin: 0 }}>
            Enter a goal above (or type <code>/plan</code> in Chat/CLI) to create a step-by-step plan.
          </p>
        </div>
      ) : (
        <div className="tasks-layout-grid">
          <div className="card-cockpit dag-view-card">
            <div className="card-header flex-between">
              <div className="flex-center-gap" style={{ flexWrap: "wrap" }}>
                <span className="card-badge font-mono">{selectedPlan.id.slice(0, 12)}</span>
                {selectedPlan.parent_plan_id && (
                  <span className="card-badge font-mono" style={{ borderColor: "rgba(56, 189, 248, 0.35)" }}>
                    SUB-PLAN · {selectedPlan.parent_plan_id.slice(0, 8)}
                  </span>
                )}
                {(selectedPlan.replan_count ?? 0) > 0 && (
                  <span className="card-badge font-mono" style={{ borderColor: "rgba(16, 185, 129, 0.35)" }}>
                    AUTO-RECOVERED ×{selectedPlan.replan_count}
                  </span>
                )}
                <span className={`status-pill ${normStatus(selectedPlan.status) === "FAILED" ? "offline" : "online"}`}>
                  {selectedPlan.approved ? "Approved" : "Awaiting approval"} · {selectedPlan.status.toUpperCase()}
                </span>
              </div>
              <div style={{ display: "flex", gap: "8px" }}>
                {planIsRunning && (
                  <button
                    className="provider-action-btn"
                    disabled={isCancelling}
                    onClick={() => void handleCancelPlan()}
                  >
                    {isCancelling ? "Cancelling..." : "Cancel"}
                  </button>
                )}
                <button
                  className="dag-simulate-btn flex-center-gap"
                  disabled={planIsRunning || steps.length === 0 || normStatus(selectedPlan.status) === "COMPLETED"}
                  onClick={() => void handleExecutePlan()}
                >
                  <span>
                    {planIsRunning
                      ? "Executing DAG..."
                      : normStatus(selectedPlan.status) === "COMPLETED"
                      ? "Completed"
                      : selectedPlan.approved
                      ? "Run Plan"
                      : "Approve & Execute"}
                  </span>
                  <IconChevronRight size={13} />
                </button>
              </div>
            </div>

            <div className="dag-node-timeline">
              {filteredSteps.map((step) => {
                const st = normStatus(step.status);
                const isSelected = selectedStep?.id === step.id;
                return (
                  <div
                    key={step.id}
                    className={`timeline-node ${st === "RUNNING" ? "active" : st.toLowerCase()} ${isSelected ? "selected" : ""}`}
                    onClick={() => setSelectedStepId(step.id)}
                  >
                    <div className="node-marker">
                      {st === "COMPLETED" ? (
                        <IconCheck size={13} />
                      ) : st === "RUNNING" ? (
                        <IconRefresh size={13} />
                      ) : (
                        <span className="node-dot-hollow" />
                      )}
                    </div>
                    <div className="node-detail">
                      <div className="node-header-row">
                        <span className="node-title">
                          <span className="font-mono text-muted">{step.id}</span> {step.title}
                        </span>
                        <span
                          className={`status-badge ${
                            st === "COMPLETED"
                              ? "operational"
                              : st === "RUNNING"
                              ? "partial"
                              : st === "FAILED"
                              ? "error"
                              : "planned"
                          }`}
                        >
                          {step.status}
                        </span>
                      </div>
                      <span className="node-meta">{step.description}</span>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>

          <div className="card-cockpit dag-detail-card">
            <div className="card-header">
              <span className="card-badge">Step details</span>
              <span className="font-mono text-secondary">{selectedStep?.id || "—"}</span>
            </div>

            {selectedStep ? (
              <div className="dag-detail-body">
                <div className="detail-hero">
                  <h3 className="detail-title">{selectedStep.title}</h3>
                  <span className="detail-phase font-mono">
                    {selectedStep.tool_name ? `Tool: ${selectedStep.tool_name}` : "Reasoning step"}
                  </span>
                  <p className="detail-summary">{selectedStep.description}</p>
                </div>

                <div className="detail-section">
                  <span className="section-label">Dependency prerequisites</span>
                  <div className="dep-chips-row">
                    {selectedStep.dependencies.length > 0 ? (
                      selectedStep.dependencies.map((dep, i) => (
                        <span key={i} className="dep-chip font-mono">
                          {dep}
                        </span>
                      ))
                    ) : (
                      <span className="dep-chip font-mono">None (root step)</span>
                    )}
                  </div>
                </div>

                {selectedStep.verification && (
                  <div className="detail-section">
                    <span className="section-label">Post-condition verification</span>
                    <div className="dag-artifacts-list">
                      <div className="artifact-item font-mono">
                        <span className="art-glyph">
                          <IconFile size={13} />
                        </span>
                        <span className="art-name">
                          [{selectedStep.verification.type}] {selectedStep.verification.target}
                          {selectedStep.verification.passed !== null && selectedStep.verification.passed !== undefined
                            ? ` → ${selectedStep.verification.passed ? "PASSED" : "FAILED"}`
                            : ""}
                        </span>
                      </div>
                    </div>
                  </div>
                )}

                {(selectedStep.result || selectedStep.error || selectedStep.dead_letter_reason) && (
                  <div className="detail-section">
                    <span className="section-label">
                      {selectedStep.dead_letter_reason
                        ? `Dead letter (retries: ${selectedStep.retry_count ?? 0})`
                        : selectedStep.error
                        ? "Step error"
                        : "Step output"}
                    </span>
                    <div className="dag-log-box font-mono">
                      <div className="dag-log-line">
                        {selectedStep.dead_letter_reason || selectedStep.error || selectedStep.result}
                      </div>
                    </div>
                  </div>
                )}

                <div className="detail-section">
                  <span className="section-label">Plan execution log</span>
                  <div className="dag-log-box font-mono">
                    {selectedPlan.execution_log.length > 0 ? (
                      selectedPlan.execution_log.map((log, i) => (
                        <div key={i} className="dag-log-line">
                          {log}
                        </div>
                      ))
                    ) : (
                      <div className="dag-log-line">Awaiting execution...</div>
                    )}
                  </div>
                </div>

                <div className="character-banner-compact">
                  <OrbitaCharacter size={52} />
                  <div className="banner-info">
                    <span className="banner-title">Orbita supervisory mesh</span>
                    <span className="banner-sub">
                      {selectedPlan.final_summary || "Topological execution & firewall verification active."}
                    </span>
                  </div>
                </div>
              </div>
            ) : (
              <div className="dag-detail-body">
                <p className="detail-summary">Select a step to inspect its dependencies, verification, and logs.</p>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
