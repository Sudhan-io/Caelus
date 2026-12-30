/**
 * CAELUS — Obsidian Vault Browser & Interactive Knowledge Graph
 */

import React, { useEffect, useMemo, useRef, useState } from "react";
import { IconSearch } from "../../ui/Icons";
import { MarkdownText } from "../../common/MarkdownText";
import { stripYamlFrontmatter } from "../../common/markdownParser";

export interface VaultNoteMeta {
  id: string;
  title: string;
  rel_path: string;
  folder: string;
  links: string[];
  tags: string[];
}

interface GraphNode {
  id: string;
  title: string;
  rel_path: string;
  folder: string;
  tags: string[];
  links: string[];
  x: number;
  y: number;
  vx: number;
  vy: number;
  degree: number;
}

interface GraphEdge {
  source: string;
  target: string;
}

interface VaultPageProps {
  onAskAboutNote?: (prompt: string) => void;
}

const VAULT_STORAGE_KEY = "caelus_obsidian_vault_path";

export const VaultPage: React.FC<VaultPageProps> = ({ onAskAboutNote }) => {
  const isTauri = typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;

  const [vaultPath, setVaultPath] = useState<string>(() => {
    if (isTauri) return "";
    try {
      return localStorage.getItem(VAULT_STORAGE_KEY) || "";
    } catch {
      return "";
    }
  });
  const [vaultReady, setVaultReady] = useState<boolean>(() => !isTauri);
  const [notes, setNotes] = useState<VaultNoteMeta[]>([]);
  const [loading, setLoading] = useState(false);
  const [errorMsg, setErrorMsg] = useState("");
  const [viewTab, setViewTab] = useState<"graph" | "notes" | "kg" | "audit">("graph");
  const [syncMode, setSyncMode] = useState<"auto_watch" | "manual_only" | "paused">("auto_watch");
  const [watcherActive, setWatcherActive] = useState(false);
  const [kgStats, setKgStats] = useState<{ nodes?: number; edges?: number }>({});
  const [kgSeedQuery, setKgSeedQuery] = useState("");
  const [kgSubgraph, setKgSubgraph] = useState<{ nodes: Array<Record<string, unknown>>; edges: Array<Record<string, unknown>> } | null>(null);
  const [kgLoading, setKgLoading] = useState(false);
  const [auditReport, setAuditReport] = useState<{
    total_notes?: number;
    broken_links?: Array<Record<string, unknown>>;
    orphan_notes?: string[];
    duplicate_titles?: Record<string, string[]>;
    stale_notes?: Array<Record<string, unknown>>;
  } | null>(null);
  const [auditLoading, setAuditLoading] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [selectedFolder, setSelectedFolder] = useState<string>("All");
  const [selectedNote, setSelectedNote] = useState<VaultNoteMeta | null>(null);
  const [noteContent, setNoteContent] = useState<string>("");
  const [noteLoading, setNoteLoading] = useState(false);
  const [hoveredNodeId, setHoveredNodeId] = useState<string | null>(null);

  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const nodesRef = useRef<GraphNode[]>([]);
  const edgesRef = useRef<GraphEdge[]>([]);
  const hoveredNodeIdRef = useRef<string | null>(null);
  const selectedNoteRef = useRef<VaultNoteMeta | null>(null);
  const requestRedrawRef = useRef<(() => void) | null>(null);
  hoveredNodeIdRef.current = hoveredNodeId;
  selectedNoteRef.current = selectedNote;
  const zoomRef = useRef(1);
  const panRef = useRef({ x: 0, y: 0 });
  const dragRef = useRef<{ active: boolean; startX: number; startY: number; origX: number; origY: number }>({
    active: false,
    startX: 0,
    startY: 0,
    origX: 0,
    origY: 0,
  });

  const refreshObsidianStatus = async () => {
    if (!isTauri) return;
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const obs = await invoke<{
        sync_mode?: "auto_watch" | "manual_only" | "paused";
        watching?: boolean;
        kg_stats?: { nodes?: number; edges?: number };
      }>("get_obsidian_status");
      if (obs?.sync_mode) setSyncMode(obs.sync_mode);
      setWatcherActive(Boolean(obs?.watching));
      if (obs?.kg_stats) setKgStats(obs.kg_stats);
    } catch {}
  };

  // Load saved vault path from backend onboarding state if present
  useEffect(() => {
    if (!isTauri) {
      setVaultReady(true);
      return;
    }
    let cancelled = false;
    import("@tauri-apps/api/core").then(async ({ invoke }) => {
      try {
        const res = await invoke<{ obsidian?: { vault_path?: string }; obsidian_vault_path?: string }>("get_onboarding_state");
        const detected = (res?.obsidian?.vault_path || res?.obsidian_vault_path || "").trim();
        if (!cancelled) {
          if (detected) {
            setVaultPath(detected);
            try {
              localStorage.setItem(VAULT_STORAGE_KEY, detected);
            } catch {}
          } else {
            setVaultPath("");
            try {
              localStorage.removeItem(VAULT_STORAGE_KEY);
            } catch {}
          }
        }
      } catch {
      } finally {
        if (!cancelled) {
          setVaultReady(true);
        }
      }
      if (!cancelled) {
        void refreshObsidianStatus();
      }
    });
    return () => {
      cancelled = true;
    };
  }, [isTauri]);

  const handleChangeSyncMode = async (nextMode: "auto_watch" | "manual_only" | "paused") => {
    setSyncMode(nextMode);
    if (!isTauri) return;
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const res = await invoke<{ sync_mode?: "auto_watch" | "manual_only" | "paused"; watching?: boolean }>(
        "set_obsidian_sync_mode",
        { syncMode: nextMode }
      );
      if (res?.sync_mode) setSyncMode(res.sync_mode);
      setWatcherActive(Boolean(res?.watching));
    } catch (err) {
      setErrorMsg(String(err));
    }
  };

  const handleRunVaultAudit = async () => {
    if (!isTauri) return;
    setAuditLoading(true);
    setErrorMsg("");
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const rep = await invoke<{
        total_notes?: number;
        broken_links?: Array<Record<string, unknown>>;
        orphan_notes?: string[];
        duplicate_titles?: Record<string, string[]>;
        stale_notes?: Array<Record<string, unknown>>;
      }>("vault_audit");
      setAuditReport(rep);
      setViewTab("audit");
    } catch (err) {
      setErrorMsg(String(err));
    } finally {
      setAuditLoading(false);
    }
  };

  const handleQueryKgSubgraph = async (nodeIdOverride?: string) => {
    if (!isTauri) return;
    const targetNode = (nodeIdOverride ?? kgSeedQuery).trim() || selectedNote?.id || "";
    if (!targetNode) return;
    setKgLoading(true);
    setErrorMsg("");
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const sub = await invoke<{ nodes?: Array<Record<string, unknown>>; edges?: Array<Record<string, unknown>> }>(
        "get_kg_subgraph",
        { nodeId: targetNode, depth: 2 }
      );
      setKgSubgraph({ nodes: sub?.nodes || [], edges: sub?.edges || [] });
      setViewTab("kg");
    } catch (err) {
      setErrorMsg(String(err));
    } finally {
      setKgLoading(false);
    }
  };

  const loadVaultNotes = async (pathToLoad: string) => {
    const clean = pathToLoad.trim();
    if (!clean) {
      setNotes([]);
      return;
    }
    setLoading(true);
    setErrorMsg("");
    try {
      if (isTauri) {
        const { invoke } = await import("@tauri-apps/api/core");
        const res = await invoke<{ notes?: VaultNoteMeta[]; error?: string }>("list_obsidian_notes", {
          vaultPath: clean,
        });
        if (res?.error) {
          setErrorMsg(res.error);
          setNotes([]);
        } else {
          const list = res?.notes || [];
          setNotes(list);
          if (list.length > 0 && !selectedNote) {
            setSelectedNote(list[0]);
          }
        }
      }
    } catch (err) {
      setErrorMsg(String(err));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (vaultReady && vaultPath) {
      void loadVaultNotes(vaultPath);
    }
  }, [vaultReady, vaultPath]);

  // Read note content when selectedNote changes
  useEffect(() => {
    if (!selectedNote || !vaultPath || !vaultReady || !isTauri) {
      setNoteContent("");
      return;
    }
    let cancelled = false;
    setNoteLoading(true);
    import("@tauri-apps/api/core")
      .then(async ({ invoke }) => {
        try {
          const res = await invoke<{ content?: string }>("read_obsidian_note", {
            vaultPath,
            relPath: selectedNote.rel_path,
          });
          if (!cancelled) {
            setNoteContent(res?.content || "");
          }
        } catch (err) {
          if (!cancelled) {
            setNoteContent(`Could not read note: ${String(err)}`);
          }
        } finally {
          if (!cancelled) {
            setNoteLoading(false);
          }
        }
      });
    return () => {
      cancelled = true;
    };
  }, [selectedNote, vaultPath, isTauri]);

  const handlePickVault = async () => {
    if (!isTauri) return;
    setErrorMsg("");
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const picked = await invoke<string | null>("pick_folder", {
        title: "Select your Obsidian Vault folder",
      });
      if (picked && picked.trim()) {
        const clean = picked.trim();
        await invoke("complete_onboarding", {
          payload: { obsidian: { vault_path: clean, enabled: true }, terms_accepted: true },
        });
        setSelectedNote(null);
        setVaultPath(clean);
        setVaultReady(true);
        try {
          localStorage.setItem(VAULT_STORAGE_KEY, clean);
        } catch {}
        void refreshObsidianStatus();
      }
    } catch (err) {
      setErrorMsg(`Could not update Obsidian vault: ${String(err)}`);
    }
  };

  const folders = useMemo(() => {
    const set = new Set<string>(["All"]);
    notes.forEach((n) => set.add(n.folder));
    return Array.from(set).slice(0, 30);
  }, [notes]);

  const filteredNotes = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return notes.filter((n) => {
      if (selectedFolder !== "All" && n.folder !== selectedFolder) return false;
      if (!q) return true;
      return (
        n.title.toLowerCase().includes(q) ||
        n.rel_path.toLowerCase().includes(q) ||
        n.tags.some((t) => t.toLowerCase().includes(q))
      );
    });
  }, [notes, selectedFolder, searchQuery]);

  // Build graph nodes & edges from filtered notes
  const { graphNodes, graphEdges, backlinksMap } = useMemo(() => {
    const byId = new Map<string, VaultNoteMeta>();
    filteredNotes.forEach((n) => byId.set(n.id.toLowerCase(), n));

    const edges: GraphEdge[] = [];
    const backlinks = new Map<string, VaultNoteMeta[]>();
    const degreeMap = new Map<string, number>();

    filteredNotes.forEach((n) => {
      n.links.forEach((targetRaw) => {
        const target = byId.get(targetRaw.toLowerCase());
        if (target && target.rel_path !== n.rel_path) {
          edges.push({ source: n.rel_path, target: target.rel_path });
          degreeMap.set(n.rel_path, (degreeMap.get(n.rel_path) || 0) + 1);
          degreeMap.set(target.rel_path, (degreeMap.get(target.rel_path) || 0) + 1);
          const list = backlinks.get(target.rel_path) || [];
          if (!list.some((x) => x.rel_path === n.rel_path)) {
            list.push(n);
            backlinks.set(target.rel_path, list);
          }
        }
      });
    });

    const capped = filteredNotes.slice(0, 180);
    const nodes: GraphNode[] = capped.map((n, idx) => {
      const angle = idx * 2.39996; // Golden angle spiral initial layout
      const radius = 34 + Math.sqrt(idx + 1) * 26;
      return {
        id: n.rel_path,
        title: n.title,
        rel_path: n.rel_path,
        folder: n.folder,
        tags: n.tags,
        links: n.links,
        x: Math.cos(angle) * radius,
        y: Math.sin(angle) * radius,
        vx: 0,
        vy: 0,
        degree: degreeMap.get(n.rel_path) || 0,
      };
    });

    return { graphNodes: nodes, graphEdges: edges, backlinksMap: backlinks };
  }, [filteredNotes]);

  useEffect(() => {
    nodesRef.current = graphNodes.map((n) => ({ ...n }));
    edgesRef.current = graphEdges;
  }, [graphNodes, graphEdges]);

  // Force-directed monochrome constellation loop
  useEffect(() => {
    if (viewTab !== "graph") return;
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    let animId = 0;
    let ticks = 0;
    let disposed = false;

    const renderFrame = () => {
      if (disposed) return;
      const dpr = window.devicePixelRatio || 1;
      const w = canvas.width;
      const h = canvas.height;
      const isLight = document.documentElement.getAttribute("data-theme") === "light";
      ctx.clearRect(0, 0, w, h);
      ctx.fillStyle = isLight ? "#FAF8F4" : "#000000";
      ctx.fillRect(0, 0, w, h);

      const cx = w / 2 + panRef.current.x * dpr;
      const cy = h / 2 + panRef.current.y * dpr;
      const z = zoomRef.current * dpr;

      const nodes = nodesRef.current;
      const edges = edgesRef.current;
      const byId = new Map<string, GraphNode>();
      nodes.forEach((n) => byId.set(n.id, n));

      const focusId = hoveredNodeIdRef.current || selectedNoteRef.current?.rel_path || null;
      const connectedSet = new Set<string>();
      if (focusId) {
        connectedSet.add(focusId);
        edges.forEach((e) => {
          if (e.source === focusId) connectedSet.add(e.target);
          if (e.target === focusId) connectedSet.add(e.source);
        });
      }

      // Draw edges
      for (const e of edges) {
        const s = byId.get(e.source);
        const t = byId.get(e.target);
        if (!s || !t) continue;
        const highlighted = focusId && (e.source === focusId || e.target === focusId);
        ctx.strokeStyle = isLight
          ? (highlighted ? "rgba(24, 24, 27, 0.55)" : "rgba(24, 24, 27, 0.14)")
          : (highlighted ? "rgba(255, 255, 255, 0.55)" : "rgba(255, 255, 255, 0.10)");
        ctx.lineWidth = (highlighted ? 1.4 : 0.8) * dpr;
        ctx.beginPath();
        ctx.moveTo(cx + s.x * z, cy + s.y * z);
        ctx.lineTo(cx + t.x * z, cy + t.y * z);
        ctx.stroke();
      }

      // Draw nodes & crisp labels
      ctx.textAlign = "center";
      ctx.font = `${12 * dpr}px "Roboto", sans-serif`;
      for (const n of nodes) {
        const sx = cx + n.x * z;
        const sy = cy + n.y * z;
        const isSelected = selectedNoteRef.current?.rel_path === n.rel_path;
        const isFocus = !focusId || connectedSet.has(n.rel_path);
        const r = Math.min(8, 3.2 + n.degree * 0.65) * dpr;

        ctx.globalAlpha = isFocus ? 1 : 0.24;
        ctx.fillStyle = isLight
          ? (isSelected ? "#18181B" : n.degree > 0 ? "#3F3F46" : "#71717A")
          : (isSelected ? "#FFFFFF" : n.degree > 0 ? "#E4E4E7" : "#71717A");
        ctx.beginPath();
        ctx.arc(sx, sy, isSelected ? r * 1.35 : r, 0, Math.PI * 2);
        ctx.fill();

        if (isSelected) {
          ctx.strokeStyle = isLight ? "rgba(24, 24, 27, 0.45)" : "rgba(255, 255, 255, 0.45)";
          ctx.lineWidth = 1.5 * dpr;
          ctx.beginPath();
          ctx.arc(sx, sy, r * 2.1, 0, Math.PI * 2);
          ctx.stroke();
        }

        if (isSelected || n.id === hoveredNodeIdRef.current || zoomRef.current > 1.15 || n.degree >= 2) {
          ctx.fillStyle = isLight
            ? (isSelected ? "#18181B" : "#52525B")
            : (isSelected ? "#FFFFFF" : "#A1A1AA");
          ctx.fillText(n.title.slice(0, 26), sx, sy + r + 12 * dpr);
        }
      }
      ctx.globalAlpha = 1;
    };

    const resize = () => {
      const parent = canvas.parentElement;
      if (!parent) return;
      const dpr = window.devicePixelRatio || 1;
      canvas.width = parent.clientWidth * dpr;
      canvas.height = parent.clientHeight * dpr;
      canvas.style.width = `${parent.clientWidth}px`;
      canvas.style.height = `${parent.clientHeight}px`;
      renderFrame();
    };
    resize();
    window.addEventListener("resize", resize);

    const stepSimulation = () => {
      const nodes = nodesRef.current;
      const edges = edgesRef.current;
      const byId = new Map<string, GraphNode>();
      nodes.forEach((n) => byId.set(n.id, n));

      // Gentle repulsion + center gravity
      for (let i = 0; i < nodes.length; i++) {
        const a = nodes[i];
        a.vx += -a.x * 0.004;
        a.vy += -a.y * 0.004;
        for (let j = i + 1; j < nodes.length; j++) {
          const b = nodes[j];
          const dx = a.x - b.x;
          const dy = a.y - b.y;
          const distSq = dx * dx + dy * dy + 12;
          if (distSq < 26000) {
            const force = 160 / distSq;
            a.vx += dx * force;
            a.vy += dy * force;
            b.vx -= dx * force;
            b.vy -= dy * force;
          }
        }
      }

      // Spring attraction along wikilinks
      for (const e of edges) {
        const s = byId.get(e.source);
        const t = byId.get(e.target);
        if (!s || !t) continue;
        const dx = t.x - s.x;
        const dy = t.y - s.y;
        s.vx += dx * 0.014;
        s.vy += dy * 0.014;
        t.vx -= dx * 0.014;
        t.vy -= dy * 0.014;
      }

      for (const n of nodes) {
        n.vx *= 0.84;
        n.vy *= 0.84;
        n.x += n.vx;
        n.y += n.vy;
      }
    };

    const draw = () => {
      if (disposed) return;
      if (ticks < 160) {
        stepSimulation();
        ticks++;
      }
      renderFrame();
      if (ticks < 160) {
        animId = requestAnimationFrame(draw);
      } else {
        animId = 0;
      }
    };

    requestRedrawRef.current = () => {
      if (!disposed) renderFrame();
    };

    const handleWheel = (e: WheelEvent) => {
      e.preventDefault();
      const factor = e.deltaY < 0 ? 1.1 : 0.9;
      zoomRef.current = Math.max(0.35, Math.min(3.0, zoomRef.current * factor));
      requestRedrawRef.current?.();
    };
    canvas.addEventListener("wheel", handleWheel, { passive: false });

    animId = requestAnimationFrame(draw);
    return () => {
      disposed = true;
      requestRedrawRef.current = null;
      if (animId) cancelAnimationFrame(animId);
      window.removeEventListener("resize", resize);
      canvas.removeEventListener("wheel", handleWheel);
    };
  }, [viewTab, graphNodes]);

  useEffect(() => {
    requestRedrawRef.current?.();
  }, [hoveredNodeId, selectedNote]);

  const hitTestNode = (clientX: number, clientY: number): GraphNode | null => {
    const canvas = canvasRef.current;
    if (!canvas) return null;
    const rect = canvas.getBoundingClientRect();
    const px = clientX - rect.left - rect.width / 2 - panRef.current.x;
    const py = clientY - rect.top - rect.height / 2 - panRef.current.y;
    const gx = px / zoomRef.current;
    const gy = py / zoomRef.current;

    let closest: GraphNode | null = null;
    let minD = 18 / zoomRef.current;
    for (const n of nodesRef.current) {
      const d = Math.hypot(n.x - gx, n.y - gy);
      if (d < minD) {
        minD = d;
        closest = n;
      }
    }
    return closest;
  };

  const selectedBacklinks = selectedNote ? backlinksMap.get(selectedNote.rel_path) || [] : [];

  return (
    <div className="page-container">
      <div className="page-header-block flex-between" style={{ gap: "16px", flexWrap: "wrap" }}>
        <div>
          <h2 className="page-title">Obsidian Vault</h2>
          <p className="page-subtitle">
            Browse your notes, inspect links, and explore your local Knowledge Graph
          </p>
        </div>
        <div style={{ display: "flex", gap: "8px", alignItems: "center", flexWrap: "wrap" }}>
          <button
            type="button"
            className="provider-action-btn"
            onClick={handlePickVault}
            title="Choose your local Obsidian vault folder"
          >
            {vaultPath ? "Change Vault" : "Select Vault Folder"}
          </button>
          {vaultPath && (
            <>
              <select
                value={syncMode}
                onChange={(e) => void handleChangeSyncMode(e.target.value as "auto_watch" | "manual_only" | "paused")}
                className="caelus-select"
                style={{ fontSize: "var(--text-sm)", padding: "5px 10px" }}
                title="Obsidian live sync mode (Phase 3 watchdog)"
              >
                <option value="auto_watch">Sync: Auto Watch {watcherActive ? "●" : ""}</option>
                <option value="manual_only">Sync: Manual Only</option>
                <option value="paused">Sync: Paused</option>
              </select>
              <button
                type="button"
                className="provider-action-btn"
                onClick={() => void handleRunVaultAudit()}
                disabled={auditLoading}
                title="Run VaultAuditor (broken links, orphans, duplicates, stale notes)"
              >
                {auditLoading ? "Auditing..." : "Audit Vault"}
              </button>
              <button
                type="button"
                className="provider-action-btn"
                onClick={() => void loadVaultNotes(vaultPath)}
                disabled={loading}
                title="Rescan markdown files and links in your vault"
              >
                {loading ? "Scanning..." : "Refresh"}
              </button>
            </>
          )}
        </div>
      </div>

      {!vaultPath ? (
        <div className="noir-card" style={{ maxWidth: "560px", padding: "28px" }}>
          <span className="noir-card-index">Obsidian integration</span>
          <h3 className="noir-card-title" style={{ marginTop: "6px" }}>Connect your Vault</h3>
          <p className="noir-card-desc" style={{ marginBottom: "16px" }}>
            Point CAELUS to your local Obsidian folder to browse notes, search tags, and visualize
            how your ideas connect in the Knowledge Graph. Nothing leaves your PC.
          </p>
          <div>
            <button type="button" className="noir-btn-primary" onClick={handlePickVault}>
              Select Obsidian Vault Folder
            </button>
          </div>
        </div>
      ) : (
        <>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "12px", marginBottom: "14px", flexWrap: "wrap" }}>
            <div className="noir-subtabs" style={{ marginBottom: 0 }}>
              <button
                type="button"
                className={`noir-subtab ${viewTab === "graph" ? "active" : ""}`}
                onClick={() => setViewTab("graph")}
              >
                Knowledge Graph
              </button>
              <button
                type="button"
                className={`noir-subtab ${viewTab === "notes" ? "active" : ""}`}
                onClick={() => setViewTab("notes")}
              >
                Browse Notes ({filteredNotes.length})
              </button>
              <button
                type="button"
                className={`noir-subtab ${viewTab === "kg" ? "active" : ""}`}
                onClick={() => setViewTab("kg")}
              >
                SQLite KG ({kgStats.nodes ?? 0}n / {kgStats.edges ?? 0}e)
              </button>
              <button
                type="button"
                className={`noir-subtab ${viewTab === "audit" ? "active" : ""}`}
                onClick={() => setViewTab("audit")}
              >
                Vault Audit
              </button>
            </div>

            <div style={{ display: "flex", gap: "8px", alignItems: "center", flexWrap: "wrap" }}>
              <div style={{ position: "relative", display: "flex", alignItems: "center" }}>
                <IconSearch size={13} />
                <input
                  type="text"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="Search notes or #tags..."
                  className="noir-input"
                  style={{ marginLeft: "6px", width: "210px" }}
                />
              </div>
              <select
                value={selectedFolder}
                onChange={(e) => setSelectedFolder(e.target.value)}
                className="caelus-select"
                style={{ fontSize: "var(--text-sm)", padding: "5px 10px" }}
                title="Filter by vault folder"
              >
                {folders.map((f) => (
                  <option key={f} value={f}>{f}</option>
                ))}
              </select>
              <span style={{ fontSize: "var(--text-xs)", color: "var(--text-muted)" }}>
                {notes.length} notes · {graphEdges.length} links
              </span>
            </div>
          </div>

          {errorMsg && (
            <div className="onboarding-alert error" style={{ marginBottom: "12px" }}>
              <span>{errorMsg}</span>
            </div>
          )}

          {/* Split View: Interactive Graph (left) + Selected Note Preview & Backlinks (right) */}
          {viewTab === "graph" ? (
            <div style={{ display: "grid", gridTemplateColumns: "minmax(0, 1.35fr) minmax(260px, 0.95fr)", gap: "14px", height: "calc(100vh - 235px)", minHeight: "340px" }}>
              <div
                style={{
                  position: "relative",
                  background: "var(--bg-canvas)",
                  border: "1px solid var(--border-subtle)",
                  borderRadius: "14px",
                  overflow: "hidden",
                }}
              >
                <canvas
                  ref={canvasRef}
                  style={{ display: "block", width: "100%", height: "100%", cursor: hoveredNodeId ? "pointer" : "grab" }}
                  onMouseDown={(e) => {
                    const hit = hitTestNode(e.clientX, e.clientY);
                    if (hit) {
                      const found = notes.find((n) => n.rel_path === hit.rel_path);
                      if (found) setSelectedNote(found);
                      return;
                    }
                    dragRef.current = {
                      active: true,
                      startX: e.clientX,
                      startY: e.clientY,
                      origX: panRef.current.x,
                      origY: panRef.current.y,
                    };
                  }}
                  onMouseMove={(e) => {
                    if (dragRef.current.active) {
                      panRef.current = {
                        x: dragRef.current.origX + (e.clientX - dragRef.current.startX),
                        y: dragRef.current.origY + (e.clientY - dragRef.current.startY),
                      };
                      requestRedrawRef.current?.();
                      return;
                    }
                    const hit = hitTestNode(e.clientX, e.clientY);
                    setHoveredNodeId(hit ? hit.id : null);
                  }}
                  onMouseUp={() => {
                    dragRef.current.active = false;
                  }}
                  onMouseLeave={() => {
                    dragRef.current.active = false;
                    setHoveredNodeId(null);
                  }}
                />
                <div style={{ position: "absolute", bottom: "10px", left: "12px", fontSize: "var(--text-xs)", color: "var(--text-muted)", pointerEvents: "none" }}>
                  Click a node to read · Drag to pan · Scroll to zoom
                </div>
              </div>

              {/* Right Panel: Selected Note Preview & Backlinks */}
              <div
                style={{
                  background: "var(--bg-card)",
                  border: "1px solid var(--border-subtle)",
                  borderRadius: "14px",
                  padding: "18px",
                  display: "flex",
                  flexDirection: "column",
                  gap: "12px",
                  overflowY: "auto",
                }}
              >
                {selectedNote ? (
                  <>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: "10px" }}>
                      <div>
                        <div className="font-mono" style={{ fontSize: "var(--text-xs)", color: "var(--text-muted)" }}>
                          {selectedNote.folder} · {selectedNote.rel_path}
                        </div>
                        <h3 style={{ margin: "4px 0 0", fontFamily: "var(--font-display)", fontSize: "var(--text-heading)", fontWeight: 600 }}>
                          {selectedNote.title}
                        </h3>
                      </div>
                      {onAskAboutNote && (
                        <button
                          type="button"
                          className="noir-btn-primary"
                          style={{ padding: "6px 12px", fontSize: "var(--text-xs)", flexShrink: 0 }}
                          onClick={() =>
                            onAskAboutNote(
                              `Read and summarize my Obsidian note "${selectedNote.rel_path}" in vault "${vaultPath}".`
                            )
                          }
                        >
                          Ask in Chat
                        </button>
                      )}
                    </div>

                    {selectedNote.tags.length > 0 && (
                      <div style={{ display: "flex", gap: "6px", flexWrap: "wrap" }}>
                        {selectedNote.tags.map((t) => (
                          <span key={t} className="noir-chip" style={{ fontSize: "var(--text-xs)", padding: "3px 9px" }}>
                            #{t}
                          </span>
                        ))}
                      </div>
                    )}

                    <div
                      style={{
                        flex: 1,
                        padding: "12px",
                        borderRadius: "10px",
                        background: "var(--bg-canvas)",
                        border: "1px solid var(--border-subtle)",
                        fontSize: "var(--text-sm)",
                        lineHeight: 1.6,
                        color: "var(--text-secondary)",
                        overflowY: "auto",
                        minHeight: "140px",
                      }}
                    >
                      {noteLoading ? (
                        "Loading note..."
                      ) : stripYamlFrontmatter(noteContent).trim() ? (
                        <MarkdownText content={noteContent} />
                      ) : (
                        "(Empty note)"
                      )}
                    </div>

                    <div>
                      <div className="noir-micro-label" style={{ marginBottom: "6px" }}>
                        Backlinks ({selectedBacklinks.length}) · Outgoing ({selectedNote.links.length})
                      </div>
                      <div style={{ display: "flex", gap: "6px", flexWrap: "wrap" }}>
                        {selectedBacklinks.map((b) => (
                          <button
                            key={b.rel_path}
                            type="button"
                            className="noir-chip"
                            onClick={() => setSelectedNote(b)}
                          >
                            ← {b.title}
                          </button>
                        ))}
                        {selectedNote.links.map((lnk) => {
                          const target = notes.find((n) => n.id.toLowerCase() === lnk.toLowerCase());
                          return (
                            <button
                              key={lnk}
                              type="button"
                              className="noir-chip"
                              disabled={!target}
                              onClick={() => target && setSelectedNote(target)}
                            >
                              → {lnk}
                            </button>
                          );
                        })}
                      </div>
                    </div>
                  </>
                ) : (
                  <p className="noir-card-desc">Select any node in the Knowledge Graph to preview its content and links.</p>
                )}
              </div>
            </div>
          ) : viewTab === "kg" ? (
            <div className="card-cockpit" style={{ padding: "16px", display: "flex", flexDirection: "column", gap: "12px" }}>
              <div style={{ display: "flex", gap: "8px", flexWrap: "wrap", alignItems: "center" }}>
                <input
                  type="text"
                  value={kgSeedQuery}
                  onChange={(e) => setKgSeedQuery(e.target.value)}
                  placeholder={selectedNote ? `Node/entity ID (default: ${selectedNote.id})` : "Entity or note ID..."}
                  className="onboarding-input"
                  style={{ flex: "1 1 240px" }}
                />
                <button
                  type="button"
                  className="dag-simulate-btn"
                  disabled={kgLoading}
                  onClick={() => void handleQueryKgSubgraph()}
                >
                  {kgLoading ? "Querying KG..." : "Inspect 2-Hop Subgraph"}
                </button>
              </div>
              {kgSubgraph ? (
                <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "12px" }}>
                  <div>
                    <div className="card-badge" style={{ marginBottom: "6px" }}>Nodes ({kgSubgraph.nodes.length})</div>
                    <div style={{ maxHeight: "340px", overflowY: "auto", display: "flex", flexDirection: "column", gap: "6px" }}>
                      {kgSubgraph.nodes.map((n, idx) => (
                        <div key={idx} className="caelus-list-row" style={{ fontSize: "var(--text-xs)", padding: "8px 10px" }}>
                          {String(n.title || n.id || "")} ({String(n.node_type || "node")})
                        </div>
                      ))}
                    </div>
                  </div>
                  <div>
                    <div className="card-badge" style={{ marginBottom: "6px" }}>Temporal edges ({kgSubgraph.edges.length})</div>
                    <div style={{ maxHeight: "340px", overflowY: "auto", display: "flex", flexDirection: "column", gap: "6px" }}>
                      {kgSubgraph.edges.map((ed, idx) => (
                        <div key={idx} className="caelus-list-row" style={{ fontSize: "var(--text-xs)", padding: "8px 10px" }}>
                          {String(ed.source || ed.source_id || "")} --[{String(ed.relation || "rel")}]--&gt; {String(ed.target || ed.target_id || "")}
                        </div>
                      ))}
                    </div>
                  </div>
                </div>
              ) : (
                <p className="noir-card-desc">Query any note or entity ID to inspect SQLite Knowledge Graph nodes, aliases, and temporal edges.</p>
              )}
            </div>
          ) : viewTab === "audit" ? (
            <div className="card-cockpit" style={{ padding: "16px", display: "flex", flexDirection: "column", gap: "12px" }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <span className="card-badge">Vault health auditor</span>
                <button type="button" className="provider-action-btn" disabled={auditLoading} onClick={() => void handleRunVaultAudit()}>
                  {auditLoading ? "Auditing..." : "Run Vault Audit"}
                </button>
              </div>
              {auditReport ? (
                <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))", gap: "12px" }}>
                  <div className="caelus-list-row" style={{ fontSize: "var(--text-xs)" }}>Total Notes: {auditReport.total_notes ?? 0}</div>
                  <div className="caelus-list-row" style={{ fontSize: "var(--text-xs)" }}>Broken Links: {(auditReport.broken_links || []).length}</div>
                  <div className="caelus-list-row" style={{ fontSize: "var(--text-xs)" }}>Orphan Notes: {(auditReport.orphan_notes || []).length}</div>
                  <div className="caelus-list-row" style={{ fontSize: "var(--text-xs)" }}>Duplicate Titles: {Object.keys(auditReport.duplicate_titles || {}).length}</div>
                  <div className="caelus-list-row" style={{ fontSize: "var(--text-xs)" }}>Stale Notes: {(auditReport.stale_notes || []).length}</div>
                </div>
              ) : (
                <p className="noir-card-desc">Click &quot;Run Vault Audit&quot; to detect broken wikilinks, orphan notes, duplicate titles, and stale notes.</p>
              )}
            </div>
          ) : (
            /* Browse Notes List + Preview */
            <div style={{ display: "grid", gridTemplateColumns: "minmax(240px, 0.85fr) minmax(0, 1.4fr)", gap: "14px", height: "calc(100vh - 235px)", minHeight: "420px" }}>
              <div style={{ background: "var(--bg-card)", border: "1px solid var(--border-subtle)", borderRadius: "14px", padding: "10px", overflowY: "auto", display: "flex", flexDirection: "column", gap: "4px" }}>
                {filteredNotes.map((n) => {
                  const active = selectedNote?.rel_path === n.rel_path;
                  return (
                    <button
                      key={n.rel_path}
                      type="button"
                      onClick={() => setSelectedNote(n)}
                      style={{
                        textAlign: "left",
                        padding: "9px 12px",
                        borderRadius: "8px",
                        border: "1px solid " + (active ? "var(--border-active)" : "transparent"),
                        background: active ? "var(--bg-card-hover)" : "transparent",
                        color: active ? "var(--text-primary)" : "var(--text-secondary)",
                        cursor: "pointer",
                      }}
                    >
                      <div style={{ fontSize: "var(--text-sm)", fontWeight: active ? 500 : 400 }}>{n.title}</div>
                      <div style={{ fontSize: "var(--text-xs)", color: "var(--text-muted)" }}>
                        {n.folder} · {n.links.length} links
                      </div>
                    </button>
                  );
                })}
                {filteredNotes.length === 0 && (
                  <p className="noir-card-desc" style={{ padding: "12px" }}>No matching notes found.</p>
                )}
              </div>

              <div style={{ background: "var(--bg-card)", border: "1px solid var(--border-subtle)", borderRadius: "14px", padding: "18px", overflowY: "auto" }}>
                {selectedNote ? (
                  <>
                    <div className="font-mono" style={{ fontSize: "var(--text-xs)", color: "var(--text-muted)" }}>{selectedNote.rel_path}</div>
                    <h3 style={{ margin: "4px 0 12px", fontFamily: "var(--font-display)", fontSize: "var(--text-heading)", fontWeight: 600 }}>{selectedNote.title}</h3>
                    <div style={{ fontSize: "var(--text-sm)", lineHeight: 1.65, color: "var(--text-secondary)" }}>
                      {noteLoading ? (
                        "Loading note..."
                      ) : stripYamlFrontmatter(noteContent).trim() ? (
                        <MarkdownText content={noteContent} />
                      ) : (
                        "(Empty note)"
                      )}
                    </div>
                  </>
                ) : (
                  <p className="noir-card-desc">Choose a note on the left to read it here.</p>
                )}
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
};
