import { Suspense, lazy, useState, useEffect, useRef } from "react";
import "./App.css";
import { Sidebar, DashboardRoute } from "./components/dashboard/Sidebar";
import { Header, TelemetrySnapshot } from "./components/dashboard/Header";
import { ConversationPage, ChatMessage, ChatThread, ToolTraceEntry } from "./components/dashboard/pages/ConversationPage";
import { fetchWorkspaceFiles } from "./utils/fileIndex";
import { SwarmTaskPayload, formatSwarmResultMarkdown } from "./utils/swarmCommand";
import type { ShadowRuleItem } from "./components/dashboard/pages/ObservatoryPage";
import type { SpecialistRoleId } from "./components/dashboard/pages/AgentsPage";
import type { SettingsCategory } from "./components/dashboard/pages/SettingsPage";
import type { KnowledgeTab } from "./components/dashboard/pages/KnowledgePage";
import type { TasksTab } from "./components/dashboard/pages/TasksProjectsPage";
import { IntegrationsPage } from "./components/dashboard/pages/IntegrationsPage";
import {
  SwarmProgressStrip,
  INITIAL_SWARM_STATE,
  SwarmProgressEventPayload,
  SwarmProgressState,
  applySwarmProgressEvent,
  dismissSwarmState,
} from "./components/dashboard/SwarmProgressStrip";
import { CompanionOrb, CompanionVisualState } from "./components/companion/CompanionOrb";
import { SpeechBubble } from "./components/companion/SpeechBubble";
import { StateSelector } from "./components/companion/StateSelector";
import type { ApprovalRequest } from "./components/modals/SecurityClearanceModal";
import { CharacterFamily } from "./components/characters/CelestialCharacters";
import type { OnboardingStatePayload } from "./components/onboarding/OnboardingFlow";

