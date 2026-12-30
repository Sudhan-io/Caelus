import React, { useState, useRef, useEffect, useMemo, useCallback } from "react";
import {
  IconArrowUp,
  IconChat,
  IconCheck,
  IconChevronsLeft,
  IconCloud,
  IconMonitor,
  IconObservatory,
  IconPanelLeft,
  IconPaperclip,
  IconPlus,
  IconProjects,
  IconResearch,
  IconShieldLock,
  IconSpark,
  IconStop,
  IconTasks,
  IconTerminal,
} from "../../ui/Icons";
import { GlassDropdown, type GlassAccent, type GlassDropdownOption } from "../../ui/GlassDropdown";
import { MarkdownText } from "../../common/MarkdownText";
import { searchFilesTimeSliced } from "../../../utils/fileIndex";
import { isClearCommand, parseSwarmInput, type SwarmTaskPayload } from "../../../utils/swarmCommand";
import type { SpecialistRoleId } from "./AgentsPage";
import {
  CharacterFamily,
  SaturaCharacter,
  LunaCharacter,
  OrbitaCharacter,
  ThenaCharacter,
} from "../../characters/CelestialCharacters";

export interface CitationEntry {
  id?: string;
  category?: string;
  trust_tier: string;
  source_url?: string | null;
}

export interface ToolTraceEntry {
  toolName: string;
  callId?: string;
  status: "completed" | "failed" | "running";
  summary: string;
  durationMs?: number | null;
  isCached?: boolean;
  trustTier?: string;
  sourceUrl?: string | null;
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  companion?: CharacterFamily;
  content: string;
  timestamp: string;
  isInterrupted?: boolean;
  failoverProvider?: string | null;
  traces?: ToolTraceEntry[];
  citations?: CitationEntry[];
  notices?: string[];
}

export interface ChatThread {
  id: string;
  title: string;
  companion: CharacterFamily;
  mode?: "chat" | "project";
  workspaceRoot?: string;
  createdAt: string;
  updatedAt: number;
  messages: ChatMessage[];
}

interface ScreenContextHint {
  image_width: number;
  image_height: number;
  ocr_line_count: number;
  approx_tokens: number;
  num_ctx: number;
  token_warning: boolean;
}

interface ConversationPageProps {
  messages: ChatMessage[];
  onSendMessage: (
    text: string,
    roleOverride?: SpecialistRoleId,
    imageDataUrl?: string,
    chatModeOverride?: "chat" | "project",
    displayText?: string,
  ) => Promise<void | boolean>;
  onRunDirectSwarm?: (
    tasks: SwarmTaskPayload[],
    maxConcurrency: number,
    displayPrompt: string,
  ) => Promise<void | boolean>;
  isGenerating: boolean;
  streamingText?: string;
  streamingStatus?: string;
  /** Model name while the daemon reports `model_loading`; null once the first token arrives. */
  loadingModel?: string | null;
  streamingTraces?: ToolTraceEntry[];
  streamingFailoverProvider?: string | null;
  onInterruptStream: () => void;
  userSid?: string;
  threads: ChatThread[];
  activeThreadId: string;
  onSelectThread: (threadId: string) => void;
  onNewThread: () => void;
  onNewProjectThread?: () => void;
  onChangeProjectFolder?: (threadId: string) => void;
  onDeleteThread: (threadId: string) => void;
  onClearThread?: () => Promise<void> | void;
  selectedFamily: CharacterFamily;
  onSelectFamily: (family: CharacterFamily) => void;
  activeRole?: SpecialistRoleId;
  onSelectRole?: (role: SpecialistRoleId) => void;
  workspaceFiles?: string[];
  pendingFileInsert?: string | null;
  onConsumePendingFileInsert?: () => void;
  daemonConnected?: boolean;
  gatewayPolicy?: string;
  onOpenModelsSettings?: () => void;
}

const COMPANION_OPTIONS: { id: CharacterFamily; label: string; tagline: string; accent: GlassAccent }[] = [
  { id: "satura", label: "Satura", tagline: "Calm & strategic", accent: "cyan" },
  { id: "thena", label: "Thena", tagline: "Warm & curious", accent: "gold" },
  { id: "luna", label: "Luna", tagline: "Reflective & deep", accent: "violet" },
  { id: "orbita", label: "Orbita", tagline: "Direct & pragmatic", accent: "silver" },
];

const ROLE_OPTIONS: { id: SpecialistRoleId; label: string; hint: string; accent: GlassAccent }[] = [
  { id: "companion", label: "Companion", hint: "Personal assistant", accent: "cyan" },
  { id: "scholar", label: "Scholar", hint: "Research & KG (no shell)", accent: "violet" },
  { id: "architect", label: "Architect", hint: "Code, terminal & tests", accent: "gold" },
  { id: "advisor", label: "Advisor", hint: "Planning & delegation", accent: "silver" },
];

const renderRoleIcon = (role: SpecialistRoleId, size = 16) => {
  switch (role) {
    case "scholar":
      return <IconResearch size={size} />;
    case "architect":
      return <IconTerminal size={size} />;
    case "advisor":
      return <IconTasks size={size} />;
    case "companion":
    default:
      return <IconSpark size={size} />;
  }
};

const renderCompanionArt = (family: CharacterFamily, size: number, isStreaming = false) => {
  const state = isStreaming ? "TEXT_STREAMING" : "IDLE";
  switch (family) {
    case "thena":
      return <ThenaCharacter size={size} state={state} isStreaming={isStreaming} />;
    case "luna":
      return <LunaCharacter size={size} state={state} isStreaming={isStreaming} />;
    case "orbita":
      return <OrbitaCharacter size={size} state={state} isStreaming={isStreaming} />;
    case "satura":
    default:
      return <SaturaCharacter size={size} state={state} isStreaming={isStreaming} />;
  }
};

const STARTER_PROMPTS = [
  "What can you help me with today?",
  "Help me brainstorm and organize an idea",
  "Summarize my recent notes and priorities",
];

const getCompanionLabel = (family: CharacterFamily) =>
  COMPANION_OPTIONS.find((c) => c.id === family)?.label ||
  (family || "satura").charAt(0).toUpperCase() + (family || "satura").slice(1);

const getPrivacyModeMeta = (policy: string) => {
  const norm = (policy || "").toLowerCase();
  if (norm === "local_only") {
    return { label: "Local only", icon: <IconShieldLock size={13} /> };
  }
  if (norm === "auto_fallback") {
    return { label: "Hybrid", icon: <IconObservatory size={13} /> };
  }
  if (norm === "cloud_only") {
    return { label: "Cloud only", icon: <IconCloud size={13} /> };
  }
  return {
    label: (policy || "Unknown").replace(/_/g, " "),
    icon: <IconShieldLock size={13} />,
  };
};

interface MessageRowProps {
  msg: ChatMessage;
  prevCompanion?: CharacterFamily;
  activeLabel: string;
  isCopied: boolean;
  onCopy: (id: string, text: string) => void;
}

