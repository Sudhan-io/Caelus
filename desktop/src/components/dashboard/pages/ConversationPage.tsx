import React, { useState, useRef, useEffect } from "react";
import { IconCheck } from "../../ui/Icons";
import { MarkdownText } from "../../common/MarkdownText";
import { searchFilesTimeSliced } from "../../../utils/fileIndex";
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
  onOpenKnowledge?: () => void;
  onOpenTasks?: () => void;
}

const COMPANION_OPTIONS: { id: CharacterFamily; label: string; tagline: string }[] = [
  { id: "satura", label: "Satura", tagline: "Calm & strategic" },
  { id: "thena", label: "Thena", tagline: "Warm & curious" },
  { id: "luna", label: "Luna", tagline: "Reflective & deep" },
  { id: "orbita", label: "Orbita", tagline: "Direct & pragmatic" },
];

const ROLE_OPTIONS: { id: SpecialistRoleId; label: string; hint: string }[] = [
  { id: "companion", label: "Companion", hint: "Personal assistant" },
  { id: "scholar", label: "Scholar", hint: "Research & KG (no shell)" },
  { id: "architect", label: "Architect", hint: "Code, terminal & tests" },
  { id: "advisor", label: "Advisor", hint: "Planning & delegation" },
];

const STARTER_PROMPTS = [
  "What can you help me with today?",
  "Help me brainstorm and organize an idea",
  "Summarize my recent notes and priorities",
];

