/**
 * CAELUS — Proactive Automation & External Tool Connections (MCP)
 */

import React, { useEffect, useState } from "react";
import { ThenaCharacter } from "../../characters/CelestialCharacters";
import { IconRefresh, IconSpark } from "../../ui/Icons";

interface ProactiveRule {
  id: string;
  name: string;
  trigger_type: string;
  autonomy_level: number;
  permission_tier: number;
  user_signed: boolean;
  enabled: boolean;
}

interface ProactiveNotification {
  id: string;
  rule_id?: string;
  level: number;
  title: string;
  body: string;
  status: string;
  created_at: number;
}

interface McpServerInfo {
  name: string;
  command: string;
  connected: boolean;
  default_tier: number;
  tool_count: number;
  tools: string[];
}

interface McpToolInfo {
  namespaced_name: string;
  description: string;
  permission_tier: string;
}

interface IntegrationsPageProps {
  daemonConnected: boolean;
  initialTab?: "proactive" | "mcp";
}

function parseCommandArgs(raw: string): string[] {
  const out: string[] = [];
  const re = /"([^"]*)"|'([^']*)'|(\S+)/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(raw)) !== null) {
    out.push(m[1] ?? m[2] ?? m[3] ?? "");
  }
  return out.filter((s) => s.length > 0);
}

const AUTONOMY_LABELS: Record<number, { short: string; desc: string }> = {
  1: { short: "Observe Silently", desc: "Log events without interrupting you" },
  2: { short: "Notify Me", desc: "Show a helpful suggestion notification" },
  3: { short: "Prepare Action", desc: "Draft an action and wait for approval" },
  4: { short: "Ask Permission", desc: "Prompt you before running anything" },
  5: { short: "Auto-Run (Safe)", desc: "Runs automatically only for read-only rules" },
};

