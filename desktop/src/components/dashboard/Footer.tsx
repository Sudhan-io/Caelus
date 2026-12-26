import React from "react";

interface FooterProps {
  userSid: string;
  gatewayPolicy: string;
  daemonVersion: string;
  gitCommit?: string;
  startedAt?: string;
}

export const Footer: React.FC<FooterProps> = ({
  userSid,
  gatewayPolicy,
  daemonVersion,
  gitCommit,
  startedAt,
}) => {
  const getPolicyAuthorization = (policy: string) => {
    switch (policy.toLowerCase()) {
      case "local_only":
        return "Cloud Routing: Prohibited by Policy";
      case "auto_fallback":
        return "Cloud Routing: Local-First + Fallback Permitted";
      case "cloud_only":
        return "Cloud Routing: Authorized";
      default:
        return `Cloud Routing: ${policy}`;
    }
  };

  return (
    <footer className="dashboard-footer">
      <div className="footer-telemetry-strip">
        <span className="telemetry-item">
          <span className="label">WIN32 SID:</span>
          <span className="value font-mono">{userSid || "Resolving Token..."}</span>
        </span>
        <span className="separator">|</span>
        <span className="telemetry-item">
          <span className="label">ROUTING:</span>
          <span className="value">{getPolicyAuthorization(gatewayPolicy)}</span>
        </span>
        <span className="separator">|</span>
        <span className="telemetry-item">
          <span className="label">EGRESS:</span>
          <span className="value muted">Unmeasured (OS socket monitoring inactive)</span>
        </span>
        <span className="separator">|</span>
        <span className="telemetry-item">
          <span className="label">FRAMING:</span>
          <span className="value font-mono">CAEL-16B (v1.1.0)</span>
        </span>
      </div>

      <div className="footer-version-tag">
        <span>
          CORE BUILD {daemonVersion}
          {gitCommit ? ` (${gitCommit})` : ""}
          {startedAt ? ` • UP ${startedAt}` : ""}
        </span>
      </div>
    </footer>
  );
};