export const ConversationPage: React.FC<ConversationPageProps> = ({
  messages,
  onSendMessage,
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
  onOpenKnowledge,
  onOpenTasks,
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
    if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
      import("@tauri-apps/api/core").then(async ({ invoke }) => {
        try {
          const mod = await invoke<string>("get_local_model");
          if (mod) setActiveModelName(mod);
        } catch {}
      });
    }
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
            setTimeout(() => textareaRef.current?.focus(), 20);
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
            if (typeof p.level === "number") setVoiceLevel(Math.max(0, Math.min(1, p.level)));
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
  const [loadingElapsed, setLoadingElapsed] = useState(0);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [expandedTraces, setExpandedTraces] = useState<Record<string, boolean>>({});
  const [mentionFiles, setMentionFiles] = useState<string[]>([]);
  const [mentionIndex, setMentionIndex] = useState(0);
  const [cursorPos, setCursorPos] = useState<number>(0);
  const endRef = useRef<HTMLDivElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  const activeThreadObj = threads.find((t) => t.id === activeThreadId);
  const isProjectMode = activeThreadObj?.mode === "project";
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
      setTimeout(() => textareaRef.current?.focus(), 20);
    }
  }, [pendingFileInsert, onConsumePendingFileInsert]);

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
    setTimeout(() => textareaRef.current?.focus(), 0);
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
    const capturedScreen = screenContext;
    const payload = capturedScreen
      ? `${text}\n\n[Screen Context: ${capturedScreen.summary}]`
      : text;
    setInputText("");
    try {
      const ok = await onSendMessage(payload, undefined, capturedScreen?.image_data_url);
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

  const handleCopy = (id: string, text: string) => {
    navigator.clipboard?.writeText(text).catch(() => {});
    setCopiedId(id);
    setTimeout(() => setCopiedId(null), 1500);
  };

  const activeMeta = COMPANION_OPTIONS.find((c) => c.id === selectedFamily) || COMPANION_OPTIONS[0];
  const companionLabel = (family: CharacterFamily) =>
    COMPANION_OPTIONS.find((c) => c.id === family)?.label || family.charAt(0).toUpperCase() + family.slice(1);
  const lastAssistantCompanion = [...messages].reverse().find((m) => m.role === "assistant" && m.companion)?.companion;
  const hasUserMessages = messages.some((m) => m.role === "user");

  const renderAvatar = (size: number, streaming = false) => {
    const state = streaming ? "TEXT_STREAMING" : "IDLE";
    switch (selectedFamily) {
      case "thena":
        return <ThenaCharacter size={size} state={state} isStreaming={streaming} />;
      case "luna":
        return <LunaCharacter size={size} state={state} isStreaming={streaming} />;
      case "orbita":
        return <OrbitaCharacter size={size} state={state} isStreaming={streaming} />;
      case "satura":
      default:
        return <SaturaCharacter size={size} state={state} isStreaming={streaming} />;
    }
  };

  return (
    <div
      className="page-container conversation-page"
      style={{ display: "flex", flexDirection: "row", height: "100%", overflow: "hidden", padding: 0 }}
    >
      {/* Left Chat History Sidebar */}
      <aside
        style={{
          width: "220px",
          minWidth: "200px",
          borderRight: "1px solid var(--border-subtle)",
          background: "var(--bg-sidebar)",
          display: "flex",
          flexDirection: "column",
          padding: "14px 12px",
          gap: "12px",
        }}
      >
        <div style={{ display: "flex", gap: "6px" }}>
          <button
            onClick={onNewThread}
            style={{
              flex: 1,
              padding: "9px 10px",
              borderRadius: "999px",
              border: "none",
              background: "var(--text-primary)",
              color: "var(--bg-deep)",
              fontSize: "12.5px",
              fontWeight: 600,
              cursor: "pointer",
            }}
          >
            + New Chat
          </button>
          {onNewProjectThread && (
            <button
              type="button"
              onClick={onNewProjectThread}
              title="Start a Project Chat bound to a folder on your PC"
              style={{
                border: "1px solid rgba(34, 211, 238, 0.45)",
                background: "rgba(34, 211, 238, 0.12)",
                color: "#67e8f9",
                borderRadius: "999px",
                padding: "9px 10px",
                fontSize: "12.5px",
                fontWeight: 600,
                cursor: "pointer",
                whiteSpace: "nowrap",
              }}
            >
              + Project
            </button>
          )}
        </div>

        <div className="font-mono" style={{ fontSize: "10px", opacity: 0.5, letterSpacing: "0.08em", padding: "0 4px" }}>
          HISTORY ({threads.length})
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
                      fontSize: "13px",
                      fontWeight: isActive ? 600 : 400,
                      whiteSpace: "nowrap",
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                    }}
                  >
                    {t.title}
                  </div>
                  <div style={{ fontSize: "11px", opacity: t.mode === "project" ? 0.9 : 0.5, marginTop: "2px", color: t.mode === "project" ? "#67e8f9" : undefined }}>
                    {(() => {
                      const compLabel = t.companion.charAt(0).toUpperCase() + t.companion.slice(1);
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
                    onClick={(e) => {
                      e.stopPropagation();
                      onDeleteThread(t.id);
                    }}
                    style={{
                      background: "transparent",
                      border: "none",
                      color: "inherit",
                      opacity: 0.45,
                      cursor: "pointer",
                      fontSize: "14px",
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
      </aside>

      {/* Main Chat Area */}
      <div style={{ flex: 1, display: "flex", flexDirection: "column", height: "100%", minWidth: 0 }}>
        {/* Companion Top Bar */}
        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            padding: "10px 22px",
            borderBottom: "1px solid var(--border-subtle)",
            background: "var(--bg-canvas)",
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: "12px" }}>
            {renderAvatar(34, isGenerating)}
            <div>
              <div style={{ fontFamily: "var(--font-serif)", fontSize: "20px", fontWeight: 400, lineHeight: 1.1 }}>{activeMeta.label}</div>
              <div style={{ fontSize: "11.5px", color: "var(--text-muted)" }}>{activeMeta.tagline}</div>
            </div>
          </div>

          <div style={{ display: "flex", gap: "8px", flexWrap: "wrap", alignItems: "center" }}>
            {onOpenModelsSettings && (
              <button
                type="button"
                className="caelus-chip"
                onClick={onOpenModelsSettings}
                title="Change local/cloud model or privacy policy in Settings"
              >
                <span className={`noir-dot ${daemonConnected ? "online" : "offline"}`} />
                <span>{activeModelName ? activeModelName : gatewayPolicy.replace("_", " ")}</span>
              </button>
            )}
            {onSelectRole && (
              <div
                role="group"
                aria-label="Specialist role"
                title="Specialist Role (controls tool permissions & model routing)"
                style={{ display: "flex", gap: "3px", background: "var(--bg-card)", padding: "4px", borderRadius: "999px", border: "1px solid var(--border-subtle)" }}
              >
                {ROLE_OPTIONS.map((r) => {
                  const sel = activeRole === r.id;
                  return (
                    <button
                      key={r.id}
                      type="button"
                      title={r.hint}
                      aria-pressed={sel}
                      aria-label={`${r.label} role: ${r.hint}`}
                      onClick={() => onSelectRole(r.id)}
                      style={{
                        padding: "4px 10px",
                        borderRadius: "999px",
                        border: "none",
                        cursor: "pointer",
                        fontSize: "11px",
                        fontWeight: sel ? 600 : 400,
                        background: sel ? "rgba(34, 211, 238, 0.22)" : "transparent",
                        color: sel ? "#22d3ee" : "var(--text-secondary)",
                      }}
                    >
                      {r.label}
                    </button>
                  );
                })}
              </div>
            )}

            <div role="group" aria-label="Companion" style={{ display: "flex", gap: "4px", background: "var(--bg-card)", padding: "4px", borderRadius: "999px", border: "1px solid var(--border-subtle)" }}>
              {COMPANION_OPTIONS.map((c) => {
                const sel = selectedFamily === c.id;
                return (
                  <button
                    key={c.id}
                    type="button"
                    aria-pressed={sel}
                    aria-label={`${c.label} companion: ${c.tagline}`}
                    onClick={() => onSelectFamily(c.id)}
                    style={{
                      padding: "5px 12px",
                      borderRadius: "999px",
                      border: "none",
                      cursor: "pointer",
                      fontSize: "12px",
                      fontWeight: sel ? 600 : 400,
                      background: sel ? "var(--text-primary)" : "transparent",
                      color: sel ? "var(--bg-deep)" : "var(--text-secondary)",
                    }}
                  >
                    {c.label}
                  </button>
                );
              })}
            </div>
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
            fontSize: "12px",
          }}
        >
          {isProjectMode ? (
            <>
              <div style={{ display: "flex", alignItems: "center", gap: "8px", minWidth: 0, flex: 1 }}>
                <span
                  className="font-mono"
                  style={{
                    fontSize: "10px",
                    fontWeight: 600,
                    padding: "2px 7px",
                    borderRadius: "999px",
                    border: "1px solid rgba(34, 211, 238, 0.45)",
                    background: "rgba(34, 211, 238, 0.14)",
                    color: "#67e8f9",
                    flexShrink: 0,
                  }}
                >
                  PROJECT
                </span>
                <span
                  className="font-mono"
                  title={activeWorkspaceRoot}
                  style={{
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
                  className="caelus-chip"
                  onClick={() => onChangeProjectFolder(activeThreadId)}
                  style={{ padding: "3px 10px", fontSize: "11px", flexShrink: 0 }}
                >
                  Change Folder
                </button>
              )}
            </>
          ) : (
            <>
              <div style={{ display: "flex", alignItems: "center", gap: "8px", minWidth: 0, flex: 1 }}>
                <span
                  className="font-mono"
                  style={{
                    fontSize: "10px",
                    fontWeight: 600,
                    padding: "2px 7px",
                    borderRadius: "999px",
                    border: "1px solid var(--border-subtle)",
                    background: "rgba(255, 255, 255, 0.05)",
                    color: "var(--text-secondary)",
                    flexShrink: 0,
                  }}
                >
                  GENERAL CHAT
                </span>
                <span
                  style={{
                    overflow: "hidden",
                    textOverflow: "ellipsis",
                    whiteSpace: "nowrap",
                    color: "var(--text-muted)",
                  }}
                >
                  Conversation only — project files, terminal, vault writes, browser &amp; UI tools disabled
                </span>
              </div>
              {onNewProjectThread && (
                <button
                  type="button"
                  className="caelus-chip"
                  onClick={onNewProjectThread}
                  style={{ padding: "3px 10px", fontSize: "11px", flexShrink: 0 }}
                >
                  Open Project Folder...
                </button>
              )}
            </>
          )}
        </div>

        {/* Messages Stream */}
        <div style={{ flex: 1, overflowY: "auto", padding: "24px 28px" }}>
          <div style={{ maxWidth: "740px", margin: "0 auto", display: "flex", flexDirection: "column", gap: "16px" }}>
            {!hasUserMessages && (
              <div style={{ textAlign: "center", padding: "24px 16px 12px", display: "flex", flexDirection: "column", alignItems: "center", gap: "12px" }}>
                {renderAvatar(108, pttActive)}
                <div className="noir-status-pill" style={{ marginBottom: 0 }}>
                  <span className={`noir-dot ${daemonConnected ? "online" : "offline"}`} />
                  <span className="font-mono">
                    {daemonConnected ? "Ready · Private on your PC" : `Standby · ${gatewayPolicy.replace("_", " ")}`}
                  </span>
                </div>
                <div style={{ fontFamily: "var(--font-serif)", fontSize: "28px", fontWeight: 400, lineHeight: 1.15 }}>
                  {getTimeGreeting()}, <em>welcome back</em>
                </div>
                <p style={{ fontSize: "13.5px", color: "var(--text-secondary)", maxWidth: "460px", margin: 0 }}>
                  {activeMeta.label} ({activeMeta.tagline}) is ready. Press <kbd className="search-kbd">Ctrl+Space</kbd> to summon anywhere, or hold <kbd className="search-kbd">Ctrl+Shift+Space</kbd> to speak.
                </p>
                <div style={{ display: "flex", gap: "8px", flexWrap: "wrap", justifyContent: "center", marginTop: "6px" }}>
                  {STARTER_PROMPTS.map((sp, i) => (
                    <button
                      key={i}
                      onClick={() => onSendMessage(sp)}
                      className="caelus-chip"
                      style={{ padding: "7px 14px", fontSize: "12.5px" }}
                    >
                      {sp}
                    </button>
                  ))}
                </div>
                {(onOpenKnowledge || onOpenTasks) && (
                  <div style={{ display: "flex", gap: "8px", marginTop: "4px" }}>
                    {onOpenKnowledge && (
                      <button type="button" className="noir-btn-secondary" onClick={onOpenKnowledge}>
                        Browse Vault &amp; Memory
                      </button>
                    )}
                    {onOpenTasks && (
                      <button type="button" className="noir-btn-secondary" onClick={onOpenTasks}>
                        Open Task Planner
                      </button>
                    )}
                  </div>
                )}
              </div>
            )}

            {messages.map((msg, msgIdx) => {
              const isUser = msg.role === "user";
              const prevCompanion = isUser
                ? undefined
                : messages
                    .slice(0, msgIdx)
                    .reverse()
                    .find((m) => m.role === "assistant" && m.companion)?.companion;
              const switchedCompanion =
                !isUser && msg.companion && prevCompanion && prevCompanion !== msg.companion ? msg.companion : undefined;
              return (
                <React.Fragment key={msg.id}>
                {switchedCompanion && (
                  <div
                    role="separator"
                    aria-label={`Switched to ${companionLabel(switchedCompanion)}`}
                    style={{ display: "flex", alignItems: "center", gap: "10px", fontSize: "11px", color: "var(--text-muted)" }}
                  >
                    <span style={{ flex: 1, height: "1px", background: "var(--border-subtle)" }} />
                    <span className="font-mono">Switched to {companionLabel(switchedCompanion)}</span>
                    <span style={{ flex: 1, height: "1px", background: "var(--border-subtle)" }} />
                  </div>
                )}
                <div
                  style={{
                    display: "flex",
                    flexDirection: "column",
                    alignItems: isUser ? "flex-end" : "flex-start",
                    gap: "4px",
                  }}
                >
                  <div
                    style={{
                      maxWidth: isUser ? "78%" : "92%",
                      padding: isUser ? "11px 16px" : "4px 0",
                      borderRadius: isUser ? "16px 16px 4px 16px" : "0",
                      background: isUser ? "var(--bg-card-hover)" : "transparent",
                      border: isUser ? "1px solid var(--border-subtle)" : "none",
                      color: "var(--text-primary)",
                      fontSize: "14.5px",
                      lineHeight: 1.65,
                      whiteSpace: "pre-wrap",
                    }}
                  >
                    {!isUser && (
                      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: "6px", fontSize: "11.5px", opacity: 0.65 }}>
                        <span style={{ fontWeight: 600 }}>
                          {msg.companion ? companionLabel(msg.companion) : activeMeta.label}
                        </span>
                        <button
                          type="button"
                          aria-label={copiedId === msg.id ? "Copied" : "Copy message"}
                          onClick={() => handleCopy(msg.id, msg.content)}
                          style={{
                            background: "transparent",
                            border: "none",
                            color: "inherit",
                            cursor: "pointer",
                            fontSize: "11px",
                            padding: 0,
                          }}
                        >
                          {copiedId === msg.id ? <IconCheck size={12} /> : "Copy"}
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
                                className="font-mono"
                                style={{
                                  display: "inline-block",
                                  maxWidth: "340px",
                                  overflow: "hidden",
                                  textOverflow: "ellipsis",
                                  whiteSpace: "nowrap",
                                  verticalAlign: "bottom",
                                  fontSize: "10px",
                                  padding: "2px 7px",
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
                                fontSize: "12px",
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
                                  fontFamily: "var(--font-mono)",
                                  fontSize: "11px",
                                }}
                              >
                                <span>
                                  {isOpen ? "▾" : "▸"} {tr.toolName}
                                </span>
                                <span style={{ opacity: 0.75 }}>
                                  {tr.isCached ? "cached · " : ""}
                                  {tr.durationMs != null ? `${Math.round(tr.durationMs)}ms · ` : ""}
                                  <span style={{ color: isFailed ? "#fb7185" : "#2dd4bf" }}>{tr.status}</span>
                                </span>
                              </button>
                              {isOpen && tr.summary && (
                                <pre
                                  style={{
                                    margin: 0,
                                    padding: "6px 10px 8px",
                                    borderTop: "1px solid rgba(255,255,255,0.06)",
                                    fontFamily: "var(--font-mono)",
                                    fontSize: "11px",
                                    whiteSpace: "pre-wrap",
                                    wordBreak: "break-word",
                                    maxHeight: "160px",
                                    overflowY: "auto",
                                    opacity: 0.85,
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
                          className="font-mono"
                          style={{
                            fontSize: "10px",
                            padding: "2px 7px",
                            borderRadius: "4px",
                            background: "rgba(245, 158, 11, 0.16)",
                            border: "1px solid rgba(245, 158, 11, 0.45)",
                            color: "#fbbf24",
                          }}
                        >
                          CLOUD ({msg.failoverProvider})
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
                              fontSize: "11px",
                              lineHeight: 1.4,
                              padding: "4px 8px",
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
                      <div style={{ fontSize: "11px", opacity: 0.55, marginTop: "6px" }}>Stopped</div>
                    )}
                  </div>
                </div>
                </React.Fragment>
              );
            })}

            {isGenerating && (
              <div
                style={{
                  display: "flex",
                  gap: "12px",
                  alignSelf: "flex-start",
                  maxWidth: "85%",
                }}
              >
                <div style={{ marginTop: "4px", flexShrink: 0 }}>{renderAvatar(28, true)}</div>
                <div
                  style={{
                    padding: "12px 16px",
                    borderRadius: "16px 16px 16px 4px",
                    background: "rgba(255, 255, 255, 0.04)",
                    border: "1px solid rgba(34, 211, 238, 0.22)",
                    fontSize: "14px",
                    lineHeight: 1.55,
                    whiteSpace: "pre-wrap",
                    wordBreak: "break-word",
                  }}
                >
                  {streamingFailoverProvider && (
                    <div style={{ marginBottom: "6px" }}>
                      <span
                        className="font-mono"
                        style={{
                          fontSize: "10px",
                          padding: "2px 7px",
                          borderRadius: "4px",
                          background: "rgba(245, 158, 11, 0.16)",
                          border: "1px solid rgba(245, 158, 11, 0.45)",
                          color: "#fbbf24",
                        }}
                      >
                        CLOUD ({streamingFailoverProvider})
                      </span>
                    </div>
                  )}
                  {streamingText ? (
                    <MarkdownText content={streamingText} />
                  ) : (
                    <span style={{ opacity: 0.75, fontSize: "13px" }} role="status">
                      {streamingStatus || `${activeMeta.label} is thinking...`}
                      {isModelLoading && (
                        <>
                          {loadingModel && <span className="font-mono"> · {loadingModel}</span>}
                          <span className="font-mono" aria-hidden="true" style={{ opacity: 0.7 }}> · {loadingElapsed}s</span>
                        </>
                      )}
                    </span>
                  )}
                  {streamingTraces.length > 0 && (
                    <div className="font-mono" style={{ marginTop: "8px", fontSize: "11px", opacity: 0.7 }}>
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
                maxWidth: "740px",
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
                    fontSize: "12px",
                    color: "#a5f3fc",
                  }}
                  title={screenContext.summary}
                >
                  {screenContext.context_hint && screenContext.context_hint.num_ctx <= 4096 && (
                    <span
                      title={`Local context window is ${screenContext.context_hint.num_ctx} tokens; this capture is ~${screenContext.context_hint.approx_tokens} tokens (${screenContext.context_hint.image_width}×${screenContext.context_hint.image_height}, ${screenContext.context_hint.ocr_line_count} OCR lines). If replies fail, raise num_ctx in Settings → Models or start a fresh chat.`}
                      style={{
                        fontSize: "11px",
                        lineHeight: 1,
                        color: "var(--status-amber)",
                        opacity: screenContext.context_hint.token_warning ? 1 : 0.7,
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
                  <span className="font-mono" style={{ maxWidth: "280px", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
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
                      fontSize: "13px",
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
                    fontSize: "12px",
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
                      fontSize: "13px",
                      lineHeight: 1,
                    }}
                  >
                    ×
                  </button>
                </div>
              )}
            </div>
          )}
          {!isGenerating && lastAssistantCompanion && lastAssistantCompanion !== selectedFamily && (
            <div
              role="status"
              style={{ maxWidth: "740px", margin: "0 auto 6px", padding: "0 4px", fontSize: "11.5px", color: "var(--text-muted)" }}
            >
              {activeMeta.label} will answer next
            </div>
          )}
          {mentionFiles.length > 0 && mentionQuery !== null && (
            <div
              style={{
                maxWidth: "740px",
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
                  style={{
                    textAlign: "left",
                    padding: "6px 10px",
                    borderRadius: "6px",
                    border: "none",
                    cursor: "pointer",
                    fontFamily: "var(--font-mono)",
                    fontSize: "12px",
                    color: idx === mentionIndex ? "#22d3ee" : "inherit",
                    background: idx === mentionIndex ? "rgba(34, 211, 238, 0.14)" : "transparent",
                  }}
                >
                  @{fp}
                </button>
              ))}
            </div>
          )}
          <div
            style={{
              maxWidth: "740px",
              margin: "0 auto",
              background: "var(--bg-card)",
              border: "1px solid var(--border-medium)",
              borderRadius: "16px",
              padding: "10px 12px",
              display: "flex",
              alignItems: "flex-end",
              gap: "10px",
            }}
          >
            {isProjectMode && (
              <button
                type="button"
                className="caelus-chip"
                title="Attach a workspace file (@)"
                onClick={() => {
                  const next = inputText.endsWith(" ") || !inputText ? `${inputText}@` : `${inputText} @`;
                  setInputText(next);
                  setCursorPos(next.length);
                  setTimeout(() => textareaRef.current?.focus(), 20);
                }}
                style={{ alignSelf: "center", padding: "6px 10px" }}
              >
                @ File
              </button>
            )}
            <button
              type="button"
              className="caelus-chip"
              title="Look at my screen (Ctrl+Alt+S)"
              disabled={screenBusy}
              onClick={() => void captureScreen()}
              style={{
                alignSelf: "center",
                padding: "6px 10px",
                borderColor: screenContext ? "rgba(34, 211, 238, 0.55)" : undefined,
                color: screenContext ? "#67e8f9" : undefined,
              }}
            >
              {screenBusy ? "..." : screenContext ? "Screen ✓" : "Screen"}
            </button>
            <button
              type="button"
              className="caelus-chip"
              title="Push-to-talk voice input (Ctrl+Shift+Space)"
              onClick={() => void toggleVoicePtt()}
              style={{
                alignSelf: "center",
                padding: "6px 10px",
                borderColor: pttActive ? "rgba(244, 63, 94, 0.55)" : undefined,
                color: pttActive ? "#fda4af" : undefined,
              }}
            >
              {pttActive ? "Stop Mic" : voiceState === "transcribing" ? "Transcribing..." : voiceState === "speaking" ? "Speaking..." : "Voice"}
            </button>
            {(voiceState !== "idle" || voiceError) && (
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: "8px",
                  fontSize: "11px",
                  padding: "3px 8px",
                  borderRadius: "8px",
                  background: voiceError ? "rgba(244, 63, 94, 0.14)" : "rgba(56, 189, 248, 0.12)",
                  color: voiceError ? "#fda4af" : "#7dd3fc",
                  maxWidth: "260px",
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                  whiteSpace: "nowrap",
                  alignSelf: "center",
                }}
                title={voiceError || voiceTranscript || voiceState}
              >
                <span style={{ textTransform: "uppercase", fontWeight: 600 }}>{voiceState}</span>
                {voiceState === "listening" && (
                  <div style={{ width: "44px", height: "5px", background: "rgba(255,255,255,0.15)", borderRadius: "3px", overflow: "hidden" }}>
                    <div style={{ width: `${Math.round(voiceLevel * 100)}%`, height: "100%", background: "#38bdf8", transition: "width 60ms linear" }} />
                  </div>
                )}
                {voiceError ? (
                  <span>{voiceError}</span>
                ) : voiceTranscript && (voiceState === "thinking" || voiceState === "speaking") ? (
                  <span style={{ opacity: 0.85 }}>&ldquo;{voiceTranscript}&rdquo;</span>
                ) : null}
              </div>
            )}
            <textarea
              ref={textareaRef}
              aria-label={`Message ${activeMeta.label}`}
              placeholder={
                isProjectMode && activeFolderName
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
              style={{
                flex: 1,
                background: "transparent",
                border: "none",
                outline: "none",
                color: "inherit",
                fontSize: "14px",
                lineHeight: 1.5,
                resize: "none",
                fontFamily: "inherit",
                padding: "6px 4px",
              }}
            />
            {isGenerating ? (
              <button
                onClick={onInterruptStream}
                style={{
                  padding: "8px 14px",
                  borderRadius: "9px",
                  border: "1px solid rgba(244, 63, 94, 0.45)",
                  background: "rgba(244, 63, 94, 0.16)",
                  color: "#ffe4e6",
                  fontSize: "12.5px",
                  fontWeight: 600,
                  cursor: "pointer",
                }}
              >
                Stop
              </button>
            ) : (
              <button
                disabled={!inputText.trim()}
                onClick={() => handleSubmit()}
                style={{
                  padding: "8px 18px",
                  borderRadius: "999px",
                  border: "none",
                  background: inputText.trim() ? "var(--text-primary)" : "var(--bg-card-hover)",
                  color: inputText.trim() ? "var(--bg-deep)" : "var(--text-muted)",
                  fontSize: "12.5px",
                  fontWeight: 600,
                  cursor: inputText.trim() ? "pointer" : "default",
                }}
              >
                Send
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