export const IntegrationsPage: React.FC<IntegrationsPageProps> = ({
  daemonConnected,
  initialTab = "proactive",
}) => {
  const isTauri = typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
  const [activeTab, setActiveTab] = useState<"proactive" | "mcp">(initialTab);
  useEffect(() => {
    setActiveTab(initialTab);
  }, [initialTab]);
  const [rules, setRules] = useState<ProactiveRule[]>([]);
  const [notifications, setNotifications] = useState<ProactiveNotification[]>([]);
  const [servers, setServers] = useState<McpServerInfo[]>([]);
  const [mcpTools, setMcpTools] = useState<McpToolInfo[]>([]);

  const [ruleName, setRuleName] = useState("");
  const [triggerType, setTriggerType] = useState("interval");
  const [triggerIntervalSec, setTriggerIntervalSec] = useState(300);
  const [autonomyLevel, setAutonomyLevel] = useState(2);

  const [mcpName, setMcpName] = useState("");
  const [mcpCommand, setMcpCommand] = useState("");
  const [mcpArgs, setMcpArgs] = useState("");
  const [busy, setBusy] = useState(false);
  const [statusMsg, setStatusMsg] = useState("");
  const [errorMsg, setErrorMsg] = useState("");

  const refreshAll = async () => {
    if (!isTauri || !daemonConnected) return;
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const [rRes, nRes, sRes, tRes] = await Promise.all([
        invoke<{ rules?: ProactiveRule[] }>("list_proactive_rules", { enabledOnly: false }),
        invoke<{ notifications?: ProactiveNotification[] }>("list_proactive_notifications", { limit: 30 }),
        invoke<{ servers?: McpServerInfo[] }>("list_mcp_servers"),
        invoke<{ tools?: McpToolInfo[] }>("list_mcp_tools"),
      ]);
      setRules(rRes?.rules || []);
      setNotifications(nRes?.notifications || []);
      setServers(sRes?.servers || []);
      setMcpTools(tRes?.tools || []);
    } catch (e) {
      setErrorMsg(`Refresh error: ${String(e)}`);
    }
  };

  useEffect(() => {
    if (daemonConnected) {
      void refreshAll();
    }
  }, [daemonConnected]);

  const handleCreateRule = async (preset?: { name: string; triggerType: string; level: number }) => {
    const finalName = (preset?.name ?? ruleName).trim();
    const finalTrigger = preset?.triggerType ?? triggerType;
    const finalLevel = preset?.level ?? autonomyLevel;
    if (!isTauri || !daemonConnected || !finalName || busy) return;
    setBusy(true);
    setErrorMsg("");
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      await invoke("create_proactive_rule", {
        payload: {
          name: finalName,
          trigger_type: finalTrigger,
          trigger_spec:
            finalTrigger === "interval"
              ? { interval_seconds: Math.max(10, triggerIntervalSec) }
              : finalTrigger === "event"
              ? { topic: "obsidian.note_changed" }
              : { lead_seconds: Math.max(60, triggerIntervalSec) },
          action_type: "notify",
          action_spec: {
            title: finalName,
            body: `Triggered automatically under '${AUTONOMY_LABELS[finalLevel]?.short || "Notify Me"}' policy.`,
          },
          autonomy_level: finalLevel,
          permission_tier: 1,
          user_signed: finalLevel === 5,
          enabled: true,
        },
      });
      if (!preset) setRuleName("");
      setStatusMsg(`Added proactive rule "${finalName}".`);
      await refreshAll();
    } catch (e) {
      setErrorMsg(`Could not add rule: ${String(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const handleToggleRule = async (rule: ProactiveRule) => {
    if (!isTauri || busy) return;
    setBusy(true);
    setErrorMsg("");
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      await invoke("toggle_proactive_rule", { ruleId: rule.id, enabled: !rule.enabled });
      await refreshAll();
    } catch (e) {
      setErrorMsg(`Could not update rule: ${String(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteRule = async (ruleId: string) => {
    if (!isTauri || busy) return;
    setBusy(true);
    setErrorMsg("");
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      await invoke("delete_proactive_rule", { ruleId });
      setStatusMsg("Removed automation rule.");
      await refreshAll();
    } catch (e) {
      setErrorMsg(`Could not remove rule: ${String(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const handleTick = async () => {
    if (!isTauri || busy) return;
    setBusy(true);
    setErrorMsg("");
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const res = await invoke<{ evaluated?: number; yielded?: boolean; reason?: string }>("trigger_proactive_tick", {
        force: true,
      });
      setStatusMsg(
        res?.yielded
          ? `Paused automatically because ${res.reason || "system is busy"}.`
          : `Checked active rules (${res?.evaluated ?? 0} evaluated).`
      );
      await refreshAll();
    } catch (e) {
      setErrorMsg(`Check failed: ${String(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const handleAckNotif = async (id: string) => {
    if (!isTauri || busy) return;
    setBusy(true);
    setErrorMsg("");
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      await invoke("ack_proactive_notification", { notificationId: id, status: "read" });
      await refreshAll();
    } catch (e) {
      setErrorMsg(`Could not mark notification as read: ${String(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const handleConnectMcp = async () => {
    if (!isTauri || !daemonConnected || !mcpName.trim() || !mcpCommand.trim() || busy) return;
    setBusy(true);
    setErrorMsg("");
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      await invoke("connect_mcp_server", {
        payload: {
          name: mcpName.trim(),
          command: mcpCommand.trim(),
          args: mcpArgs.trim() ? parseCommandArgs(mcpArgs.trim()) : [],
          default_tier: 2,
          enabled: true,
        },
      });
      setMcpName("");
      setMcpCommand("");
      setMcpArgs("");
      setStatusMsg("Connected tool server inside a restricted Windows sandbox.");
      await refreshAll();
    } catch (e) {
      setErrorMsg(`Could not connect tool server: ${String(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const handleDisconnectMcp = async (name: string) => {
    if (!isTauri || busy) return;
    setBusy(true);
    setErrorMsg("");
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      await invoke("disconnect_mcp_server", { name });
      setStatusMsg(`Disconnected "${name}".`);
      await refreshAll();
    } catch (e) {
      setErrorMsg(`Could not disconnect "${name}": ${String(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const unreadCount = notifications.filter((n) => n.status !== "read").length;

  return (
    <div className="page-container">
      <div className="page-header-block flex-between" style={{ gap: "16px", flexWrap: "wrap" }}>
        <div style={{ display: "flex", alignItems: "center", gap: "14px" }}>
          <ThenaCharacter size={48} state="IDLE" />
          <div>
            <h2 className="page-title">Automation &amp; External Tools</h2>
            <p className="page-subtitle">
              Configure helpful background reminders and connect sandboxed external tools (MCP) with clear permission limits.
            </p>
          </div>
        </div>
        <div style={{ display: "flex", gap: "8px" }}>
          <button className="noir-btn-secondary" onClick={() => void refreshAll()} disabled={!daemonConnected}>
            <IconRefresh size={14} /> Refresh
          </button>
          <button className="noir-btn-primary" onClick={() => void handleTick()} disabled={!daemonConnected || busy}>
            <IconSpark size={14} /> Check Rules Now
          </button>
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

      <div style={{ marginBottom: "14px" }}>
        <div className="caelus-tab-strip">
          <button
            className={`caelus-tab-btn ${activeTab === "proactive" ? "active" : ""}`}
            onClick={() => setActiveTab("proactive")}
          >
            Proactive Rules &amp; Alerts ({unreadCount > 0 ? `${unreadCount} new` : rules.length})
          </button>
          <button
            className={`caelus-tab-btn ${activeTab === "mcp" ? "active" : ""}`}
            onClick={() => setActiveTab("mcp")}
          >
            External Tool Servers (MCP · {servers.length})
          </button>
        </div>
      </div>

      {activeTab === "proactive" && (
        <div style={{ display: "grid", gridTemplateColumns: "1.15fr 1fr", gap: "16px" }}>
          <div className="card-cockpit" style={{ padding: "16px" }}>
            <div className="card-badge" style={{ marginBottom: "10px" }}>New automation rule</div>
            <div style={{ display: "flex", gap: "8px", marginBottom: "8px", flexWrap: "wrap" }}>
              <input
                className="onboarding-input"
                placeholder="Rule name (e.g. Remind me of project deadlines)"
                value={ruleName}
                onChange={(e) => setRuleName(e.target.value)}
                style={{ flex: 1, minWidth: "180px" }}
              />
              <select
                className="caelus-select"
                value={triggerType}
                onChange={(e) => setTriggerType(e.target.value)}
              >
                <option value="interval">Every few minutes</option>
                <option value="event">When a vault note changes</option>
                <option value="goal_deadline">Before a task deadline</option>
              </select>
              {triggerType !== "event" && (
                <input
                  type="number"
                  min={10}
                  className="onboarding-input"
                  value={triggerIntervalSec}
                  onChange={(e) => setTriggerIntervalSec(Number(e.target.value) || 300)}
                  title={triggerType === "interval" ? "Interval in seconds" : "Lead time in seconds"}
                  style={{ width: "92px" }}
                />
              )}
              <select
                className="caelus-select"
                value={autonomyLevel}
                onChange={(e) => setAutonomyLevel(Number(e.target.value))}
              >
                {Object.entries(AUTONOMY_LABELS).map(([lvl, meta]) => (
                  <option key={lvl} value={lvl}>
                    L{lvl}: {meta.short}
                  </option>
                ))}
              </select>
              <button className="noir-btn-primary" onClick={() => void handleCreateRule()} disabled={!daemonConnected || busy || !ruleName.trim()}>
                Add Rule
              </button>
            </div>
            <div style={{ fontSize: "12px", color: "var(--text-muted)", marginBottom: "12px" }}>
              Policy: <strong>{AUTONOMY_LABELS[autonomyLevel]?.short}</strong> — {AUTONOMY_LABELS[autonomyLevel]?.desc}. High-risk actions always require your approval.
            </div>

            <div style={{ display: "flex", gap: "6px", flexWrap: "wrap", marginBottom: "14px" }}>
              <button
                className="caelus-chip"
                onClick={() => void handleCreateRule({ name: "Watch Vault Notes", triggerType: "event", level: 2 })}
                disabled={!daemonConnected || busy}
              >
                + Watch Vault Notes
              </button>
              <button
                className="caelus-chip"
                onClick={() => void handleCreateRule({ name: "Goal Deadline Check", triggerType: "goal_deadline", level: 2 })}
                disabled={!daemonConnected || busy}
              >
                + Deadline Reminder
              </button>
            </div>

            <div className="card-badge" style={{ marginBottom: "8px" }}>Active rules ({rules.length})</div>
            <div style={{ display: "flex", flexDirection: "column", gap: "8px", maxHeight: "300px", overflowY: "auto" }}>
              {rules.length === 0 ? (
                <div className="caelus-empty-state">No rules configured yet. Add one above or pick a quick preset.</div>
              ) : (
                rules.map((r) => (
                  <div key={r.id} className="caelus-list-row">
                    <div>
                      <div style={{ fontSize: "var(--text-sm)", fontWeight: 500 }}>{r.name}</div>
                      <div style={{ fontSize: "var(--text-xs)", color: "var(--text-muted)", marginTop: "2px" }}>
                        {r.trigger_type} · {AUTONOMY_LABELS[r.autonomy_level]?.short || `Level ${r.autonomy_level}`} · {r.enabled ? "Active" : "Paused"}
                      </div>
                    </div>
                    <div style={{ display: "flex", gap: "6px" }}>
                      <button className="noir-btn-secondary" disabled={busy} onClick={() => void handleToggleRule(r)}>
                        {r.enabled ? "Pause" : "Enable"}
                      </button>
                      <button className="noir-btn-secondary" disabled={busy} onClick={() => void handleDeleteRule(r.id)}>
                        Remove
                      </button>
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>

          <div className="card-cockpit" style={{ padding: "16px" }}>
            <div className="card-badge" style={{ marginBottom: "10px" }}>Suggestions &amp; alerts ({notifications.length})</div>
            <div style={{ display: "flex", flexDirection: "column", gap: "8px", maxHeight: "420px", overflowY: "auto" }}>
              {notifications.length === 0 ? (
                <div className="caelus-empty-state">
                  You&apos;re all caught up. Proactive reminders and prepared approvals appear here.
                </div>
              ) : (
                notifications.map((n) => (
                  <div key={n.id} className="caelus-list-row" style={{ opacity: n.status === "read" ? 0.75 : 1 }}>
                    <div style={{ flex: 1 }}>
                      <div style={{ fontSize: "var(--text-sm)", fontWeight: 500 }}>{n.title}</div>
                      <div style={{ fontSize: "var(--text-xs)", color: "var(--text-secondary)", marginTop: "3px" }}>{n.body}</div>
                    </div>
                    {n.status !== "read" ? (
                      <button className="noir-btn-secondary" disabled={busy} onClick={() => void handleAckNotif(n.id)}>
                        Mark Read
                      </button>
                    ) : (
                      <span style={{ fontSize: "var(--text-xs)", color: "var(--text-dim)" }}>Read</span>
                    )}
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      )}

      {activeTab === "mcp" && (
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "16px" }}>
          <div className="card-cockpit" style={{ padding: "16px" }}>
            <div className="card-badge" style={{ marginBottom: "10px" }}>Connect sandboxed tool server</div>
            <p style={{ fontSize: "var(--text-sm)", color: "var(--text-secondary)", marginTop: 0, marginBottom: "12px" }}>
              External MCP tool servers run inside a strict 512 MB Windows Job Object sandbox with no leaked environment secrets. Every tool call asks for permission by default.
            </p>
            <div
              role="note"
              style={{
                fontSize: "12px",
                color: "var(--text-muted)",
                background: "rgba(255, 255, 255, 0.03)",
                border: "1px solid var(--border-subtle, rgba(255, 255, 255, 0.1))",
                borderRadius: "8px",
                padding: "8px 10px",
                marginBottom: "12px",
                lineHeight: 1.45,
              }}
            >
              1-click npx MCP presets (Playwright, Filesystem, GitHub) are paused for v2.0.0 pending v2.0.1 transport rework. Manual MCP servers (python.exe, node.exe, etc.) can be connected directly below.
            </div>
            <div style={{ display: "flex", flexDirection: "column", gap: "8px", marginBottom: "14px" }}>
              <input
                className="onboarding-input"
                placeholder="Server name (e.g. github-tools)"
                value={mcpName}
                onChange={(e) => setMcpName(e.target.value)}
              />
              <input
                className="onboarding-input"
                placeholder="Executable path (e.g. python.exe or node.exe)"
                value={mcpCommand}
                onChange={(e) => setMcpCommand(e.target.value)}
              />
              <input
                className="onboarding-input"
                placeholder="Arguments (optional, space-separated)"
                value={mcpArgs}
                onChange={(e) => setMcpArgs(e.target.value)}
              />
              <button
                className="noir-btn-primary"
                onClick={() => void handleConnectMcp()}
                disabled={!daemonConnected || busy || !mcpName.trim() || !mcpCommand.trim()}
              >
                Connect in Sandbox
              </button>
            </div>

            <div className="card-badge" style={{ marginBottom: "8px" }}>Connected servers ({servers.length})</div>
            <div style={{ display: "flex", flexDirection: "column", gap: "8px" }}>
              {servers.length === 0 ? (
                <div className="caelus-empty-state">No external tool servers connected.</div>
              ) : (
                servers.map((s) => (
                  <div key={s.name} className="caelus-list-row">
                    <div>
                      <div style={{ fontSize: "var(--text-sm)", fontWeight: 500 }}>
                        {s.name} · <span style={{ color: s.connected ? "var(--status-emerald)" : "var(--text-muted)" }}>{s.connected ? "Online" : "Offline"}</span>
                      </div>
                      <div style={{ fontSize: "var(--text-xs)", color: "var(--text-muted)" }}>
                        {s.tool_count} tool{s.tool_count === 1 ? "" : "s"} · Approval required before running
                      </div>
                    </div>
                    <button className="noir-btn-secondary" disabled={busy} onClick={() => void handleDisconnectMcp(s.name)}>
                      Disconnect
                    </button>
                  </div>
                ))
              )}
            </div>
          </div>

          <div className="card-cockpit" style={{ padding: "16px" }}>
            <div className="card-badge" style={{ marginBottom: "10px" }}>Available external tools ({mcpTools.length})</div>
            <div style={{ display: "flex", flexDirection: "column", gap: "8px", maxHeight: "420px", overflowY: "auto" }}>
              {mcpTools.length === 0 ? (
                <div className="caelus-empty-state">
                  Connect an MCP server on the left to inspect its tools here.
                </div>
              ) : (
                mcpTools.map((t) => (
                  <div key={t.namespaced_name} className="caelus-list-row" style={{ flexDirection: "column", alignItems: "flex-start" }}>
                    <div style={{ display: "flex", justifyContent: "space-between", width: "100%" }}>
                      <strong style={{ fontSize: "var(--text-sm)" }}>{t.namespaced_name}</strong>
                      <span className="card-badge" style={{ margin: 0 }}>{t.permission_tier}</span>
                    </div>
                    <div style={{ fontSize: "var(--text-xs)", color: "var(--text-secondary)" }}>{t.description}</div>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
