import { useState, useEffect, useRef } from "react";
import "./App.css";
import { Sidebar, DashboardRoute } from "./components/dashboard/Sidebar";
import { Header, TelemetrySnapshot } from "./components/dashboard/Header";
import { ConversationPage, ChatMessage, ChatThread, ToolTraceEntry } from "./components/dashboard/pages/ConversationPage";
import { fetchWorkspaceFiles } from "./utils/fileIndex";
import { ShadowRuleItem } from "./components/dashboard/pages/ObservatoryPage";
import { SpecialistRoleId } from "./components/dashboard/pages/AgentsPage";
import { SettingsPage, SettingsCategory } from "./components/dashboard/pages/SettingsPage";
import { GuidePage } from "./components/dashboard/pages/GuidePage";
import { KnowledgePage, KnowledgeTab } from "./components/dashboard/pages/KnowledgePage";
import { TasksProjectsPage, TasksTab } from "./components/dashboard/pages/TasksProjectsPage";
import { IntegrationsPage } from "./components/dashboard/pages/IntegrationsPage";
import { ContextualInspector } from "./components/dashboard/ContextualInspector";
import { CompanionOrb, CompanionVisualState } from "./components/companion/CompanionOrb";
import { SpeechBubble } from "./components/companion/SpeechBubble";
import { StateSelector } from "./components/companion/StateSelector";
import { SecurityClearanceModal, ApprovalRequest } from "./components/modals/SecurityClearanceModal";
import { CommandPaletteModal } from "./components/modals/CommandPaletteModal";
import { CharacterFamily } from "./components/characters/CelestialCharacters";
import { OnboardingFlow, OnboardingStatePayload } from "./components/onboarding/OnboardingFlow";