const MessageRow: React.FC<MessageRowProps> = React.memo(
  ({ msg, prevCompanion, activeLabel, isCopied, onCopy }) => {
    const [expandedTraces, setExpandedTraces] = useState<Record<string, boolean>>({});
    const isUser = msg.role === "user";
    const switchedCompanion =
      !isUser && msg.companion && prevCompanion && prevCompanion !== msg.companion
        ? msg.companion
        : undefined;

    return (
      <React.Fragment>
        {switchedCompanion && (
          <div
            role="separator"
            aria-label={`Switched to ${getCompanionLabel(switchedCompanion)}`}
            style={{ display: "flex", alignItems: "center", gap: "10px", fontFamily: "var(--font-ui)", fontSize: "var(--text-xs)", color: "var(--text-muted)" }}
          >
            <span style={{ flex: 1, height: "1px", background: "var(--border-subtle)" }} />
            <span>Switched to {getCompanionLabel(switchedCompanion)}</span>
            <span style={{ flex: 1, height: "1px", background: "var(--border-subtle)" }} />
          </div>
        )}
        <div
          style={{
            display: "flex",
            flexDirection: "column",
            alignItems: isUser ? "flex-end" : "flex-start",
            gap: "6px",
          }}
        >
          <div
            style={{
              maxWidth: isUser ? "78%" : "100%",
              padding: isUser ? "11px 16px" : "2px 0",
              borderRadius: isUser ? "16px 16px 4px 16px" : "0",
              background: isUser ? "var(--bg-card-hover)" : "transparent",
              border: isUser ? "1px solid var(--border-subtle)" : "none",
              color: "var(--text-primary)",
              fontFamily: isUser ? "var(--font-ui)" : "var(--font-display)",
              fontSize: isUser ? "var(--text-sm)" : "var(--text-reply)",
              fontWeight: 400,
              lineHeight: isUser ? 1.55 : "var(--leading-reply)",
              whiteSpace: "pre-wrap",
            }}
          >
            {!isUser && (
              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "12px", marginBottom: "6px", fontFamily: "var(--font-ui)", fontSize: "var(--text-xs)", color: "var(--text-muted)" }}>
                <span style={{ fontWeight: 500, color: "var(--text-secondary)" }}>
                  {msg.companion ? getCompanionLabel(msg.companion) : activeLabel}
                </span>
                <button
                  type="button"
                  aria-label={isCopied ? "Copied" : "Copy message"}
                  onClick={() => onCopy(msg.id, msg.content)}
                  style={{
                    background: "transparent",
                    border: "none",
                    color: "var(--text-muted)",
                    cursor: "pointer",
                    fontFamily: "var(--font-ui)",
                    fontSize: "var(--text-xs)",
                    fontWeight: 500,
                    padding: 0,
                  }}
                >
                  {isCopied ? <IconCheck size={12} /> : "Copy"}
                </button>
              </div>
            )}
            {isUser ? (
              <div>{msg.content}</div>
            ) : (
              <MarkdownText content={msg.content} />
            )}
            {(() => {
              if (!msg.citations || msg.citations.length === 0) return null;
              if (msg.isInterrupted) return null;
              if (msg.traces && msg.traces.length > 0 && msg.traces.every((tr) => tr.status === "failed")) {
                return null;
              }
              const seen = new Set<string>();
              const visibleCitations = msg.citations.filter((cite) => {
                if (
                  !cite.source_url &&
                  (cite.category === "conversation_history" || cite.category === "chat_history")
                ) {
                  return false;
                }
                const key = `${cite.trust_tier || "local_verified"}|${cite.source_url || cite.category || ""}`;
                if (seen.has(key)) return false;
                seen.add(key);
                return true;
              });
              if (visibleCitations.length === 0) return null;
              return (
                <div style={{ marginTop: "8px", display: "flex", flexWrap: "wrap", gap: "6px" }}>
                  {visibleCitations.map((cite, cIdx) => {
                    const tier = cite.trust_tier || "local_verified";
                    const tierColor =
                      tier === "local_verified"
                        ? "#2dd4bf"
                        : tier === "web_cited"
                          ? "#60a5fa"
                          : "#f59e0b";
                    return (
                      <span
                        key={`${msg.id}_cite_${cIdx}`}
                        style={{
                          display: "inline-block",
                          maxWidth: "340px",
                          overflow: "hidden",
                          textOverflow: "ellipsis",
                          whiteSpace: "nowrap",
                          verticalAlign: "bottom",
                          fontFamily: "var(--font-ui)",
                          fontSize: "var(--text-xs)",
                          padding: "2px 8px",
                          borderRadius: "4px",
                          border: `1px solid ${tierColor}55`,
                          background: "rgba(15, 23, 42, 0.55)",
                          color: tierColor,
                        }}
                        title={cite.source_url || cite.category || tier}
                      >
                        {tier}
                        {cite.source_url ? ` · ${cite.source_url}` : cite.category ? ` · ${cite.category}` : ""}
                      </span>
                    );
                  })}
                </div>
              );
            })()}
            {msg.traces && msg.traces.length > 0 && (
              <div style={{ marginTop: "10px", display: "flex", flexDirection: "column", gap: "6px" }}>
                {msg.traces.map((tr, tIdx) => {
                  const traceKey = `${msg.id}_tr_${tIdx}`;
                  const isOpen = !!expandedTraces[traceKey];
                  const isFailed = tr.status === "failed";
                  return (
                    <div
                      key={traceKey}
                      style={{
                        border: `1px solid ${isFailed ? "rgba(244, 63, 94, 0.35)" : "rgba(45, 212, 191, 0.25)"}`,
                        borderRadius: "8px",
                        background: "rgba(3, 14, 20, 0.45)",
                        fontFamily: "var(--font-ui)",
                        fontSize: "var(--text-xs)",
                      }}
                    >
                      <button
                        type="button"
                        aria-expanded={isOpen}
                        onClick={() => setExpandedTraces((prev) => ({ ...prev, [traceKey]: !isOpen }))}
                        style={{
                          width: "100%",
                          display: "flex",
                          alignItems: "center",
                          justifyContent: "space-between",
                          gap: "8px",
                          padding: "6px 10px",
                          background: "transparent",
                          border: "none",
                          color: "inherit",
                          cursor: "pointer",
                          fontFamily: "var(--font-ui)",
                          fontSize: "var(--text-xs)",
                          fontWeight: 500,
                        }}
                      >
                        <span>
                          {isOpen ? "▾" : "▸"} {tr.toolName}
                        </span>
                        <span style={{ color: "var(--text-muted)" }}>
                          {tr.isCached ? "cached · " : ""}
                          {tr.durationMs != null ? `${Math.round(tr.durationMs)}ms · ` : ""}
                          <span style={{ color: isFailed ? "#fb7185" : "#2dd4bf" }}>{tr.status}</span>
                        </span>
                      </button>
                      {isOpen && tr.summary && (
                        <pre
                          className="font-mono"
                          style={{
                            margin: 0,
                            padding: "8px 10px",
                            borderTop: "1px solid rgba(255,255,255,0.06)",
                            fontFamily: "var(--font-mono)",
                            fontSize: "var(--text-code)",
                            whiteSpace: "pre-wrap",
                            wordBreak: "break-word",
                            maxHeight: "160px",
                            overflowY: "auto",
                            color: "var(--text-secondary)",
                          }}
                        >
                          {tr.summary}
                        </pre>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
            {msg.failoverProvider && (
              <div style={{ marginTop: "6px" }}>
                <span
                  style={{
                    fontFamily: "var(--font-ui)",
                    fontSize: "var(--text-xs)",
                    fontWeight: 500,
                    padding: "2px 8px",
                    borderRadius: "4px",
                    background: "rgba(245, 158, 11, 0.16)",
                    border: "1px solid rgba(245, 158, 11, 0.45)",
                    color: "#fbbf24",
                  }}
                >
                  Cloud ({msg.failoverProvider})
                </span>
              </div>
            )}
            {msg.notices && msg.notices.length > 0 && (
              <div style={{ marginTop: "6px", display: "flex", flexDirection: "column", gap: "4px" }}>
                {msg.notices.map((note) => (
                  <div
                    key={note}
                    role="note"
                    style={{
                      fontFamily: "var(--font-ui)",
                      fontSize: "var(--text-xs)",
                      lineHeight: 1.45,
                      padding: "6px 10px",
                      borderRadius: "4px",
                      background: "var(--status-amber-glow)",
                      borderLeft: "2px solid var(--status-amber)",
                      color: "var(--status-amber)",
                    }}
                  >
                    {note}
                  </div>
                ))}
              </div>
            )}
            {msg.isInterrupted && (
              <div style={{ fontFamily: "var(--font-ui)", fontSize: "var(--text-xs)", color: "var(--text-muted)", marginTop: "6px" }}>Stopped</div>
            )}
          </div>
        </div>
      </React.Fragment>
    );
  },
);
MessageRow.displayName = "MessageRow";

export const ConversationPage: React.FC<ConversationPageProps> = ({
  messages,
  onSendMessage,
  onRunDirectSwarm,
  isGenerating,
  streamingText = "",
  streamingStatus = "",
  loadingModel = null,
  streamingTraces = [],
  streamingFailoverProvider = null,
  onInterruptStream,
  threads,
  activeThreadId,
  onSelectThread,
  onNewThread,
  onNewProjectThread,
  onChangeProjectFolder,
  onDeleteThread,
  onClearThread,
  selectedFamily,
  onSelectFamily,
  activeRole = "companion",
  onSelectRole,
  workspaceFiles = [],
  pendingFileInsert = null,
  onConsumePendingFileInsert,
  daemonConnected = false,
  gatewayPolicy = "local_only",
  onOpenModelsSettings,
}) => {
  const [activeModelName, setActiveModelName] = useState<string>("");
  const [pttActive, setPttActive] = useState(false);
  const [voiceState, setVoiceState] = useState<"idle" | "listening" | "transcribing" | "thinking" | "speaking" | "error">("idle");
  const [voiceLevel, setVoiceLevel] = useState(0);
  const [voiceTranscript, setVoiceTranscript] = useState("");
  const [voiceError, setVoiceError] = useState("");
  const [screenBusy, setScreenBusy] = useState(false);
  const [screenError, setScreenError] = useState<string>("");
  const [screenContext, setScreenContext] = useState<{
    summary: string;
    window_title?: string;
    image_data_url?: string;
    context_hint?: ScreenContextHint;
  } | null>(null);

  useEffect(() => {
    if (typeof window === "undefined" || !("__TAURI_INTERNALS__" in window)) return;
    let cancelled = false;
    import("@tauri-apps/api/core")
      .then(async ({ invoke }) => {
        try {
          const mod = await invoke<string>("get_local_model");
          if (!cancelled && mod) setActiveModelName(mod);
        } catch {}
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [daemonConnected]);

  useEffect(() => {
    if (typeof window === "undefined" || !("__TAURI_INTERNALS__" in window)) return;
    let cancelled = false;
    let unlistenTranscript: (() => void) | undefined;
    let unlistenState: (() => void) | undefined;
    import("@tauri-apps/api/event").then(({ listen }) => {
      listen<{ transcript?: string; text?: string; session_id?: string; auto_sent?: boolean } | string>(
        "caelus://voice-transcript",
        (ev) => {
          if (cancelled) return;
          const p = ev.payload;
          const transcript =
            typeof p === "string" ? p.trim() : String(p?.transcript || p?.text || "").trim();
          const autoSent = typeof p === "object" && p !== null && Boolean(p.auto_sent);
          if (!transcript) return;
          setPttActive(false);
          setVoiceTranscript(transcript);
          if (!autoSent) {
            setInputText((prev) => (prev.trim() ? `${prev.trim()} ${transcript}` : transcript));
            scheduleFocus(20);
          }
        }
      ).then((fn) => {
        if (cancelled) fn();
        else unlistenTranscript = fn;
      });
      listen<{ state?: string; level?: number; transcript?: string; error?: string; stage?: string }>(
        "caelus://voice-state",
        (ev) => {
          if (cancelled) return;
          const p = ev.payload || {};
          const st = String(p.state || "idle").toLowerCase();
          if (st === "listening") {
            setVoiceState("listening");
            setVoiceError("");
            setVoiceLevel(
              typeof p.level === "number" && Number.isFinite(p.level)
                ? Math.max(0, Math.min(1, p.level))
                : 0,
            );
          } else if (st === "transcribing") {
            setVoiceState("transcribing");
            setPttActive(false);
          } else if (st === "thinking") {
            setVoiceState("thinking");
            if (p.transcript) setVoiceTranscript(p.transcript);
          } else if (st === "speaking") {
            setVoiceState("speaking");
          } else if (st === "error") {
            setVoiceState("error");
            setPttActive(false);
            const msg = p.error || "Voice pipeline error";
            setVoiceError(p.stage ? `[${p.stage}] ${msg}` : msg);
          } else {
            setVoiceState("idle");
            setVoiceLevel(0);
            setPttActive(false);
          }
        }
      ).then((fn) => {
        if (cancelled) fn();
        else unlistenState = fn;
      });
    });
    return () => {
      cancelled = true;
      unlistenTranscript?.();
      unlistenState?.();
    };
  }, []);

  const toggleVoicePtt = async () => {
    if (typeof window === "undefined" || !("__TAURI_INTERNALS__" in window)) return;
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      if (!pttActive) {
        setPttActive(true);
        setScreenError("");
        await invoke("voice_ptt_start", { sessionId: activeThreadId || "voice-ptt" });
      } else {
        setPttActive(false);
        await invoke("voice_ptt_stop");
      }
    } catch (err) {
      setPttActive(false);
      setScreenError(`Voice PTT error: ${String(err)}`);
    }
  };

  const getTimeGreeting = (): string => {
    const h = new Date().getHours();
    if (h < 12) return "Good morning";
    if (h < 18) return "Good afternoon";
    return "Good evening";
  };
  const [inputText, setInputText] = useState("");
  const [swarmMode, setSwarmMode] = useState(false);
  const [swarmNotice, setSwarmNotice] = useState("");
  const [historyOpen, setHistoryOpen] = useState<boolean>(() => {
    try {
      const saved = localStorage.getItem("caelus_history_panel_open");
      if (saved === "0" || saved === "false") return false;
      if (saved === "1" || saved === "true") return true;
    } catch {}
    return true;
  });
  const toggleHistoryPanel = useCallback(() => {
    setHistoryOpen((prev) => {
      const next = !prev;
      try {
        localStorage.setItem("caelus_history_panel_open", next ? "1" : "0");
      } catch {}
      return next;
    });
  }, []);

  useEffect(() => {
    const onHistoryShortcut = (ev: KeyboardEvent) => {
      if (ev.ctrlKey && ev.shiftKey && !ev.altKey && (ev.key === "h" || ev.key === "H")) {
        ev.preventDefault();
        toggleHistoryPanel();
      }
    };
    window.addEventListener("keydown", onHistoryShortcut);
    return () => window.removeEventListener("keydown", onHistoryShortcut);
  }, [toggleHistoryPanel]);
  const [loadingElapsed, setLoadingElapsed] = useState(0);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [mentionFiles, setMentionFiles] = useState<string[]>([]);
  const [mentionIndex, setMentionIndex] = useState(0);
  const [cursorPos, setCursorPos] = useState<number>(0);
  const endRef = useRef<HTMLDivElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const copyTimerRef = useRef<number | null>(null);
  const focusTimerRef = useRef<number | null>(null);

  const scheduleFocus = useCallback((delayMs: number) => {
    if (focusTimerRef.current !== null) {
      window.clearTimeout(focusTimerRef.current);
    }
    focusTimerRef.current = window.setTimeout(() => {
      focusTimerRef.current = null;
      textareaRef.current?.focus();
    }, delayMs);
  }, []);

  useEffect(() => {
    return () => {
      if (copyTimerRef.current !== null) {
        window.clearTimeout(copyTimerRef.current);
        copyTimerRef.current = null;
      }
      if (focusTimerRef.current !== null) {
        window.clearTimeout(focusTimerRef.current);
        focusTimerRef.current = null;
      }
    };
  }, []);

  const activeThreadObj = threads.find((t) => t.id === activeThreadId);
  const isProjectMode = activeThreadObj?.mode === "project";
  useEffect(() => {
    if (!isProjectMode && swarmMode) {
      setSwarmMode(false);
    }
    if (isProjectMode && swarmNotice.includes("only available in Project Chat")) {
      setSwarmNotice("");
    }
  }, [isProjectMode, swarmMode, swarmNotice]);
  const activeWorkspaceRoot = activeThreadObj?.workspaceRoot || "";
  const activeFolderName = activeWorkspaceRoot
    ? activeWorkspaceRoot.split(/[\\/]/).filter(Boolean).pop() || activeWorkspaceRoot
    : "";

  const textBeforeCursor = inputText.slice(0, Math.min(cursorPos, inputText.length));
  const mentionMatch = /(?:^|\s)@([^\s@]*)$/.exec(textBeforeCursor);
  const mentionQuery = mentionMatch ? mentionMatch[1] : null;

  useEffect(() => {
    if (pendingFileInsert) {
      setInputText((prev) => {
        const sep = prev.length > 0 && !prev.endsWith(" ") && !prev.endsWith("\n") ? " " : "";
        return `${prev}${sep}@${pendingFileInsert} `;
      });
      onConsumePendingFileInsert?.();
      scheduleFocus(20);
    }
  }, [pendingFileInsert, onConsumePendingFileInsert, scheduleFocus]);

  useEffect(() => {
    setMentionFiles([]);
    if (!isProjectMode || mentionQuery === null || workspaceFiles.length === 0) {
      return;
    }
    const ctrl = new AbortController();
    searchFilesTimeSliced(workspaceFiles, mentionQuery, 8, ctrl.signal).then((res) => {
      if (!ctrl.signal.aborted) {
        setMentionFiles(res.map((r) => r.path));
        setMentionIndex(0);
      }
    });
    return () => ctrl.abort();
  }, [isProjectMode, mentionQuery, workspaceFiles]);

  const applyMention = (filePath: string) => {
    if (!mentionMatch) return;
    const caret = Math.min(cursorPos, inputText.length);
    const replaceStart = caret - mentionMatch[1].length - 1;
    const next = `${inputText.slice(0, replaceStart)}@${filePath} ${inputText.slice(caret)}`;
    setInputText(next);
    setCursorPos(replaceStart + filePath.length + 2);
    setMentionFiles([]);
    scheduleFocus(0);
  };

  const isModelLoading = isGenerating && !streamingText && loadingModel !== null;
  useEffect(() => {
    setLoadingElapsed(0);
    if (!isModelLoading) return;
    const startedAt = Date.now();
    const timer = window.setInterval(() => setLoadingElapsed(Math.floor((Date.now() - startedAt) / 1000)), 1000);
    return () => window.clearInterval(timer);
  }, [isModelLoading]);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, isGenerating]);

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(160, Math.max(44, el.scrollHeight))}px`;
  }, [inputText]);

  const captureScreen = async () => {
    if (!(typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) || screenBusy) return;
    setScreenBusy(true);
    setScreenError("");
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const res = await invoke<{
        summary?: string;
        window_title?: string;
        image_data_url?: string;
        context_hint?: ScreenContextHint;
        error?: string;
      }>("capture_screen_context", { monitorIndex: 0 });
      if (res?.summary) {
        setScreenContext({
          summary: res.summary,
          window_title: res.window_title,
          image_data_url: res.image_data_url,
          context_hint: res.context_hint,
        });
      } else {
        setScreenError(res?.error || "Screen capture returned no context.");
      }
    } catch (err) {
      setScreenError(`Screen capture failed: ${String(err)}`);
    } finally {
      setScreenBusy(false);
    }
  };

  useEffect(() => {
    const onWinKey = (ev: KeyboardEvent) => {
      if (ev.ctrlKey && ev.altKey && ev.key.toLowerCase() === "s") {
        ev.preventDefault();
        void captureScreen();
      }
    };
    window.addEventListener("keydown", onWinKey);
    return () => window.removeEventListener("keydown", onWinKey);
  }, [screenBusy]);

  const handleSubmit = async (e?: React.FormEvent) => {
    if (e) e.preventDefault();
    if (!inputText.trim() || isGenerating) return;
    const text = inputText.trim();
    if (isClearCommand(text)) {
      setInputText("");
      setSwarmNotice("");
      setSwarmMode(false);
      setScreenContext(null);
      setScreenError("");
      await onClearThread?.();
      return;
    }
    const parsed = parseSwarmInput(text, isProjectMode && swarmMode);

    if (!isProjectMode && parsed.kind !== "normal") {
      setSwarmNotice("Swarm is only available in Project Chat. Open or switch to a project thread first.");
      return;
    }

    if (parsed.kind === "empty") {
      setSwarmNotice("Usage: /swarm <goal> or /swarm task 1 | task 2");
      return;
    }

    if (parsed.kind === "direct") {
      setSwarmNotice("");
      setInputText("");
      setSwarmMode(false);
      if (onRunDirectSwarm) {
        await onRunDirectSwarm(parsed.tasks, parsed.maxConcurrency, parsed.displayPrompt);
      } else {
        setSwarmNotice("Swarm execution is unavailable in this view.");
      }
      return;
    }

    setSwarmNotice("");
    const capturedScreen = screenContext;
    const isAgentSwarm = parsed.kind === "agent";
    const outgoingText = isAgentSwarm ? parsed.prompt : text;
    const displayText = isAgentSwarm ? parsed.displayPrompt : undefined;
    const payload = capturedScreen
      ? `${outgoingText}\n\n[Screen Context: ${capturedScreen.summary}]`
      : outgoingText;
    setInputText("");
    if (isAgentSwarm) {
      setSwarmMode(false);
    }
    try {
      const ok = await onSendMessage(
        payload,
        undefined,
        capturedScreen?.image_data_url,
        isAgentSwarm ? "project" : undefined,
        displayText,
      );
      if (ok !== false) {
        setScreenContext(null);
        setScreenError("");
      } else if (capturedScreen) {
        setScreenContext(capturedScreen);
        setScreenError("Send failed — preserved captured screen context so you can retry.");
      }
    } catch (err) {
      if (capturedScreen) {
        setScreenContext(capturedScreen);
        setScreenError(`Send failed (${String(err)}) — preserved captured screen context.`);
      }
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (mentionFiles.length > 0 && mentionQuery !== null) {
      if (e.key === "ArrowDown") {
        e.preventDefault();
        setMentionIndex((prev) => (prev + 1) % mentionFiles.length);
        return;
      }
      if (e.key === "ArrowUp") {
        e.preventDefault();
        setMentionIndex((prev) => (prev - 1 + mentionFiles.length) % mentionFiles.length);
        return;
      }
      if ((e.key === "Enter" && !e.shiftKey) || e.key === "Tab") {
        e.preventDefault();
        if (mentionFiles[mentionIndex]) {
          applyMention(mentionFiles[mentionIndex]);
        }
        return;
      }
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        setMentionFiles([]);
        return;
      }
    }
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      handleSubmit();
    } else if (e.key === "Escape" && isGenerating) {
      e.preventDefault();
      e.stopPropagation();
      onInterruptStream();
    }
  };

  const handleCopy = useCallback((id: string, text: string) => {
    navigator.clipboard?.writeText(text).catch(() => {});
    setCopiedId(id);
    if (copyTimerRef.current !== null) {
      window.clearTimeout(copyTimerRef.current);
    }
    copyTimerRef.current = window.setTimeout(() => {
      copyTimerRef.current = null;
      setCopiedId(null);
    }, 1500);
  }, []);

  const activeMeta = COMPANION_OPTIONS.find((c) => c.id === selectedFamily) || COMPANION_OPTIONS[0];
  const { prevCompanions, lastAssistantCompanion, hasUserMessages } = useMemo(() => {
    const prev: Array<CharacterFamily | undefined> = new Array(messages.length);
    let lastAssistant: CharacterFamily | undefined;
    let hasUser = false;
    for (let i = 0; i < messages.length; i += 1) {
      const m = messages[i];
      if (m.role === "user") {
        hasUser = true;
        prev[i] = undefined;
      } else {
        prev[i] = lastAssistant;
        if (m.companion) lastAssistant = m.companion;
      }
    }
    return {
      prevCompanions: prev,
      lastAssistantCompanion: lastAssistant,
      hasUserMessages: hasUser,
    };
  }, [messages]);

  const visibleMessages = useMemo(
    () =>
      hasUserMessages
        ? messages
        : messages.filter(
            (m) =>
              !(
                m.role === "assistant" &&
                m.id.startsWith("m_init_") &&
                m.content.includes("is online and ready")
              ),
          ),
    [hasUserMessages, messages],
  );

  const renderAvatar = (size: number, streaming = false) =>
    renderCompanionArt(selectedFamily, size, streaming);

  const roleDropdownOptions = useMemo<GlassDropdownOption<SpecialistRoleId>[]>(
    () =>
      ROLE_OPTIONS.map((r) => ({
        value: r.id,
        label: r.label,
        description: r.hint,
        accent: r.accent,
        renderMedia: () => (
          <span className="glass-dd-role-badge">{renderRoleIcon(r.id, 17)}</span>
        ),
      })),
    [],
  );

  const companionDropdownOptions = useMemo<GlassDropdownOption<CharacterFamily>[]>(
    () =>
      COMPANION_OPTIONS.map((c) => ({
        value: c.id,
        label: c.label,
        description: c.tagline,
        accent: c.accent,
        cosmicMedia: true,
        showOrbitRing: true,
        renderMedia: () => renderCompanionArt(c.id, 38, false),
      })),
    [],
  );

  const activeRoleMeta = ROLE_OPTIONS.find((r) => r.id === activeRole) || ROLE_OPTIONS[0];
  const privacyMeta = getPrivacyModeMeta(gatewayPolicy);

  return (
    <div
      className="page-container conversation-page"
      style={{ display: "flex", flexDirection: "row", flex: 1, minHeight: 0, overflow: "hidden", padding: 0 }}
    >
      {/* Left Chat History Sidebar (closable independently of main sidebar) */}
      <aside
        className={`history-panel-shell ${historyOpen ? "open" : "closed"}`}
        aria-hidden={!historyOpen}
        aria-label="Chat history"
      >
        <div className="history-panel-inner">
          <div className="history-panel-header">
            <span className="history-panel-title">
              History ({threads.length})
            </span>
            <button
              type="button"
              className="history-panel-toggle-btn"
              onClick={toggleHistoryPanel}
              aria-label="Close chat history"
              title="Close chat history"
              tabIndex={historyOpen ? 0 : -1}
            >
              <IconChevronsLeft size={14} />
            </button>
          </div>

          <div className="history-action-block" data-accent={activeMeta.accent}>
            <button
              type="button"
              className="history-action-primary"
              onClick={onNewThread}
              tabIndex={historyOpen ? 0 : -1}
            >
              <IconPlus size={14} />
              <span>New chat</span>
            </button>
            {onNewProjectThread && (
              <button
                type="button"
                className="history-action-secondary"
                onClick={onNewProjectThread}
                title="Start a Project Chat bound to a folder on your PC"
                tabIndex={historyOpen ? 0 : -1}
              >
                <IconProjects size={14} />
                <span>Open project</span>
              </button>
            )}
          </div>

          <div style={{ flex: 1, overflowY: "auto", display: "flex", flexDirection: "column", gap: "4px" }}>
            {threads.map((t) => {
              const isActive = t.id === activeThreadId;
              return (
                <div
                  key={t.id}
                  onClick={() => onSelectThread(t.id)}
                  style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    gap: "6px",
                    padding: "9px 10px",
                    borderRadius: "9px",
                    cursor: "pointer",
                    background: isActive ? "rgba(255, 255, 255, 0.08)" : "transparent",
                    border: isActive ? "1px solid rgba(255, 255, 255, 0.14)" : "1px solid transparent",
                  }}
                >
                  <div style={{ minWidth: 0, flex: 1 }}>
                    <div
                      style={{
                        fontFamily: "var(--font-ui)",
                        fontSize: "var(--text-sm)",
                        fontWeight: isActive ? 500 : 400,
                        color: "var(--text-primary)",
                        whiteSpace: "nowrap",
                        overflow: "hidden",
                        textOverflow: "ellipsis",
                      }}
                    >
                      {t.title}
                    </div>
                    <div style={{ fontFamily: "var(--font-ui)", fontSize: "var(--text-xs)", marginTop: "2px", color: t.mode === "project" ? "#67e8f9" : "var(--text-muted)" }}>
                      {(() => {
                        const comp = t.companion || "satura";
                        const compLabel = comp.charAt(0).toUpperCase() + comp.slice(1);
                        if (t.mode === "project") {
                          const folderLabel = t.workspaceRoot
                            ? t.workspaceRoot.split(/[\\/]/).filter(Boolean).pop() || t.workspaceRoot
                            : "";
                          return folderLabel ? `Project · ${folderLabel} · ${compLabel}` : `Project · ${compLabel}`;
                        }
                        return `${compLabel} · ${t.createdAt}`;
                      })()}
                    </div>
                  </div>
                  {threads.length > 1 && (
                    <button
                      title="Delete chat"
                      aria-label={`Delete chat ${t.title}`}
                      tabIndex={historyOpen ? 0 : -1}
                      onClick={(e) => {
                        e.stopPropagation();
                        onDeleteThread(t.id);
                      }}
                      style={{
                        background: "transparent",
                        border: "none",
                        color: "var(--text-muted)",
                        cursor: "pointer",
                        fontSize: "var(--text-sm)",
                        padding: "2px 5px",
                      }}
                    >
                      ×
                    </button>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      </aside>

      {/* Main Chat Area */}
      <div style={{ flex: 1, display: "flex", flexDirection: "column", height: "100%", minWidth: 0, overflow: "hidden" }}>
        {/* Companion Top Bar */}
        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            flexWrap: "wrap",
            gap: "10px",
            padding: "10px 20px",
            borderBottom: "1px solid var(--border-subtle)",
            background: "var(--bg-canvas)",
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: "10px", minWidth: 0 }}>
            {!historyOpen && (
              <button
                type="button"
                className="history-panel-toggle-btn glass-icon-pill"
                onClick={toggleHistoryPanel}
                aria-label="Open chat history"
                title="Open chat history"
              >
                <IconPanelLeft size={14} />
              </button>
            )}
            {renderAvatar(34, isGenerating)}
            <div style={{ minWidth: 0 }}>
              <div style={{ fontFamily: "var(--font-display)", fontSize: "var(--text-heading)", fontWeight: 600, lineHeight: 1.2, color: "var(--text-primary)" }}>{activeMeta.label}</div>
              <div style={{ fontFamily: "var(--font-ui)", fontSize: "var(--text-xs)", color: "var(--text-muted)" }}>{activeMeta.tagline}</div>
            </div>
          </div>

          <div style={{ display: "flex", gap: "8px", flexWrap: "wrap", alignItems: "center", minWidth: 0, maxWidth: "100%" }}>
            {onOpenModelsSettings && (
              <button
                type="button"
                className="caelus-status-chip caelus-status-chip-interactive caelus-grad-privacy"
                onClick={onOpenModelsSettings}
                title={
                  activeModelName
                    ? `Privacy mode: ${privacyMeta.label} · Model: ${activeModelName} — click to configure`
                    : `Privacy mode: ${privacyMeta.label} — click to configure`
                }
              >
                <span className="caelus-status-chip-icon" aria-hidden="true">
                  {privacyMeta.icon}
                </span>
                <span>{privacyMeta.label}</span>
              </button>
            )}
            {onSelectRole && (
              <GlassDropdown
                id="role-dropdown"
                ariaLabel="Specialist role"
                title="Specialist Role (controls tool permissions & model routing)"
                value={activeRole}
                options={roleDropdownOptions}
                onChange={onSelectRole}
                triggerLabel={activeRoleMeta.label}
                triggerLeading={
                  <span className="glass-dd-trigger-icon">{renderRoleIcon(activeRole, 13)}</span>
                }
              />
            )}

            <GlassDropdown
              id="companion-dropdown"
              ariaLabel="Companion"
              title="Active Companion"
              value={selectedFamily}
              options={companionDropdownOptions}
              onChange={onSelectFamily}
              triggerLabel={activeMeta.label}
              triggerLeading={<span className="glass-dd-trigger-orb" />}
            />
          </div>
        </div>

        {/* Active Mode / Project Folder Bar */}
        <div
          style={{
            padding: "7px 22px",
            borderBottom: "1px solid var(--border-subtle)",
            background: "rgba(255, 255, 255, 0.02)",
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: "10px",
            fontFamily: "var(--font-ui)",
            fontSize: "var(--text-xs)",
          }}
        >
          {isProjectMode ? (
            <>
              <div style={{ display: "flex", alignItems: "center", gap: "8px", minWidth: 0, flex: 1 }}>
                <span className="caelus-status-chip caelus-status-chip-project">
                  <span className="caelus-status-chip-icon" aria-hidden="true">
                    <IconProjects size={12} />
                  </span>
                  <span>Project</span>
                </span>
                <span
                  className="font-mono"
                  title={activeWorkspaceRoot}
                  style={{
                    fontSize: "var(--text-code)",
                    overflow: "hidden",
                    textOverflow: "ellipsis",
                    whiteSpace: "nowrap",
                    color: "var(--text-secondary)",
                    minWidth: 0,
                  }}
                >
                  {activeWorkspaceRoot}
                </span>
              </div>
              {onChangeProjectFolder && (
                <button
                  type="button"
                  className="caelus-status-chip caelus-status-chip-interactive"
                  onClick={() => onChangeProjectFolder(activeThreadId)}
                  style={{ flexShrink: 0 }}
                >
                  <span className="caelus-status-chip-icon" aria-hidden="true">
                    <IconProjects size={12} />
                  </span>
                  <span>Change folder</span>
                </button>
              )}
            </>
          ) : (
            <>
              <div style={{ display: "flex", alignItems: "center", gap: "8px", minWidth: 0, flex: 1 }}>
                <span
                  className="caelus-tooltip-wrap"
                  tabIndex={0}
                  aria-describedby="general-chat-tools-tip"
                >
                  <span className="caelus-status-chip">
                    <span className="caelus-status-chip-icon" aria-hidden="true">
                      <IconChat size={12} />
                    </span>
                    <span>General chat</span>
                  </span>
                  <span
                    id="general-chat-tools-tip"
                    role="tooltip"
                    className="caelus-tooltip-bubble"
                  >
                    Conversation &amp; web search only — project files, terminal, vault writes, browser &amp; UI tools are disabled.
                  </span>
                </span>
                <span className="caelus-mode-note">Limited tools</span>
              </div>
              {onNewProjectThread && (
                <button
                  type="button"
                  className="caelus-status-chip caelus-status-chip-interactive"
                  onClick={onNewProjectThread}
                  style={{ flexShrink: 0 }}
                >
                  <span className="caelus-status-chip-icon" aria-hidden="true">
                    <IconProjects size={12} />
                  </span>
                  <span>Open project folder</span>
                </button>
              )}
            </>
          )}
        </div>

        {/* Messages Stream */}
        <div style={{ flex: 1, overflowY: "auto", padding: "16px 24px", display: "flex", flexDirection: "column" }}>
          <div
            style={{
              width: "100%",
              maxWidth: "720px",
              margin: !hasUserMessages && visibleMessages.length === 0 && !isGenerating ? "auto" : "0 auto",
              display: "flex",
              flexDirection: "column",
              gap: "24px",
            }}
          >
            {!hasUserMessages && (
              <div style={{ textAlign: "center", padding: "12px 12px", display: "flex", flexDirection: "column", alignItems: "center", gap: "12px" }}>
                {renderAvatar(96, pttActive)}
                <div style={{ fontFamily: "var(--font-display)", fontSize: "var(--text-greeting)", fontWeight: 600, lineHeight: 1.15, letterSpacing: "-0.02em", color: "var(--text-primary)" }}>
                  {getTimeGreeting()}, <em>welcome back</em>
                </div>
                <p style={{ fontFamily: "var(--font-ui)", fontSize: "var(--text-sm)", color: "var(--text-secondary)", maxWidth: "460px", margin: 0, lineHeight: 1.5 }}>
                  {activeMeta.label} is ready.
                </p>
                <div style={{ display: "flex", gap: "8px", flexWrap: "wrap", justifyContent: "center", marginTop: "4px" }}>
                  {STARTER_PROMPTS.map((sp, i) => (
                    <button
                      key={i}
                      onClick={() => onSendMessage(sp)}
                      className="caelus-chip"
                      style={{ padding: "7px 14px", fontFamily: "var(--font-ui)", fontSize: "var(--text-sm)", fontWeight: 500 }}
                    >
                      {sp}
                    </button>
                  ))}
                </div>
              </div>
            )}

            {visibleMessages.map((msg) => {
              const msgIdx = messages.indexOf(msg);
              return (
                <MessageRow
                  key={msg.id}
                  msg={msg}
                  prevCompanion={msgIdx >= 0 ? prevCompanions[msgIdx] : undefined}
                  activeLabel={activeMeta.label}
                  isCopied={copiedId === msg.id}
                  onCopy={handleCopy}
                />
              );
            })}

            {isGenerating && (
              <div
                style={{
                  display: "flex",
                  gap: "12px",
                  alignSelf: "flex-start",
                  maxWidth: "100%",
                }}
              >
                <div style={{ marginTop: "4px", flexShrink: 0 }}>{renderAvatar(28, true)}</div>
                <div
                  style={{
                    padding: "12px 16px",
                    borderRadius: "16px 16px 16px 4px",
                    background: "rgba(255, 255, 255, 0.04)",
                    border: "1px solid rgba(34, 211, 238, 0.22)",
                    fontFamily: "var(--font-display)",
                    fontSize: "var(--text-reply)",
                    fontWeight: 400,
                    lineHeight: "var(--leading-reply)",
                    color: "var(--text-primary)",
                    whiteSpace: "pre-wrap",
                    wordBreak: "break-word",
                  }}
                >
                  {streamingFailoverProvider && (
                    <div style={{ marginBottom: "6px" }}>
                      <span
                        style={{
                          fontFamily: "var(--font-ui)",
                          fontSize: "var(--text-xs)",
                          fontWeight: 500,
                          padding: "2px 8px",
                          borderRadius: "4px",
                          background: "rgba(245, 158, 11, 0.16)",
                          border: "1px solid rgba(245, 158, 11, 0.45)",
                          color: "#fbbf24",
                        }}
                      >
                        Cloud ({streamingFailoverProvider})
                      </span>
                    </div>
                  )}
                  {streamingText ? (
                    <MarkdownText content={streamingText} />
                  ) : (
                    <span style={{ fontFamily: "var(--font-ui)", color: "var(--text-secondary)", fontSize: "var(--text-sm)" }} role="status">
                      {streamingStatus || `${activeMeta.label} is thinking...`}
                      {isModelLoading && (
                        <>
                          {loadingModel && <span> · {loadingModel}</span>}
                          <span aria-hidden="true" style={{ color: "var(--text-muted)" }}> · {loadingElapsed}s</span>
                        </>
                      )}
                    </span>
                  )}
                  {streamingTraces.length > 0 && (
                    <div style={{ marginTop: "8px", fontFamily: "var(--font-ui)", fontSize: "var(--text-xs)", color: "var(--text-muted)" }}>
                      {streamingTraces.map((tr, i) => (
                        <div key={`st_tr_${i}`}>
                          • {tr.toolName}: {tr.status}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            )}

            <div ref={endRef} />
          </div>
        </div>

        {/* Modern Floating Composer */}
        <div style={{ padding: "12px 24px 18px", position: "relative" }}>
          {(screenContext || screenError) && (
            <div
              style={{
                maxWidth: "720px",
                margin: "0 auto 8px",
                display: "flex",
                alignItems: "center",
                gap: "10px",
                flexWrap: "wrap",
              }}
            >
              {screenContext && (
                <div
                  style={{
                    display: "inline-flex",
                    alignItems: "center",
                    gap: "8px",
                    padding: "4px 10px 4px 6px",
                    borderRadius: "10px",
                    background: "rgba(34, 211, 238, 0.1)",
                    border: "1px solid rgba(34, 211, 238, 0.35)",
                    fontFamily: "var(--font-ui)",
                    fontSize: "var(--text-xs)",
                    color: "#a5f3fc",
                  }}
                  title={screenContext.summary}
                >
                  {screenContext.context_hint && screenContext.context_hint.num_ctx <= 4096 && (
                    <span
                      title={`Local context window is ${screenContext.context_hint.num_ctx} tokens; this capture is ~${screenContext.context_hint.approx_tokens} tokens (${screenContext.context_hint.image_width}×${screenContext.context_hint.image_height}, ${screenContext.context_hint.ocr_line_count} OCR lines). If replies fail, raise num_ctx in Settings → Models or start a fresh chat.`}
                      style={{
                        fontSize: "var(--text-xs)",
                        lineHeight: 1,
                        color: "var(--status-amber)",
                        opacity: screenContext.context_hint.token_warning ? 1 : 0.75,
                      }}
                    >
                      ⚠
                    </span>
                  )}
                  {screenContext.image_data_url && (
                    <img
                      src={screenContext.image_data_url}
                      alt="Captured screen preview"
                      style={{
                        height: "32px",
                        width: "auto",
                        maxWidth: "60px",
                        objectFit: "cover",
                        borderRadius: "5px",
                        border: "1px solid rgba(34, 211, 238, 0.35)",
                      }}
                    />
                  )}
                  <span style={{ maxWidth: "280px", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                    {screenContext.window_title || "Screen captured"}
                  </span>
                  <button
                    type="button"
                    onClick={() => setScreenContext(null)}
                    title="Clear captured screen context"
                    aria-label="Clear captured screen context"
                    style={{
                      background: "transparent",
                      border: "none",
                      color: "inherit",
                      cursor: "pointer",
                      padding: "0 2px",
                      fontSize: "var(--text-sm)",
                      lineHeight: 1,
                    }}
                  >
                    ×
                  </button>
                </div>
              )}
              {screenError && (
                <div
                  style={{
                    display: "inline-flex",
                    alignItems: "center",
                    gap: "8px",
                    padding: "4px 10px",
                    borderRadius: "10px",
                    background: "rgba(244, 63, 94, 0.12)",
                    border: "1px solid rgba(244, 63, 94, 0.35)",
                    fontFamily: "var(--font-ui)",
                    fontSize: "var(--text-xs)",
                    color: "#fda4af",
                  }}
                >
                  <span>{screenError}</span>
                  <button
                    type="button"
                    onClick={() => setScreenError("")}
                    aria-label="Dismiss error"
                    style={{
                      background: "transparent",
                      border: "none",
                      color: "inherit",
                      cursor: "pointer",
                      padding: "0 2px",
                      fontSize: "var(--text-sm)",
                      lineHeight: 1,
                    }}
                  >
                    ×
                  </button>
                </div>
              )}
            </div>
          )}
          {swarmNotice && (
            <div
              role="status"
              style={{
                maxWidth: "740px",
                margin: "0 auto 8px",
                display: "flex",
                alignItems: "center",
                gap: "8px",
                padding: "6px 10px",
                borderRadius: "10px",
                background: "rgba(34, 211, 238, 0.1)",
                border: "1px solid rgba(34, 211, 238, 0.35)",
                fontSize: "12px",
                color: "#a5f3fc",
              }}
            >
              <span style={{ flex: 1 }}>{swarmNotice}</span>
              <button
                type="button"
                onClick={() => setSwarmNotice("")}
                aria-label="Dismiss swarm notice"
                style={{
                  background: "transparent",
                  border: "none",
                  color: "inherit",
                  cursor: "pointer",
                  padding: "0 2px",
                  fontSize: "13px",
                  lineHeight: 1,
                }}
              >
                ×
              </button>
            </div>
          )}
          {!isGenerating && lastAssistantCompanion && lastAssistantCompanion !== selectedFamily && (
            <div
              role="status"
              style={{ maxWidth: "720px", margin: "0 auto 6px", padding: "0 4px", fontFamily: "var(--font-ui)", fontSize: "var(--text-xs)", color: "var(--text-muted)" }}
            >
              {activeMeta.label} will answer next
            </div>
          )}
          {mentionFiles.length > 0 && mentionQuery !== null && (
            <div
              style={{
                maxWidth: "720px",
                margin: "0 auto 6px",
                background: "rgba(9, 18, 28, 0.96)",
                border: "1px solid rgba(34, 211, 238, 0.3)",
                borderRadius: "10px",
                padding: "4px",
                display: "flex",
                flexDirection: "column",
                gap: "2px",
              }}
            >
              {mentionFiles.map((fp, idx) => (
                <button
                  key={fp}
                  type="button"
                  onClick={() => applyMention(fp)}
                  className="font-mono"
                  style={{
                    textAlign: "left",
                    padding: "6px 10px",
                    borderRadius: "6px",
                    border: "none",
                    cursor: "pointer",
                    fontFamily: "var(--font-mono)",
                    fontSize: "var(--text-code)",
                    color: idx === mentionIndex ? "#22d3ee" : "inherit",
                    background: idx === mentionIndex ? "rgba(34, 211, 238, 0.14)" : "transparent",
                  }}
                >
                  @{fp}
                </button>
              ))}
            </div>
          )}
          {(() => {
            const hasText = inputText.trim().length > 0;
            const effectiveVoiceMode: "idle" | "listening" | "ripple" | "error" =
              voiceState === "error"
                ? "error"
                : pttActive || voiceState === "listening"
                  ? "listening"
                  : voiceState === "thinking" ||
                      voiceState === "speaking" ||
                      voiceState === "transcribing"
                    ? "ripple"
                    : "idle";
            const voiceLabel =
              pttActive || voiceState === "listening"
                ? "Stop voice input"
                : voiceState === "transcribing"
                  ? "Transcribing speech"
                  : voiceState === "thinking"
                    ? "Voice thinking"
                    : voiceState === "speaking"
                      ? "Voice speaking"
                      : voiceState === "error"
                        ? `Voice error: ${voiceError || "check microphone"}`
                        : "Start voice input";
            const screenLabel = screenBusy
              ? "Capturing screen..."
              : screenContext
                ? "Share screen (attached)"
                : "Share screen";

            return (
              <div className="composer-glass-bar" data-accent={activeMeta.accent}>
                <textarea
                  ref={textareaRef}
                  className="composer-textarea"
                  aria-label={`Message ${activeMeta.label}`}
                  placeholder={
                    isProjectMode && swarmMode
                      ? "Swarm mode: describe a multi-part goal, or separate tasks with | for parallel workers..."
                      : isProjectMode && activeFolderName
                        ? `Ask or edit files in ${activeFolderName}...`
                        : `Message ${activeMeta.label}...`
                  }
                  rows={1}
                  value={inputText}
                  onChange={(e) => {
                    setInputText(e.target.value);
                    setCursorPos(e.target.selectionStart ?? e.target.value.length);
                  }}
                  onClick={(e) => setCursorPos((e.target as HTMLTextAreaElement).selectionStart ?? inputText.length)}
                  onKeyUp={(e) => setCursorPos((e.target as HTMLTextAreaElement).selectionStart ?? inputText.length)}
                  onKeyDown={handleKeyDown}
                />

                <div className="composer-toolbar">
                  <div className="composer-toolbar-left">
                    {isProjectMode && (
                      <button
                        type="button"
                        className="composer-icon-btn composer-ring-btn composer-file-btn"
                        title="Attach project file (@)"
                        aria-label="Attach project file (@)"
                        onClick={() => {
                          const next = inputText.endsWith(" ") || !inputText ? `${inputText}@` : `${inputText} @`;
                          setInputText(next);
                          setCursorPos(next.length);
                          scheduleFocus(20);
                        }}
                      >
                        <IconPaperclip size={18} />
                      </button>
                    )}

                    <button
                      type="button"
                      className={`composer-icon-btn composer-ring-btn composer-screen-btn ${screenContext ? "is-active" : ""} ${screenBusy ? "is-busy" : ""}`}
                      aria-label={screenLabel}
                      aria-pressed={Boolean(screenContext)}
                      title={screenLabel}
                      disabled={screenBusy}
                      onClick={() => void captureScreen()}
                    >
                      <IconMonitor size={19} />
                      {screenContext && <span className="composer-active-dot" aria-hidden="true" />}
                    </button>

                    {isProjectMode && (
                      <button
                        type="button"
                        className={`caelus-status-chip caelus-status-chip-interactive ${swarmMode ? "caelus-status-chip-project" : ""}`}
                        aria-pressed={swarmMode}
                        title="Toggle parallel swarm mode (or type /swarm)"
                        aria-label="Toggle swarm mode"
                        onClick={() => {
                          setSwarmMode((prev) => !prev);
                          setSwarmNotice("");
                        }}
                      >
                        Swarm
                      </button>
                    )}
                  </div>

                  <div className="composer-toolbar-right">
                    {(voiceState !== "idle" || voiceError) && (
                      <div
                        className={`composer-voice-status ${voiceError ? "is-error" : ""}`}
                        role="status"
                        aria-live="polite"
                        title={voiceError || voiceTranscript || voiceState}
                      >
                        <span className="composer-voice-status-label">
                          {voiceState === "idle" && voiceError
                            ? "Error"
                            : voiceState.charAt(0).toUpperCase() + voiceState.slice(1)}
                        </span>
                        {voiceError ? (
                          <span className="composer-voice-status-detail">{voiceError}</span>
                        ) : voiceTranscript && (voiceState === "thinking" || voiceState === "speaking") ? (
                          <span className="composer-voice-status-detail">&ldquo;{voiceTranscript}&rdquo;</span>
                        ) : null}
                      </div>
                    )}

                    <button
                      type="button"
                      className={`composer-icon-btn composer-ring-btn composer-waveform-btn is-${effectiveVoiceMode}`}
                      style={{ "--voice-level": String(voiceLevel) } as React.CSSProperties}
                      aria-label={voiceLabel}
                      aria-pressed={pttActive}
                      title={voiceLabel}
                      onClick={() => void toggleVoicePtt()}
                    >
                      <span className="composer-waveform" aria-hidden="true">
                        <span className="composer-waveform-bar bar-1" />
                        <span className="composer-waveform-bar bar-2" />
                        <span className="composer-waveform-bar bar-3" />
                        <span className="composer-waveform-bar bar-4" />
                      </span>
                    </button>

                    {isGenerating ? (
                      <button
                        type="button"
                        className="composer-icon-btn composer-stop-btn"
                        aria-label="Stop response"
                        title="Stop response"
                        onClick={onInterruptStream}
                      >
                        <IconStop size={14} />
                      </button>
                    ) : hasText ? (
                      <button
                        type="button"
                        className="composer-icon-btn composer-send-btn"
                        aria-label="Send message"
                        title="Send message"
                        onClick={() => handleSubmit()}
                      >
                        <IconArrowUp size={18} />
                      </button>
                    ) : null}
                  </div>
                </div>
              </div>
            );
          })()}
        </div>
      </div>
    </div>
  );
};
