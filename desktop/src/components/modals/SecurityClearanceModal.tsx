import React, { useState, useEffect, useRef } from "react";

export interface ApprovalRequest {
  id: string;
  tool_name: string;
  reason: string;
  parameters: Record<string, unknown>;
  risk_level: "LOW" | "MEDIUM" | "HIGH" | "CRITICAL";
  timeout_sec?: number;
  requires_double_confirmation?: boolean;
}

interface SecurityClearanceModalProps {
  request: ApprovalRequest;
  onApprove: (id: string, decision?: "allow_once" | "allow_session", doubleConfirmed?: boolean) => void;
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
  const [submitting, setSubmitting] = useState(false);
  const submittedRef = useRef(false);

  const onDenyRef = useRef(onDeny);
  useEffect(() => {
    onDenyRef.current = onDeny;
  }, [onDeny]);

  // Anti-clickjacking 500ms delay before buttons become active (re-arms on request change)
  useEffect(() => {
    setClickjackProtected(true);
    setDoubleConfirmChecked(false);
    setSubmitting(false);
    submittedRef.current = false;
    setCountdown(request.timeout_sec && request.timeout_sec > 0 ? request.timeout_sec : 30);
    const timer = setTimeout(() => setClickjackProtected(false), 500);
    return () => clearTimeout(timer);
  }, [request.id, request.timeout_sec]);

  // 30s auto-deny countdown (stable against parent callback identity changes)
  useEffect(() => {
    const timer = setInterval(() => {
      setCountdown((prev) => (prev <= 1 ? 0 : prev - 1));
    }, 1000);
    return () => clearInterval(timer);
  }, [request.id]);

  useEffect(() => {
    if (countdown === 0 && !submittedRef.current) {
      submittedRef.current = true;
      setSubmitting(true);
      onDenyRef.current(request.id);
    }
  }, [countdown, request.id]);

  const handleDenyClick = () => {
    if (submitting || submittedRef.current) return;
    submittedRef.current = true;
    setSubmitting(true);
    onDeny(request.id);
  };

  const handleApproveClick = (
    decision: "allow_once" | "allow_session",
    doubleConfirmed: boolean,
  ) => {
    if (submitting || submittedRef.current) return;
    submittedRef.current = true;
    setSubmitting(true);
    onApprove(request.id, decision, doubleConfirmed);
  };

  const isHighRisk =
    !!request.requires_double_confirmation ||
    request.risk_level === "HIGH" ||
    request.risk_level === "CRITICAL";

  return (
    <div className="security-modal-overlay">
      <div className="clearance-terminal-chassis">
        {/* Header */}
        <div className="terminal-header-strip">
          <div className="terminal-title-group">
            <span className="terminal-title">Permission Required</span>
          </div>
          <div className="auto-deny-countdown-badge">
            <span>Waiting for choice ({countdown}s)</span>
          </div>
        </div>

        {/* Body */}
        <div className="terminal-content-body">
          <div className="risk-level-banner">
            <span className="banner-label">SAFETY LEVEL:</span>
            <span className={`risk-tag ${request.risk_level.toLowerCase()}`}>{request.risk_level}</span>
            <span className="ipc-note">(Pauses until you approve or deny)</span>
          </div>

          <div className="spec-group">
            <label className="spec-title-label">Action</label>
            <div className="tool-name-container">
              <code>{request.tool_name}</code>
            </div>
          </div>

          <div className="spec-group">
            <label className="spec-title-label">Why CAELUS is asking</label>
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
            disabled={clickjackProtected || submitting}
            onClick={handleDenyClick}
          >
            Deny & Abort
          </button>
          {!isHighRisk && (
            <button
              className="btn-clearance-approve"
              disabled={clickjackProtected || submitting}
              onClick={() => handleApproveClick("allow_session", false)}
            >
              Allow for Session
            </button>
          )}
          <button
            className="btn-clearance-approve"
            disabled={clickjackProtected || submitting || (isHighRisk && !doubleConfirmChecked)}
            onClick={() => handleApproveClick("allow_once", isHighRisk ? doubleConfirmChecked : false)}
          >
            Authorize Once
          </button>
        </div>
      </div>
    </div>
  );
};
