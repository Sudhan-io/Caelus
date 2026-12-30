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
          <span className="label">Win32 SID:</span>
          <span className="value">{userSid || "Resolving token..."}</span>
        </span>
        <span className="separator">|</span>
        <span className="telemetry-item">
          <span className="label">Routing:</span>
          <span className="value">{getPolicyAuthorization(gatewayPolicy)}</span>
        </span>
        <span className="separator">|</span>
        <span className="telemetry-item">
          <span className="label">Egress:</span>
          <span className="value muted">Unmeasured (OS socket monitoring inactive)</span>
        </span>
        <span className="separator">|</span>
        <span className="telemetry-item">
          <span className="label">Framing:</span>
          <span className="value">CAEL-16B (v2.0.0)</span>
        </span>
      </div>

      <div className="footer-version-tag">
        <span>
          Core build {daemonVersion}
          {gitCommit ? ` (${gitCommit})` : ""}
          {startedAt ? ` • Up ${startedAt}` : ""}
        </span>
      </div>
    </footer>
  );
};
