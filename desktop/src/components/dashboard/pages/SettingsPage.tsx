/**
 * CAELUS — Unified Searchable Settings Drawer (6 Categories)
 */

import React, { useState, useEffect } from "react";
import { ObservatoryPage, ShadowRuleItem } from "./ObservatoryPage";
import { ModelsPage } from "./ModelsPage";
import { AgentsPage, SpecialistRoleId } from "./AgentsPage";
import { IntegrationsPage } from "./IntegrationsPage";
import {
  CharacterFamily,
  SaturaCharacter,
  LunaCharacter,
  OrbitaCharacter,
  ThenaCharacter,
} from "../../characters/CelestialCharacters";
import { IconSearch } from "../../ui/Icons";
import { SHORTCUT_GROUPS } from "../../../utils/shortcuts";
import {
  FALLBACK_VOICE_PACKS,
  TTS_PROVIDER_IDS,
  TtsProviderId,
  TtsProviderInfo,
  VoicePackInfo,
  VoicePackProgressPayload,
  formatProviderOptionLabel,
  formatSpeakTestStatus,
  formatVoicePackProgress,
  normalizeTtsProvider,
  validateCosyVoiceConfig,
} from "../../../utils/ttsProviderUi";
import { SavedSetting } from "../../../utils/savedSetting";

export type SettingsCategory =
  | "general"
  | "models"
  | "agents"
  | "mcp"
  | "security"
  | "backups";

interface SettingsPageProps {
  userSid: string;
  selectedFamily: CharacterFamily;
  onSelectFamily: (f: CharacterFamily) => void;
  companionOpacity: number;
  onChangeOpacity: (opacity: number) => void;
  animationIntensity: "minimal" | "balanced" | "cinematic";
  onChangeIntensity: (val: "minimal" | "balanced" | "cinematic") => void;
  theme?: "dark" | "light";
  onChangeTheme?: (val: "dark" | "light") => void;
  onRestored?: () => void;
  onOpenOnboarding?: () => void;
  userName?: string;
  daemonConnected?: boolean;
  gatewayPolicy?: string;
  onUpdateGatewayPolicy?: (policy: string) => void;
  activeRole?: SpecialistRoleId;
  onSelectRole?: (role: SpecialistRoleId) => void;
  sessionId?: string;
  mutexHeld?: boolean;
  auditLocked?: boolean;
  shadowRules?: ShadowRuleItem[];
  onRecheckHealth?: () => Promise<void>;
  onWorkspaceChanged?: (path: string) => void;
  initialCategory?: SettingsCategory;
  onClose?: () => void;
}

const CATEGORIES: Array<{ id: SettingsCategory; label: string; keywords: string }> = [
  { id: "general", label: "General & Companion", keywords: "name theme companion opacity hotkey shortcut keyboard workspace vault voice tts piper cosyvoice whisper download pack install kokoro desktop instant control privacy" },
  { id: "models", label: "Models & Hardware", keywords: "ollama local cloud openrouter gemini vram gpu ram policy" },
  { id: "agents", label: "Agents & Permissions", keywords: "role scholar architect advisor companion subagent rbac" },
  { id: "mcp", label: "External Tools (MCP)", keywords: "mcp server stdio sandbox tools" },
  { id: "security", label: "Security & Observatory", keywords: "quarantine audit sid mutex shadow rules" },
  { id: "backups", label: "Backups & Diagnostics", keywords: "backup restore cbak diagnostics export" },
];

function useSavedSetting<T>(initial: T): [T, SavedSetting<T>] {
  const [value, setValue] = useState<T>(initial);
  const [setting] = useState(() => new SavedSetting<T>(initial, (next) => setValue(() => next)));
  return [value, setting];
}

