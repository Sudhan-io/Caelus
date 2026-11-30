/**
 * CAELUS Context & Memory Inspector (320px)
 *
 * Flat, stackable grid cells separated by 1px gold hairline dividers
 * displaying active memory nodes, hash IDs, and runtime invariants.
 */

import React from "react";
import { DashboardRoute } from "./Sidebar";
import {
  CharacterFamily,
  SaturaCharacter,
  LunaCharacter,
  OrbitaCharacter,
  ThenaCharacter,
} from "../characters/CelestialCharacters";

interface ContextualInspectorProps {
  activeRoute: DashboardRoute;
  selectedFamily: CharacterFamily;
  daemonConnected: boolean;
  userSid: string;
  gatewayPolicy: string;
  isOpen: boolean;
  onClose: () => void;
}

const MEMORY_CELLS = [
  {
    hash: "0x8F4A..19C2",
    tag: "VECTOR RECALL",
    preview: "Win32 Named Pipe 16-byte binary framing specification & SID DACL rules.",
  },
  {
    hash: "0x3B7E..90D1",
    tag: "INVARIANT",
    preview: "Thena Speech Invariant: mouth remains neutral during TEXT_STREAMING.",
  },
  {
    hash: "0xA12C..44F0",
    tag: "WORKFLOW",
    preview: "Job Object Profile B 2048 MB sandbox assigned before process resume.",
  },
];

export const ContextualInspector: React.FC<ContextualInspectorProps> = ({
  activeRoute,
  selectedFamily,
  daemonConnected,
  userSid,
  gatewayPolicy,
  isOpen,
  onClose,
}) => {
  if (!isOpen) return null;

  return (
    <aside className="contextual-inspector-chassis">
      <div className="inspector-header">
        <div className="inspector-title-group">
          <span className="inspector-badge font-mono">CONTEXT & MEMORY</span>
          <span className="inspector-route">{activeRoute}</span>
        </div>
        <button className="inspector-close-btn" onClick={onClose} title="Close Inspector">
          ✕
        </button>
      </div>

      <div className="inspector-grid-stack">
        {/* Flat Cell 1: Active Companion */}
        <div className="inspector-grid-cell entity-cell">
          <div className="entity-avatar-frame">
            {selectedFamily === "satura" && <SaturaCharacter size={52} interactive={true} />}
            {selectedFamily === "luna" && <LunaCharacter size={52} interactive={true} />}
            {selectedFamily === "orbita" && <OrbitaCharacter size={52} interactive={true} />}
            {selectedFamily === "thena" && <ThenaCharacter size={52} interactive={true} />}
          </div>
          <div className="entity-meta">
            <span className="entity-name-serif">
              {selectedFamily.charAt(0).toUpperCase() + selectedFamily.slice(1)}
            </span>
            <span className="entity-status font-mono">
              {daemonConnected ? "LOCAL CORE ONLINE" : "DAEMON QUIESCENT"}
            </span>
          </div>
        </div>

        {/* Flat Cell 2: Runtime Specifications */}
        <div className="inspector-grid-cell">
          <div className="cell-kicker font-mono">RUNTIME TELEMETRY</div>
          <div className="inspector-spec-grid">
            <div className="spec-item">
              <span className="spec-label">Token SID</span>
              <span className="spec-val font-mono">{userSid ? userSid.slice(0, 14) + "…" : "Resolving"}</span>
            </div>
            <div className="spec-item">
              <span className="spec-label">Policy</span>
              <span className="spec-val font-mono">{gatewayPolicy}</span>
            </div>
            <div className="spec-item">
              <span className="spec-label">Protocol</span>
              <span className="spec-val font-mono">CAEL-16B</span>
            </div>
          </div>
        </div>

        {/* Flat Cells 3..5: Active Memory Chunks */}
        <div className="inspector-grid-cell header-subcell">
          <span className="cell-kicker font-mono">ACTIVE MEMORY NODES</span>
        </div>

        {MEMORY_CELLS.map((cell) => (
          <div key={cell.hash} className="inspector-grid-cell memory-cell">
            <div className="memory-cell-top">
              <span className="memory-hash font-mono">{cell.hash}</span>
              <span className="memory-tag font-mono">{cell.tag}</span>
            </div>
            <p className="memory-preview">{cell.preview}</p>
          </div>
        ))}
      </div>
    </aside>
  );
};
