/**
 * CAELUS Context & Memory Inspector (320px)
 *
 * Displays live SQLite/Vector memory nodes via Named Pipe IPC with search,
 * deletion (with cryptographic tombstones), and JSON export (AC-14).
 */

import React, { useEffect, useState } from "react";
import { DashboardRoute } from "./Sidebar";
import {
  CharacterFamily,
  SaturaCharacter,
  LunaCharacter,
  OrbitaCharacter,
  ThenaCharacter,
} from "../characters/CelestialCharacters";

interface MemoryNodeItem {
  id: string;
  content: string;
  category: string;
  source: string;
  created_at?: number;
  trust_tier?: string;
}

interface ContextualInspectorProps {
  activeRoute: DashboardRoute;
  selectedFamily: CharacterFamily;
  daemonConnected: boolean;
  userSid: string;
  gatewayPolicy: string;
  isOpen: boolean;
  onClose: () => void;
}

export const ContextualInspector: React.FC<ContextualInspectorProps> = ({
  activeRoute,
  selectedFamily,
  daemonConnected,
  userSid,
  gatewayPolicy,
  isOpen,
  onClose,
}) => {
  const isTauri = typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
  const [query, setQuery] = useState("");
  const [records, setRecords] = useState<MemoryNodeItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [errorMsg, setErrorMsg] = useState("");

  const loadMemories = async (searchQuery = query) => {
    if (!isTauri || !daemonConnected) return;
    setLoading(true);
    setErrorMsg("");
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const list = await invoke<MemoryNodeItem[]>("query_memory", {
        query: searchQuery,
        limit: 15,
      });
      setRecords(Array.isArray(list) ? list : []);
    } catch (err) {
      setRecords([]);
      setErrorMsg(String(err));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (isOpen && daemonConnected) {
      void loadMemories("");
    }
  }, [isOpen, daemonConnected]);

  const handleDelete = async (recordId: string) => {
    if (!isTauri) return;
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      await invoke("delete_memory", { recordId });
      setRecords((prev) => prev.filter((r) => r.id !== recordId));
    } catch (err) {
      setErrorMsg(String(err));
    }
  };

  const handleExport = async () => {
    if (!isTauri) return;
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const exported = await invoke<Record<string, unknown>>("export_memories");
      const blob = new Blob([JSON.stringify(exported, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `caelus-memories-${new Date().toISOString().slice(0, 10)}.json`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      setErrorMsg(String(err));
    }
  };

  if (!isOpen) return null;

  return (
    <aside className="contextual-inspector-chassis">
      <div className="inspector-header">
        <div className="inspector-title-group">
          <span className="inspector-badge font-mono">SYSTEM DETAILS</span>
          <span className="inspector-route">{activeRoute}</span>
        </div>
        <button className="inspector-close-btn" onClick={onClose} title="Close Details">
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
              {daemonConnected ? "ENGINE ONLINE" : "ENGINE OFFLINE"}
            </span>
          </div>
        </div>

        {/* Flat Cell 2: Runtime Specifications */}
        <div className="inspector-grid-cell">
          <div className="cell-kicker font-mono">SYSTEM STATUS</div>
          <div className="inspector-spec-grid">
            <div className="spec-item">
              <span className="spec-label">Windows User</span>
              <span className="spec-val font-mono">{userSid ? userSid.slice(0, 14) + "…" : "Resolving"}</span>
            </div>
            <div className="spec-item">
              <span className="spec-label">Privacy Mode</span>
              <span className="spec-val font-mono">{gatewayPolicy}</span>
            </div>
            <div className="spec-item">
              <span className="spec-label">Sandbox</span>
              <span className="spec-val font-mono">512MB / 2GB</span>
            </div>
            <div className="spec-item">
              <span className="spec-label">Connection</span>
              <span className="spec-val font-mono">Local IPC</span>
            </div>
          </div>
        </div>

        {/* Flat Cell 3: Live Memory Atlas */}
        <div className="inspector-grid-cell memory-atlas-cell">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "8px" }}>
            <div className="cell-kicker font-mono" style={{ margin: 0 }}>
              SAVED MEMORIES ({records.length})
            </div>
            <button
              type="button"
              className="provider-action-btn"
              style={{ fontSize: "10px", padding: "2px 7px" }}
              onClick={() => void handleExport()}
              disabled={!daemonConnected}
            >
              Export JSON
            </button>
          </div>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              void loadMemories(query);
            }}
            style={{ display: "flex", gap: "6px", marginBottom: "8px" }}
          >
            <input
              type="text"
              className="onboarding-input"
              style={{ flex: 1, fontSize: "11.5px", padding: "4px 8px" }}
              placeholder="Filter memories..."
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
            <button type="submit" className="provider-action-btn" style={{ fontSize: "11px" }} disabled={loading}>
              {loading ? "…" : "Find"}
            </button>
          </form>

          {errorMsg && (
            <div className="font-mono" style={{ fontSize: "10.5px", color: "#fb7185", marginBottom: "8px" }}>
              {errorMsg}
            </div>
          )}

          <div className="memory-cell-list">
            {records.length === 0 ? (
              <div className="memory-cell-item">
                <p className="memory-preview" style={{ opacity: 0.7 }}>
                  {daemonConnected
                    ? loading
                      ? "Querying encrypted SQLite store..."
                      : "No memory nodes matched."
                    : "Start daemon to inspect live memory records."}
                </p>
              </div>
            ) : (
              records.map((cell) => (
                <div key={cell.id} className="memory-cell-item">
                  <div className="memory-cell-top">
                    <span className="memory-hash font-mono">{cell.id.slice(0, 10)}</span>
                    <div style={{ display: "flex", gap: "6px", alignItems: "center" }}>
                      <span className="memory-tag font-mono">{cell.category.toUpperCase()}</span>
                      <button
                        type="button"
                        onClick={() => void handleDelete(cell.id)}
                        title="Delete memory (records cryptographic tombstone)"
                        style={{
                          background: "none",
                          border: "none",
                          color: "#fb7185",
                          cursor: "pointer",
                          fontSize: "11px",
                          padding: 0,
                        }}
                      >
                        ✕
                      </button>
                    </div>
                  </div>
                  <p className="memory-preview">{cell.content}</p>
                </div>
              ))
            )}
          </div>
        </div>
      </div>
    </aside>
  );
};