export default function App() {
  // Navigation & Layout State (restore pending route if main window was rebuilt from tray/companion)
  const [activeRoute, setActiveRoute] = useState<DashboardRoute>(() => {
    try {
      const pending = localStorage.getItem("caelus_pending_route");
      if (pending) {
        localStorage.removeItem("caelus_pending_route");
        if (pending === "knowledge" || pending === "vault" || pending === "memory" || pending === "research") return "knowledge";
        if (pending === "tasks" || pending === "projects") return "tasks";
        if (pending === "automations" || pending === "integrations") return "automations";
      }
    } catch {}
    return "chat";
  });
  const [knowledgeTab, setKnowledgeTab] = useState<KnowledgeTab>("vault");
  const [tasksTab, setTasksTab] = useState<TasksTab>("planner");
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [settingsCategory, setSettingsCategory] = useState<SettingsCategory>("general");
  const [guideOpen, setGuideOpen] = useState(false);
  const [unreadAlerts, setUnreadAlerts] = useState(0);
  const [proactiveToast, setProactiveToast] = useState<{ title: string; body: string } | null>(null);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [companionVisible, setCompanionVisible] = useState(true);
  const [inspectorOpen, setInspectorOpen] = useState(false);
  const [commandPaletteOpen, setCommandPaletteOpen] = useState(false);

  const openSettings = (cat: SettingsCategory = "general") => {
    setSettingsCategory(cat);
    setSettingsOpen(true);
    setGuideOpen(false);
  };

  const navigateFromString = (rawRoute: string) => {
    const r = (rawRoute || "").toLowerCase();
    if (r === "chat" || r === "overview" || r === "conversation") {
      setActiveRoute("chat");
    } else if (r === "knowledge" || r === "vault") {
      setKnowledgeTab("vault");
      setActiveRoute("knowledge");
    } else if (r === "research") {
      setKnowledgeTab("research");
      setActiveRoute("knowledge");
    } else if (r === "memory") {
      setKnowledgeTab("memory");
      setActiveRoute("knowledge");
    } else if (r === "tasks") {
      setTasksTab("planner");
      setActiveRoute("tasks");
    } else if (r === "projects") {
      setTasksTab("files");
      setActiveRoute("tasks");
    } else if (r === "automations" || r === "integrations") {
      setUnreadAlerts(0);
      setActiveRoute("automations");
    } else if (r === "models") {
      openSettings("models");
    } else if (r === "agents") {
      openSettings("agents");
    } else if (r === "observatory") {
      openSettings("security");
    } else if (r === "settings") {
      openSettings("general");
    } else if (r === "guide") {
      setGuideOpen(true);
    }
  };

  // Companion Entity State
  const [companionState, setCompanionState] = useState<CompanionVisualState>("IDLE");
  const [characterFamily, setCharacterFamily] = useState<CharacterFamily>(() => {
    try {
      const saved = localStorage.getItem("caelus_character_family");
      if (saved && ["satura", "luna", "orbita", "thena"].includes(saved)) {
        return saved as CharacterFamily;
      }
    } catch {}
    return "satura";
  });
  const [specialistRole, setSpecialistRole] = useState<SpecialistRoleId>(() => {
    try {
      const saved = localStorage.getItem("caelus_specialist_role");
      if (saved && ["companion", "scholar", "architect", "advisor"].includes(saved)) {
        return saved as SpecialistRoleId;
      }
    } catch {}
    return "companion";
  });
  const handleSelectRole = (nextRole: SpecialistRoleId) => {
    setSpecialistRole(nextRole);
    try {
      localStorage.setItem("caelus_specialist_role", nextRole);
    } catch {}
    if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
      import("@tauri-apps/api/core")
        .then(({ invoke }) =>
          invoke("set_active_role", {
            roleId: nextRole,
            sessionId: activeThreadIdRef.current || "desktop-client",
          })
        )
        .catch(() => {});
    }
  };
  const [devMode, setDevMode] = useState(false);
  const [speechBubbleText, setSpeechBubbleText] = useState(
    "CAELUS Core online. Ready to orchestrate workspace operations."
  );
  const [showSpeechBubble, setShowSpeechBubble] = useState(true);
  const [companionOpacity, setCompanionOpacity] = useState<number>(() => {
    try {
      const v = Number(localStorage.getItem("caelus_companion_opacity"));
      return Number.isFinite(v) && v >= 30 && v <= 100 ? v : 90;
    } catch {
      return 90;
    }
  });
  const [animationIntensity, setAnimationIntensity] = useState<"minimal" | "balanced" | "cinematic">(() => {
    try {
      const saved = localStorage.getItem("caelus_animation_intensity");
      if (saved === "minimal" || saved === "balanced" || saved === "cinematic") return saved;
    } catch {}
    return "cinematic";
  });
  const [theme, setTheme] = useState<"dark" | "light">(() => {
    try {
      return localStorage.getItem("caelus_theme") === "light" ? "light" : "dark";
    } catch {
      return "dark";
    }
  });

  useEffect(() => {
    try {
      localStorage.setItem("caelus_companion_opacity", String(companionOpacity));
      localStorage.setItem("caelus_animation_intensity", animationIntensity);
      localStorage.setItem("caelus_theme", theme);
    } catch {}
    document.documentElement.dataset.theme = theme;
    document.documentElement.dataset.animationIntensity = animationIntensity;
    if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
      import("@tauri-apps/api/event")
        .then(({ emit }) =>
          emit("caelus://preferences-updated", { companionOpacity, animationIntensity, theme })
        )
        .catch(() => {});
    }
  }, [companionOpacity, animationIntensity, theme]);

  // Backend Daemon Health & Telemetry State
  const [daemonConnected, setDaemonConnected] = useState(false);
  const [userSid, setUserSid] = useState("");
  const [gatewayPolicy, setGatewayPolicy] = useState("local_only");
  const [mutexHeld, setMutexHeld] = useState(true);
  const [auditLocked, setAuditLocked] = useState(false);
  const [quarantineMode, setQuarantineMode] = useState(false);
  const [quarantineReason, setQuarantineReason] = useState("");
  const [quarantineError, setQuarantineError] = useState("");
  const [quarantineBusy, setQuarantineBusy] = useState(false);
  const activeTurnSeqRef = useRef(0);
  const activeTurnThreadIdRef = useRef<string | null>(null);
  const [streamingText, setStreamingText] = useState("");
  const [streamingStatus, setStreamingStatus] = useState("");
  const [loadingModel, setLoadingModel] = useState<string | null>(null);
  const [streamingTraces, setStreamingTraces] = useState<ToolTraceEntry[]>([]);
  const [streamingFailoverProvider, setStreamingFailoverProvider] = useState<string | null>(null);
  const [streamingThreadId, setStreamingThreadId] = useState<string | null>(null);
  const [userName, setUserName] = useState("");
  const [onboardingState, setOnboardingState] = useState<OnboardingStatePayload | null>(null);
  const [showOnboarding, setShowOnboarding] = useState(false);
  const [onboardingLoaded, setOnboardingLoaded] = useState(false);
  const [daemonBootDiag, setDaemonBootDiag] = useState<{ status: string; error?: string | null; pid?: number | null; interpreter?: string | null } | null>(null);
  const [daemonCommit, setDaemonCommit] = useState("");
  const [daemonStartedAt, setDaemonStartedAt] = useState("");
  const staleWarnedRef = useRef(false);
  const [telemetry, setTelemetry] = useState<TelemetrySnapshot | null>(null);
  const [workspaceFiles, setWorkspaceFiles] = useState<string[]>([]);
  const [pendingFileInsert, setPendingFileInsert] = useState<string | null>(null);

  const folderBaseName = (p: string): string =>
    p.split(/[\\/]/).filter(Boolean).pop() || p;

  // Conversation Stream State — always starts with a fresh chat on each launch, preserving past threads
  const createGreetingMessage = (
    fam: CharacterFamily,
    nameOverride?: string,
    mode: "chat" | "project" = "chat",
    workspaceRoot?: string,
  ): ChatMessage => {
    const cleanName = (nameOverride ?? userName).trim();
    const prefix = cleanName ? `Welcome back, ${cleanName}. ` : "";
    const famLabel = fam.charAt(0).toUpperCase() + fam.slice(1);
    const content =
      mode === "project" && workspaceRoot
        ? `${prefix}Project workspace attached: ${workspaceRoot}. ${famLabel} is ready to inspect, edit, and run tests inside this folder.`
        : `${prefix}${famLabel} is online and ready to help privately on your PC.`;
    return {
      id: `m_init_${Date.now()}`,
      role: "assistant",
      content,
      timestamp: "Just now",
    };
  };

  const [initialThread] = useState<ChatThread>(() => ({
    id: `chat_${Date.now()}`,
    title: "New chat",
    companion: characterFamily,
    mode: "chat",
    createdAt: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
    updatedAt: Date.now(),
    messages: [createGreetingMessage(characterFamily)],
  }));

  const [threads, setThreads] = useState<ChatThread[]>(() => {
    try {
      const raw = localStorage.getItem("caelus_chat_threads");
      if (raw) {
        const parsed = JSON.parse(raw) as ChatThread[];
        const nonEmpty = parsed.filter((t) => t.messages && t.messages.some((m) => m.role === "user"));
        return [initialThread, ...nonEmpty];
      }
    } catch {}
    return [initialThread];
  });
  const threadsRef = useRef<ChatThread[]>(threads);
  threadsRef.current = threads;
  const [activeThreadId, setActiveThreadId] = useState<string>(initialThread.id);
  const activeThreadIdRef = useRef<string>(activeThreadId);
  activeThreadIdRef.current = activeThreadId;
  const characterFamilyRef = useRef<CharacterFamily>(characterFamily);
  characterFamilyRef.current = characterFamily;
  const activeThread = threads.find((t) => t.id === activeThreadId) || threads[0];
  const messages = activeThread?.messages || [];

  const refreshWorkspaceFiles = async () => {
    try {
      const files = await fetchWorkspaceFiles(1000);
      setWorkspaceFiles(files);
    } catch {}
  };

  const persistThreads = (nextThreads: ChatThread[]) => {
    try {
      const persistable = nextThreads.filter((t) => t.messages.some((m) => m.role === "user"));
      localStorage.setItem("caelus_chat_threads", JSON.stringify(persistable.slice(0, 40)));
    } catch {}
  };

  const syncEmptyThreadGreeting = (fam: CharacterFamily) => {
    const tid = activeThreadIdRef.current;
    setThreads((prevThreads) => {
      let changed = false;
      const nextThreads = prevThreads.map((t) => {
        if (t.id !== tid) return t;
        const hasUserMsg = t.messages.some((m) => m.role === "user");
        if (hasUserMsg) return t;
        const label = `${fam.charAt(0).toUpperCase() + fam.slice(1)} is online`;
        if (t.companion === fam && t.messages.length === 1 && t.messages[0].content.includes(label)) {
          return t;
        }
        changed = true;
        return { ...t, companion: fam, messages: [createGreetingMessage(fam)] };
      });
      if (changed) persistThreads(nextThreads);
      return changed ? nextThreads : prevThreads;
    });
  };

  const setMessages = (updater: ChatMessage[] | ((prev: ChatMessage[]) => ChatMessage[])) => {
    const targetTid = activeThreadIdRef.current;
    const curFam = characterFamilyRef.current;
    setThreads((prevThreads) => {
      const nextThreads = prevThreads.map((t) => {
        if (t.id !== targetTid) return t;
        const nextMsgs = typeof updater === "function" ? updater(t.messages) : updater;
        const firstUser = nextMsgs.find((m) => m.role === "user");
        const nextTitle = firstUser
          ? firstUser.content.slice(0, 36) + (firstUser.content.length > 36 ? "..." : "")
          : t.title;
        const hadUser = t.messages.some((m) => m.role === "user");
        return {
          ...t,
          title: nextTitle,
          companion: hadUser ? t.companion : curFam,
          updatedAt: Date.now(),
          messages: nextMsgs,
        };
      });
      persistThreads(nextThreads);
      return nextThreads;
    });
  };

  const handleNewThread = () => {
    const fresh: ChatThread = {
      id: `chat_${Date.now()}`,
      title: "New chat",
      companion: characterFamily,
      mode: "chat",
      createdAt: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
      updatedAt: Date.now(),
      messages: [createGreetingMessage(characterFamily, userName, "chat")],
    };
    setThreads((prev) => [fresh, ...prev]);
    setActiveThreadId(fresh.id);
  };

  const handleNewProjectThread = async () => {
    let cleanPath = "D:\\Projects\\Demo";
    if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
      try {
        const { invoke } = await import("@tauri-apps/api/core");
        const picked = await invoke<string | null>("pick_folder", {
          title: "Select Project Folder",
        });
        if (!picked || !picked.trim()) return;
        cleanPath = picked.trim();
        await invoke("set_workspace_root", { path: cleanPath });
      } catch (err) {
        setSpeechBubbleText(`Could not open project folder: ${String(err)}`);
        setShowSpeechBubble(true);
        return;
      }
    }
    const fresh: ChatThread = {
      id: `proj_${Date.now()}`,
      title: folderBaseName(cleanPath),
      mode: "project",
      workspaceRoot: cleanPath,
      companion: characterFamilyRef.current,
      createdAt: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
      updatedAt: Date.now(),
      messages: [createGreetingMessage(characterFamilyRef.current, userName, "project", cleanPath)],
    };
    setThreads((prev) => [fresh, ...prev]);
    activeThreadIdRef.current = fresh.id;
    setActiveThreadId(fresh.id);
    handleSelectRole("architect");
    void refreshWorkspaceFiles();
    setActiveRoute("chat");
  };

  const handleChangeProjectFolder = async (threadId: string) => {
    if (typeof window === "undefined" || !("__TAURI_INTERNALS__" in window)) return;
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const picked = await invoke<string | null>("pick_folder", {
        title: "Select Project Folder",
      });
      if (!picked || !picked.trim()) return;
      const cleanPath = picked.trim();
      await invoke("set_workspace_root", { path: cleanPath });
      setThreads((prev) => {
        const nextThreads = prev.map((t) => {
          if (t.id !== threadId) return t;
          const oldFolder = t.workspaceRoot ? folderBaseName(t.workspaceRoot) : "";
          const nextTitle =
            t.title === "New chat" || (oldFolder && t.title === oldFolder)
              ? folderBaseName(cleanPath)
              : t.title;
          return {
            ...t,
            title: nextTitle,
            mode: "project" as const,
            workspaceRoot: cleanPath,
            updatedAt: Date.now(),
          };
        });
        persistThreads(nextThreads);
        return nextThreads;
      });
      void refreshWorkspaceFiles();
    } catch (err) {
      setSpeechBubbleText(`Could not change project folder: ${String(err)}`);
      setShowSpeechBubble(true);
    }
  };

  const handleSelectThread = (threadId: string) => {
    setActiveThreadId(threadId);
    const found = threadsRef.current.find((t) => t.id === threadId);
    if (found && found.companion && found.companion !== characterFamilyRef.current) {
      handleSelectFamily(found.companion);
    }
    if (
      found?.mode === "project" &&
      found.workspaceRoot &&
      typeof window !== "undefined" &&
      "__TAURI_INTERNALS__" in window
    ) {
      import("@tauri-apps/api/core")
        .then(({ invoke }) =>
          invoke("set_workspace_root", { path: found.workspaceRoot })
            .then(() => refreshWorkspaceFiles())
        )
        .catch(() => {});
    }
  };

  const handleDeleteThread = (threadId: string) => {
    if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
      import("@tauri-apps/api/core")
        .then(({ invoke }) => invoke("clear_session", { sessionId: threadId }))
        .catch(() => {});
    }
    setThreads((prev) => {
      const remaining = prev.filter((t) => t.id !== threadId);
      if (remaining.length === 0) {
        const fresh: ChatThread = {
          id: `chat_${Date.now()}`,
          title: "New chat",
          companion: characterFamily,
          mode: "chat",
          createdAt: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
          updatedAt: Date.now(),
          messages: [createGreetingMessage(characterFamily, userName, "chat")],
        };
        setActiveThreadId(fresh.id);
        try {
          localStorage.removeItem("caelus_chat_threads");
        } catch {}
        return [fresh];
      }
      if (activeThreadId === threadId) {
        setActiveThreadId(remaining[0].id);
      }
      try {
        const persistable = remaining.filter((t) => t.messages.some((m) => m.role === "user"));
        localStorage.setItem("caelus_chat_threads", JSON.stringify(persistable.slice(0, 40)));
      } catch {}
      return remaining;
    });
  };
  const [isGenerating, setIsGenerating] = useState(false);

  // Security Clearance Modal Queue & Shadow Rules State
  const [approvalQueue, setApprovalQueue] = useState<ApprovalRequest[]>([]);
  const approvalRequest = approvalQueue[0] || null;
  const [shadowRules, setShadowRules] = useState<ShadowRuleItem[]>([]);

  // Listen for navigation, character family, approval requests, and daemon push events
  useEffect(() => {
    let unlistenNav: (() => void) | undefined;
    let unlistenFam: (() => void) | undefined;
    let unlistenApproval: (() => void) | undefined;
    let unlistenDaemonEvt: (() => void) | undefined;
    let unlistenPinBtw: (() => void) | undefined;
    let unlistenAbort: (() => void) | undefined;
    let unlistenProactive: (() => void) | undefined;

    const appendBtwPin = (pin: { prompt?: string; reply?: string }) => {
      const promptText = pin?.prompt;
      const replyText = pin?.reply;
      if (!promptText || !replyText) return;
      setMessages((prev) => [
        ...prev,
        { id: `btw_u_${Date.now()}`, role: "user", content: `/btw ${promptText}`, timestamp: "Pinned" },
        { id: `btw_a_${Date.now() + 1}`, role: "assistant", content: replyText, timestamp: "Pinned" },
      ]);
    };

    try {
      const pendingRaw = localStorage.getItem("caelus_pending_btw_pins");
      if (pendingRaw) {
        localStorage.removeItem("caelus_pending_btw_pins");
        const parsed = JSON.parse(pendingRaw);
        if (Array.isArray(parsed)) parsed.forEach(appendBtwPin);
      }
    } catch {}

    let cancelled = false;
    async function setupListeners() {
      if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
        try {
          const { listen } = await import("@tauri-apps/api/event");
          const u1 = await listen<{ route: string }>("caelus://navigate", (e) => {
            if (e.payload && e.payload.route) {
              navigateFromString(e.payload.route);
            }
          });
          if (cancelled) { u1(); return; }
          unlistenNav = u1;

          const u2 = await listen<string>("caelus://set-character-family", (e) => {
            if (e.payload && ["satura", "luna", "orbita", "thena"].includes(e.payload)) {
              const fam = e.payload as CharacterFamily;
              characterFamilyRef.current = fam;
              setCharacterFamily(fam);
              try { localStorage.setItem("caelus_character_family", fam); } catch {}
              syncEmptyThreadGreeting(fam);
            }
          });
          if (cancelled) { u2(); return; }
          unlistenFam = u2;

          const u3 = await listen<{
            approval_id?: string;
            id?: string;
            tool_name?: string;
            arguments?: Record<string, unknown>;
            risk_level?: string;
            explanation?: string;
            timeout_sec?: number;
            requires_double_confirmation?: boolean;
          }>("caelus://approval-request", (e) => {
            const p = e.payload;
            if (!p) return;
            const rawRisk = String(p.risk_level || "HIGH").toUpperCase();
            const riskLevel: ApprovalRequest["risk_level"] =
              rawRisk === "LOW" || rawRisk === "MEDIUM" || rawRisk === "HIGH" || rawRisk === "CRITICAL"
                ? rawRisk
                : "HIGH";
            const mappedReq: ApprovalRequest = {
              id: p.approval_id || p.id || `req_${Date.now()}`,
              tool_name: p.tool_name || "unknown_tool",
              reason: p.explanation || "Interactive authorization required.",
              parameters: p.arguments || {},
              risk_level: riskLevel,
              timeout_sec: p.timeout_sec,
              requires_double_confirmation: !!p.requires_double_confirmation,
            };
            setApprovalQueue((prev) =>
              prev.some((q) => q.id === mappedReq.id) ? prev : [...prev, mappedReq],
            );
            setCompanionState("APPROVAL");
          });
          if (cancelled) { u3(); return; }
          unlistenApproval = u3;

          const uAbort = await listen("caelus://emergency-abort", () => {
            turnCancelledRef.current = true;
            setIsGenerating(false);
            setApprovalQueue([]);
            setCompanionState("IDLE");
            setSpeechBubbleText("Emergency UIA abort triggered (Ctrl+Alt+Esc).");
          });
          if (cancelled) { uAbort(); return; }
          unlistenAbort = uAbort;

          const uProactive = await listen<{ title?: string; body?: string }>("caelus://proactive-notification", (e) => {
            if (cancelled) return;
            const title = e.payload?.title || "Proactive Suggestion";
            const body = e.payload?.body || "";
            setUnreadAlerts((n) => n + 1);
            setProactiveToast({ title, body });
          });
          if (cancelled) { uProactive(); return; }
          unlistenProactive = uProactive;

          // Flush any approvals that arrived while main window was closed/booting
          const { invoke } = await import("@tauri-apps/api/core");
          invoke<Array<{
            approval_id?: string;
            id?: string;
            tool_name?: string;
            arguments?: Record<string, unknown>;
            risk_level?: string;
            explanation?: string;
            timeout_sec?: number;
            requires_double_confirmation?: boolean;
          }>>("get_pending_approvals")
            .then((items) => {
              if (cancelled || !Array.isArray(items) || items.length === 0) return;
              const mapped: ApprovalRequest[] = items.map((p) => {
                const rawRisk = String(p.risk_level || "HIGH").toUpperCase();
                const riskLevel: ApprovalRequest["risk_level"] =
                  rawRisk === "LOW" || rawRisk === "MEDIUM" || rawRisk === "HIGH" || rawRisk === "CRITICAL"
                    ? rawRisk
                    : "HIGH";
                return {
                  id: p.approval_id || p.id || `req_${Date.now()}`,
                  tool_name: p.tool_name || "unknown_tool",
                  reason: p.explanation || "Interactive authorization required.",
                  parameters: p.arguments || {},
                  risk_level: riskLevel,
                  timeout_sec: p.timeout_sec,
                  requires_double_confirmation: !!p.requires_double_confirmation,
                };
              });
              setApprovalQueue((prev) => {
                const existing = new Set(prev.map((x) => x.id));
                return [...prev, ...mapped.filter((m) => !existing.has(m.id))];
              });
              setCompanionState("APPROVAL");
            })
            .catch(() => {});

          const u4 = await listen<{ event?: string; data?: { rules?: ShadowRuleItem[] } }>(
            "caelus://daemon-event",
            (e) => {
              const p = e.payload;
              if (p?.event === "shadow_rules" && Array.isArray(p.data?.rules)) {
                setShadowRules(p.data.rules);
              }
            }
          );
          if (cancelled) { u4(); return; }
          unlistenDaemonEvt = u4;

          const u5 = await listen<{ prompt?: string; reply?: string }>(
            "caelus://pin-btw-to-chat",
            (e) => {
              try {
                localStorage.removeItem("caelus_pending_btw_pins");
              } catch {}
              appendBtwPin(e.payload || {});
            }
          );
          if (cancelled) { u5(); return; }
          unlistenPinBtw = u5;
        } catch (e) {
          console.warn("[App] Event listener registration notice:", e);
        }
      }
    }
    setupListeners();
    return () => {
      cancelled = true;
      if (unlistenNav) unlistenNav();
      if (unlistenFam) unlistenFam();
      if (unlistenApproval) unlistenApproval();
      if (unlistenDaemonEvt) unlistenDaemonEvt();
      if (unlistenPinBtw) unlistenPinBtw();
      if (unlistenAbort) unlistenAbort();
      if (unlistenProactive) unlistenProactive();
    };
  }, []);

  // Poll daemon health over Win32 Named Pipe via Tauri IPC if available
  const checkHealth = async () => {
    try {
      if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
        const { invoke } = await import("@tauri-apps/api/core");
        try {
          const boot = await invoke<{ status: string; error?: string | null; pid?: number | null; interpreter?: string | null }>("get_daemon_diagnostics");
          setDaemonBootDiag(boot);
          if (boot.status === "boot_error" && boot.error) {
            setSpeechBubbleText(`Daemon boot error: ${boot.error}`);
            try {
              if (!onboardingLoaded && !localStorage.getItem("caelus_onboarding_completed")) {
                setShowOnboarding(true);
              }
            } catch {}
          }
        } catch {}

        const res = await invoke<{
          status: string;
          user_sid: string;
          gateway_policy: string;
          mutex_held: boolean;
          audit_ledger_locked: boolean;
          quarantine_mode?: boolean;
          quarantine_reason?: string;
          user_name?: string;
          onboarding_completed?: boolean;
          active_role?: string;
          git_commit?: string;
          repo_head?: string;
          started_at?: string;
          active_companion?: string;
          version: string;
        }>("get_daemon_health");

        const connected = res.status === "running";
        setDaemonConnected(connected);
        setUserSid(res.user_sid || "");
        setGatewayPolicy(res.gateway_policy || "local_only");
        setMutexHeld(res.mutex_held ?? true);
        setAuditLocked(res.audit_ledger_locked ?? false);
        setQuarantineMode(Boolean(res.quarantine_mode));
        setQuarantineReason(res.quarantine_reason || "");
        if (
          res.active_companion &&
          ["satura", "luna", "orbita", "thena"].includes(res.active_companion)
        ) {
          const fam = res.active_companion as CharacterFamily;
          if (fam !== characterFamilyRef.current) {
            characterFamilyRef.current = fam;
            setCharacterFamily(fam);
            try { localStorage.setItem("caelus_character_family", fam); } catch {}
          }
          syncEmptyThreadGreeting(fam);
        }
        if (res.git_commit) setDaemonCommit(res.git_commit);
        if (res.started_at) setDaemonStartedAt(res.started_at);
        if (
          import.meta.env.DEV &&
          res.git_commit &&
          res.repo_head &&
          res.git_commit !== "unknown" &&
          res.repo_head !== "unknown" &&
          res.git_commit !== res.repo_head &&
          !staleWarnedRef.current
        ) {
          staleWarnedRef.current = true;
          const warnMsg = `Stale daemon running commit ${res.git_commit} (repo HEAD is ${res.repo_head}). Restart the daemon.`;
          console.warn("[CAELUS DEV]", warnMsg);
          setSpeechBubbleText(warnMsg);
        }
        if (res.user_name) setUserName(res.user_name);
        if (res.active_role && ["companion", "scholar", "architect", "advisor"].includes(res.active_role)) {
          setSpecialistRole(res.active_role as SpecialistRoleId);
        }

        if (connected && !onboardingLoaded) {
          try {
            const onb = await invoke<OnboardingStatePayload>("get_onboarding_state");
            setOnboardingState(onb);
            setOnboardingLoaded(true);
            if (onb.user_name) setUserName(onb.user_name);
            if (onb.onboarding_completed) {
              try { localStorage.setItem("caelus_onboarding_completed", "1"); } catch {}
            } else {
              setShowOnboarding(true);
            }
          } catch {}
        }
      } else {
        // Browser Preview Mode
        setDaemonConnected(true);
        setUserSid("S-1-5-21-3817043645-2921212813-1398731593-1001");
        setGatewayPolicy("local_only");
        setMutexHeld(true);
        setAuditLocked(false);
      }
    } catch {
      setDaemonConnected(false);
    }
  };

  useEffect(() => {
    let cancelled = false;
    let unlisten: (() => void) | undefined;
    if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
      import("@tauri-apps/api/event").then(({ listen }) => {
        listen<{
          session_id?: string;
          ephemeral?: boolean;
          ttft_ms?: number | null;
          tokens_per_second?: number | null;
          total_tokens?: number | null;
          cache_hit_ratio?: number | null;
        }>("caelus://telemetry", (event) => {
          const p = event.payload;
          if (!p || p.ephemeral) return;
          const expectedSid = activeTurnThreadIdRef.current || activeThreadIdRef.current;
          if (p.session_id && p.session_id !== expectedSid && p.session_id !== "desktop-client") return;
          setTelemetry({
            ttftMs: p.ttft_ms ?? null,
            tokensPerSecond: p.tokens_per_second ?? null,
            totalTokens: p.total_tokens ?? null,
            cacheHitRatio: p.cache_hit_ratio ?? null,
          });
        }).then((fn) => {
          if (cancelled) {
            fn();
          } else {
            unlisten = fn;
          }
        });
      });
    }
    return () => {
      cancelled = true;
      if (unlisten) unlisten();
    };
  }, []);

  // Sync daemon-dispatched voice turns into chat threads so both words and replies show & persist
  useEffect(() => {
    if (typeof window === "undefined" || !("__TAURI_INTERNALS__" in window)) return;
    let cancelled = false;
    let unlistenTranscript: (() => void) | undefined;
    let unlistenReply: (() => void) | undefined;
    let unlistenVoiceState: (() => void) | undefined;
    const VALID_FAMILIES = new Set<CharacterFamily>(["satura", "thena", "luna", "orbita"]);
    const parseVoiceCompanion = (sid?: string): CharacterFamily | null => {
      if (!sid || !sid.startsWith("voice-ptt:")) return null;
      const candidate = sid.slice("voice-ptt:".length).trim().toLowerCase() as CharacterFamily;
      return VALID_FAMILIES.has(candidate) ? candidate : null;
    };
    const appendVoiceMessage = (
      sid: string | undefined,
      msg: ChatMessage,
    ) => {
      const voiceFam = parseVoiceCompanion(sid);
      setThreads((prevThreads) => {
        if (sid && !sid.startsWith("voice-ptt")) {
          const nextThreads = prevThreads.map((t) =>
            t.id === sid
              ? {
                  ...t,
                  updatedAt: Date.now(),
                  title:
                    msg.role === "user" && !t.messages.some((m) => m.role === "user")
                      ? msg.content.slice(0, 36) + (msg.content.length > 36 ? "..." : "")
                      : t.title,
                  messages: [...t.messages, msg],
                }
              : t,
          );
          persistThreads(nextThreads);
          return nextThreads;
        }
        const targetFam = voiceFam ?? characterFamilyRef.current;
        const active = prevThreads.find((t) => t.id === activeThreadIdRef.current);
        let targetThread =
          active && (!voiceFam || active.companion === voiceFam)
            ? active
            : prevThreads.find((t) => t.companion === targetFam);
        if (!targetThread) {
          const fresh: ChatThread = {
            id: `chat_voice_${targetFam}_${Date.now()}`,
            title:
              msg.role === "user"
                ? msg.content.slice(0, 36) + (msg.content.length > 36 ? "..." : "")
                : "New chat",
            companion: targetFam,
            createdAt: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
            updatedAt: Date.now(),
            messages: [msg],
          };
          const nextThreads = [fresh, ...prevThreads];
          persistThreads(nextThreads);
          if (activeThreadIdRef.current !== fresh.id) {
            setActiveThreadId(fresh.id);
          }
          return nextThreads;
        }
        const targetTid = targetThread.id;
        if (activeThreadIdRef.current !== targetTid) {
          setActiveThreadId(targetTid);
        }
        const nextThreads = prevThreads.map((t) =>
          t.id === targetTid
            ? {
                ...t,
                updatedAt: Date.now(),
                title:
                  msg.role === "user" && !t.messages.some((m) => m.role === "user")
                    ? msg.content.slice(0, 36) + (msg.content.length > 36 ? "..." : "")
                    : t.title,
                messages: [...t.messages, msg],
              }
            : t,
        );
        persistThreads(nextThreads);
        return nextThreads;
      });
    };

    import("@tauri-apps/api/event").then(({ listen }) => {
      listen<{ transcript?: string; session_id?: string; auto_sent?: boolean }>(
        "caelus://voice-transcript",
        (ev) => {
          if (cancelled) return;
          const p = ev.payload || {};
          if (!p.auto_sent) return;
          const text = String(p.transcript || "").trim();
          if (!text) return;
          const userMsg: ChatMessage = {
            id: `vuser_${Date.now()}`,
            role: "user",
            content: text,
            timestamp: "Just now",
          };
          appendVoiceMessage(p.session_id, userMsg);
        },
      ).then((fn) => {
        if (cancelled) fn();
        else unlistenTranscript = fn;
      });

      listen<{ reply?: string; session_id?: string }>(
        "caelus://voice-reply",
        (ev) => {
          if (cancelled) return;
          const p = ev.payload || {};
          const text = String(p.reply || "").trim();
          if (!text) return;
          const asstMsg: ChatMessage = {
            id: `vasst_${Date.now()}`,
            role: "assistant",
            content: text,
            timestamp: "Just now",
          };
          appendVoiceMessage(p.session_id, asstMsg);
        },
      ).then((fn) => {
        if (cancelled) fn();
        else unlistenReply = fn;
      });
      listen<{ state?: string; error?: string; stage?: string; session_id?: string }>(
        "caelus://voice-state",
        (ev) => {
          if (cancelled) return;
          const p = ev.payload || {};
          if (p.state !== "error") return;
          const errText = String(p.error || "Voice turn failed.").trim();
          const stageLabel = p.stage ? ` (${p.stage})` : "";
          setSpeechBubbleText(`Voice error${stageLabel}: ${errText}`);
          appendVoiceMessage(p.session_id, {
            id: `verr_${Date.now()}`,
            role: "assistant",
            content: `Voice error${stageLabel}: ${errText}`,
            timestamp: "Just now",
          });
        },
      ).then((fn) => {
        if (cancelled) fn();
        else unlistenVoiceState = fn;
      });
    });
    return () => {
      cancelled = true;
      unlistenTranscript?.();
      unlistenReply?.();
      unlistenVoiceState?.();
    };
  }, []);

  useEffect(() => {
    if (!daemonConnected) return;
    let cancelled = false;
    fetchWorkspaceFiles(1000).then((files) => {
      if (!cancelled && files.length > 0) {
        setWorkspaceFiles(files);
      }
    });
    return () => {
      cancelled = true;
    };
  }, [daemonConnected]);

  useEffect(() => {
    if (commandPaletteOpen && daemonConnected && workspaceFiles.length === 0) {
      fetchWorkspaceFiles(1000).then((files) => {
        if (files.length > 0) setWorkspaceFiles(files);
      });
    }
  }, [commandPaletteOpen, daemonConnected, workspaceFiles.length]);

  useEffect(() => {
    checkHealth();
    const timer = setInterval(() => {
      if (typeof document === "undefined" || !document.hidden) {
        checkHealth();
      }
    }, 5000);
    const onVisibility = () => {
      if (!document.hidden) {
        checkHealth();
      }
    };
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, []);

  // Global Keyboard Shortcuts (Ctrl+Space for Companion, Ctrl+\ for Sidebar, Esc for interrupt)
  useEffect(() => {
    const handleGlobalKeyDown = (e: KeyboardEvent) => {
      if (e.altKey || e.getModifierState("AltGraph")) return;
      if (e.ctrlKey && e.code === "Space") {
        e.preventDefault();
        setCompanionVisible((prev) => !prev);
      } else if (e.ctrlKey && (e.key === "k" || e.key === "K")) {
        e.preventDefault();
        setCommandPaletteOpen((prev) => !prev);
      } else if (e.ctrlKey && e.key === ",") {
        e.preventDefault();
        setSettingsOpen((prev) => !prev);
      } else if (e.ctrlKey && e.key === "\\") {
        e.preventDefault();
        setSidebarCollapsed((prev) => !prev);
      } else if (e.ctrlKey && (e.key === "i" || e.key === "I")) {
        e.preventDefault();
        setInspectorOpen((prev) => !prev);
      } else if (e.ctrlKey && e.shiftKey && (e.key === "d" || e.key === "D")) {
        e.preventDefault();
        setDevMode((prev) => !prev);
      } else if (e.key === "Escape") {
        if (commandPaletteOpen) {
          e.preventDefault();
          setCommandPaletteOpen(false);
        } else if (settingsOpen) {
          e.preventDefault();
          setSettingsOpen(false);
        } else if (guideOpen) {
          e.preventDefault();
          setGuideOpen(false);
        } else if (isGenerating) {
          handleInterruptStream();
        }
      }
    };

    window.addEventListener("keydown", handleGlobalKeyDown);
    return () => window.removeEventListener("keydown", handleGlobalKeyDown);
  }, [isGenerating, commandPaletteOpen, settingsOpen, guideOpen]);

  const turnCancelledRef = useRef(false);

  // Turn Dispatch over Named Pipe
  const handleSendMessage = async (
    text: string,
    roleOverride?: SpecialistRoleId,
    imageDataUrl?: string,
    chatModeOverride?: "chat" | "project",
  ): Promise<boolean> => {
    const targetThreadId = activeThreadIdRef.current;
    const targetThread = threadsRef.current.find((t) => t.id === targetThreadId);
    const effectiveChatMode: "chat" | "project" =
      chatModeOverride ?? (targetThread?.mode === "project" ? "project" : "chat");
    const effectiveWorkspaceRoot =
      effectiveChatMode === "project" ? targetThread?.workspaceRoot : undefined;
    activeTurnThreadIdRef.current = targetThreadId;
    turnCancelledRef.current = false;
    setStreamingText("");
    setStreamingStatus("");
    setLoadingModel(null);
    setStreamingTraces([]);
    setStreamingFailoverProvider(null);
    setStreamingThreadId(targetThreadId);

    const userMsg: ChatMessage = {
      id: `usr_${Date.now()}`,
      role: "user",
      content: text,
      timestamp: "Just now",
    };
    setThreads((prevThreads) => {
      const nextThreads = prevThreads.map((t) => {
        if (t.id !== targetThreadId) return t;
        const nextMsgs = [...t.messages, userMsg];
        const firstUser = nextMsgs.find((m) => m.role === "user");
        const nextTitle = firstUser
          ? firstUser.content.slice(0, 36) + (firstUser.content.length > 36 ? "..." : "")
          : t.title;
        const hadUser = t.messages.some((m) => m.role === "user");
        const nextMode = effectiveChatMode === "project" ? "project" : (t.mode || "chat");
        return {
          ...t,
          title: nextTitle,
          mode: nextMode,
          companion: hadUser ? t.companion : characterFamilyRef.current,
          updatedAt: Date.now(),
          messages: nextMsgs,
        };
      });
      persistThreads(nextThreads);
      return nextThreads;
    });

    setIsGenerating(true);
    setCompanionState("THINKING");
    setSpeechBubbleText(`Processing turn: "${text}"`);
    setShowSpeechBubble(true);

    const myTurnSeq = ++activeTurnSeqRef.current;
    const collectedTraces: ToolTraceEntry[] = [];
    const collectedNotices: string[] = [];
    const collectedCitations: Array<{ id?: string; category?: string; trust_tier: string; source_url?: string | null }> = [];
    let failoverProviderUsed: string | null = null;
    let unlistenTurnEvent: (() => void) | undefined;
    let unlistenStreamDelta: (() => void) | undefined;

    try {
      if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
        const { invoke } = await import("@tauri-apps/api/core");
        const { listen } = await import("@tauri-apps/api/event");
        unlistenStreamDelta = await listen<{
          delta?: string;
          sessionId?: string;
          ephemeral?: boolean;
        }>("caelus://stream-delta", (ev) => {
          if (activeTurnSeqRef.current !== myTurnSeq) return;
          const p = ev.payload;
          if (!p || p.ephemeral) return;
          if (p.sessionId && p.sessionId !== targetThreadId) return;
          if (p.delta) {
            setLoadingModel(null);
            setStreamingText((prev) => prev + p.delta);
          }
        });
        unlistenTurnEvent = await listen<{
          event?: string;
          tool?: string;
          call_id?: string;
          status?: string;
          notice?: boolean;
          summary?: string;
          duration_ms?: number | null;
          is_cached?: boolean;
          is_error?: boolean;
          failover_provider?: string | null;
          metrics?: { trust_tier?: string; source_url?: string };
          citations?: Array<{ id?: string; category?: string; trust_tier: string; source_url?: string | null }>;
          sessionId?: string;
          ephemeral?: boolean;
        }>("caelus://turn-event", (ev) => {
          if (activeTurnSeqRef.current !== myTurnSeq) return;
          const p = ev.payload;
          if (!p || p.ephemeral) return;
          if (p.sessionId && p.sessionId !== targetThreadId) return;
          if (p.event === "reset") {
            setLoadingModel(null);
            setStreamingText("");
            if (p.failover_provider) {
              failoverProviderUsed = p.failover_provider;
              setStreamingFailoverProvider(failoverProviderUsed);
              setStreamingStatus(`Failing over to ${failoverProviderUsed}...`);
            } else {
              setStreamingStatus("Refining response...");
            }
          } else if (p.event === "status" && p.status) {
            setStreamingStatus(p.status);
            if (p.notice && !collectedNotices.includes(p.status)) {
              collectedNotices.push(p.status);
            }
          } else if (p.event === "model_loading") {
            setStreamingStatus((p as { message?: string }).message || "Waking up the local model...");
            setLoadingModel((p as { model?: string }).model || "");
          } else if (p.event === "cancelled") {
            turnCancelledRef.current = true;
          } else if (p.event === "provenance" && Array.isArray(p.citations)) {
            for (const c of p.citations) {
              collectedCitations.push(c);
            }
          } else if (p.event === "tool_requested" && p.tool) {
            setStreamingStatus(`Executing ${p.tool}...`);
          } else if (p.event === "tool_executed" && p.tool) {
            const rawSummary = typeof p.summary === "string" ? p.summary : "";
            const cappedSummary = rawSummary.length > 512 ? `${rawSummary.slice(0, 509)}...` : rawSummary;
            const traceObj: ToolTraceEntry = {
              toolName: p.tool,
              callId: p.call_id,
              status: p.is_error || p.status === "failed" ? "failed" : "completed",
              summary: cappedSummary,
              durationMs: p.duration_ms ?? null,
              isCached: !!p.is_cached,
              trustTier: p.metrics?.trust_tier,
              sourceUrl: p.metrics?.source_url ?? null,
            };
            collectedTraces.push(traceObj);
            setStreamingTraces([...collectedTraces]);
            if (p.metrics?.trust_tier && !p.is_error && p.status !== "failed") {
              collectedCitations.push({
                category: p.tool,
                trust_tier: p.metrics.trust_tier,
                source_url: p.metrics.source_url ?? null,
              });
            }
          }
        });
        setCompanionState("TEXT_STREAMING");
        const effectiveRole = roleOverride ?? specialistRole;
        const reply = await invoke<string>("send_prompt", {
          prompt: text,
          companionId: characterFamilyRef.current,
          roleId: effectiveRole,
          sessionId: targetThreadId,
          ephemeral: false,
          imageDataUrl: imageDataUrl || undefined,
          chatMode: effectiveChatMode,
          workspaceRoot: effectiveWorkspaceRoot,
        });
        if (activeTurnSeqRef.current !== myTurnSeq) return false;
        const wasCancelled = turnCancelledRef.current;
        setCompanionState(wasCancelled ? "IDLE" : "SUCCESS");
        const allToolsFailed =
          collectedTraces.length > 0 && collectedTraces.every((tr) => tr.status === "failed");
        const asstMsg: ChatMessage = {
          id: `asst_${Date.now()}`,
          role: "assistant",
          companion: characterFamilyRef.current,
          content: reply || (wasCancelled ? "Turn cancelled by operator." : ""),
          timestamp: "Just now",
          isInterrupted: wasCancelled,
          failoverProvider: failoverProviderUsed,
          traces: collectedTraces.length > 0 ? [...collectedTraces] : undefined,
          notices: collectedNotices.length > 0 ? [...collectedNotices] : undefined,
          citations:
            !wasCancelled && !allToolsFailed && collectedCitations.length > 0
              ? [...collectedCitations]
              : undefined,
        };
        setThreads((prevThreads) => {
          const nextThreads = prevThreads.map((t) =>
            t.id === targetThreadId
              ? { ...t, updatedAt: Date.now(), messages: [...t.messages, asstMsg] }
              : t,
          );
          persistThreads(nextThreads);
          return nextThreads;
        });
        if (!wasCancelled) {
          setSpeechBubbleText(reply.slice(0, 100) + (reply.length > 100 ? "..." : ""));
          setTimeout(() => setCompanionState("IDLE"), 2000);
        }
      } else {
        // Simulated local dev response
        setTimeout(() => {
          setCompanionState("TEXT_STREAMING");
          const reply = `Acknowledged: "${text}". Turn executed by local intelligence runtime.`;
          setMessages((prev) => [
            ...prev,
            {
              id: `asst_${Date.now()}`,
              role: "assistant",
              content: reply,
              timestamp: "Just now",
            },
          ]);
          setSpeechBubbleText(reply);
          setCompanionState("SUCCESS");
          setTimeout(() => setCompanionState("IDLE"), 2500);
        }, 1200);
      }
      return true;
    } catch (err) {
      if (activeTurnSeqRef.current !== myTurnSeq) return false;
      const errText = `Could not complete response: ${String(err)}`;
      setCompanionState("ERROR");
      setSpeechBubbleText(errText);
      const errMsg: ChatMessage = {
        id: `err_${Date.now()}`,
        role: "assistant",
        content: errText,
        timestamp: "Just now",
      };
      setThreads((prevThreads) => {
        const nextThreads = prevThreads.map((t) =>
          t.id === targetThreadId
            ? { ...t, updatedAt: Date.now(), messages: [...t.messages, errMsg] }
            : t,
        );
        persistThreads(nextThreads);
        return nextThreads;
      });
      return false;
    } finally {
      if (unlistenTurnEvent) unlistenTurnEvent();
      if (unlistenStreamDelta) unlistenStreamDelta();
      if (activeTurnSeqRef.current === myTurnSeq) {
        activeTurnThreadIdRef.current = null;
        setStreamingText("");
        setStreamingStatus("");
        setLoadingModel(null);
        setStreamingTraces([]);
        setStreamingFailoverProvider(null);
        setStreamingThreadId(null);
        setIsGenerating(false);
      }
    }
  };

  // Duplex Pipe Turn Interrupt Handler
  const handleInterruptStream = async () => {
    if (!isGenerating) return;
    const targetCancelSid = activeTurnThreadIdRef.current || activeThreadIdRef.current || "desktop-client";
    turnCancelledRef.current = true;
    setIsGenerating(false);
    setLoadingModel(null);
    setCompanionState("IDLE");
    setSpeechBubbleText("Turn cancelled by operator.");
    setShowSpeechBubble(true);
    if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
      try {
        const { invoke } = await import("@tauri-apps/api/core");
        await invoke("cancel_turn", { sessionId: targetCancelSid });
      } catch {}
    }
  };

  // Companion State Change Handler
  const handleOrbClick = () => {
    const states: CompanionVisualState[] = [
      "IDLE",
      "LISTENING",
      "THINKING",
      "TEXT_STREAMING",
      "AUDIO_SPEAKING",
      "WORKING",
      "WAITING",
      "APPROVAL",
      "SUCCESS",
      "ERROR",
    ];
    const nextIdx = (states.indexOf(companionState) + 1) % states.length;
    const nextState = states[nextIdx];
    setCompanionState(nextState);

    const speechMap: Record<CompanionVisualState, string> = {
      IDLE: "Observing desktop state. Core ready.",
      LISTENING: "Listening for your voice...",
      THINKING: "Thinking through your request...",
      TEXT_STREAMING: "Responding...",
      AUDIO_SPEAKING: "Speaking response...",
      WORKING: "Working on a task step...",
      WAITING: "Waiting for tool result...",
      APPROVAL: "Sensitive action authorization required. Awaiting clearance.",
      SUCCESS: "Cognitive workflow completed cleanly.",
      ERROR: "Anomaly detected in execution pipeline.",
    };
    setSpeechBubbleText(speechMap[nextState]);
    setShowSpeechBubble(true);

    if (import.meta.env.DEV && nextState === "APPROVAL") {
      triggerSampleApproval();
    }
  };

  const triggerSampleApproval = () => {
    if (!import.meta.env.DEV) return;
    const sample: ApprovalRequest = {
      id: "req_sec_8019",
      tool_name: "caelus.security.filesystem.write_restricted",
      reason: "Agent requested modification of configuration file outside permitted workspace boundary.",
      parameters: {
        target_path: "D:\\PROJECTS\\CAELUS\\config.json",
        operation: "OVERWRITE",
        bytes: 1420,
        content_hash: "sha256:7f83b1657ff1fc53b92dc18148a1d65dfc2d4b1fa3d677284addd200126d9069",
      },
      risk_level: "HIGH",
    };
    setApprovalQueue((prev) => (prev.some((q) => q.id === sample.id) ? prev : [...prev, sample]));
  };

  const handleSelectFamily = async (fam: CharacterFamily) => {
    characterFamilyRef.current = fam;
    setCharacterFamily(fam);
    syncEmptyThreadGreeting(fam);
    try {
      localStorage.setItem("caelus_character_family", fam);
      if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
        const { invoke } = await import("@tauri-apps/api/core");
        await invoke("broadcast_character_family", { family: fam });
      }
    } catch (e) {
      console.warn("broadcast_character_family notice:", e);
    }
  };

  const handleApproveAction = async (
    id?: string,
    decision: "allow_once" | "allow_session" = "allow_once",
    doubleConfirmed = false,
  ) => {
    const targetId = id || approvalRequest?.id || "";
    if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window && targetId) {
      try {
        const { invoke } = await import("@tauri-apps/api/core");
        await invoke("submit_security_approval", {
          id: targetId,
          decision,
          approved: true,
          doubleConfirmed,
        });
      } catch (err) {
        const msg = `Approval RPC failed: ${String(err)}`;
        setApprovalQueue((prev) => prev.filter((item) => item.id !== targetId));
        setCompanionState("IDLE");
        setSpeechBubbleText(msg);
        setShowSpeechBubble(true);
        setProactiveToast({ title: "Security Approval Error", body: msg });
        return;
      }
    }
    setApprovalQueue((prev) => prev.filter((item) => item.id !== targetId));
    setCompanionState("IDLE");
    setSpeechBubbleText(
      decision === "allow_session"
        ? "Session allowance granted. Execution proceeding inside sandbox."
        : "Action approved. Execution proceeding inside Profile B container."
    );
    setShowSpeechBubble(true);
  };

  const handleDenyAction = async (id?: string) => {
    const targetId = id || approvalRequest?.id || "";
    let rpcError: string | null = null;
    if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window && targetId) {
      try {
        const { invoke } = await import("@tauri-apps/api/core");
        await invoke("submit_security_approval", { id: targetId, decision: "deny", approved: false });
      } catch (err) {
        rpcError = `Denial RPC failed: ${String(err)}`;
      }
    }
    setApprovalQueue((prev) => prev.filter((item) => item.id !== targetId));
    setCompanionState("IDLE");
    if (rpcError) {
      setSpeechBubbleText(rpcError);
      setProactiveToast({ title: "Security Denial Error", body: rpcError });
    } else {
      setSpeechBubbleText("Action explicitly denied by operator. Operation halted.");
    }
    setShowSpeechBubble(true);
  };

  return (
    <div className="caelus-app-root">
      {/* Global Application Header */}
      <Header
        activeRoute={activeRoute}
        daemonConnected={daemonConnected}
        gatewayPolicy={gatewayPolicy}
        telemetry={telemetry}
        companionVisible={companionVisible}
        onToggleCompanion={() => setCompanionVisible(!companionVisible)}
        onOpenCommandPalette={() => setCommandPaletteOpen(true)}
        inspectorOpen={inspectorOpen}
        onToggleInspector={() => setInspectorOpen(!inspectorOpen)}
        quarantineMode={quarantineMode}
        quarantineReason={quarantineReason}
        quarantineError={quarantineError}
        quarantineBusy={quarantineBusy}
        onClearQuarantine={async () => {
          setQuarantineBusy(true);
          setQuarantineError("");
          try {
            if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
              const { invoke } = await import("@tauri-apps/api/core");
              await invoke("set_quarantine_mode", { enabled: false });
              setQuarantineMode(false);
              setQuarantineReason("");
            }
          } catch (err) {
            setQuarantineError(String(err));
          } finally {
            setQuarantineBusy(false);
          }
        }}
      />

      {/* Main Workspace Chassis */}
      <div className="dashboard-main-body">
        <Sidebar
          activeRoute={activeRoute}
          onRouteChange={(r) => {
            if (r === "automations") setUnreadAlerts(0);
            setActiveRoute(r);
          }}
          collapsed={sidebarCollapsed}
          onToggleCollapse={() => setSidebarCollapsed(!sidebarCollapsed)}
          selectedFamily={characterFamily}
          onSelectFamily={handleSelectFamily}
          unreadAlerts={unreadAlerts}
          onOpenSettings={() => openSettings("general")}
          onOpenGuide={() => setGuideOpen(true)}
          daemonCommit={daemonCommit}
          daemonStartedAt={daemonStartedAt}
        />

        {/* Dynamic Route Viewport (4 Calm Destinations) */}
        <main className="dashboard-viewport">
          {proactiveToast && (
            <div
              className="card-cockpit"
              style={{
                margin: "10px 24px 0",
                padding: "10px 14px",
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                gap: "12px",
                borderColor: "rgba(56, 189, 248, 0.45)",
              }}
            >
              <div>
                <strong style={{ fontSize: "13px" }}>{proactiveToast.title}</strong>
                {proactiveToast.body && (
                  <span style={{ fontSize: "12.5px", color: "var(--text-secondary)", marginLeft: "8px" }}>
                    {proactiveToast.body}
                  </span>
                )}
              </div>
              <div style={{ display: "flex", gap: "8px" }}>
                <button
                  type="button"
                  className="noir-btn-primary"
                  style={{ padding: "5px 12px", fontSize: "12px" }}
                  onClick={() => {
                    setProactiveToast(null);
                    setUnreadAlerts(0);
                    setActiveRoute("automations");
                  }}
                >
                  View
                </button>
                <button
                  type="button"
                  className="noir-btn-secondary"
                  style={{ padding: "5px 10px", fontSize: "12px" }}
                  onClick={() => setProactiveToast(null)}
                >
                  Dismiss
                </button>
              </div>
            </div>
          )}

          {activeRoute === "chat" && (
            <ConversationPage
              messages={messages}
              onSendMessage={handleSendMessage}
              isGenerating={isGenerating && streamingThreadId === activeThreadId}
              streamingText={streamingThreadId === activeThreadId ? streamingText : ""}
              streamingStatus={streamingThreadId === activeThreadId ? streamingStatus : ""}
              loadingModel={streamingThreadId === activeThreadId ? loadingModel : null}
              streamingTraces={streamingThreadId === activeThreadId ? streamingTraces : []}
              streamingFailoverProvider={streamingThreadId === activeThreadId ? streamingFailoverProvider : null}
              onInterruptStream={handleInterruptStream}
              userSid={userSid}
              threads={threads}
              activeThreadId={activeThreadId}
              onSelectThread={handleSelectThread}
              onNewThread={handleNewThread}
              onNewProjectThread={() => void handleNewProjectThread()}
              onChangeProjectFolder={(tid) => void handleChangeProjectFolder(tid)}
              onDeleteThread={handleDeleteThread}
              selectedFamily={characterFamily}
              onSelectFamily={handleSelectFamily}
              activeRole={specialistRole}
              onSelectRole={handleSelectRole}
              workspaceFiles={workspaceFiles}
              pendingFileInsert={pendingFileInsert}
              onConsumePendingFileInsert={() => setPendingFileInsert(null)}
              daemonConnected={daemonConnected}
              gatewayPolicy={gatewayPolicy}
              onOpenModelsSettings={() => openSettings("models")}
              onOpenKnowledge={() => setActiveRoute("knowledge")}
              onOpenTasks={() => setActiveRoute("tasks")}
            />
          )}

          {activeRoute === "knowledge" && (
            <KnowledgePage
              daemonConnected={daemonConnected}
              sessionId={activeThreadId || "desktop-client"}
              activeTab={knowledgeTab}
              onSelectTab={setKnowledgeTab}
              onAskAboutNote={(prompt) => {
                setActiveRoute("chat");
                void handleSendMessage(prompt);
              }}
            />
          )}

          {activeRoute === "tasks" && (
            <TasksProjectsPage
              activeTab={tasksTab}
              onSelectTab={setTasksTab}
              workspaceFiles={workspaceFiles}
              onSelectFile={(path) => {
                setPendingFileInsert(path);
                setActiveRoute("chat");
              }}
              onRunBuildCommand={(prompt) => {
                handleSelectRole("architect");
                setActiveRoute("chat");
                void handleSendMessage(prompt, "architect", undefined, "project");
              }}
            />
          )}

          {activeRoute === "automations" && (
            <IntegrationsPage daemonConnected={daemonConnected} initialTab="proactive" />
          )}
        </main>

        {/* Contextual Right Inspector (300px) */}
        <ContextualInspector
          activeRoute={activeRoute}
          selectedFamily={characterFamily}
          daemonConnected={daemonConnected}
          userSid={userSid}
          gatewayPolicy={gatewayPolicy}
          isOpen={inspectorOpen}
          onClose={() => setInspectorOpen(false)}
        />
      </div>

      {/* Floating Companion Entity (Surface B - Web Preview Fallback) */}
      {companionVisible && (typeof window === "undefined" || !("__TAURI_INTERNALS__" in window)) && (
        <div
          className="companion-floating-anchor"
          style={{ opacity: companionOpacity / 100 }}
        >
          <CompanionOrb
            state={companionState}
            characterFamily={characterFamily}
            onClick={handleOrbClick}
            onDoubleClick={() => setActiveRoute("chat")}
          />

          {showSpeechBubble && (
            <SpeechBubble
              text={speechBubbleText}
              onDismiss={() => setShowSpeechBubble(false)}
            />
          )}
        </div>
      )}

      {/* State Switcher for Manual Testing (Debug Mode: Ctrl+Shift+D) */}
      {devMode && (
        <StateSelector
          activeState={companionState}
          onSelectState={(s) => {
            setCompanionState(s);
            if (import.meta.env.DEV && s === "APPROVAL") triggerSampleApproval();
          }}
        />
      )}

      {/* Security Action Clearance Terminal */}
      {approvalRequest && (
        <SecurityClearanceModal
          key={approvalRequest.id}
          request={approvalRequest}
          onApprove={handleApproveAction}
          onDeny={handleDenyAction}
        />
      )}

      {/* Guided First-Run Onboarding Pages */}
      {showOnboarding && (
        <OnboardingFlow
          initialState={onboardingState}
          bootDiag={daemonBootDiag}
          isTauri={typeof window !== "undefined" && "__TAURI_INTERNALS__" in window}
          onRetryHealth={checkHealth}
          canCancel={Boolean(onboardingState?.onboarding_completed)}
          onCancel={() => setShowOnboarding(false)}
          onCompleted={(updated) => {
            setOnboardingState(updated);
            setUserName(updated.user_name || "");
            setGatewayPolicy(updated.gateway_policy || "local_only");
            try { localStorage.setItem("caelus_onboarding_completed", "1"); } catch {}
            if (updated.active_companion && ["satura", "luna", "orbita", "thena"].includes(updated.active_companion)) {
              setCharacterFamily(updated.active_companion as CharacterFamily);
            }
            setShowOnboarding(false);
            void checkHealth();
          }}
        />
      )}

      {/* Cybernetic Command Palette Modal (Ctrl+K) */}
      <CommandPaletteModal
        isOpen={commandPaletteOpen}
        onClose={() => setCommandPaletteOpen(false)}
        onNavigate={(r) => setActiveRoute(r)}
        onOpenSettings={(cat) => openSettings(cat || "general")}
        onOpenGuide={() => setGuideOpen(true)}
        onSelectFamily={handleSelectFamily}
        onToggleInspector={() => setInspectorOpen(!inspectorOpen)}
        onToggleSidebar={() => setSidebarCollapsed(!sidebarCollapsed)}
        workspaceFiles={workspaceFiles}
        onSelectFile={(filePath) => {
          setPendingFileInsert(filePath);
          setActiveRoute("chat");
        }}
        onSummonCompanion={async () => {
          if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
            try {
              const { invoke } = await import("@tauri-apps/api/core");
              await invoke("toggle_companion");
            } catch {}
          } else {
            setCompanionVisible(!companionVisible);
          }
        }}
      />

      {/* Unified Searchable Settings Modal/Drawer (Ctrl+,) */}
      {settingsOpen && (
        <div
          style={{
            position: "fixed",
            inset: 0,
            zIndex: 900,
            background: "rgba(3, 6, 14, 0.72)",
            backdropFilter: "blur(10px)",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            padding: "24px",
          }}
          onClick={(e) => {
            if (e.target === e.currentTarget) setSettingsOpen(false);
          }}
        >
          <div
            style={{
              width: "min(1100px, 94vw)",
              height: "min(780px, 88vh)",
              background: "var(--bg-deep)",
              border: "1px solid var(--border-medium)",
              borderRadius: "16px",
              overflow: "hidden",
              boxShadow: "0 24px 64px rgba(0, 0, 0, 0.65)",
            }}
          >
            <SettingsPage
              userSid={userSid}
              selectedFamily={characterFamily}
              onSelectFamily={handleSelectFamily}
              companionOpacity={companionOpacity}
              onChangeOpacity={setCompanionOpacity}
              animationIntensity={animationIntensity}
              onChangeIntensity={setAnimationIntensity}
              theme={theme}
              onChangeTheme={setTheme}
              userName={userName}
              onOpenOnboarding={() => {
                setSettingsOpen(false);
                setShowOnboarding(true);
              }}
              daemonConnected={daemonConnected}
              gatewayPolicy={gatewayPolicy}
              onUpdateGatewayPolicy={(p) => setGatewayPolicy(p)}
              activeRole={specialistRole}
              onSelectRole={handleSelectRole}
              sessionId={activeThreadId || "desktop-client"}
              mutexHeld={mutexHeld}
              auditLocked={auditLocked}
              shadowRules={shadowRules}
              onRecheckHealth={checkHealth}
              onWorkspaceChanged={() => void refreshWorkspaceFiles()}
              initialCategory={settingsCategory}
              onClose={() => setSettingsOpen(false)}
              onRestored={async () => {
                try {
                  if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
                    const { invoke } = await import("@tauri-apps/api/core");
                    const res = await invoke<{ quarantine_mode?: boolean; quarantine_reason?: string }>("get_daemon_health");
                    setQuarantineMode(Boolean(res.quarantine_mode));
                    setQuarantineReason(res.quarantine_reason || "");
                  }
                } catch {}
              }}
            />
          </div>
        </div>
      )}

      {/* Help & Guide Drawer */}
      {guideOpen && (
        <div
          style={{
            position: "fixed",
            inset: 0,
            zIndex: 900,
            background: "rgba(3, 6, 14, 0.72)",
            backdropFilter: "blur(10px)",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            padding: "24px",
          }}
          onClick={(e) => {
            if (e.target === e.currentTarget) setGuideOpen(false);
          }}
        >
          <div
            style={{
              width: "min(980px, 92vw)",
              height: "min(760px, 86vh)",
              background: "var(--bg-deep)",
              border: "1px solid var(--border-medium)",
              borderRadius: "16px",
              overflowY: "auto",
              position: "relative",
              boxShadow: "0 24px 64px rgba(0, 0, 0, 0.65)",
            }}
          >
            <button
              type="button"
              className="noir-btn-secondary"
              onClick={() => setGuideOpen(false)}
              style={{ position: "sticky", top: "14px", float: "right", margin: "14px 16px 0 0", zIndex: 2 }}
            >
              Close (Esc)
            </button>
            <GuidePage
              onNavigate={(r) => {
                setGuideOpen(false);
                setActiveRoute(r);
              }}
              onOpenSettings={(cat) => {
                setGuideOpen(false);
                openSettings(cat || "general");
              }}
            />
          </div>
        </div>
      )}
    </div>
  );
}
