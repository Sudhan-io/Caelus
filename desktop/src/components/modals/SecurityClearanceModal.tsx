import React, { useState, useEffect, useRef } from "react";

export interface ApprovalRequest {
  id: string;
  tool_name: string;
  reason: string;
  parameters: Record<string, unknown>;
  risk_level: "LOW" | "MEDIUM" | "HIGH" | "CRITICAL";
}

interface SecurityClearanceModalProps {
  request: ApprovalRequest;
  onApprove: (id: string) => void;
  onDeny: (id: string) => void;
}

export const SecurityClearanceModal: React.FC<SecurityClearanceModalProps> = ({
  request,
  onApprove,
  onDeny,
}) => {
  const [countdown, setCountdown] = useState(30);
  const [doubleConfirmChecked, setDoubleConfirmChecked] = useState(false);
  const [clickjackProtected, setClickjackProtected] = useState(true);

  const onDenyRef = useRef(onDeny);
  useEffect(() => {
    onDenyRef.current = onDeny;
  }, [onDeny]);

  // Anti-clickjacking 500ms delay before buttons become active (re-arms on request change)
  useEffect(() => {
    setClickjackProtected(true);
    setDoubleConfirmChecked(false);
    setCountdown(30);
    const timer = setTimeout(() => setClickjackProtected(false), 500);
    return () => clearTimeout(timer);
  }, [request.id]);

  // 30s auto-deny countdown (stable against parent callback identity changes)
  useEffect(() => {
    const timer = setInterval(() => {
      setCountdown((prev) => {
        if (prev <= 1) {
          clearInterval(timer);
          onDenyRef.current(request.id);
          return 0;
        }
        return prev - 1;
      });
    }, 1000);
    return () => clearInterval(timer);
  }, [request.id]);

  const isHighRisk = request.risk_level === "HIGH" || request.risk_level === "CRITICAL";

  return (
    <div className="security-modal-overlay">
      <div className="clearance-terminal-chassis">
        {/* Terminal Header */}
        <div className="terminal-header-strip">
          <div className="terminal-title-group">
            <span className="warning-glyph">⚠️</span>
            <span className="terminal-title">SECURITY ACTION CLEARANCE REQUIRED</span>
          </div>
          <div className="auto-deny-countdown-badge">
            <span className="clock-icon">⏱</span>
            <span>AUTO-DENY: {countdown}s</span>
          </div>
        </div>

        {/* Terminal Body */}
        <div className="terminal-content-body">
          <div className="risk-level-banner">
            <span className="banner-label">RISK CLASSIFICATION:</span>
            <span className={`risk-tag ${request.risk_level.toLowerCase()}`}>{request.risk_level}</span>
            <span className="ipc-note">(UI Clearance Prototype • WP-M2-05 IPC Extension)</span>
          </div>

          <div className="spec-group">
            <label className="spec-title-label">Target Capability</label>
            <div className="tool-name-container">
              <code>{request.tool_name}</code>
            </div>
          </div>

          <div className="spec-group">
            <label className="spec-title-label">Operational Justification</label>
            <div className="reason-text-box">{request.reason}</div>
          </div>

          <div className="spec-group">
            <label className="spec-title-label">Parameters (Read-Only Preview)</label>
            <pre className="parameter-inspector-pre">
              {JSON.stringify(request.parameters, null, 2)}
            </pre>
          </div>

          {isHighRisk && (
            <div className="double-confirm-field">
              <input
                type="checkbox"
                id="doubleConfirmInput"
                checked={doubleConfirmChecked}
                onChange={(e) => setDoubleConfirmChecked(e.target.checked)}
              />
              <label htmlFor="doubleConfirmInput">
                I explicitly acknowledge this action involves consequential system modifications and authorize execution inside the restricted container.
              </label>
            </div>
          )}
        </div>

        {/* Action Bar */}
        <div className="terminal-actions-bar">
          <button
            className="btn-clearance-deny"
            disabled={clickjackProtected}
            onClick={() => onDeny(request.id)}
          >
            Deny & Abort
          </button>
          <button
            className="btn-clearance-approve"
            disabled={clickjackProtected || (isHighRisk && !doubleConfirmChecked)}
            onClick={() => onApprove(request.id)}
          >
            Authorize Action
          </button>
        </div>
      </div>
    </div>
  );
};
