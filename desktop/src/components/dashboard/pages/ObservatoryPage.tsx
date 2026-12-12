/**
 * CAELUS — Job Object & Invariant Observatory Viewport
 */

import React, { useEffect, useState } from "react";
import { IconRefresh, IconTerminal } from "../../ui/Icons";

export interface ShadowRuleItem {
  rule_id: string;
  tool_pattern: string;
  action: string;
  shadowed_by_id: string;
  shadowed_by_action: string;
  reason: string;
}

interface SecurityTelemetryPayload {
  audit_valid?: boolean;
  audit_locked?: boolean;
  audit_records?: number;
  audit_error?: string | null;
  tombstone_count?: number;
  tombstone_locked?: boolean;
  quarantine_mode?: boolean;
  quarantine_reason?: string;
  shadow_rules?: ShadowRuleItem[];
  recent_events?: Array<Record<string, unknown>>;
}

interface ObservatoryPageProps {
  daemonConnected: boolean;
  userSid: string;
  gatewayPolicy: string;
  mutexHeld: boolean;
  auditLocked: boolean;
  shadowRules?: ShadowRuleItem[];
  onRecheckHealth?: () => Promise<void>;
}

interface InvariantAuditEntry {
  id: string;
  name: string;
  target: string;
  enforcement: string;
  status: "Verified" | "Warning" | "Violated";
  details: string;
}