export const SettingsPage: React.FC<SettingsPageProps> = ({
  userSid,
  selectedFamily,
  onSelectFamily,
  companionOpacity,
  onChangeOpacity,
  animationIntensity,
  onChangeIntensity,
  theme = "dark",
  onChangeTheme,
  onRestored,
  onOpenOnboarding,
  userName,
  daemonConnected = false,
  gatewayPolicy = "local_first",
  onUpdateGatewayPolicy,
  activeRole = "companion",
  onSelectRole,
  sessionId = "desktop-client",
  mutexHeld = false,
  auditLocked = false,
  shadowRules = [],
  onRecheckHealth,
  onWorkspaceChanged,
  initialCategory = "general",
  onClose,
}) => {
  const [category, setCategory] = useState<SettingsCategory>(initialCategory);
  const [searchQuery, setSearchQuery] = useState("");
  const [summonHotkey, summonHotkeySetting] = useSavedSetting("ctrl+space");
  const [cycleHotkey, cycleHotkeySetting] = useSavedSetting("alt+shift+c");
  const [hotkeyStatus, setHotkeyStatus] = useState<string>("");
  const [workspacePath, setWorkspacePath] = useState<string>("");
  const [vaultPath, setVaultPath] = useState<string>("");
  const [pathStatus, setPathStatus] = useState<string>("");
  const [backupPassphrase, setBackupPassphrase] = useState("");
  const [backupPath, setBackupPath] = useState("");
  const [backupsList, setBackupsList] = useState<Array<{ name: string; path: string; bytes: number }>>([]);
  const [backupStatus, setBackupStatus] = useState<string>("");
  const [backupBusy, setBackupBusy] = useState(false);
  const [tgEnabled, setTgEnabled] = useState(false);
  const [tgChatIds, setTgChatIds] = useState("");
  const [tgToken, setTgToken] = useState("");
  const [tgConfigured, setTgConfigured] = useState(false);
  const [tgRunning, setTgRunning] = useState(false);
  const [tgStatus, setTgStatus] = useState("");
  const [audioInputs, setAudioInputs] = useState<Array<{ index: number; name: string }>>([]);
  const [audioOutputs, setAudioOutputs] = useState<Array<{ index: number; name: string }>>([]);
  const [availableVoices, setAvailableVoices] = useState<Array<{ id: string; name: string; engine: string }>>([]);
  const [voiceInputDev, voiceInputDevSetting] = useSavedSetting<string>("");
  const [voiceOutputDev, voiceOutputDevSetting] = useSavedSetting<string>("");
  const [voiceId, voiceIdSetting] = useSavedSetting<string>("af_heart");
  const [voiceSpeed, voiceSpeedSetting] = useSavedSetting<number>(1.0);
  const [ttsProvider, ttsProviderSetting] = useSavedSetting<TtsProviderId>("builtin");
  const [ttsProvidersInfo, setTtsProvidersInfo] = useState<TtsProviderInfo[]>([]);
  const [voicePacks, setVoicePacks] = useState<VoicePackInfo[]>(FALLBACK_VOICE_PACKS);
  const [installingPackId, setInstallingPackId] = useState<string | null>(null);
  const [voicePackProgress, setVoicePackProgress] = useState<VoicePackProgressPayload | null>(null);
  const [voicePackStatus, setVoicePackStatus] = useState<{ ok: boolean; msg: string } | null>(null);
  const [showAdvancedTts, setShowAdvancedTts] = useState<boolean>(false);
  const [piperBinaryPath, setPiperBinaryPath] = useState<string>("piper");
  const [piperModelPath, setPiperModelPath] = useState<string>("");
  const [cosyvoiceHost, setCosyvoiceHost] = useState<string>("127.0.0.1");
  const [cosyvoicePort, setCosyvoicePort] = useState<string>("50000");
  const [sttModelSize, sttModelSizeSetting] = useSavedSetting<string>("base");
  const [sttDevice, sttDeviceSetting] = useSavedSetting<string>("cpu");
  const [sttModelCached, setSttModelCached] = useState<boolean | null>(null);
  const [sttModelSizes, setSttModelSizes] = useState<string[]>(["tiny", "base", "small", "medium", "large-v3-turbo"]);
  const [cudaAvailable, setCudaAvailable] = useState<boolean>(false);
  const [companionVoices, companionVoicesSetting] = useSavedSetting<Record<string, string>>({
    satura: "af_heart",
    thena: "af_bella",
    luna: "af_nova",
    orbita: "bf_emma",
  });
  const [voiceStatus, setVoiceStatus] = useState<string>("");
  const [voiceTestBusy, setVoiceTestBusy] = useState<boolean>(false);
  const [desktopMode, setDesktopMode] = useState<"drive" | "guide" | "dry_run">("drive");
  const [excludedAppsText, setExcludedAppsText] = useState<string>(
    "1password.exe, bitwarden.exe, keepass.exe, keepassxc.exe"
  );
  const [instantCommandsEnabled, setInstantCommandsEnabled] = useState<boolean>(true);
  const [doubleEscAbort, setDoubleEscAbort] = useState<boolean>(true);
  const [desktopControlStatus, setDesktopControlStatus] = useState<string>("");
  const [savingDesktopControl, setSavingDesktopControl] = useState<boolean>(false);

  useEffect(() => {
    if (typeof window === "undefined" || !("__TAURI_INTERNALS__" in window) || !daemonConnected) return;
    import("@tauri-apps/api/core").then(async ({ invoke }) => {
      try {
        const dc = await invoke<{
          mode?: "drive" | "guide" | "dry_run";
          excluded_apps?: string[];
          instant_commands_enabled?: boolean;
          double_esc_abort?: boolean;
        }>("get_desktop_control");
        if (dc?.mode === "drive" || dc?.mode === "guide" || dc?.mode === "dry_run") {
          setDesktopMode(dc.mode);
        }
        if (Array.isArray(dc?.excluded_apps)) {
          setExcludedAppsText(dc.excluded_apps.join(", "));
        }
        if (typeof dc?.instant_commands_enabled === "boolean") {
          setInstantCommandsEnabled(dc.instant_commands_enabled);
        }
        if (typeof dc?.double_esc_abort === "boolean") {
          setDoubleEscAbort(dc.double_esc_abort);
        }
      } catch {}
      try {
        const res = await invoke<{
          telegram_enabled?: boolean;
          allowed_chat_ids?: number[];
          token_configured?: boolean;
          running?: boolean;
        }>("get_telegram_settings");
        setTgEnabled(Boolean(res?.telegram_enabled));
        setTgChatIds((res?.allowed_chat_ids || []).join(", "));
        setTgConfigured(Boolean(res?.token_configured));
        setTgRunning(Boolean(res?.running));
      } catch {}
      try {
        const [devs, vRes, vCfg, ttsProvRes, voicePacksRes] = await Promise.all([
          invoke<{ input_devices?: Array<{ index: number; name: string }>; output_devices?: Array<{ index: number; name: string }> }>("list_audio_devices"),
          invoke<{ kokoro_voices?: Array<{ id: string; name: string; engine: string }>; sapi5_voices?: Array<{ id: string; name: string; engine: string }> }>("list_voices"),
          invoke<{ input_device?: number | null; output_device?: number | null; tts_voice?: string; tts_speed?: number; tts_provider?: string; piper_binary_path?: string; piper_model_path?: string; cosyvoice_host?: string; cosyvoice_port?: number; companion_voices?: Record<string, string>; stt_model_size?: string; stt_device?: string; stt_model_cached?: boolean; stt_model_sizes?: string[]; cuda_available?: boolean }>("get_voice_settings"),
          invoke<{ providers?: TtsProviderInfo[]; active_provider?: string }>("list_tts_providers").catch(() => null),
          invoke<{ packs?: VoicePackInfo[]; active_provider?: string }>("list_voice_packs").catch(() => null),
        ]);
        setAudioInputs(devs?.input_devices || []);
        setAudioOutputs(devs?.output_devices || []);
        setAvailableVoices([...(vRes?.kokoro_voices || []), ...(vRes?.sapi5_voices || [])]);
        if (vCfg?.input_device !== undefined && vCfg?.input_device !== null) voiceInputDevSetting.load(String(vCfg.input_device));
        if (vCfg?.output_device !== undefined && vCfg?.output_device !== null) voiceOutputDevSetting.load(String(vCfg.output_device));
        if (vCfg?.tts_voice) voiceIdSetting.load(vCfg.tts_voice);
        if (typeof vCfg?.tts_speed === "number") voiceSpeedSetting.load(vCfg.tts_speed);
        if (vCfg?.tts_provider) ttsProviderSetting.load(normalizeTtsProvider(vCfg.tts_provider));
        if (typeof vCfg?.piper_binary_path === "string" && vCfg.piper_binary_path) setPiperBinaryPath(vCfg.piper_binary_path);
        if (typeof vCfg?.piper_model_path === "string") setPiperModelPath(vCfg.piper_model_path);
        if (typeof vCfg?.cosyvoice_host === "string" && vCfg.cosyvoice_host) setCosyvoiceHost(vCfg.cosyvoice_host);
        if (typeof vCfg?.cosyvoice_port === "number" && Number.isFinite(vCfg.cosyvoice_port)) setCosyvoicePort(String(vCfg.cosyvoice_port));
        if (Array.isArray(ttsProvRes?.providers)) setTtsProvidersInfo(ttsProvRes.providers);
        if (Array.isArray(voicePacksRes?.packs) && voicePacksRes.packs.length > 0) setVoicePacks(voicePacksRes.packs);
        if (vCfg?.companion_voices) companionVoicesSetting.load((prev) => ({ ...prev, ...vCfg.companion_voices }));
        if (vCfg?.stt_model_size) sttModelSizeSetting.load(vCfg.stt_model_size);
        if (vCfg?.stt_device) sttDeviceSetting.load(vCfg.stt_device);
        if (typeof vCfg?.stt_model_cached === "boolean") setSttModelCached(vCfg.stt_model_cached);
        if (Array.isArray(vCfg?.stt_model_sizes) && vCfg.stt_model_sizes.length > 0) setSttModelSizes(vCfg.stt_model_sizes);
        setCudaAvailable(Boolean(vCfg?.cuda_available));
      } catch (vErr) {
        setVoiceStatus(`Voice settings load error: ${String(vErr)}`);
      }
    });
  }, [daemonConnected]);

  useEffect(() => {
    if (typeof window === "undefined" || !("__TAURI_INTERNALS__" in window) || !daemonConnected) return;
    let cancelled = false;
    let unlisten: (() => void) | undefined;
    import("@tauri-apps/api/event").then(({ listen }) => {
      listen<VoicePackProgressPayload>("caelus://voice-pack-progress", (ev) => {
        if (cancelled || !ev.payload) return;
        setVoicePackProgress(ev.payload);
      }).then((fn) => {
        if (cancelled) fn();
        else unlisten = fn;
      });
    });
    return () => {
      cancelled = true;
      if (unlisten) unlisten();
    };
  }, [daemonConnected]);

  const refreshTtsProviders = async () => {
    if (typeof window === "undefined" || !("__TAURI_INTERNALS__" in window)) return;
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const [res, vpRes] = await Promise.all([
        invoke<{ providers?: TtsProviderInfo[]; active_provider?: string }>("list_tts_providers").catch(() => null),
        invoke<{ packs?: VoicePackInfo[]; active_provider?: string }>("list_voice_packs").catch(() => null),
      ]);
      if (Array.isArray(res?.providers)) {
        setTtsProvidersInfo(res.providers);
      }
      if (Array.isArray(vpRes?.packs) && vpRes.packs.length > 0) {
        setVoicePacks(vpRes.packs);
      }
    } catch {}
  };

  const handleInstallVoicePack = async (packId: string) => {
    if (installingPackId) return;
    if (typeof window === "undefined" || !("__TAURI_INTERNALS__" in window)) return;
    setInstallingPackId(packId);
    setVoiceStatus("");
    setVoicePackStatus(null);
    setVoicePackProgress({ pack_id: packId, status: "downloading", percent: 0 });
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const res = await invoke<{
        packs?: VoicePackInfo[];
        providers?: TtsProviderInfo[];
        voice_settings?: {
          tts_provider?: string;
          piper_binary_path?: string;
          piper_model_path?: string;
        };
      }>("install_voice_pack", { packId, activate: true });
      if (Array.isArray(res?.packs) && res.packs.length > 0) {
        setVoicePacks(res.packs);
      }
      if (Array.isArray(res?.providers)) {
        setTtsProvidersInfo(res.providers);
      }
      if (res?.voice_settings?.tts_provider) {
        ttsProviderSetting.load(normalizeTtsProvider(res.voice_settings.tts_provider));
      }
      if (typeof res?.voice_settings?.piper_binary_path === "string" && res.voice_settings.piper_binary_path) {
        setPiperBinaryPath(res.voice_settings.piper_binary_path);
      }
      if (typeof res?.voice_settings?.piper_model_path === "string") {
        setPiperModelPath(res.voice_settings.piper_model_path);
      }
      try {
        const vRes = await invoke<{
          kokoro_voices?: Array<{ id: string; name: string; engine: string }>;
          sapi5_voices?: Array<{ id: string; name: string; engine: string }>;
        }>("list_voices");
        setAvailableVoices([...(vRes?.kokoro_voices || []), ...(vRes?.sapi5_voices || [])]);
      } catch {}
      setVoiceStatus("Voice pack installed and activated.");
      setVoicePackStatus({ ok: true, msg: "Voice pack installed and activated." });
    } catch (err) {
      const msg = `Voice pack install failed: ${String(err)}`;
      setVoiceStatus(msg);
      setVoicePackStatus({ ok: false, msg });
    } finally {
      setInstallingPackId(null);
      setVoicePackProgress(null);
    }
  };

  const saveVoiceUpdates = async (updates: Record<string, unknown>): Promise<boolean> => {
    if (typeof window === "undefined" || !("__TAURI_INTERNALS__" in window)) return true;
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const res = await invoke<{ stt_model_cached?: boolean }>("update_voice_settings", { updates });
      if (typeof res?.stt_model_cached === "boolean") setSttModelCached(res.stt_model_cached);
      if (
        "tts_provider" in updates ||
        "piper_binary_path" in updates ||
        "piper_model_path" in updates ||
        "cosyvoice_host" in updates ||
        "cosyvoice_port" in updates
      ) {
        await refreshTtsProviders();
      }
      setVoiceStatus("Voice settings saved.");
      return true;
    } catch (err) {
      setVoiceStatus(`Failed to save voice settings: ${String(err)}`);
      return false;
    }
  };

  const handleSaveDesktopControl = async (
    patch?: Partial<{
      mode: "drive" | "guide" | "dry_run";
      excluded_apps: string[];
      instant_commands_enabled: boolean;
      double_esc_abort: boolean;
    }>
  ) => {
    const parsedExcluded = excludedAppsText
      .split(/[,\n]+/)
      .map((s) => s.trim())
      .filter(Boolean);
    const updates = {
      mode: patch?.mode ?? desktopMode,
      excluded_apps: patch?.excluded_apps ?? parsedExcluded,
      instant_commands_enabled: patch?.instant_commands_enabled ?? instantCommandsEnabled,
      double_esc_abort: patch?.double_esc_abort ?? doubleEscAbort,
    };
    if (patch?.mode) setDesktopMode(patch.mode);
    if (typeof patch?.instant_commands_enabled === "boolean") {
      setInstantCommandsEnabled(patch.instant_commands_enabled);
    }
    if (typeof patch?.double_esc_abort === "boolean") {
      setDoubleEscAbort(patch.double_esc_abort);
    }
    if (typeof window === "undefined" || !("__TAURI_INTERNALS__" in window)) return;
    setSavingDesktopControl(true);
    setDesktopControlStatus("");
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const res = await invoke<{
        mode?: "drive" | "guide" | "dry_run";
        excluded_apps?: string[];
        instant_commands_enabled?: boolean;
        double_esc_abort?: boolean;
      }>("update_desktop_control", { updates });
      if (res?.mode === "drive" || res?.mode === "guide" || res?.mode === "dry_run") {
        setDesktopMode(res.mode);
      }
      if (Array.isArray(res?.excluded_apps)) {
        setExcludedAppsText(res.excluded_apps.join(", "));
      }
      if (typeof res?.instant_commands_enabled === "boolean") {
        setInstantCommandsEnabled(res.instant_commands_enabled);
      }
      if (typeof res?.double_esc_abort === "boolean") {
        setDoubleEscAbort(res.double_esc_abort);
      }
      setDesktopControlStatus("Desktop control settings saved.");
    } catch (err) {
      // The controls are disabled while saving, so these still hold the values from before the change.
      setDesktopMode(desktopMode);
      setInstantCommandsEnabled(instantCommandsEnabled);
      setDoubleEscAbort(doubleEscAbort);
      setDesktopControlStatus(`Failed to save: ${String(err)}`);
    } finally {
      setSavingDesktopControl(false);
    }
  };

  const handleSpeakTest = async () => {
    if (typeof window === "undefined" || !("__TAURI_INTERNALS__" in window)) return;
    setVoiceTestBusy(true);
    setVoiceStatus("");
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const res = await invoke<{
        duration_ms?: number;
        provider_used?: string;
        fallback_used?: boolean;
        detail?: string;
      }>("speak_test", {
        voice: voiceId,
        speed: voiceSpeed,
        outputDevice: voiceOutputDev ? Number(voiceOutputDev) : null,
      });
      setVoiceStatus(formatSpeakTestStatus(res));
    } catch (err) {
      setVoiceStatus(`Test voice error: ${String(err)}`);
    } finally {
      setVoiceTestBusy(false);
    }
  };

  const handleSaveTelegram = async () => {
    if (typeof window === "undefined" || !("__TAURI_INTERNALS__" in window)) return;
    setTgStatus("Saving...");
    try {
      const ids = tgChatIds
        .split(",")
        .map((s) => parseInt(s.trim(), 10))
        .filter((n) => Number.isInteger(n) && n > 0);
      const { invoke } = await import("@tauri-apps/api/core");
      const res = await invoke<{
        telegram_enabled?: boolean;
        allowed_chat_ids?: number[];
        token_configured?: boolean;
        running?: boolean;
      }>("update_telegram_settings", {
        telegramEnabled: tgEnabled,
        allowedChatIds: ids,
        botToken: tgToken.trim() ? tgToken.trim() : null,
      });
      setTgToken("");
      setTgConfigured(Boolean(res?.token_configured));
      setTgRunning(Boolean(res?.running));
      setTgStatus(res?.running ? "Telegram bridge active." : "Saved (fail-closed until enabled + token + allowlist).");
    } catch (e) {
      setTgStatus(`Failed: ${String(e)}`);
    }
  };

  useEffect(() => {
    setCategory(initialCategory);
  }, [initialCategory]);

  const refreshBackups = async () => {
    if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
      try {
        const { invoke } = await import("@tauri-apps/api/core");
        const res = await invoke<{ backups?: Array<{ name: string; path: string; bytes: number }> }>("list_backups");
        const list = res?.backups || [];
        setBackupsList(list);
        if (!backupPath && list.length > 0) {
          setBackupPath(list[0].path);
        }
      } catch {}
    }
  };

  useEffect(() => {
    if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
      import("@tauri-apps/api/core").then(async ({ invoke }) => {
        try {
          const hk = await invoke<{ summon_hotkey: string; cycle_hotkey: string }>("get_hotkeys");
          if (hk.summon_hotkey) summonHotkeySetting.load(hk.summon_hotkey);
          if (hk.cycle_hotkey) cycleHotkeySetting.load(hk.cycle_hotkey);
        } catch {}
        try {
          const st = await invoke<{
            workspace_root?: string;
            obsidian?: { vault_path?: string };
            obsidian_vault_path?: string;
          }>("get_onboarding_state");
          if (st?.workspace_root) setWorkspacePath(st.workspace_root);
          const vp = st?.obsidian?.vault_path || st?.obsidian_vault_path || "";
          if (vp) setVaultPath(vp);
        } catch {}
      });
      void refreshBackups();
    }
  }, []);

  const handlePickDirectory = async (kind: "workspace" | "vault") => {
    if (typeof window === "undefined" || !("__TAURI_INTERNALS__" in window)) return;
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const picked = await invoke<string | null>("pick_folder", {
        title: kind === "workspace" ? "Select Workspace Folder" : "Select Obsidian Vault Folder",
      });
      if (!picked || !picked.trim()) return;
      const clean = picked.trim();
      if (kind === "workspace") {
        setWorkspacePath(clean);
        await invoke("set_workspace_root", { path: clean });
        onWorkspaceChanged?.(clean);
        setPathStatus(`Workspace folder updated: ${clean}`);
      } else {
        setVaultPath(clean);
        await invoke("complete_onboarding", {
          payload: { obsidian: { vault_path: clean, enabled: true }, terms_accepted: true },
        });
        setPathStatus(`Obsidian vault updated: ${clean}`);
      }
    } catch (e) {
      setPathStatus(`Could not update path: ${String(e)}`);
    }
  };

  const handleChangeSummonHotkey = (nextKey: string) =>
    summonHotkeySetting.save(nextKey, async () => {
      if (typeof window === "undefined" || !("__TAURI_INTERNALS__" in window)) return true;
      try {
        const { invoke } = await import("@tauri-apps/api/core");
        await invoke("set_summon_hotkey", { hotkey: nextKey });
        setHotkeyStatus(`Summon hotkey saved: ${nextKey.toUpperCase()}`);
        return true;
      } catch (err) {
        setHotkeyStatus(String(err));
        return false;
      }
    });

  const handleChangeCycleHotkey = (nextKey: string) =>
    cycleHotkeySetting.save(nextKey, async () => {
      if (typeof window === "undefined" || !("__TAURI_INTERNALS__" in window)) return true;
      try {
        const { invoke } = await import("@tauri-apps/api/core");
        await invoke("set_cycle_hotkey", { hotkey: nextKey });
        setHotkeyStatus(`Cycle companion hotkey saved: ${nextKey.toUpperCase()}`);
        return true;
      } catch (err) {
        setHotkeyStatus(String(err));
        return false;
      }
    });

  const filteredCats = CATEGORIES.filter((c) => {
    const q = searchQuery.trim().toLowerCase();
    if (!q) return true;
    return c.label.toLowerCase().includes(q) || c.keywords.includes(q);
  });

  return (
    <div style={{ display: "flex", height: "100%", overflow: "hidden" }}>
      {/* Left Settings Category Rail */}
      <aside
        style={{
          width: "240px",
          flexShrink: 0,
          borderRight: "1px solid var(--border-subtle)",
          padding: "16px 12px",
          display: "flex",
          flexDirection: "column",
          gap: "10px",
          background: "var(--bg-canvas)",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", padding: "0 4px" }}>
          <strong style={{ fontSize: "var(--text-sm)", fontWeight: 500 }}>Settings</strong>
          {onClose && (
            <button type="button" className="noir-btn-secondary" onClick={onClose} style={{ padding: "5px 10px", fontSize: "var(--text-xs)" }}>
              Done (Esc)
            </button>
          )}
        </div>

        <div style={{ position: "relative" }}>
          <span style={{ position: "absolute", left: "10px", top: "50%", transform: "translateY(-50%)", color: "var(--text-muted)", pointerEvents: "none", display: "inline-flex" }}>
            <IconSearch size={13} />
          </span>
          <input
            type="text"
            className="onboarding-input"
            placeholder="Find a setting..."
            aria-label="Find a setting"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            style={{ width: "100%", paddingLeft: "30px", fontSize: "var(--text-sm)" }}
          />
        </div>

        <div style={{ display: "flex", flexDirection: "column", gap: "3px" }}>
          {filteredCats.map((c) => (
            <button
              key={c.id}
              type="button"
              className={`nav-item-btn ${category === c.id ? "active" : ""}`}
              aria-current={category === c.id ? "page" : undefined}
              onClick={() => setCategory(c.id)}
              style={{ padding: "8px 10px", fontSize: "var(--text-sm)" }}
            >
              <span>{c.label}</span>
            </button>
          ))}
        </div>
      </aside>

      {/* Main Settings Content */}
      <div style={{ flex: 1, overflowY: "auto" }}>
        {category === "models" && (
          <ModelsPage gatewayPolicy={gatewayPolicy} onUpdateGatewayPolicy={onUpdateGatewayPolicy} />
        )}

        {category === "agents" && onSelectRole && (
          <AgentsPage
            activeCompanion={selectedFamily}
            activeRole={activeRole}
            onSelectRole={onSelectRole}
            sessionId={sessionId}
            daemonConnected={daemonConnected}
          />
        )}

        {category === "mcp" && (
          <IntegrationsPage daemonConnected={daemonConnected} initialTab="mcp" />
        )}

        {category === "security" && (
          <ObservatoryPage
            daemonConnected={daemonConnected}
            userSid={userSid}
            gatewayPolicy={gatewayPolicy}
            mutexHeld={mutexHeld}
            auditLocked={auditLocked}
            shadowRules={shadowRules}
            onRecheckHealth={onRecheckHealth}
          />
        )}

        {category === "general" && (
          <div className="page-container settings-page">
            <div className="page-header-block">
              <h2 className="page-title">General &amp; Companion</h2>
              <p className="page-subtitle">Personalize your companion, shortcuts, theme, and local folders</p>
            </div>

            <div className="settings-cards-stack">
              <div className="card-cockpit setting-group-card">
                <div className="card-header">
                  <span className="card-badge">Folders &amp; Vault</span>
                </div>
                <div className="setting-control-row">
                  <div className="control-label-box">
                    <span className="control-name">Project Workspace Folder</span>
                    <span className="control-sub font-mono">{workspacePath || "Default workspace"}</span>
                  </div>
                  <button className="noir-btn-secondary" onClick={() => void handlePickDirectory("workspace")}>
                    Change Folder
                  </button>
                </div>
                <div className="setting-control-row">
                  <div className="control-label-box">
                    <span className="control-name">Obsidian Vault Folder</span>
                    <span className="control-sub font-mono">{vaultPath || "Not connected"}</span>
                  </div>
                  <button className="noir-btn-secondary" onClick={() => void handlePickDirectory("vault")}>
                    Select Vault
                  </button>
                </div>
                {pathStatus && <div style={{ fontSize: "12px", color: "var(--status-emerald)", paddingTop: "6px" }}>{pathStatus}</div>}
              </div>

              <div className="card-cockpit setting-group-card">
                <div className="card-header">
                  <span className="card-badge">Companion Presentation</span>
                </div>
                <div className="setting-control-row">
                  <div className="control-label-box">
                    <span className="control-name">Active Companion</span>
                    <span className="control-sub">Choose your companion&apos;s personality and voice</span>
                  </div>
                  <div className="control-widget" style={{ display: "flex", gap: "8px", flexWrap: "wrap" }}>
                    {(["satura", "thena", "luna", "orbita"] as CharacterFamily[]).map((fam) => {
                      const active = selectedFamily === fam;
                      return (
                        <button
                          key={fam}
                          type="button"
                          className={`caelus-chip ${active ? "active" : ""}`}
                          onClick={() => onSelectFamily(fam)}
                          style={{
                            borderColor: active ? "var(--accent-cyan)" : undefined,
                            color: active ? "var(--accent-cyan)" : undefined,
                          }}
                        >
                          {fam === "satura" && <SaturaCharacter size={20} />}
                          {fam === "thena" && <ThenaCharacter size={20} />}
                          {fam === "luna" && <LunaCharacter size={20} />}
                          {fam === "orbita" && <OrbitaCharacter size={20} />}
                          <span style={{ textTransform: "capitalize" }}>{fam}</span>
                        </button>
                      );
                    })}
                  </div>
                </div>

                <div className="setting-control-row">
                  <div className="control-label-box">
                    <span className="control-name">Global summon hotkey</span>
                    <span className="control-sub">Reveal or hide the floating companion</span>
                  </div>
                  <select className="hotkey-display font-mono" value={summonHotkey} onChange={(e) => handleChangeSummonHotkey(e.target.value)}>
                    <option value="ctrl+space">Ctrl + Space</option>
                    <option value="ctrl+shift+c">Ctrl + Shift + C</option>
                    <option value="alt+space">Alt + Space</option>
                    <option value="ctrl+alt+space">Ctrl + Alt + Space</option>
                  </select>
                </div>

                <div className="setting-control-row">
                  <div className="control-label-box">
                    <span className="control-name">Cycle companion hotkey</span>
                    <span className="control-sub">Switch characters anywhere{hotkeyStatus ? ` · ${hotkeyStatus}` : ""}</span>
                  </div>
                  <select className="hotkey-display font-mono" value={cycleHotkey} onChange={(e) => handleChangeCycleHotkey(e.target.value)}>
                    <option value="alt+shift+c">Alt + Shift + C</option>
                    <option value="ctrl+alt+c">Ctrl + Alt + C</option>
                    <option value="ctrl+shift+n">Ctrl + Shift + N</option>
                  </select>
                </div>

                <div className="setting-control-row">
                  <div className="control-label-box">
                    <span className="control-name">Idle window opacity ({companionOpacity}%)</span>
                    <span className="control-sub">Transparency of the floating companion when idle</span>
                  </div>
                  <input
                    type="range"
                    min="30"
                    max="100"
                    value={companionOpacity}
                    onChange={(e) => onChangeOpacity(Number(e.target.value))}
                    className="opacity-slider"
                  />
                </div>

                <div className="setting-control-row">
                  <div className="control-label-box">
                    <span className="control-name">Animation fidelity</span>
                    <span className="control-sub">Motion density and 3D particle count</span>
                  </div>
                  <div className="segmented-selector">
                    {(["minimal", "balanced", "cinematic"] as const).map((lvl) => (
                      <button
                        key={lvl}
                        className={`seg-btn ${animationIntensity === lvl ? "active" : ""}`}
                        onClick={() => onChangeIntensity(lvl)}
                      >
                        {lvl.charAt(0).toUpperCase() + lvl.slice(1)}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="setting-control-row">
                  <div className="control-label-box">
                    <span className="control-name">Voice input device</span>
                    <span className="control-sub">Microphone used for Push-to-Talk</span>
                  </div>
                  <select
                    className="hotkey-display"
                    value={voiceInputDev}
                    onChange={(e) => {
                      const val = e.target.value;
                      void voiceInputDevSetting.save(val, () => saveVoiceUpdates({ input_device: val ? Number(val) : null }));
                    }}
                  >
                    <option value="">System Default</option>
                    {audioInputs.map((d) => (
                      <option key={d.index} value={String(d.index)}>{`[${d.index}] ${d.name}`}</option>
                    ))}
                  </select>
                </div>

                <div className="setting-control-row">
                  <div className="control-label-box">
                    <span className="control-name">Voice output device</span>
                    <span className="control-sub">Speaker/headphones used for TTS</span>
                  </div>
                  <select
                    className="hotkey-display"
                    value={voiceOutputDev}
                    onChange={(e) => {
                      const val = e.target.value;
                      void voiceOutputDevSetting.save(val, () => saveVoiceUpdates({ output_device: val ? Number(val) : null }));
                    }}
                  >
                    <option value="">System Default</option>
                    {audioOutputs.map((d) => (
                      <option key={d.index} value={String(d.index)}>{`[${d.index}] ${d.name}`}</option>
                    ))}
                  </select>
                </div>

                <div className="setting-control-row">
                  <div className="control-label-box">
                    <span className="control-name">TTS provider</span>
                    <span className="control-sub">Built-in Kokoro/SAPI5, optional local Piper CLI, or loopback CosyVoice</span>
                  </div>
                  <select
                    aria-label="TTS provider"
                    className="hotkey-display"
                    value={ttsProvider}
                    onChange={(e) => {
                      const next = normalizeTtsProvider(e.target.value);
                      void ttsProviderSetting.save(next, () => saveVoiceUpdates({ tts_provider: next }));
                    }}
                  >
                    {TTS_PROVIDER_IDS.map((id) => (
                      <option key={id} value={id}>
                        {formatProviderOptionLabel(id, ttsProvidersInfo)}
                      </option>
                    ))}
                  </select>
                </div>
                <div style={{ display: "grid", gap: "8px", padding: "8px 0" }}>
                  <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px", flexWrap: "wrap" }}>
                    <span className="control-name" style={{ fontSize: "12px" }}>Voice packs (1-click install)</span>
                    <button
                      type="button"
                      className="caelus-chip"
                      aria-expanded={showAdvancedTts}
                      onClick={() => setShowAdvancedTts((prev) => !prev)}
                    >
                      {showAdvancedTts ? "Hide advanced paths" : "Advanced paths"}
                    </button>
                  </div>
                  {voicePacks
                    .filter((p) => p.downloadable)
                    .map((pack) => {
                      const isInstalling = installingPackId === pack.id;
                      const sizeLabel = `~${pack.size_mb} MB`;
                      return (
                        <div
                          key={pack.id}
                          style={{
                            display: "flex",
                            alignItems: "center",
                            justifyContent: "space-between",
                            gap: "12px",
                            padding: "8px 10px",
                            borderRadius: "8px",
                            border: "1px solid var(--border-subtle, rgba(148, 163, 184, 0.2))",
                            background: "rgba(15, 23, 42, 0.35)",
                            flexWrap: "wrap",
                          }}
                        >
                          <div style={{ minWidth: 0, flex: "1 1 220px" }}>
                            <div style={{ display: "flex", alignItems: "center", gap: "6px", flexWrap: "wrap" }}>
                              <span style={{ fontSize: "13px", fontWeight: 600 }}>{pack.name}</span>
                              <span className="font-mono" style={{ fontSize: "11px", opacity: 0.78 }}>{sizeLabel}</span>
                              {pack.recommended && (
                                <span className="status-badge operational" style={{ fontSize: "10px", padding: "1px 6px" }}>
                                  Recommended
                                </span>
                              )}
                            </div>
                            <div className="control-sub" style={{ fontSize: "11px", marginTop: "2px" }}>
                              {pack.description}
                            </div>
                          </div>
                          <div style={{ display: "flex", alignItems: "center", gap: "6px", flexShrink: 0 }}>
                            {pack.installed ? (
                              <>
                                <span className="status-badge operational">
                                  {pack.active ? "Active" : "Installed"}
                                </span>
                                {!pack.active && (
                                  <button
                                    type="button"
                                    className="caelus-chip"
                                    onClick={() => {
                                      const next = normalizeTtsProvider(pack.provider);
                                      void ttsProviderSetting.save(next, () => saveVoiceUpdates({ tts_provider: next }));
                                    }}
                                  >
                                    Use
                                  </button>
                                )}
                              </>
                            ) : (
                              <button
                                type="button"
                                className="caelus-chip"
                                disabled={installingPackId !== null}
                                onClick={() => void handleInstallVoicePack(pack.id)}
                              >
                                {isInstalling ? "Installing..." : `Download (${sizeLabel})`}
                              </button>
                            )}
                          </div>
                        </div>
                      );
                    })}
                  {installingPackId && voicePackProgress && (
                    <div style={{ display: "grid", gap: "4px" }}>
                      <div className="font-mono" style={{ fontSize: "11px", color: "#22d3ee" }}>
                        {formatVoicePackProgress(voicePackProgress)}
                      </div>
                      {typeof voicePackProgress.percent === "number" && (
                        <div
                          style={{
                            height: "4px",
                            borderRadius: "999px",
                            background: "rgba(148, 163, 184, 0.2)",
                            overflow: "hidden",
                          }}
                        >
                          <div
                            style={{
                              width: `${Math.max(0, Math.min(100, voicePackProgress.percent))}%`,
                              height: "100%",
                              background: "#22d3ee",
                              transition: "width 150ms linear",
                            }}
                          />
                        </div>
                      )}
                    </div>
                  )}
                  {voicePackStatus && (
                    <div
                      role="status"
                      style={{
                        display: "flex",
                        alignItems: "center",
                        justifyContent: "space-between",
                        gap: "8px",
                        fontSize: "12px",
                        padding: "6px 10px",
                        borderRadius: "6px",
                        color: voicePackStatus.ok ? "#2dd4bf" : "#fb7185",
                        background: voicePackStatus.ok
                          ? "rgba(45, 212, 191, 0.1)"
                          : "rgba(251, 113, 133, 0.1)",
                        border: `1px solid ${voicePackStatus.ok ? "rgba(45, 212, 191, 0.28)" : "rgba(251, 113, 133, 0.28)"}`,
                      }}
                    >
                      <span>{voicePackStatus.msg}</span>
                      <button
                        type="button"
                        aria-label="Dismiss voice pack status"
                        onClick={() => setVoicePackStatus(null)}
                        style={{
                          background: "transparent",
                          border: "none",
                          color: "inherit",
                          cursor: "pointer",
                          fontSize: "14px",
                          lineHeight: 1,
                          padding: "0 2px",
                        }}
                      >
                        ×
                      </button>
                    </div>
                  )}
                  {voicePacks.some(
                    (p) => p.id === "kokoro_neural" && p.installed && p.package_installed === false,
                  ) && (
                    <div className="text-amber" style={{ fontSize: "12px", opacity: 0.85, padding: "2px" }}>
                      Kokoro model files are downloaded, but the kokoro-onnx Python package is not installed yet; playback will fall back to Windows SAPI5.
                    </div>
                  )}
                </div>
                {showAdvancedTts && (
                  <div className="setting-control-row" style={{ gap: "8px", flexWrap: "wrap" }}>
                    <input
                      type="text"
                      aria-label="Piper binary path"
                      className="hotkey-display"
                      placeholder="piper"
                      value={piperBinaryPath}
                      onChange={(e) => setPiperBinaryPath(e.target.value)}
                      style={{ minWidth: "150px", flex: "1 1 150px" }}
                    />
                    <input
                      type="text"
                      aria-label="Piper model path"
                      className="hotkey-display"
                      placeholder="Path to Piper .onnx model"
                      value={piperModelPath}
                      onChange={(e) => setPiperModelPath(e.target.value)}
                      style={{ minWidth: "220px", flex: "2 1 220px" }}
                    />
                    <button
                      type="button"
                      className="caelus-chip"
                      onClick={() =>
                        void saveVoiceUpdates({
                          piper_binary_path: piperBinaryPath.trim() || "piper",
                          piper_model_path: piperModelPath.trim(),
                        })
                      }
                    >
                      Save Piper Config
                    </button>
                  </div>
                )}
                {ttsProvider === "cosyvoice" && (
                  <div className="setting-control-row" style={{ gap: "8px", flexWrap: "wrap" }}>
                    <input
                      type="text"
                      aria-label="CosyVoice host"
                      className="hotkey-display"
                      placeholder="127.0.0.1"
                      value={cosyvoiceHost}
                      onChange={(e) => setCosyvoiceHost(e.target.value)}
                      style={{ minWidth: "150px", flex: "2 1 150px" }}
                    />
                    <input
                      type="text"
                      aria-label="CosyVoice port"
                      className="hotkey-display"
                      placeholder="50000"
                      value={cosyvoicePort}
                      onChange={(e) => setCosyvoicePort(e.target.value)}
                      style={{ width: "100px" }}
                    />
                    <button
                      type="button"
                      className="caelus-chip"
                      onClick={() => {
                        const check = validateCosyVoiceConfig(cosyvoiceHost, cosyvoicePort);
                        if (!check.ok) {
                          setVoiceStatus(check.error);
                          return;
                        }
                        setCosyvoiceHost(check.host);
                        setCosyvoicePort(String(check.port));
                        void saveVoiceUpdates({
                          cosyvoice_host: check.host,
                          cosyvoice_port: check.port,
                        });
                      }}
                    >
                      Save CosyVoice Config
                    </button>
                  </div>
                )}
                {ttsProvider !== "builtin" &&
                  ttsProvidersInfo.some(
                    (p) => p.name.trim().toLowerCase() === ttsProvider && p.available === false,
                  ) && (
                    <div className="text-amber" style={{ fontSize: "12px", opacity: 0.85, padding: "4px 2px" }}>
                      {ttsProvider === "piper"
                        ? "Piper is not configured or its binary/model was not found; playback will fall back to Built-in until configured."
                        : "CosyVoice server is offline; playback will fall back to Built-in until it is running locally."}
                    </div>
                  )}

                <div className="setting-control-row">
                  <div className="control-label-box">
                    <span className="control-name">Voice &amp; Speed ({voiceSpeed.toFixed(2)}x)</span>
                    <span className="control-sub">Kokoro + SAPI5 voices and playback speed</span>
                  </div>
                  <div style={{ display: "flex", gap: "8px", alignItems: "center", flexWrap: "wrap" }}>
                    <select
                      className="hotkey-display"
                      value={voiceId}
                      onChange={(e) => {
                        const val = e.target.value;
                        void voiceIdSetting.save(val, () => saveVoiceUpdates({ tts_voice: val }));
                      }}
                    >
                      {availableVoices.length === 0 && <option value={voiceId}>{voiceId}</option>}
                      {availableVoices.map((v) => (
                        <option key={`${v.engine}:${v.id}`} value={v.id}>{`[${v.engine}] ${v.name}`}</option>
                      ))}
                    </select>
                    <input
                      type="range"
                      min="0.7"
                      max="1.5"
                      step="0.05"
                      value={voiceSpeed}
                      onChange={(e) => {
                        const sp = Number(e.target.value);
                        void voiceSpeedSetting.save(sp, () => saveVoiceUpdates({ tts_speed: sp }));
                      }}
                      className="opacity-slider"
                      style={{ width: "90px" }}
                    />
                    <button
                      type="button"
                      className="caelus-chip"
                      disabled={voiceTestBusy}
                      onClick={() => void handleSpeakTest()}
                    >
                      {voiceTestBusy ? "Playing..." : "Test voice"}
                    </button>
                  </div>
                </div>

                <div className="setting-control-row">
                  <div className="control-label-box">
                    <span className="control-name">Whisper model &amp; device</span>
                    <span className="control-sub">Larger models are more accurate but use more memory and are slower; CUDA needs an NVIDIA GPU. Applies on next STT load.</span>
                  </div>
                  <div style={{ display: "flex", gap: "8px", alignItems: "center", flexWrap: "wrap" }}>
                    <select
                      className="hotkey-display"
                      aria-label="Whisper model size"
                      value={sttModelSize}
                      onChange={(e) => {
                        const val = e.target.value;
                        void sttModelSizeSetting.save(val, () => saveVoiceUpdates({ stt_model_size: val }));
                      }}
                    >
                      {!sttModelSizes.includes(sttModelSize) && <option value={sttModelSize}>{sttModelSize}</option>}
                      {sttModelSizes.map((m) => (
                        <option key={m} value={m}>{m}</option>
                      ))}
                    </select>
                    <select
                      className="hotkey-display"
                      aria-label="Whisper compute device"
                      value={sttDevice}
                      onChange={(e) => {
                        const val = e.target.value;
                        void sttDeviceSetting.save(val, () => saveVoiceUpdates({ stt_device: val }));
                      }}
                    >
                      <option value="cpu">CPU</option>
                      <option value="cuda" disabled={!cudaAvailable}>{cudaAvailable ? "CUDA (GPU)" : "CUDA (not detected)"}</option>
                    </select>
                  </div>
                </div>
                {sttDevice === "cuda" && !cudaAvailable && (
                  <div className="text-amber" style={{ fontSize: "12px", opacity: 0.85, padding: "4px 2px" }}>
                    CUDA is selected but not detected; Whisper will fall back to CPU.
                  </div>
                )}
                {sttModelCached === false && (
                  <div className="text-amber" style={{ fontSize: "12px", opacity: 0.85, padding: "4px 2px" }}>
                    {`Whisper model "${sttModelSize}" is not cached locally yet; it will be downloaded on first use.`}
                  </div>
                )}

                <div className="setting-control-row">
                  <div className="control-label-box">
                    <span className="control-name">Default voice per companion</span>
                    <span className="control-sub">Assigned voice when switching companions</span>
                  </div>
                  <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "8px" }}>
                    {(["satura", "thena", "luna", "orbita"] as const).map((comp) => (
                      <label key={comp} style={{ display: "flex", alignItems: "center", gap: "6px", fontSize: "12px" }}>
                        <span style={{ textTransform: "capitalize", minWidth: "48px" }}>{comp}</span>
                        <select
                          className="hotkey-display"
                          value={companionVoices[comp] || "af_heart"}
                          onChange={(e) => {
                            const val = e.target.value;
                            void companionVoicesSetting.save(
                              (prev) => ({ ...prev, [comp]: val }),
                              (next) => saveVoiceUpdates({ companion_voices: next }),
                            );
                          }}
                        >
                          {availableVoices.length === 0 && <option value={companionVoices[comp] || "af_heart"}>{companionVoices[comp] || "af_heart"}</option>}
                          {availableVoices.map((v) => (
                            <option key={`${comp}:${v.engine}:${v.id}`} value={v.id}>{`[${v.engine}] ${v.name}`}</option>
                          ))}
                        </select>
                      </label>
                    ))}
                  </div>
                </div>
                {voiceStatus && (
                  <div style={{ fontSize: "12px", opacity: 0.85, padding: "4px 2px", color: voiceStatus.toLowerCase().includes("error") || voiceStatus.toLowerCase().includes("failed") ? "#fda4af" : "var(--accent-cyan)" }}>
                    {voiceStatus}
                  </div>
                )}

                {onChangeTheme && (
                  <div className="setting-control-row">
                    <div className="control-label-box">
                      <span className="control-name">Theme</span>
                      <span className="control-sub">Dark astronomical or light manuscript</span>
                    </div>
                    <div className="segmented-selector">
                      {(["dark", "light"] as const).map((t) => (
                        <button
                          key={t}
                          className={`seg-btn ${theme === t ? "active" : ""}`}
                          onClick={() => onChangeTheme(t)}
                        >
                          {t.charAt(0).toUpperCase() + t.slice(1)}
                        </button>
                      ))}
                    </div>
                  </div>
                )}
              </div>

              {onOpenOnboarding && (
                <div className="card-cockpit setting-group-card">
                  <div className="setting-control-row">
                    <div className="control-label-box">
                      <span className="control-name">First-Time Setup Wizard</span>
                      <span className="control-sub">Revisit initial onboarding{userName ? ` for ${userName}` : ""}</span>
                    </div>
                    <button className="noir-btn-secondary" onClick={onOpenOnboarding}>
                      Re-run Setup Wizard
                    </button>
                  </div>
                </div>
              )}

              <div className="card-cockpit setting-group-card">
                <div className="card-header">
                  <span className="card-badge">Desktop Control &amp; Privacy</span>
                </div>
                <div className="setting-control-row">
                  <div className="control-label-box">
                    <span className="control-name">Control Mode</span>
                    <span className="control-sub">
                      {desktopMode === "drive"
                        ? "Executes desktop actions with safety approvals"
                        : desktopMode === "guide"
                        ? "Highlights where to click/type on screen without taking control"
                        : "Previews planned desktop actions in chat only"}
                    </span>
                  </div>
                  <div className="segmented-selector">
                    {(
                      [
                        { id: "drive", label: "Drive" },
                        { id: "guide", label: "Guide" },
                        { id: "dry_run", label: "Dry-Run" },
                      ] as const
                    ).map((m) => (
                      <button
                        key={m.id}
                        type="button"
                        disabled={savingDesktopControl}
                        className={`seg-btn ${desktopMode === m.id ? "active" : ""}`}
                        onClick={() => void handleSaveDesktopControl({ mode: m.id })}
                      >
                        {m.label}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="setting-control-row">
                  <div className="control-label-box">
                    <span className="control-name">Zero-latency instant commands</span>
                    <span className="control-sub">
                      Route next tab, scroll down, undo, refresh page directly without waiting for the LLM
                    </span>
                  </div>
                  <input
                    type="checkbox"
                    checked={instantCommandsEnabled}
                    disabled={savingDesktopControl}
                    onChange={(e) =>
                      void handleSaveDesktopControl({ instant_commands_enabled: e.target.checked })
                    }
                  />
                </div>

                <div className="setting-control-row">
                  <div className="control-label-box">
                    <span className="control-name">Double-Esc panic stop</span>
                    <span className="control-sub">
                      Tap Esc twice rapidly to abort active desktop automation alongside Ctrl+Alt+Esc
                    </span>
                  </div>
                  <input
                    type="checkbox"
                    checked={doubleEscAbort}
                    disabled={savingDesktopControl}
                    onChange={(e) =>
                      void handleSaveDesktopControl({ double_esc_abort: e.target.checked })
                    }
                  />
                </div>

                <div className="setting-control-row" style={{ alignItems: "flex-start" }}>
                  <div className="control-label-box">
                    <span className="control-name">Excluded Apps (Capture &amp; UIA Blocklist)</span>
                    <span className="control-sub">Comma-separated process names blocked from screen capture and UIA</span>
                  </div>
                  <div style={{ display: "flex", gap: "8px", alignItems: "center", flex: 1, maxWidth: "420px" }}>
                    <input
                      type="text"
                      className="onboarding-input"
                      value={excludedAppsText}
                      onChange={(e) => setExcludedAppsText(e.target.value)}
                      placeholder="1password.exe, bitwarden.exe, keepassxc.exe"
                      style={{ flex: 1, fontSize: "var(--text-sm)" }}
                    />
                    <button
                      type="button"
                      className="noir-btn-secondary"
                      disabled={savingDesktopControl}
                      onClick={() => void handleSaveDesktopControl()}
                    >
                      Save Blocklist
                    </button>
                  </div>
                </div>
                {desktopControlStatus && (
                  <div
                    style={{
                      fontSize: "12px",
                      paddingTop: "4px",
                      color: desktopControlStatus.toLowerCase().includes("failed")
                        ? "#fda4af"
                        : "var(--status-emerald)",
                    }}
                  >
                    {desktopControlStatus}
                  </div>
                )}
              </div>

              <div className="card-cockpit setting-group-card">
                <div className="setting-control-row" style={{ marginBottom: "10px" }}>
                  <div className="control-label-box">
                    <span className="control-name">Telegram Remote Bridge (Fail-Closed)</span>
                    <span className="control-sub">
                      {tgRunning ? "Polling active" : "Stopped"} · Keyring token: {tgConfigured ? "Configured" : "Not set"}
                    </span>
                  </div>
                  <label style={{ display: "flex", alignItems: "center", gap: "8px", fontSize: "13px" }}>
                    <input
                      type="checkbox"
                      checked={tgEnabled}
                      onChange={(e) => setTgEnabled(e.target.checked)}
                    />
                    Enable
                  </label>
                </div>
                <div style={{ display: "flex", flexDirection: "column", gap: "8px" }}>
                  <input
                    type="text"
                    className="onboarding-input"
                    value={tgChatIds}
                    onChange={(e) => setTgChatIds(e.target.value)}
                    placeholder="Allowed integer Telegram chat/user IDs (comma-separated, e.g. 123456789)"
                  />
                  <div style={{ display: "flex", gap: "8px" }}>
                    <input
                      type="password"
                      className="onboarding-input"
                      value={tgToken}
                      onChange={(e) => setTgToken(e.target.value)}
                      placeholder={tgConfigured ? "Bot token stored in Windows DPAPI keyring (leave blank to keep)" : "Paste Telegram bot token (stored in Windows keyring)"}
                      style={{ flex: 1 }}
                    />
                    <button
                      className="noir-btn-primary"
                      onClick={() => void handleSaveTelegram()}
                      disabled={!daemonConnected}
                    >
                      Save Telegram
                    </button>
                  </div>
                  {tgStatus && <div style={{ fontSize: "12px", color: "var(--text-muted)" }}>{tgStatus}</div>}
                </div>
              </div>

              <div className="card-cockpit setting-group-card">
                <div className="card-header">
                  <span className="card-badge">Keyboard Shortcuts</span>
                </div>
                <div style={{ display: "flex", flexDirection: "column", gap: "14px" }}>
                  {SHORTCUT_GROUPS.map((group) => (
                    <div key={group.label}>
                      <div
                        style={{
                          fontFamily: "var(--font-ui)",
                          fontSize: "var(--text-xs)",
                          fontWeight: 600,
                          color: "var(--text-muted)",
                          marginBottom: "4px",
                        }}
                      >
                        {group.label}
                      </div>
                      <div style={{ display: "flex", flexDirection: "column" }}>
                        {group.items.map((s) => (
                          <div key={s.keys} className="setting-control-row" style={{ padding: "7px 0" }}>
                            <span style={{ fontFamily: "var(--font-ui)", fontSize: "var(--text-sm)", color: "var(--text-secondary)" }}>
                              {s.action}
                            </span>
                            <kbd className="search-kbd" style={{ fontFamily: "var(--font-mono)", fontSize: "var(--text-code)", padding: "3px 8px" }}>
                              {s.keys}
                            </kbd>
                          </div>
                        ))}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          </div>
        )}

        {category === "backups" && (
          <div className="page-container settings-page">
            <div className="page-header-block">
              <h2 className="page-title">Backups &amp; Diagnostics</h2>
              <p className="page-subtitle">Create AES-256-GCM encrypted backups and export secret-scrubbed diagnostics</p>
            </div>
            <div className="settings-cards-stack">
              <div className="card-cockpit setting-group-card">
                <div className="setting-control-row">
                  <div className="control-label-box">
                    <span className="control-name">Backup passphrase</span>
                    <span className="control-sub">Scrypt key derivation + Win32 CNG AEAD; never persisted</span>
                  </div>
                  <div className="control-widget" style={{ display: "flex", gap: "8px" }}>
                    <input
                      type="password"
                      className="noir-input"
                      placeholder="Passphrase"
                      value={backupPassphrase}
                      onChange={(e) => setBackupPassphrase(e.target.value)}
                    />
                    <button
                      className="noir-btn-primary"
                      disabled={backupBusy || !backupPassphrase}
                      onClick={async () => {
                        if (typeof window === "undefined" || !("__TAURI_INTERNALS__" in window)) return;
                        const pp = backupPassphrase;
                        setBackupPassphrase("");
                        setBackupBusy(true);
                        setBackupStatus("Creating encrypted backup...");
                        try {
                          const { invoke } = await import("@tauri-apps/api/core");
                          const res = await invoke<{ backup_path: string; bytes: number }>("backup_create", { passphrase: pp });
                          setBackupPath(res.backup_path);
                          setBackupStatus(`Backup created (${res.bytes} bytes): ${res.backup_path}`);
                          await refreshBackups();
                        } catch (err) {
                          setBackupStatus(`Backup create failed: ${String(err)}`);
                        } finally {
                          setBackupBusy(false);
                        }
                      }}
                    >
                      Create Backup
                    </button>
                  </div>
                </div>

                <div className="setting-control-row">
                  <div className="control-label-box">
                    <span className="control-name">Verify or restore backup</span>
                    <span className="control-sub">Select a .cbak archive ({backupsList.length} found)</span>
                  </div>
                  <div className="control-widget" style={{ display: "flex", gap: "8px", flexWrap: "wrap" }}>
                    <select className="caelus-select font-mono" value={backupPath} onChange={(e) => setBackupPath(e.target.value)}>
                      <option value="">Select backup...</option>
                      {backupsList.map((b) => (
                        <option key={b.path} value={b.path}>{b.name}</option>
                      ))}
                    </select>
                    <button
                      className="noir-btn-secondary"
                      disabled={backupBusy || !backupPath || !backupPassphrase}
                      onClick={async () => {
                        if (typeof window === "undefined" || !("__TAURI_INTERNALS__" in window)) return;
                        const pp = backupPassphrase;
                        setBackupPassphrase("");
                        setBackupBusy(true);
                        try {
                          const { invoke } = await import("@tauri-apps/api/core");
                          const res = await invoke<{ valid: boolean; entries: string[] }>("backup_verify", { backupPath, passphrase: pp });
                          setBackupStatus(res.valid ? `Backup verified (${res.entries.length} entries)` : "Verification failed");
                        } catch (err) {
                          setBackupStatus(`Verify failed: ${String(err)}`);
                        } finally {
                          setBackupBusy(false);
                        }
                      }}
                    >
                      Verify
                    </button>
                    <button
                      className="noir-btn-secondary"
                      disabled={backupBusy || !backupPath || !backupPassphrase}
                      onClick={async () => {
                        if (typeof window === "undefined" || !("__TAURI_INTERNALS__" in window)) return;
                        const pp = backupPassphrase;
                        setBackupPassphrase("");
                        setBackupBusy(true);
                        try {
                          const { invoke } = await import("@tauri-apps/api/core");
                          const res = await invoke<{ restored: boolean; tombstones_purged: number }>("backup_restore", { backupPath, passphrase: pp });
                          setBackupStatus(`Restored (${res.tombstones_purged} tombstones applied)`);
                          if (onRestored) onRestored();
                        } catch (err) {
                          setBackupStatus(`Restore failed: ${String(err)}`);
                        } finally {
                          setBackupBusy(false);
                        }
                      }}
                    >
                      Restore
                    </button>
                  </div>
                </div>

                <div className="setting-control-row">
                  <div className="control-label-box">
                    <span className="control-name">Export scrubbed diagnostics</span>
                    <span className="control-sub">Generates a diagnostic archive with secrets redacted</span>
                  </div>
                  <button
                    className="noir-btn-secondary"
                    disabled={backupBusy}
                    onClick={async () => {
                      if (typeof window === "undefined" || !("__TAURI_INTERNALS__" in window)) return;
                      setBackupBusy(true);
                      try {
                        const { invoke } = await import("@tauri-apps/api/core");
                        const res = await invoke<{ path: string; size_bytes: number }>("export_diagnostics", {});
                        setBackupStatus(`Diagnostics saved: ${res.path}`);
                      } catch (err) {
                        setBackupStatus(`Export failed: ${String(err)}`);
                      } finally {
                        setBackupBusy(false);
                      }
                    }}
                  >
                    Export Diagnostics
                  </button>
                </div>

                {backupStatus && <div style={{ fontSize: "12px", color: "var(--text-secondary)", paddingTop: "8px" }}>{backupStatus}</div>}
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
};
