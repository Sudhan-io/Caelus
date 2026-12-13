import React, { useEffect, useState } from "react";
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
}

export const IntegrationsPage: React.FC<IntegrationsPageProps> = ({ daemonConnected }) => {
  const [rules, setRules] = useState<ProactiveRule[]>([]);
  const [notifications, setNotifications] = useState<ProactiveNotification[]>([]);
  const [servers, setServers] = useState<McpServerInfo[]>([]);
  const [mcpTools, setMcpTools] = useState<McpToolInfo[]>([]);

  const [ruleName, setRuleName] = useState("");
  const [triggerType, setTriggerType] = useState("interval");
  const [autonomyLevel, setAutonomyLevel] = useState(2);

  const [mcpName, setMcpName] = useState("");
  const [mcpCommand, setMcpCommand] = useState("");
  const [mcpArgs, setMcpArgs] = useState("");
  const [statusMsg, setStatusMsg] = useState("");

  const refreshAll = async () => {
    if (!daemonConnected) return;
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const [rRes, nRes, sRes, tRes] = await Promise.all([
        invoke<{ rules?: ProactiveRule[] }>("list_proactive_rules", { enabledOnly: false }),
        invoke<{ notifications?: ProactiveNotification[] }>("list_proactive_notifications", { limit: 30 }),
        invoke<{ servers?: McpServerInfo[] }>("list_mcp_servers"),
        invoke<{ tools?: McpToolInfo[] }>("list_mcp_tools"),
      ]);
      setRules(rRes.rules || []);
      setNotifications(nRes.notifications || []);
      setServers(sRes.servers || []);
      setMcpTools(tRes.tools || []);
    } catch (e) {
      setStatusMsg(`Refresh error: ${String(e)}`);
    }
  };

  useEffect(() => {
    if (daemonConnected) {
      void refreshAll();
    }
  }, [daemonConnected]);

  const handleCreateRule = async () => {
    if (!daemonConnected || !ruleName.trim()) return;
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      await invoke("create_proactive_rule", {
        payload: {
          name: ruleName.trim(),
          trigger_type: triggerType,
          trigger_spec: triggerType === "interval" ? { interval_seconds: 300 } : {},
          action_type: "notify",
          action_spec: { title: ruleName.trim(), body: "Triggered from Proactive Automation." },
          autonomy_level: autonomyLevel,
          permission_tier: 1,
          user_signed: autonomyLevel === 5,
          enabled: true,
        },
      });
      setRuleName("");
      await refreshAll();
    } catch (e) {
      setStatusMsg(`Create rule failed: ${String(e)}`);
    }
  };

  const handleToggleRule = async (rule: ProactiveRule) => {
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      await invoke("toggle_proactive_rule", { ruleId: rule.id, enabled: !rule.enabled });
      await refreshAll();
    } catch {}
  };

  const handleDeleteRule = async (ruleId: string) => {
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      await invoke("delete_proactive_rule", { ruleId });
      await refreshAll();
    } catch {}
  };

  const handleTick = async () => {
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const res = await invoke<Record<string, unknown>>("trigger_proactive_tick", { force: true });
      setStatusMsg(`Proactive tick result: ${JSON.stringify(res)}`);
      await refreshAll();
    } catch (e) {
      setStatusMsg(`Tick failed: ${String(e)}`);
    }
  };

  const handleAckNotif = async (id: string) => {
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      await invoke("ack_proactive_notification", { notificationId: id, status: "read" });
      await refreshAll();
    } catch {}
  };

  const handleConnectMcp = async () => {
    if (!daemonConnected || !mcpName.trim() || !mcpCommand.trim()) return;
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      await invoke("connect_mcp_server", {
        payload: {
          name: mcpName.trim(),
          command: mcpCommand.trim(),
          args: mcpArgs.trim() ? mcpArgs.trim().split(/\s+/) : [],
          default_tier: 2,
          enabled: true,
        },
      });
      setMcpName("");
      setMcpCommand("");
      setMcpArgs("");
      setStatusMsg("Connected MCP server in Profile A sandbox.");
      await refreshAll();
    } catch (e) {
      setStatusMsg(`MCP connect failed: ${String(e)}`);
    }
  };

  const handleDisconnectMcp = async (name: string) => {
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      await invoke("disconnect_mcp_server", { name });
      await refreshAll();
    } catch {}
  };

  return (
    <div className="page-container">
      <div className="page-header">
        <div>
          <h1 className="page-title">Integrations, MCP Host &amp; Proactive Rules</h1>
          <p className="page-subtitle">
            Manage 5-level proactive triggers and Profile A sandboxed stdio MCP servers behind ExecutionFirewall.
          </p>
        </div>
        <div style={{ display: "flex", gap: "8px" }}>
          <button className="btn-secondary" onClick={() => void refreshAll()} disabled={!daemonConnected}>
            <IconRefresh size={14} /> Refresh
          </button>
          <button className="btn-primary" onClick={() => void handleTick()} disabled={!daemonConnected}>
            <IconSpark size={14} /> Run Proactive Tick
          </button>
        </div>
      </div>

      {statusMsg && (
        <div className="glass-card" style={{ marginBottom: "14px", padding: "10px 14px", fontSize: "0.84rem" }}>
          {statusMsg}
        </div>
      )}

      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "16px" }}>
        <div className="glass-card" style={{ padding: "16px" }}>
          <h3 style={{ marginTop: 0, fontSize: "0.95rem" }}>Proactive Rules (5-Level Autonomy)</h3>
          <div style={{ display: "flex", gap: "6px", marginBottom: "10px", flexWrap: "wrap" }}>
            <input
              className="settings-input"
              placeholder="Rule name..."
              value={ruleName}
              onChange={(e) => setRuleName(e.target.value)}
              style={{ flex: 1, minWidth: "140px" }}
            />
            <select
              className="settings-input"
              value={triggerType}
              onChange={(e) => setTriggerType(e.target.value)}
            >
              <option value="interval">Interval</option>
              <option value="event">Event</option>
              <option value="goal_deadline">Goal Deadline</option>
            </select>
            <select
              className="settings-input"
              value={autonomyLevel}
              onChange={(e) => setAutonomyLevel(Number(e.target.value))}
            >
              <option value={1}>L1 Observe</option>
              <option value={2}>L2 Recommend</option>
              <option value={3}>L3 Prepare</option>
              <option value={4}>L4 Ask Permission</option>
              <option value={5}>L5 Autonomous (Tier 1)</option>
            </select>
            <button className="btn-primary" onClick={() => void handleCreateRule()} disabled={!daemonConnected}>
              Add
            </button>
          </div>

          <div style={{ display: "flex", flexDirection: "column", gap: "6px", maxHeight: "220px", overflowY: "auto" }}>
            {rules.map((r) => (
              <div
                key={r.id}
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  padding: "8px 10px",
                  borderRadius: "8px",
                  border: "1px solid rgba(255,255,255,0.08)",
                }}
              >
                <div>
                  <div style={{ fontSize: "0.86rem", fontWeight: 500 }}>{r.name}</div>
                  <div style={{ fontSize: "0.75rem", opacity: 0.7 }}>
                    {r.trigger_type} · Level {r.autonomy_level} · Tier {r.permission_tier}
                  </div>
                </div>
                <div style={{ display: "flex", gap: "6px" }}>
                  <button className="btn-secondary" onClick={() => void handleToggleRule(r)}>
                    {r.enabled ? "Disable" : "Enable"}
                  </button>
                  <button className="btn-secondary" onClick={() => void handleDeleteRule(r.id)}>
                    Delete
                  </button>
                </div>
              </div>
            ))}
            {rules.length === 0 && <div style={{ fontSize: "0.82rem", opacity: 0.65 }}>No proactive rules yet.</div>}
          </div>

          <h4 style={{ margin: "14px 0 8px", fontSize: "0.88rem" }}>Proactive Notifications</h4>
          <div style={{ display: "flex", flexDirection: "column", gap: "6px", maxHeight: "180px", overflowY: "auto" }}>
            {notifications.map((n) => (
              <div
                key={n.id}
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  padding: "8px 10px",
                  borderRadius: "8px",
                  background: "rgba(255,255,255,0.04)",
                }}
              >
                <div>
                  <div style={{ fontSize: "0.83rem", fontWeight: 500 }}>{n.title}</div>
                  <div style={{ fontSize: "0.75rem", opacity: 0.72 }}>{n.body}</div>
                </div>
                {n.status !== "read" && (
                  <button className="btn-secondary" onClick={() => void handleAckNotif(n.id)}>
                    Ack
                  </button>
                )}
              </div>
            ))}
            {notifications.length === 0 && <div style={{ fontSize: "0.82rem", opacity: 0.65 }}>No notifications.</div>}
          </div>
        </div>

        <div className="glass-card" style={{ padding: "16px" }}>
          <h3 style={{ marginTop: 0, fontSize: "0.95rem" }}>Sandboxed MCP Host (Profile A)</h3>
          <div style={{ display: "flex", gap: "6px", marginBottom: "10px", flexWrap: "wrap" }}>
            <input
              className="settings-input"
              placeholder="Server name (e.g. fs)"
              value={mcpName}
              onChange={(e) => setMcpName(e.target.value)}
              style={{ width: "130px" }}
            />
            <input
              className="settings-input"
              placeholder="Executable (e.g. python.exe)"
              value={mcpCommand}
              onChange={(e) => setMcpCommand(e.target.value)}
              style={{ flex: 1 }}
            />
            <input
              className="settings-input"
              placeholder="Args..."
              value={mcpArgs}
              onChange={(e) => setMcpArgs(e.target.value)}
              style={{ flex: 1 }}
            />
            <button className="btn-primary" onClick={() => void handleConnectMcp()} disabled={!daemonConnected}>
              Connect
            </button>
          </div>

          <div style={{ display: "flex", flexDirection: "column", gap: "6px", marginBottom: "12px" }}>
            {servers.map((s) => (
              <div
                key={s.name}
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  padding: "8px 10px",
                  borderRadius: "8px",
                  border: "1px solid rgba(255,255,255,0.08)",
                }}
              >
                <div>
                  <div style={{ fontSize: "0.86rem", fontWeight: 500 }}>
                    {s.name} ({s.connected ? "Connected" : "Offline"})
                  </div>
                  <div style={{ fontSize: "0.75rem", opacity: 0.7 }}>
                    {s.command} · {s.tool_count} tools · Tier {s.default_tier}+
                  </div>
                </div>
                <button className="btn-secondary" onClick={() => void handleDisconnectMcp(s.name)}>
                  Disconnect
                </button>
              </div>
            ))}
            {servers.length === 0 && <div style={{ fontSize: "0.82rem", opacity: 0.65 }}>No MCP servers connected.</div>}
          </div>

          <h4 style={{ margin: "12px 0 6px", fontSize: "0.88rem" }}>Discovered MCP Tools ({mcpTools.length})</h4>
          <div style={{ display: "flex", flexDirection: "column", gap: "5px", maxHeight: "200px", overflowY: "auto" }}>
            {mcpTools.map((t) => (
              <div key={t.namespaced_name} style={{ fontSize: "0.8rem", padding: "6px 8px", background: "rgba(255,255,255,0.04)", borderRadius: "6px" }}>
                <strong>{t.namespaced_name}</strong> ({t.permission_tier}) — {t.description}
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
};