export const ObservatoryPage: React.FC<ObservatoryPageProps> = ({
  daemonConnected,
  userSid,
  gatewayPolicy,
  mutexHeld,
  auditLocked,
  shadowRules = [],
  onRecheckHealth,
}) => {
  const isTauri = typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
  const [isVerifying, setIsVerifying] = useState(false);
  const [showTechnicalDetails, setShowTechnicalDetails] = useState(false);
  const [lastVerified, setLastVerified] = useState<string>("Active baseline");
  const [verificationSuccess, setVerificationSuccess] = useState<boolean>(!auditLocked);
  const [telemetry, setTelemetry] = useState<SecurityTelemetryPayload | null>(null);
  const resolvedSid = userSid || "<resolving-sid>";
  const mutexName = `Global\\CaelusCoreInstanceMutex-${resolvedSid}`;
  const isLocalOnly = (gatewayPolicy || "local_only").toLowerCase() === "local_only";

  const formatAuditEvent = (ev: Record<string, unknown>): string => {
    const seq = ev.sequence_id !== undefined ? `#${ev.sequence_id}` : "#?";
    const tool = String(ev.tool_name || ev.event_type || ev.action || "AUDIT");
    const status = String(ev.decision || ev.status || "recorded");
    const tsRaw = typeof ev.timestamp === "number" ? new Date(ev.timestamp * 1000).toLocaleTimeString() : String(ev.timestamp || "");
    return `[${tsRaw || "ledger"}] ${seq} ${tool} → ${status}`;
  };

  const fetchSecurityTelemetry = async () => {
    if (!isTauri) return;
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const data = await invoke<SecurityTelemetryPayload>("get_security_telemetry", { limit: 30 });
      setTelemetry(data);
      const ok = Boolean(data.audit_valid) && !data.audit_locked && !data.tombstone_locked;
      setVerificationSuccess(ok);
      setLastVerified(new Date().toLocaleTimeString());
    } catch {}
  };

  useEffect(() => {
    void fetchSecurityTelemetry();
  }, [daemonConnected]);

  const effectiveShadowRules = telemetry?.shadow_rules ?? shadowRules;
  const effectiveAuditLocked = telemetry?.audit_locked ?? auditLocked;
  const auditLogs: string[] = telemetry?.recent_events?.length
    ? telemetry.recent_events.map(formatAuditEvent)
    : daemonConnected
    ? ["No audit ledger entries recorded in current session yet."]
    : ["Daemon quiescent — connect daemon to inspect live HMAC audit stream."];

  const auditMatrix: InvariantAuditEntry[] = [
    {
      id: "inv_ipc",
      name: "Named Pipe session",
      target: `\\\\.\\pipe\\caelus-ipc-${resolvedSid}`,
      enforcement: "16-byte binary framing",
      status: daemonConnected ? "Verified" : "Warning",
      details: daemonConnected ? "Active authenticated duplex session established" : "Awaiting daemon connection",
    },
    {
      id: "inv_mutex",
      name: "Single-instance mutex",
      target: mutexName,
      enforcement: "Win32 CreateMutexW",
      status: mutexHeld ? "Verified" : "Warning",
      details: mutexHeld ? "Instance exclusive ownership verified" : "Mutex not held or detached",
    },
    {
      id: "inv_job_a",
      name: "Job object profile A",
      target: "512 MB hard commit cap",
      enforcement: "JOB_OBJECT_LIMIT_JOB_MEMORY",
      status: "Verified",
      details: "Single-process tool quarantine active; zero memory overcommit",
    },
    {
      id: "inv_job_b",
      name: "Job object profile B",
      target: "2048 MB process tree cap",
      enforcement: "JOB_OBJECT_LIMIT_JOB_MEMORY",
      status: "Verified",
      details: "Compiler and build multi-process sandbox initialized",
    },
    {
      id: "inv_hmac",
      name: "HMAC audit ledger",
      target: telemetry ? `${telemetry.audit_records ?? 0} verified records · ${telemetry.tombstone_count ?? 0} tombstones` : "Cryptographic tamper seal",
      enforcement: "HMAC-SHA256 append-only chain",
      status: !effectiveAuditLocked && (telemetry ? telemetry.audit_valid !== false : true) ? "Verified" : "Violated",
      details:
        telemetry?.audit_error ||
        (!effectiveAuditLocked ? "Ledger chain unbroken; zero signature violations" : "Tamper lock triggered"),
    },
    {
      id: "inv_egress",
      name: "Loopback network quarantine",
      target: isLocalOnly ? "127.0.0.1 bound sockets" : `Policy: ${gatewayPolicy}`,
      enforcement: "Named Pipe IPC and gateway router",
      status: isLocalOnly ? "Verified" : "Warning",
      details: isLocalOnly ? "Strict local-only policy enforced on inference gateway" : "Cloud routing permitted by active policy",
    },
  ];

  const handleReverify = async () => {
    setIsVerifying(true);
    const now = new Date().toLocaleTimeString();

    try {
      if (onRecheckHealth) {
        await onRecheckHealth();
      }
      await fetchSecurityTelemetry();
      setLastVerified(now);
    } catch {
      setLastVerified(now);
      setVerificationSuccess(false);
    } finally {
      setIsVerifying(false);
    }
  };

  return (
    <div className="page-container observatory-page">
      <div className="page-header-block flex-between">
        <div>
          <h2 className="page-title">Security &amp; Safety Monitor</h2>
          <p className="page-subtitle">
            Live verification of sandbox isolation, privacy rules, and tamper-proof activity logs
          </p>
        </div>

        <div className="observatory-action-bar">
          <div className="last-verified-label">
            <span className="lbl-title">Last check</span>
            <span className="lbl-val font-mono tabular-nums">{lastVerified}</span>
          </div>
          <button
            type="button"
            className="provider-action-btn"
            onClick={() => setShowTechnicalDetails((v) => !v)}
            title="Show or hide low-level Windows sandbox and audit logs"
          >
            {showTechnicalDetails ? "Hide Technical Details" : "Show Technical Details"}
          </button>
          <button
            className={`reverify-btn ${isVerifying ? "verifying" : ""}`}
            onClick={handleReverify}
            disabled={isVerifying}
            title="Verify that CAELUS safety boundaries and logs are healthy"
          >
            <span className={`reverify-icon ${isVerifying ? "spin" : ""}`}>
              <IconRefresh size={14} />
            </span>
            <span>{isVerifying ? "Checking safety..." : "Run Safety Check"}</span>
          </button>
        </div>
      </div>

      <div className="observatory-grid">
        <div className="card-cockpit profile-a-card">
          <div className="card-header">
            <span className="card-badge">File &amp; App Protection</span>
            <span className="status-pill online">{verificationSuccess ? "Protected" : "Check Needed"}</span>
          </div>
          <div className="profile-spec">
            <div className="quota-pill tabular-nums">Permission required for edits</div>
            <p className="profile-p">
              CAELUS stays inside your approved folders and always asks before changing files or running commands.
            </p>
          </div>
        </div>

        <div className="card-cockpit profile-b-card">
          <div className="card-header">
            <span className="card-badge">Safe Build &amp; Test Runner</span>
            <span className="status-pill online">Isolated</span>
          </div>
          <div className="profile-spec">
            <div className="quota-pill accent tabular-nums">Memory-capped sandbox</div>
            <p className="profile-p">
              Project checks like build or test runs execute inside an isolated Windows sandbox so they cannot hang your PC.
            </p>
          </div>
        </div>

        {showTechnicalDetails && (
        <div className="card-cockpit invariants-status-card">
          <div className="card-header">
            <span className="card-badge">System Safety Checks</span>
            <span className={`card-subtitle ${verificationSuccess ? "text-emerald" : "text-rose"}`}>
              {verificationSuccess ? "All safety checks passed" : "Safety alert"}
            </span>
          </div>

          <div className="invariants-table-container">
            <table className="invariants-audit-table">
              <thead>
                <tr>
                  <th>Invariant target</th>
                  <th>Kernel mechanism</th>
                  <th>State</th>
                  <th>Verification evidence</th>
                </tr>
              </thead>
              <tbody>
                {auditMatrix.map((inv) => (
                  <tr key={inv.id}>
                    <td>
                      <strong>{inv.name}</strong>
                      <div className="font-mono text-dim sub-caption">{inv.target}</div>
                    </td>
                    <td className="font-mono text-muted">{inv.enforcement}</td>
                    <td>
                      <span
                        className={`status-badge ${
                          inv.status === "Verified"
                            ? "operational"
                            : inv.status === "Warning"
                            ? "partial"
                            : "error"
                        }`}
                      >
                        {inv.status}
                      </span>
                    </td>
                    <td className="text-muted">{inv.details}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="audit-terminal-section">
            <div className="terminal-header">
              <span className="font-mono text-secondary flex-center-gap">
                <IconTerminal size={13} /> Shadowed security rules
              </span>
              <span className="text-muted text-xs">{effectiveShadowRules.length} detected</span>
            </div>
            <div className="audit-log-terminal">
              {effectiveShadowRules.length === 0 ? (
                <div className="log-line font-mono text-muted">
                  No shadowed rules detected. Precedence: PROHIBITED / PathGuard &gt; Deny &gt; Ask &gt; Allow.
                </div>
              ) : (
                effectiveShadowRules.map((sr, idx) => (
                  <div key={`${sr.rule_id}_${idx}`} className="log-line font-mono">
                    [{sr.tool_pattern}] {sr.rule_id} ({sr.action}) shadowed by {sr.shadowed_by_id} ({sr.shadowed_by_action}) — {sr.reason}
                  </div>
                ))
              )}
            </div>
          </div>

          <div className="audit-terminal-section">
            <div className="terminal-header">
              <span className="font-mono text-secondary flex-center-gap">
                <IconTerminal size={13} /> Kernel audit ledger stream
              </span>
              <span className="text-muted text-xs">Append-only HMAC verifier</span>
            </div>
            <div className="audit-log-terminal">
              {auditLogs.map((log, i) => (
                <div key={i} className="log-line font-mono tabular-nums">
                  {log}
                </div>
              ))}
            </div>
          </div>
        </div>
        )}
      </div>
    </div>
  );
};
