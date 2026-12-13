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
  initialCategory?: SettingsCategory;
  onClose?: () => void;
}

const CATEGORIES: Array<{ id: SettingsCategory; label: string; keywords: string }> = [
  { id: "general", label: "General & Companion", keywords: "name theme companion opacity hotkey workspace vault" },
  { id: "models", label: "Models & Hardware", keywords: "ollama local cloud openrouter gemini vram gpu ram policy" },
  { id: "agents", label: "Agents & Permissions", keywords: "role scholar architect advisor companion subagent rbac" },
  { id: "mcp", label: "External Tools (MCP)", keywords: "mcp server stdio sandbox tools" },
  { id: "security", label: "Security & Observatory", keywords: "quarantine audit sid mutex shadow rules" },
  { id: "backups", label: "Backups & Diagnostics", keywords: "backup restore cbak diagnostics export" },
];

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
  initialCategory = "general",
  onClose,
}) => {
  const [category, setCategory] = useState<SettingsCategory>(initialCategory);
  const [searchQuery, setSearchQuery] = useState("");
  const [summonHotkey, setSummonHotkey] = useState("ctrl+space");
  const [cycleHotkey, setCycleHotkey] = useState("alt+shift+c");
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

  useEffect(() => {
    if (typeof window === "undefined" || !("__TAURI_INTERNALS__" in window) || !daemonConnected) return;
    import("@tauri-apps/api/core").then(async ({ invoke }) => {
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
    });
  }, [daemonConnected]);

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
          if (hk.summon_hotkey) setSummonHotkey(hk.summon_hotkey);
          if (hk.cycle_hotkey) setCycleHotkey(hk.cycle_hotkey);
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
        await invoke("complete_onboarding", { payload: { workspace_root: clean, terms_accepted: true } });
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

  const handleChangeSummonHotkey = async (nextKey: string) => {
    setSummonHotkey(nextKey);
    if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
      try {
        const { invoke } = await import("@tauri-apps/api/core");
        await invoke("set_summon_hotkey", { hotkey: nextKey });
        setHotkeyStatus(`Summon hotkey saved: ${nextKey.toUpperCase()}`);
      } catch (err) {
        setHotkeyStatus(String(err));
      }
    }
  };

  const handleChangeCycleHotkey = async (nextKey: string) => {
    setCycleHotkey(nextKey);
    if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
      try {
        const { invoke } = await import("@tauri-apps/api/core");
        await invoke("set_cycle_hotkey", { hotkey: nextKey });
        setHotkeyStatus(`Cycle companion hotkey saved: ${nextKey.toUpperCase()}`);
      } catch (err) {
        setHotkeyStatus(String(err));
      }
    }
  };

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
          <strong style={{ fontSize: "14px" }}>Settings</strong>
          {onClose && (
            <button type="button" className="noir-btn-secondary" onClick={onClose} style={{ padding: "4px 10px", fontSize: "11.5px" }}>
              Done (Esc)
            </button>
          )}
        </div>

        <div style={{ position: "relative" }}>
          <span style={{ position: "absolute", left: "10px", top: "50%", transform: "translateY(-50%)", opacity: 0.55, pointerEvents: "none", display: "inline-flex" }}>
            <IconSearch size={13} />
          </span>
          <input
            type="text"
            className="onboarding-input"
            placeholder="Find a setting..."
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            style={{ width: "100%", paddingLeft: "30px", fontSize: "12.5px" }}
          />
        </div>

        <div style={{ display: "flex", flexDirection: "column", gap: "3px" }}>
          {filteredCats.map((c) => (
            <button
              key={c.id}
              type="button"
              className={`nav-item-btn ${category === c.id ? "active" : ""}`}
              onClick={() => setCategory(c.id)}
              style={{ padding: "8px 10px", fontSize: "12.5px" }}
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
                      className="noir-input font-mono"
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
