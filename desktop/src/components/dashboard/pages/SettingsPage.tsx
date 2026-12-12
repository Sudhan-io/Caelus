import React, { useState, useEffect } from "react";
import { ObservatoryPage, ShadowRuleItem } from "./ObservatoryPage";
import {
  CharacterFamily,
  SaturaCharacter,
  LunaCharacter,
  OrbitaCharacter,
  ThenaCharacter,
} from "../../characters/CelestialCharacters";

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
  mutexHeld?: boolean;
  auditLocked?: boolean;
  shadowRules?: ShadowRuleItem[];
  onRecheckHealth?: () => Promise<void>;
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
  mutexHeld = false,
  auditLocked = false,
  shadowRules = [],
  onRecheckHealth,
}) => {
  const [settingsTab, setSettingsTab] = useState<"preferences" | "security">("preferences");
  const [summonHotkey, setSummonHotkey] = useState("ctrl+space");
  const [cycleHotkey, setCycleHotkey] = useState("alt+shift+c");
  const [hotkeyStatus, setHotkeyStatus] = useState<string>("");
  const [backupPassphrase, setBackupPassphrase] = useState("");
  const [backupPath, setBackupPath] = useState("");
  const [backupsList, setBackupsList] = useState<Array<{ name: string; path: string; bytes: number }>>([]);
  const [backupStatus, setBackupStatus] = useState<string>("");
  const [backupBusy, setBackupBusy] = useState(false);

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
      });
      void refreshBackups();
    }
  }, []);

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

  if (settingsTab === "security") {
    return (
      <div className="page-container settings-page">
        <div className="noir-subtabs">
          <button type="button" className="noir-subtab" onClick={() => setSettingsTab("preferences")}>
            Preferences
          </button>
          <button type="button" className="noir-subtab active" onClick={() => setSettingsTab("security")}>
            Security &amp; Diagnostics
          </button>
        </div>
        <ObservatoryPage
          daemonConnected={daemonConnected}
          userSid={userSid}
          gatewayPolicy={gatewayPolicy}
          mutexHeld={mutexHeld}
          auditLocked={auditLocked}
          shadowRules={shadowRules}
          onRecheckHealth={onRecheckHealth}
        />
      </div>
    );
  }

  return (
    <div className="page-container settings-page">
      <div className="noir-subtabs">
        <button type="button" className="noir-subtab active" onClick={() => setSettingsTab("preferences")}>
          Preferences
        </button>
        <button type="button" className="noir-subtab" onClick={() => setSettingsTab("security")}>
          Security &amp; Diagnostics
        </button>
      </div>
      <div className="page-header-block">
        <h2 className="page-title">Settings</h2>
        <p className="page-subtitle">
          Companion appearance, shortcuts, backups, and security diagnostics
        </p>
      </div>

      <div className="settings-cards-stack">
        <div className="card-cockpit setting-group-card">
          <div className="card-header">
            <span className="card-badge">Companion presentation</span>
          </div>

          <div className="setting-control-row">
            <div className="control-label-box">
              <span className="control-name">Global summon hotkey</span>
              <span className="control-sub">Keyboard shortcut to reveal or hide the floating companion</span>
            </div>
            <div className="control-widget">
              <select
                className="hotkey-display font-mono"
                value={summonHotkey}
                onChange={(e) => handleChangeSummonHotkey(e.target.value)}
                style={{ cursor: "pointer" }}
              >
                <option value="ctrl+space">Ctrl + Space</option>
                <option value="ctrl+shift+c">Ctrl + Shift + C</option>
                <option value="alt+space">Alt + Space</option>
                <option value="ctrl+alt+space">Ctrl + Alt + Space</option>
              </select>
            </div>
          </div>

          <div className="setting-control-row">
            <div className="control-label-box">
              <span className="control-name">Cycle companion hotkey</span>
              <span className="control-sub">
                Switch between Satura, Thena, Luna, and Orbita (also Ctrl+Tab inside companion window)
                {hotkeyStatus ? ` · ${hotkeyStatus}` : ""}
              </span>
            </div>
            <div className="control-widget">
              <select
                className="hotkey-display font-mono"
                value={cycleHotkey}
                onChange={(e) => handleChangeCycleHotkey(e.target.value)}
                style={{ cursor: "pointer" }}
              >
                <option value="alt+shift+c">Alt + Shift + C</option>
                <option value="ctrl+alt+c">Ctrl + Alt + C</option>
                <option value="ctrl+shift+n">Ctrl + Shift + N</option>
              </select>
            </div>
          </div>

          <div className="setting-control-row">
            <div className="control-label-box">
              <span className="control-name">Idle window opacity</span>
              <span className="control-sub">Transparency of the floating companion when idle ({companionOpacity}%)</span>
            </div>
            <div className="control-widget">
              <input
                type="range"
                min="30"
                max="100"
                value={companionOpacity}
                onChange={(e) => onChangeOpacity(Number(e.target.value))}
                className="opacity-slider"
              />
            </div>
          </div>

          <div className="setting-control-row">
            <div className="control-label-box">
              <span className="control-name">Animation fidelity</span>
              <span className="control-sub">Motion density and 3D orbital particle count</span>
            </div>
            <div className="control-widget">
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
          </div>

          {onChangeTheme && (
            <div className="setting-control-row">
              <div className="control-label-box">
                <span className="control-name">Workspace theme</span>
                <span className="control-sub">Switch between dark astronomical and light manuscript themes</span>
              </div>
              <div className="control-widget">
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
            </div>
          )}

          <div className="setting-control-row">
            <div className="control-label-box">
              <span className="control-name">Active celestial companion</span>
              <span className="control-sub">Select the 3D holographic companion family</span>
            </div>
            <div className="control-widget">
              <div className="segmented-selector">
                {(["satura", "luna", "orbita", "thena"] as const).map((fam) => (
                  <button
                    key={fam}
                    className={`seg-btn ${selectedFamily === fam ? "active" : ""}`}
                    onClick={() => onSelectFamily(fam)}
                  >
                    {fam.charAt(0).toUpperCase() + fam.slice(1)}
                  </button>
                ))}
              </div>
            </div>
          </div>

          {/* Live Family Avatar Preview */}
          <div className="family-live-preview-card">
            <div className="preview-canvas-box">
              {selectedFamily === "satura" && <SaturaCharacter size={104} interactive={true} />}
              {selectedFamily === "luna" && <LunaCharacter size={104} interactive={true} />}
              {selectedFamily === "orbita" && <OrbitaCharacter size={104} interactive={true} />}
              {selectedFamily === "thena" && <ThenaCharacter size={104} interactive={true} />}
            </div>
            <div className="preview-info-box">
              <span className="preview-fam-title">
                {selectedFamily === "satura" && "Satura — 3D Saturnian particle sphere and rings"}
                {selectedFamily === "luna" && "Luna — 3D prolate lunar ellipsoid and crescent halo"}
                {selectedFamily === "orbita" && "Orbita — 3D mechanical gyroscopic orrery and singularity"}
                {selectedFamily === "thena" && "Thena — 3D holographic feminine maiden and seraphic ribbons"}
              </span>
              <p className="preview-fam-desc">
                {selectedFamily === "satura" &&
                  "Planetary AI core with 3D Fibonacci golden-spiral particle nodes, concentric Cassini-division orbital rings, and dynamic acoustic wave tracking."}
                {selectedFamily === "luna" &&
                  "Living prolate lunar entity with 3D geodesic meridian ribs, Fibonacci ellipsoid particles, and a counter-rotating crescent-phase stardust halo."}
                {selectedFamily === "orbita" &&
                  "3D Fibonacci particle singularity surrounded by triple concentric articulating gimbal rings with unified depth-sorted occlusion."}
                {selectedFamily === "thena" &&
                  "Sculpted 3D feminine silhouette with flowing celestial hair, almond eyes with Poisson blinking, orbiting starlight tiara, and helical silk ribbons."}
              </p>
            </div>
          </div>
        </div>

        {/* Identity & Process Token */}
        <div className="card-cockpit setting-group-card">
          <div className="card-header">
            <span className="card-badge">Authenticated identity</span>
          </div>

          <div className="setting-control-row">
            <div className="control-label-box">
              <span className="control-name">Win32 process user SID</span>
              <span className="control-sub">Resolved directly via OpenProcessToken and GetTokenInformation</span>
            </div>
            <div className="control-widget">
              <span className="font-mono sid-badge">{userSid || "Resolving"}</span>
            </div>
          </div>
        </div>

        {/* Encrypted Backup & Restore Vault */}
        <div className="card-cockpit setting-group-card">
          <div className="card-header">
            <span className="card-badge">Encrypted Backup Vault (AES-256-GCM)</span>
          </div>

          <div className="setting-control-row">
            <div className="control-label-box">
              <span className="control-name">Backup passphrase</span>
              <span className="control-sub">Scrypt key derivation + Win32 CNG AEAD; never persisted or logged</span>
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
                className="ribbon-action-btn"
                disabled={backupBusy || !backupPassphrase}
                onClick={async () => {
                  if (typeof window === "undefined" || !("__TAURI_INTERNALS__" in window)) {
                    setBackupStatus("Backup creation requires Caelus Desktop.");
                    return;
                  }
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
              <span className="control-sub">Check backup integrity or restore from a saved archive</span>
            </div>
            <div className="control-widget" style={{ display: "flex", gap: "8px", flexWrap: "wrap", alignItems: "center" }}>
              <select
                className="noir-input font-mono"
                value={backupPath}
                onChange={(e) => setBackupPath(e.target.value)}
                onFocus={refreshBackups}
                style={{ maxWidth: "240px" }}
              >
                <option value="">Select backup archive...</option>
                {backupsList.map((b) => (
                  <option key={b.path} value={b.path}>{b.name}</option>
                ))}
              </select>
              <button
                className="ribbon-action-btn"
                disabled={backupBusy || !backupPath || !backupPassphrase}
                onClick={async () => {
                  if (typeof window === "undefined" || !("__TAURI_INTERNALS__" in window)) {
                    setBackupStatus("Backup creation requires Caelus Desktop.");
                    return;
                  }
                  const pp = backupPassphrase;
                  setBackupPassphrase("");
                  setBackupBusy(true);
                  setBackupStatus("Verifying archive...");
                  try {
                    const { invoke } = await import("@tauri-apps/api/core");
                    const res = await invoke<{ valid: boolean; entries: string[] }>("backup_verify", { backupPath, passphrase: pp });
                    setBackupStatus(`Verified (${res.entries?.join(", ")})`);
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
                className="ribbon-action-btn"
                disabled={backupBusy || !backupPath || !backupPassphrase}
                onClick={async () => {
                  if (typeof window === "undefined" || !("__TAURI_INTERNALS__" in window)) {
                    setBackupStatus("Backup restore requires Caelus Desktop.");
                    return;
                  }
                  if (!window.confirm("Restore this encrypted backup? Current memory.db will be replaced and tombstoned records will be purged.")) {
                    return;
                  }
                  const pp = backupPassphrase;
                  setBackupPassphrase("");
                  setBackupBusy(true);
                  setBackupStatus("Restoring archive...");
                  try {
                    const { invoke } = await import("@tauri-apps/api/core");
                    const res = await invoke<{ restored: boolean; tombstones_purged: number }>("backup_restore", { backupPath, passphrase: pp });
                    setBackupStatus(`Restored (tombstones purged: ${res.tombstones_purged})`);
                    onRestored?.();
                  } catch (err) {
                    setBackupStatus(`Restore failed: ${String(err)}`);
                  } finally {
                    setBackupBusy(false);
                  }
                }}
              >
                Restore
              </button>
              <button
                className="ribbon-action-btn"
                disabled={backupBusy}
                onClick={async () => {
                  if (typeof window === "undefined" || !("__TAURI_INTERNALS__" in window)) {
                    setBackupStatus("Diagnostics export requires Caelus Desktop.");
                    return;
                  }
                  setBackupBusy(true);
                  setBackupStatus("Scrubbing logs & exporting diagnostics...");
                  try {
                    const { invoke } = await import("@tauri-apps/api/core");
                    const res = await invoke<{ path: string; size_bytes: number }>("export_diagnostics", {});
                    setBackupStatus(`Diagnostics bundle saved: ${res.path} (${res.size_bytes} bytes)`);
                  } catch (err) {
                    setBackupStatus(`Diagnostics export failed: ${String(err)}`);
                  } finally {
                    setBackupBusy(false);
                  }
                }}
              >
                Export Diagnostics
              </button>
            </div>
          </div>

          {backupStatus && (
            <div className="font-mono" style={{ padding: "8px 14px", fontSize: "11px", color: "#94a3b8" }}>
              {backupStatus}
            </div>
          )}
        </div>

        {onOpenOnboarding && (
          <div className="card-cockpit setting-group-card">
            <div className="card-header">
              <span className="card-badge">Profile & Setup Wizard</span>
            </div>
            <div className="setting-control-row">
              <div className="control-label-box">
                <span className="control-name">First-Time Setup & Onboarding</span>
                <span className="control-sub">
                  Update your name{userName ? ` (${userName})` : ""}, API keys (OpenRouter, Gemini, NVIDIA, FreeLLMAPI), workspace folder, or Obsidian vault path
                </span>
              </div>
              <div className="control-widget">
                <button className="ribbon-action-btn" onClick={onOpenOnboarding}>
                  Re-run Setup Wizard
                </button>
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
};