const SettingsPage = lazy(() =>
  import("./components/dashboard/pages/SettingsPage").then((m) => ({ default: m.SettingsPage })),
);
const GuidePage = lazy(() =>
  import("./components/dashboard/pages/GuidePage").then((m) => ({ default: m.GuidePage })),
);
const KnowledgePage = lazy(() =>
  import("./components/dashboard/pages/KnowledgePage").then((m) => ({ default: m.KnowledgePage })),
);
const TasksProjectsPage = lazy(() =>
  import("./components/dashboard/pages/TasksProjectsPage").then((m) => ({ default: m.TasksProjectsPage })),
);
const ContextualInspector = lazy(() =>
  import("./components/dashboard/ContextualInspector").then((m) => ({ default: m.ContextualInspector })),
);
const SecurityClearanceModal = lazy(() =>
  import("./components/modals/SecurityClearanceModal").then((m) => ({ default: m.SecurityClearanceModal })),
);
const CommandPaletteModal = lazy(() =>
  import("./components/modals/CommandPaletteModal").then((m) => ({ default: m.CommandPaletteModal })),
);
const OnboardingFlow = lazy(() =>
  import("./components/onboarding/OnboardingFlow").then((m) => ({ default: m.OnboardingFlow })),
);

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
  const [swarmState, setSwarmState] = useState<SwarmProgressState>(INITIAL_SWARM_STATE);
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
  const [speechBubbleText, setSpeechBubbleText] = useState("");
  const [showSpeechBubble, setShowSpeechBubble] = useState(false);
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
  const streamingTextRef = useRef("");
  const streamingRafRef = useRef<number | null>(null);
  const cancelStreamingRaf = () => {
    if (streamingRafRef.current !== null) {
      cancelAnimationFrame(streamingRafRef.current);
      streamingRafRef.current = null;
    }
  };
  const flushStreamingText = () => {
    cancelStreamingRaf();
    setStreamingText(streamingTextRef.current);
  };
  const resetStreamingText = () => {
    cancelStreamingRaf();
    streamingTextRef.current = "";
    setStreamingText("");
  };
  const queueStreamingDelta = (delta: string) => {
    streamingTextRef.current += delta;
    if (streamingRafRef.current !== null) return;
    streamingRafRef.current = requestAnimationFrame(() => {
      streamingRafRef.current = null;
      setStreamingText(streamingTextRef.current);
    });
  };
  useEffect(() => () => cancelStreamingRaf(), []);
  const [streamingStatus, setStreamingStatus] = useState("");
  const [loadingModel, setLoadingModel] = useState<string | null>(null);
  const [streamingTraces, setStreamingTraces] = useState<ToolTraceEntry[]>([]);
  const [streamingFailoverProvider, setStreamingFailoverProvider] = useState<string | null>(null);
  const [streamingThreadId, setStreamingThreadId] = useState<string | null>(null);
  const [userName, setUserName] = useState("");
  const [onboardingState, setOnboardingState] = useState<OnboardingStatePayload | null>(null);
  const [showOnboarding, setShowOnboarding] = useState(false);
  const [onboardingLoaded, setOnboardingLoaded] = useState(false);
  const onboardingLoadedRef = useRef(false);
  const healthInFlightRef = useRef(false);
  useEffect(() => {
    if (onboardingLoaded) onboardingLoadedRef.current = true;
  }, [onboardingLoaded]);
  const [daemonBootDiag, setDaemonBootDiag] = useState<{ status: string; error?: string | null; pid?: number | null; interpreter?: string | null } | null>(null);
  const [daemonCommit, setDaemonCommit] = useState("");
  const [daemonVersion, setDaemonVersion] = useState<string | null>(null);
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

  const applyThreadsUpdate = (
    updater: (prev: ChatThread[]) => ChatThread[],
    shouldPersist = true,
  ): ChatThread[] => {
    const prev = threadsRef.current;
    const next = updater(prev);
    if (next === prev) return prev;
    threadsRef.current = next;
    setThreads(next);
    if (shouldPersist) persistThreads(next);
    return next;
  };

  const syncEmptyThreadGreeting = (fam: CharacterFamily) => {
    const tid = activeThreadIdRef.current;
    applyThreadsUpdate((prevThreads) => {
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
      return changed ? nextThreads : prevThreads;
    });
  };

  const setMessages = (updater: ChatMessage[] | ((prev: ChatMessage[]) => ChatMessage[])) => {
    const targetTid = activeThreadIdRef.current;
    const curFam = characterFamilyRef.current;
    applyThreadsUpdate((prevThreads) =>
      prevThreads.map((t) => {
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
      }),
    );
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
    applyThreadsUpdate((prev) => [fresh, ...prev], false);
    activeThreadIdRef.current = fresh.id;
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
    applyThreadsUpdate((prev) => [fresh, ...prev], false);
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
      applyThreadsUpdate((prev) =>
        prev.map((t) => {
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
        }),
      );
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
    if (found?.mode === "project" && specialistRole !== "architect") {
      handleSelectRole("architect");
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
    const remaining = threadsRef.current.filter((t) => t.id !== threadId);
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
      threadsRef.current = [fresh];
      setThreads([fresh]);
      activeThreadIdRef.current = fresh.id;
      setActiveThreadId(fresh.id);
      try {
        localStorage.removeItem("caelus_chat_threads");
      } catch {}
      return;
    }
    threadsRef.current = remaining;
    setThreads(remaining);
    if (activeThreadIdRef.current === threadId) {
      activeThreadIdRef.current = remaining[0].id;
      setActiveThreadId(remaining[0].id);
    }
    persistThreads(remaining);
  };

  const handleClearThread = async (threadId?: string) => {
    const targetId = threadId || activeThreadIdRef.current;
    if (!targetId) return;
    if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
      try {
        const { invoke } = await import("@tauri-apps/api/core");
        await invoke("clear_session", { sessionId: targetId });
      } catch {}
    }
    applyThreadsUpdate((prev) =>
      prev.map((t) => {
        if (t.id !== targetId) return t;
        const clearedMsg: ChatMessage = {
          id: `m_clear_${Date.now()}`,
          role: "assistant",
          companion: characterFamilyRef.current,
          content:
            t.mode === "project" && t.workspaceRoot
              ? `Session cleared. Project workspace remains attached: ${t.workspaceRoot}.`
              : "Session cleared. Ready for a fresh conversation.",
          timestamp: "Just now",
        };
        return {
          ...t,
          updatedAt: Date.now(),
          messages: [clearedMsg],
        };
      }),
    );
    setSpeechBubbleText("Session history cleared.");
  };

  const [isGenerating, setIsGenerating] = useState(false);
  const isGeneratingRef = useRef(false);
  isGeneratingRef.current = isGenerating;

  // Security Clearance Modal Queue & Shadow Rules State
  const [approvalQueue, setApprovalQueue] = useState<ApprovalRequest[]>([]);
  const approvalQueueRef = useRef<ApprovalRequest[]>([]);
  useEffect(() => {
    approvalQueueRef.current = approvalQueue;
  }, [approvalQueue]);
  const approvalRequest = approvalQueue[0] || null;
  const [shadowRules, setShadowRules] = useState<ShadowRuleItem[]>([]);

  // Listen for navigation, character family, approval requests, and daemon push events
  useEffect(() => {
    let unlistenNav: (() => void) | undefined;
    let unlistenFam: (() => void) | undefined;
    let unlistenApproval: (() => void) | undefined;
    let unlistenApprovalResolved: (() => void) | undefined;
    let unlistenDaemonEvt: (() => void) | undefined;
    let unlistenPinBtw: (() => void) | undefined;
    let unlistenAbort: (() => void) | undefined;
    let unlistenProactive: (() => void) | undefined;
    let unlistenSwarm: (() => void) | undefined;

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
            setApprovalQueue((prev) => {
              if (prev.some((q) => q.id === mappedReq.id)) return prev;
              const next = [...prev, mappedReq];
              approvalQueueRef.current = next;
              return next;
            });
            setCompanionState("APPROVAL");
          });
          if (cancelled) { u3(); return; }
          unlistenApproval = u3;

          const uApprovalResolved = await listen<{ id?: string; request_id?: string }>(
            "caelus://approval-resolved",
            (e) => {
              const resolvedId = String(e.payload?.id || e.payload?.request_id || "").trim();
              if (!resolvedId) return;
              const prevSnapshot = approvalQueueRef.current;
              const hadItem = prevSnapshot.some((item) => item.id === resolvedId);
              const nextSnapshot = prevSnapshot.filter((item) => item.id !== resolvedId);
              approvalQueueRef.current = nextSnapshot;
              setApprovalQueue((prev) => {
                const next = prev.filter((item) => item.id !== resolvedId);
                approvalQueueRef.current = next;
                return next;
              });
              if (hadItem && nextSnapshot.length === 0) {
                setCompanionState((prev) =>
                  prev === "APPROVAL" ? (isGeneratingRef.current ? "THINKING" : "IDLE") : prev,
                );
              }
            },
          );
          if (cancelled) { uApprovalResolved(); return; }
          unlistenApprovalResolved = uApprovalResolved;

          const uAbort = await listen("caelus://emergency-abort", () => {
            turnCancelledRef.current = true;
            setIsGenerating(false);
            approvalQueueRef.current = [];
            setApprovalQueue([]);
            setCompanionState("IDLE");
            setSpeechBubbleText("Emergency UIA abort triggered (Ctrl+Alt+Esc).");
            setShowSpeechBubble(true);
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

          const uSwarm = await listen<SwarmProgressEventPayload>("caelus://swarm-progress", (e) => {
            if (cancelled) return;
            setSwarmState((prev) => applySwarmProgressEvent(prev, e.payload));
          });
          if (cancelled) { uSwarm(); return; }
          unlistenSwarm = uSwarm;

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
                const next = [...prev, ...mapped.filter((m) => !existing.has(m.id))];
                approvalQueueRef.current = next;
                return next;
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
      if (unlistenApprovalResolved) unlistenApprovalResolved();
      if (unlistenDaemonEvt) unlistenDaemonEvt();
      if (unlistenPinBtw) unlistenPinBtw();
      if (unlistenAbort) unlistenAbort();
      if (unlistenProactive) unlistenProactive();
      if (unlistenSwarm) unlistenSwarm();
    };
  }, []);

  // Poll daemon health over Win32 Named Pipe via Tauri IPC if available
  const checkHealth = async (isCancelled?: () => boolean) => {
    if (healthInFlightRef.current) return;
    healthInFlightRef.current = true;
    try {
      if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
        const { invoke } = await import("@tauri-apps/api/core");
        if (isCancelled?.()) return;
        try {
          const boot = await invoke<{ status: string; error?: string | null; pid?: number | null; interpreter?: string | null }>("get_daemon_diagnostics");
          if (isCancelled?.()) return;
          setDaemonBootDiag(boot);
          if (boot.status === "boot_error" && boot.error) {
            setSpeechBubbleText(`Daemon boot error: ${boot.error}`);
            setShowSpeechBubble(true);
            try {
              if (!onboardingLoadedRef.current && !localStorage.getItem("caelus_onboarding_completed")) {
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
        if (isCancelled?.()) return;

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
          if (res.version) setDaemonVersion(res.version);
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
          setShowSpeechBubble(true);
        }
        if (res.user_name) setUserName(res.user_name);
        if (res.active_role && ["companion", "scholar", "architect", "advisor"].includes(res.active_role)) {
          setSpecialistRole(res.active_role as SpecialistRoleId);
        }

        if (connected && !onboardingLoadedRef.current) {
          try {
            const onb = await invoke<OnboardingStatePayload>("get_onboarding_state");
            if (isCancelled?.()) return;
            onboardingLoadedRef.current = true;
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
      if (!isCancelled?.()) setDaemonConnected(false);
    } finally {
      healthInFlightRef.current = false;
    }
  };

  useEffect(() => {
    let cancelled = false;
    let unlisten: (() => void) | undefined;
    if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
      import("@tauri-apps/api/event")
        .then(({ listen }) =>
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
          })
        )
        .catch((e) => console.warn("[App] Telemetry listener error:", e));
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
      const prevThreads = threadsRef.current;
      if (sid && !sid.startsWith("voice-ptt")) {
        applyThreadsUpdate(() =>
          prevThreads.map((t) =>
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
          ),
        );
        return;
      }
      const targetFam = voiceFam ?? characterFamilyRef.current;
      const active = prevThreads.find((t) => t.id === activeThreadIdRef.current);
      const targetThread =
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
        applyThreadsUpdate((prev) => [fresh, ...prev]);
        if (activeThreadIdRef.current !== fresh.id) {
          activeThreadIdRef.current = fresh.id;
          setActiveThreadId(fresh.id);
        }
        return;
      }
      const targetTid = targetThread.id;
      if (activeThreadIdRef.current !== targetTid) {
        activeThreadIdRef.current = targetTid;
        setActiveThreadId(targetTid);
      }
      applyThreadsUpdate((prev) =>
        prev.map((t) =>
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
        ),
      );
    };

    import("@tauri-apps/api/event")
      .then(({ listen }) => {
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
        )
          .then((fn) => {
            if (cancelled) fn();
            else unlistenTranscript = fn;
          })
          .catch((e) => console.warn("[App] voice-transcript listener error:", e));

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
        )
          .then((fn) => {
            if (cancelled) fn();
            else unlistenReply = fn;
          })
          .catch((e) => console.warn("[App] voice-reply listener error:", e));

        listen<{ state?: string; error?: string; stage?: string; session_id?: string }>(
          "caelus://voice-state",
          (ev) => {
            if (cancelled) return;
            const p = ev.payload || {};
            if (p.state !== "error") return;
            const errText = String(p.error || "Voice turn failed.").trim();
            const stageLabel = p.stage ? ` (${p.stage})` : "";
            setSpeechBubbleText(`Voice error${stageLabel}: ${errText}`);
            setShowSpeechBubble(true);
            appendVoiceMessage(p.session_id, {
              id: `verr_${Date.now()}`,
              role: "assistant",
              content: `Voice error${stageLabel}: ${errText}`,
              timestamp: "Just now",
            });
          },
        )
          .then((fn) => {
            if (cancelled) fn();
            else unlistenVoiceState = fn;
          })
          .catch((e) => console.warn("[App] voice-state listener error:", e));
      })
      .catch((e) => console.warn("[App] Voice listener import error:", e));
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
    let cancelled = false;
    const runCheck = () => {
      if (!cancelled) void checkHealth(() => cancelled);
    };
    runCheck();
    const timer = setInterval(() => {
      if (!cancelled && (typeof document === "undefined" || !document.hidden)) {
        runCheck();
      }
    }, 5000);
    const onVisibility = () => {
      if (!cancelled && !document.hidden) {
        runCheck();
      }
    };
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      cancelled = true;
      clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, []);

  // Global Keyboard Shortcuts (Ctrl+Space for Companion, Ctrl+\ for Sidebar, Esc for interrupt)
  useEffect(() => {
    const handleGlobalKeyDown = (e: KeyboardEvent) => {
      if (e.defaultPrevented) return;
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
    displayText?: string,
  ): Promise<boolean> => {
    const targetThreadId = activeThreadIdRef.current;
    const targetThread = threadsRef.current.find((t) => t.id === targetThreadId);
    const effectiveChatMode: "chat" | "project" =
      chatModeOverride ?? (targetThread?.mode === "project" ? "project" : "chat");
    const effectiveWorkspaceRoot =
      effectiveChatMode === "project" ? targetThread?.workspaceRoot : undefined;
    activeTurnThreadIdRef.current = targetThreadId;
    turnCancelledRef.current = false;
    resetStreamingText();
    setStreamingStatus("");
    setLoadingModel(null);
    setStreamingTraces([]);
    setStreamingFailoverProvider(null);
    setStreamingThreadId(targetThreadId);

    const visibleText = displayText ?? text;
    const userMsg: ChatMessage = {
      id: `usr_${Date.now()}`,
      role: "user",
      content: visibleText,
      timestamp: "Just now",
    };
    applyThreadsUpdate((prevThreads) =>
      prevThreads.map((t) => {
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
      }),
    );

    setIsGenerating(true);
    setCompanionState("THINKING");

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
          if (typeof p.delta === "string" && p.delta) {
            setLoadingModel(null);
            queueStreamingDelta(p.delta);
          }
        });
        unlistenTurnEvent = await listen<{
          event?: string;
          tool?: string;
          call_id?: string;
          status?: string;
          notice?: boolean;
          notices?: string[];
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
            resetStreamingText();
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
          } else if (p.event === "turn_completed" && Array.isArray(p.notices)) {
          for (const notice of p.notices) {
            if (notice && !collectedNotices.includes(notice)) {
              collectedNotices.push(notice);
            }
          }
        } else if (p.event === "model_loading") {
            setStreamingStatus((p as { message?: string }).message || "Waking up the local model...");
            setLoadingModel((p as { model?: string }).model || "");
          } else if (p.event === "cancelled") {
            turnCancelledRef.current = true;
            cancelStreamingRaf();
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
        flushStreamingText();
        const wasCancelled = turnCancelledRef.current;
        const safeReply = typeof reply === "string" ? reply : "";
        setCompanionState(wasCancelled ? "IDLE" : "SUCCESS");
        const allToolsFailed =
          collectedTraces.length > 0 && collectedTraces.every((tr) => tr.status === "failed");
        const asstMsg: ChatMessage = {
          id: `asst_${Date.now()}`,
          role: "assistant",
          companion: characterFamilyRef.current,
          content: safeReply || (wasCancelled ? "Turn cancelled by operator." : ""),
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
        applyThreadsUpdate((prevThreads) =>
          prevThreads.map((t) =>
            t.id === targetThreadId
              ? { ...t, updatedAt: Date.now(), messages: [...t.messages, asstMsg] }
              : t,
          ),
        );
        if (!wasCancelled) {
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
          setCompanionState("SUCCESS");
          setTimeout(() => setCompanionState("IDLE"), 2500);
        }, 1200);
      }
      return true;
    } catch (err) {
      if (activeTurnSeqRef.current !== myTurnSeq) return false;
      cancelStreamingRaf();
      const errText = `Could not complete response: ${String(err)}`;
      setCompanionState("ERROR");
      setSpeechBubbleText(errText);
      setShowSpeechBubble(true);
      const errMsg: ChatMessage = {
        id: `err_${Date.now()}`,
        role: "assistant",
        content: errText,
        timestamp: "Just now",
      };
      applyThreadsUpdate((prevThreads) =>
        prevThreads.map((t) =>
          t.id === targetThreadId
            ? { ...t, updatedAt: Date.now(), messages: [...t.messages, errMsg] }
            : t,
        ),
      );
      return false;
    } finally {
      if (unlistenTurnEvent) unlistenTurnEvent();
      if (unlistenStreamDelta) unlistenStreamDelta();
      if (activeTurnSeqRef.current === myTurnSeq) {
        activeTurnThreadIdRef.current = null;
        resetStreamingText();
        setStreamingStatus("");
        setLoadingModel(null);
        setStreamingTraces([]);
        setStreamingFailoverProvider(null);
        setStreamingThreadId(null);
        setIsGenerating(false);
      }
    }
  };

  const handleRunDirectSwarm = async (
    tasks: SwarmTaskPayload[],
    maxConcurrency: number,
    displayPrompt: string,
  ): Promise<boolean> => {
    if (isGenerating || tasks.length === 0) return false;
    const targetThreadId = activeThreadIdRef.current;
    activeTurnThreadIdRef.current = targetThreadId;
    turnCancelledRef.current = false;
    resetStreamingText();
    setStreamingStatus(`Running swarm (${tasks.length} parallel workers)...`);
    setLoadingModel(null);
    setStreamingTraces([]);
    setStreamingFailoverProvider(null);
    setStreamingThreadId(targetThreadId);

    const userMsg: ChatMessage = {
      id: `usr_${Date.now()}`,
      role: "user",
      content: displayPrompt,
      timestamp: "Just now",
    };
    applyThreadsUpdate((prevThreads) =>
      prevThreads.map((t) => {
        if (t.id !== targetThreadId) return t;
        const nextMsgs = [...t.messages, userMsg];
        const firstUser = nextMsgs.find((m) => m.role === "user");
        const nextTitle = firstUser
          ? firstUser.content.slice(0, 36) + (firstUser.content.length > 36 ? "..." : "")
          : t.title;
        const hadUser = t.messages.some((m) => m.role === "user");
        return {
          ...t,
          title: nextTitle,
          mode: "project",
          companion: hadUser ? t.companion : characterFamilyRef.current,
          updatedAt: Date.now(),
          messages: nextMsgs,
        };
      }),
    );

    setIsGenerating(true);
    setCompanionState("WORKING");

    setSwarmState({
      swarmId: `pending_${Date.now()}`,
      active: true,
      dismissed: false,
      workers: Object.fromEntries(
        tasks.map((t) => [
          t.task_id,
          {
            task_id: t.task_id,
            companion_id: t.companion_id,
            role_id: t.role_id,
            status: "running" as const,
            detail: "Queued worker...",
          },
        ]),
      ),
      succeeded: 0,
      failed: 0,
      status: "running",
    });

    const myTurnSeq = ++activeTurnSeqRef.current;
    try {
      let content: string;
      if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
        const { invoke } = await import("@tauri-apps/api/core");
        const result = await invoke<unknown>("run_companion_swarm", {
          tasks,
          maxConcurrency,
          parentSessionId: targetThreadId,
        });
        if (activeTurnSeqRef.current !== myTurnSeq) return false;
        content = formatSwarmResultMarkdown(result);
      } else {
        content = formatSwarmResultMarkdown({
          succeeded: tasks.length,
          failed: 0,
          merged_summary: tasks
            .map((t) => `[${t.companion_id.toUpperCase()} / ${t.role_id}]\nPreview mode: ${t.prompt}`)
            .join("\n\n"),
        });
      }

      const asstMsg: ChatMessage = {
        id: `asst_${Date.now()}`,
        role: "assistant",
        companion: characterFamilyRef.current,
        content,
        timestamp: "Just now",
      };
      applyThreadsUpdate((prevThreads) =>
        prevThreads.map((t) =>
          t.id === targetThreadId
            ? { ...t, updatedAt: Date.now(), messages: [...t.messages, asstMsg] }
            : t,
        ),
      );
      setSwarmState((prev) =>
        prev.active ? { ...prev, active: false, status: prev.failed > 0 ? "partial" : "completed" } : prev,
      );
      setCompanionState("SUCCESS");
      setTimeout(() => setCompanionState("IDLE"), 2000);
      return true;
    } catch (err) {
      if (activeTurnSeqRef.current !== myTurnSeq) return false;
      setSwarmState((prev) =>
        prev.active ? { ...prev, active: false, status: "failed" } : prev,
      );
      const errText = `Could not complete swarm run: ${String(err)}`;
      setCompanionState("ERROR");
      setSpeechBubbleText(errText);
      setShowSpeechBubble(true);
      const errMsg: ChatMessage = {
        id: `err_${Date.now()}`,
        role: "assistant",
        content: errText,
        timestamp: "Just now",
      };
      applyThreadsUpdate((prevThreads) =>
        prevThreads.map((t) =>
          t.id === targetThreadId
            ? { ...t, updatedAt: Date.now(), messages: [...t.messages, errMsg] }
            : t,
        ),
      );
      return false;
    } finally {
      if (activeTurnSeqRef.current === myTurnSeq) {
        activeTurnThreadIdRef.current = null;
        resetStreamingText();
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
    cancelStreamingRaf();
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
        assistantStatus={
          !daemonConnected
            ? "offline"
            : companionState === "ERROR"
              ? "error"
              : isGenerating ||
                  companionState === "THINKING" ||
                  companionState === "TEXT_STREAMING" ||
                  companionState === "WORKING"
                ? "thinking"
                : "ready"
        }
        gatewayPolicy={gatewayPolicy}
        telemetry={telemetry}
        selectedFamily={characterFamily}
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
          daemonCommit={daemonCommit} daemonVersion={daemonVersion}
          daemonStartedAt={daemonStartedAt}
        />

        {/* Dynamic Route Viewport (4 Calm Destinations) */}
        <main className="dashboard-viewport">
          <SwarmProgressStrip
            state={swarmState}
            onDismiss={() => setSwarmState(dismissSwarmState())}
          />
          {showSpeechBubble && speechBubbleText && (
            <div className="speech-bubble-banner" role="alert">
              <SpeechBubble
                text={speechBubbleText}
                onDismiss={() => setShowSpeechBubble(false)}
              />
            </div>
          )}
          {proactiveToast && (
            <div
              className="card-cockpit"
              style={{
                flexShrink: 0,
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
                <strong style={{ fontFamily: "var(--font-ui)", fontSize: "var(--text-sm)", fontWeight: 500 }}>{proactiveToast.title}</strong>
                {proactiveToast.body && (
                  <span style={{ fontFamily: "var(--font-ui)", fontSize: "var(--text-xs)", color: "var(--text-secondary)", marginLeft: "8px" }}>
                    {proactiveToast.body}
                  </span>
                )}
              </div>
              <div style={{ display: "flex", gap: "8px" }}>
                <button
                  type="button"
                  className="noir-btn-primary"
                  style={{ padding: "5px 12px", fontFamily: "var(--font-ui)", fontSize: "var(--text-xs)", fontWeight: 500 }}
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
                  style={{ padding: "5px 10px", fontFamily: "var(--font-ui)", fontSize: "var(--text-xs)", fontWeight: 500 }}
                  onClick={() => setProactiveToast(null)}
                >
                  Dismiss
                </button>
              </div>
            </div>
          )}

          <div className="dashboard-route-slot">
          {activeRoute === "chat" && (
            <ConversationPage
              messages={messages}
              onSendMessage={handleSendMessage}
              onRunDirectSwarm={handleRunDirectSwarm}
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
              onClearThread={() => void handleClearThread(activeThreadId)}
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
            />
          )}

          {activeRoute === "knowledge" && (
            <Suspense fallback={null}>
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
            </Suspense>
          )}

          {activeRoute === "tasks" && (
            <Suspense fallback={null}>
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
            </Suspense>
          )}

          {activeRoute === "automations" && (
            <IntegrationsPage daemonConnected={daemonConnected} initialTab="proactive" />
          )}
          </div>
        </main>

        {/* Contextual Right Inspector (300px) */}
        {inspectorOpen && (
          <Suspense fallback={null}>
            <ContextualInspector
              activeRoute={activeRoute}
              selectedFamily={characterFamily}
              daemonConnected={daemonConnected}
              userSid={userSid}
              gatewayPolicy={gatewayPolicy}
              isOpen={inspectorOpen}
              onClose={() => setInspectorOpen(false)}
            />
          </Suspense>
        )}
      </div>

      {/* Floating Companion Entity (Surface B - Web Preview Fallback; hidden on empty home screen) */}
      {companionVisible &&
        !(activeRoute === "chat" && !(isGenerating && streamingThreadId === activeThreadId) && !messages.some((m) => m.role === "user")) &&
        (typeof window === "undefined" || !("__TAURI_INTERNALS__" in window)) && (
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
        <Suspense fallback={null}>
          <SecurityClearanceModal
            key={approvalRequest.id}
            request={approvalRequest}
            onApprove={handleApproveAction}
            onDeny={handleDenyAction}
          />
        </Suspense>
      )}

      {/* Guided First-Run Onboarding Pages */}
      {showOnboarding && (
        <Suspense fallback={null}>
          <OnboardingFlow
            initialState={onboardingState}
            bootDiag={daemonBootDiag}
            isTauri={typeof window !== "undefined" && "__TAURI_INTERNALS__" in window}
            onRetryHealth={() => checkHealth()}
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
        </Suspense>
      )}

      {/* Cybernetic Command Palette Modal (Ctrl+K) */}
      {commandPaletteOpen && (
        <Suspense fallback={null}>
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
        </Suspense>
      )}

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
            <Suspense fallback={null}>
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
                onRecheckHealth={() => checkHealth()}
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
            </Suspense>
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
            <Suspense fallback={null}>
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
            </Suspense>
          </div>
        </div>
      )}
    </div>
  );
}
