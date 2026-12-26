pub mod ipc;

use std::sync::Arc;
use ipc::CaelusIpcClient;
use tauri::menu::{Menu, MenuItem};
use tauri::tray::TrayIconBuilder;
use tauri::{AppHandle, Emitter, Manager, State};
use tauri_plugin_global_shortcut::{GlobalShortcutExt, Shortcut, ShortcutState};

#[derive(serde::Serialize, serde::Deserialize, Clone, Copy, Debug)]
pub struct WindowPosition {
    pub x: i32,
    pub y: i32,
}

#[derive(serde::Serialize, serde::Deserialize, Clone, Debug)]
pub struct HotkeyConfig {
    pub summon_hotkey: String,
    pub cycle_hotkey: String,
}

#[derive(serde::Serialize, serde::Deserialize, Clone, Debug)]
pub struct DaemonBootStatus {
    pub status: String,
    pub error: Option<String>,
    pub pid: Option<u32>,
    pub interpreter: Option<String>,
}

pub struct AppState {
    pub client: Arc<CaelusIpcClient>,
    pub hotkeys: std::sync::Mutex<HotkeyConfig>,
    pub pending_approvals: std::sync::Mutex<Vec<serde_json::Value>>,
    pub daemon_boot: Arc<std::sync::Mutex<DaemonBootStatus>>,
    pub active_sessions: Arc<std::sync::Mutex<std::collections::HashSet<String>>>,
    pub ptt_held: Arc<std::sync::atomic::AtomicBool>,
    pub double_esc_abort: Arc<std::sync::atomic::AtomicBool>,
}

fn get_companion_pos_path() -> std::path::PathBuf {
    if let Ok(profile) = std::env::var("USERPROFILE") {
        let p = std::path::PathBuf::from(profile).join(".caelus");
        let _ = std::fs::create_dir_all(&p);
        p.join("companion_pos.json")
    } else if let Ok(home) = std::env::var("HOME") {
        let p = std::path::PathBuf::from(home).join(".caelus");
        let _ = std::fs::create_dir_all(&p);
        p.join("companion_pos.json")
    } else {
        std::path::PathBuf::from(".caelus_companion_pos.json")
    }
}

#[tauri::command]
fn save_companion_position(x: i32, y: i32) -> Result<(), String> {
    let path = get_companion_pos_path();
    let pos = WindowPosition { x, y };
    if let Ok(data) = serde_json::to_string_pretty(&pos) {
        let _ = std::fs::write(path, data);
    }
    Ok(())
}

#[tauri::command]
fn load_companion_position() -> Result<Option<WindowPosition>, String> {
    let path = get_companion_pos_path();
    if path.exists() {
        if let Ok(content) = std::fs::read_to_string(path) {
            if let Ok(pos) = serde_json::from_str::<WindowPosition>(&content) {
                return Ok(Some(pos));
            }
        }
    }
    Ok(None)
}

fn clamp_pos_to_monitor(
    window: &tauri::WebviewWindow,
    pos: tauri::PhysicalPosition<i32>,
) -> Option<tauri::PhysicalPosition<i32>> {
    // Ignore Windows minimized/hidden sentinel coordinates (-32000, -32000)
    if pos.x <= -16000 || pos.y <= -16000 {
        return None;
    }
    let size = window.outer_size().ok()?;
    let w = size.width as i32;
    let h = size.height as i32;
    let cx = pos.x + w / 2;
    let cy = pos.y + h / 2;

    let monitors = window.available_monitors().ok()?;
    let target = monitors
        .into_iter()
        .min_by_key(|m| {
            let mp = m.position();
            let ms = m.size();
            let mx = mp.x + (ms.width as i32) / 2;
            let my = mp.y + (ms.height as i32) / 2;
            let dx = (cx - mx) as i64;
            let dy = (cy - my) as i64;
            dx * dx + dy * dy
        })
        .or_else(|| window.current_monitor().ok().flatten())
        .or_else(|| window.primary_monitor().ok().flatten())?;

    let mp = target.position();
    let ms = target.size();
    let orb_pad = (60.0 * target.scale_factor()).round() as i32;

    let min_cx = mp.x + orb_pad;
    let max_cx = (mp.x + ms.width as i32 - orb_pad).max(min_cx);
    let min_cy = mp.y + orb_pad;
    let max_cy = (mp.y + ms.height as i32 - orb_pad).max(min_cy);

    let clamped_cx = cx.clamp(min_cx, max_cx);
    let clamped_cy = cy.clamp(min_cy, max_cy);

    Some(tauri::PhysicalPosition::new(clamped_cx - w / 2, clamped_cy - h / 2))
}

fn clamp_window_in_place(window: &tauri::WebviewWindow) {
    if let Ok(pos) = window.outer_position() {
        if let Some(clamped) = clamp_pos_to_monitor(window, pos) {
            if clamped.x != pos.x || clamped.y != pos.y {
                let _ = window.set_position(clamped);
            }
            let _ = save_companion_position(clamped.x, clamped.y);
        }
    }
}

#[tauri::command]
fn toggle_companion(app: AppHandle) -> Result<bool, String> {
    if let Some(companion) = app.get_webview_window("companion") {
        let is_vis = companion.is_visible().map_err(|e| e.to_string())?;
        if is_vis {
            companion.hide().map_err(|e| e.to_string())?;
            Ok(false)
        } else {
            let _ = companion.unminimize();
            clamp_window_in_place(&companion);
            companion.show().map_err(|e| e.to_string())?;
            let _ = companion.set_focus();
            let _ = companion.emit("caelus://companion-summoned", ());
            Ok(true)
        }
    } else {
        Err("Companion window not found".to_string())
    }
}

fn apply_capture_exclusion(window: &tauri::WebviewWindow) {
    #[cfg(target_os = "windows")]
    {
        use std::ffi::c_void;
        const WDA_EXCLUDEFROMCAPTURE: u32 = 0x0000_0011;
        #[link(name = "user32")]
        extern "system" {
            fn SetWindowDisplayAffinity(hwnd: *mut c_void, dw_affinity: u32) -> i32;
        }
        if let Ok(hwnd) = window.hwnd() {
            unsafe {
                let _ = SetWindowDisplayAffinity(hwnd.0 as *mut c_void, WDA_EXCLUDEFROMCAPTURE);
            }
        }
    }
    #[cfg(not(target_os = "windows"))]
    let _ = window;
}

fn signal_hardware_abort_event() {
    #[cfg(target_os = "windows")]
    {
        use std::ffi::{c_void, OsStr};
        use std::os::windows::ffi::OsStrExt;
        use std::ptr;
        #[link(name = "kernel32")]
        extern "system" {
            fn CreateEventW(
                lp_event_attributes: *mut c_void,
                b_manual_reset: i32,
                b_initial_state: i32,
                lp_name: *const u16,
            ) -> *mut c_void;
            fn SetEvent(h_event: *mut c_void) -> i32;
            fn CloseHandle(h_object: *mut c_void) -> i32;
        }
        let sid = ipc::get_current_user_sid().unwrap_or_else(|_| "default".to_string());
        let name = format!(r"Local\CaelusAbortEvent-{}", sid);
        let wide: Vec<u16> = OsStr::new(&name).encode_wide().chain(std::iter::once(0)).collect();
        unsafe {
            let h = CreateEventW(ptr::null_mut(), 1, 0, wide.as_ptr());
            if !h.is_null() {
                let _ = SetEvent(h);
                let _ = CloseHandle(h);
            }
        }
    }
}

fn trigger_emergency_abort(app: &AppHandle) {
    signal_hardware_abort_event();
    if let Some(ov) = app.get_webview_window("overlay") {
        let _ = ov.hide();
    }
    if let Some(st) = app.try_state::<AppState>() {
        if let Ok(mut pending) = st.pending_approvals.lock() {
            pending.clear();
        }
        let active_sids: Vec<String> = st
            .active_sessions
            .lock()
            .map(|s| s.iter().cloned().collect())
            .unwrap_or_default();
        let c = Arc::clone(&st.client);
        std::thread::spawn(move || {
            for sid in active_sids {
                let _ = c.cancel_turn(&sid);
            }
            let _ = c.cancel_turn("desktop-client");
            let _ = c.cancel_turn("companion-pill");
            if c.probe_pipe_exists() {
                let _ = c.call_rpc("caelus.voice_stop", serde_json::json!({}));
            }
        });
    }
    let _ = app.emit("caelus://emergency-abort", ());
}

fn spawn_double_esc_monitor(app: AppHandle, enabled: Arc<std::sync::atomic::AtomicBool>) {
    #[cfg(target_os = "windows")]
    {
        std::thread::Builder::new()
            .name("caelus-double-esc-monitor".to_string())
            .spawn(move || {
                const VK_ESCAPE: i32 = 0x1B;
                #[link(name = "user32")]
                extern "system" {
                    fn GetAsyncKeyState(v_key: i32) -> i16;
                }
                let mut was_down = false;
                let mut last_press: Option<std::time::Instant> = None;
                loop {
                    std::thread::sleep(std::time::Duration::from_millis(25));
                    let is_down = unsafe { (GetAsyncKeyState(VK_ESCAPE) as u16) & 0x8000 != 0 };
                    if is_down && !was_down {
                        if enabled.load(std::sync::atomic::Ordering::Relaxed) {
                            let now = std::time::Instant::now();
                            let is_double = last_press
                                .map(|prev| {
                                    let elapsed = now.duration_since(prev);
                                    elapsed >= std::time::Duration::from_millis(40)
                                        && elapsed <= std::time::Duration::from_millis(400)
                                })
                                .unwrap_or(false);
                            if is_double {
                                last_press = None;
                                signal_hardware_abort_event();
                                let overlay_vis = app
                                    .get_webview_window("overlay")
                                    .and_then(|ov| ov.is_visible().ok())
                                    .unwrap_or(false);
                                let has_active_work = overlay_vis
                                    || app
                                        .try_state::<AppState>()
                                        .map(|st| {
                                            let active_non_empty = st
                                                .active_sessions
                                                .lock()
                                                .map(|s| !s.is_empty())
                                                .unwrap_or(false);
                                            let pending_non_empty = st
                                                .pending_approvals
                                                .lock()
                                                .map(|p| !p.is_empty())
                                                .unwrap_or(false);
                                            active_non_empty || pending_non_empty
                                        })
                                        .unwrap_or(false);
                                if has_active_work {
                                    trigger_emergency_abort(&app);
                                }
                            } else {
                                last_press = Some(now);
                            }
                        } else {
                            last_press = None;
                        }
                    }
                    was_down = is_down;
                }
            })
            .ok();
    }
    #[cfg(not(target_os = "windows"))]
    {
        let _ = app;
        let _ = enabled;
    }
}

fn load_double_esc_abort() -> bool {
    let path = get_caelus_config_path();
    if path.exists() {
        if let Ok(content) = std::fs::read_to_string(&path) {
            if let Ok(val) = serde_json::from_str::<serde_json::Value>(&content) {
                return val
                    .get("desktop_control")
                    .and_then(|d| d.get("double_esc_abort"))
                    .and_then(|b| b.as_bool())
                    .unwrap_or(true);
            }
        }
    }
    true
}

#[tauri::command]
fn hide_overlay(app: AppHandle) -> Result<(), String> {
    if let Some(ov) = app.get_webview_window("overlay") {
        let _ = ov.hide();
    }
    Ok(())
}

#[tauri::command]
async fn get_desktop_control(state: State<'_, AppState>) -> Result<serde_json::Value, String> {
    call_daemon_rpc(&state, "caelus.get_desktop_control", serde_json::json!({}), 10).await
}

#[tauri::command]
async fn update_desktop_control(
    state: State<'_, AppState>,
    updates: serde_json::Value,
) -> Result<serde_json::Value, String> {
    let res = call_daemon_rpc(&state, "caelus.update_desktop_control", updates.clone(), 10).await?;
    if let Some(flag) = res.get("double_esc_abort").and_then(|v| v.as_bool()) {
        state
            .double_esc_abort
            .store(flag, std::sync::atomic::Ordering::SeqCst);
    }
    Ok(res)
}

fn open_or_focus_main_dashboard(app: &AppHandle) -> Result<(), String> {
    if let Some(main) = app.get_webview_window("main") {
        let _ = main.unminimize();
        let _ = main.show();
        let _ = main.set_focus();
        Ok(())
    } else {
        let cfg = app
            .config()
            .app
            .windows
            .iter()
            .find(|w| w.label == "main")
            .cloned()
            .ok_or_else(|| "Main dashboard window config not found".to_string())?;
        let win = tauri::WebviewWindowBuilder::from_config(app, &cfg)
            .map_err(|e| e.to_string())?
            .build()
            .map_err(|e| e.to_string())?;
        let _ = win.set_focus();
        Ok(())
    }
}

#[tauri::command]
fn focus_main_dashboard(app: AppHandle) -> Result<(), String> {
    open_or_focus_main_dashboard(&app)
}

#[tauri::command]
fn set_companion_mode(app: AppHandle, mode: String) -> Result<(), String> {
    if let Some(companion) = app.get_webview_window("companion") {
        if mode == "minimal" {
            companion
                .set_size(tauri::LogicalSize::new(640.0, 280.0))
                .map_err(|e| e.to_string())?;
        } else {
            companion
                .set_size(tauri::LogicalSize::new(380.0, 520.0))
                .map_err(|e| e.to_string())?;
        }
        let _ = companion.emit("caelus://set-companion-mode", &mode);
        Ok(())
    } else {
        Err("Companion window not found".to_string())
    }
}

#[tauri::command]
async fn get_daemon_health(state: State<'_, AppState>) -> Result<serde_json::Value, String> {
    let client = Arc::clone(&state.client);
    tauri::async_runtime::spawn_blocking(move || client.health_check())
        .await
        .map_err(|e| format!("Health task join error: {e}"))?
}

#[tauri::command]
async fn list_backups(state: State<'_, AppState>) -> Result<serde_json::Value, String> {
    let client = Arc::clone(&state.client);
    tauri::async_runtime::spawn_blocking(move || {
        client.call_rpc_with_timeouts(
            "caelus.list_backups",
            serde_json::json!({}),
            std::time::Duration::from_secs(5),
            std::time::Duration::from_secs(15),
        )
    })
    .await
    .map_err(|e| format!("List backups join error: {e}"))?
}

#[tauri::command]
async fn backup_create(
    state: State<'_, AppState>,
    passphrase: String,
    dest_path: Option<String>,
) -> Result<serde_json::Value, String> {
    let client = Arc::clone(&state.client);
    tauri::async_runtime::spawn_blocking(move || {
        client.call_rpc_with_timeouts(
            "caelus.backup_create",
            serde_json::json!({ "passphrase": passphrase, "dest_path": dest_path }),
            std::time::Duration::from_secs(5),
            std::time::Duration::from_secs(95),
        )
    })
    .await
    .map_err(|e| format!("Backup create join error: {e}"))?
}

#[tauri::command]
async fn backup_verify(
    state: State<'_, AppState>,
    backup_path: String,
    passphrase: String,
) -> Result<serde_json::Value, String> {
    let client = Arc::clone(&state.client);
    tauri::async_runtime::spawn_blocking(move || {
        client.call_rpc_with_timeouts(
            "caelus.backup_verify",
            serde_json::json!({ "backup_path": backup_path, "passphrase": passphrase }),
            std::time::Duration::from_secs(5),
            std::time::Duration::from_secs(95),
        )
    })
    .await
    .map_err(|e| format!("Backup verify join error: {e}"))?
}

#[tauri::command]
async fn backup_restore(
    state: State<'_, AppState>,
    backup_path: String,
    passphrase: String,
) -> Result<serde_json::Value, String> {
    let client = Arc::clone(&state.client);
    tauri::async_runtime::spawn_blocking(move || {
        client.call_rpc_with_timeouts(
            "caelus.backup_restore",
            serde_json::json!({ "backup_path": backup_path, "passphrase": passphrase }),
            std::time::Duration::from_secs(5),
            std::time::Duration::from_secs(95),
        )
    })
    .await
    .map_err(|e| format!("Backup restore join error: {e}"))?
}

#[tauri::command]
async fn set_quarantine_mode(
    state: State<'_, AppState>,
    enabled: bool,
    reason: Option<String>,
) -> Result<serde_json::Value, String> {
    let client = Arc::clone(&state.client);
    tauri::async_runtime::spawn_blocking(move || {
        client.call_rpc_with_timeouts(
            "caelus.set_quarantine_mode",
            serde_json::json!({ "enabled": enabled, "reason": reason.unwrap_or_default() }),
            std::time::Duration::from_secs(5),
            std::time::Duration::from_secs(15),
        )
    })
    .await
    .map_err(|e| format!("Set quarantine mode join error: {e}"))?
}

struct ActiveSessionGuard {
    sessions: Arc<std::sync::Mutex<std::collections::HashSet<String>>>,
    session_id: String,
}

impl Drop for ActiveSessionGuard {
    fn drop(&mut self) {
        if let Ok(mut set) = self.sessions.lock() {
            set.remove(&self.session_id);
        }
    }
}

async fn call_daemon_rpc(
    state: &State<'_, AppState>,
    method: &'static str,
    params: serde_json::Value,
    timeout_secs: u64,
) -> Result<serde_json::Value, String> {
    let client = Arc::clone(&state.client);
    tauri::async_runtime::spawn_blocking(move || {
        client.call_rpc_with_timeouts(
            method,
            params,
            std::time::Duration::from_secs(3),
            std::time::Duration::from_secs(timeout_secs),
        )
    })
    .await
    .map_err(|e| format!("{method} join error: {e}"))?
}

#[tauri::command]
async fn send_prompt(
    app: AppHandle,
    state: State<'_, AppState>,
    prompt: String,
    companion_id: Option<String>,
    role_id: Option<String>,
    session_id: Option<String>,
    ephemeral: Option<bool>,
    image_data_url: Option<String>,
    chat_mode: Option<String>,
    workspace_root: Option<String>,
) -> Result<String, String> {
    let client = Arc::clone(&state.client);
    let sid = session_id.unwrap_or_else(|| "desktop-client".to_string());
    let is_ephemeral = ephemeral.unwrap_or(false);
    let sid_emit = sid.clone();
    let sessions_arc = Arc::clone(&state.active_sessions);
    if let Ok(mut set) = sessions_arc.lock() {
        set.insert(sid.clone());
    }
    tauri::async_runtime::spawn_blocking(move || {
        let _guard = ActiveSessionGuard {
            sessions: sessions_arc,
            session_id: sid.clone(),
        };
        client.dispatch_turn_with_context(
            &prompt,
            companion_id.as_deref(),
            role_id.as_deref(),
            Some(&sid),
            is_ephemeral,
            image_data_url.as_deref(),
            chat_mode.as_deref(),
            workspace_root.as_deref(),
            move |ev_json| {
                let ev_type = ev_json.get("event").and_then(|v| v.as_str()).unwrap_or("");
                if ev_type == "token" {
                    if let Some(delta) = ev_json.get("text").and_then(|v| v.as_str()) {
                        let _ = app.emit(
                            "caelus://stream-delta",
                            serde_json::json!({
                                "delta": delta,
                                "sessionId": sid_emit,
                                "ephemeral": is_ephemeral
                            }),
                        );
                    }
                } else {
                    let mut payload = ev_json.clone();
                    if let Some(obj) = payload.as_object_mut() {
                        obj.insert("sessionId".to_string(), serde_json::json!(sid_emit));
                        obj.insert("ephemeral".to_string(), serde_json::json!(is_ephemeral));
                    }
                    let _ = app.emit("caelus://turn-event", payload);
                }
            },
        )
    })
    .await
    .map_err(|e| format!("Dispatch task join error: {e}"))?
}

#[tauri::command]
async fn pick_folder(app: AppHandle, title: Option<String>) -> Result<Option<String>, String> {
    let owner_hwnd: Option<isize> = {
        #[cfg(target_os = "windows")]
        {
            app.get_webview_window("main")
                .and_then(|w| w.hwnd().ok())
                .map(|h| h.0 as isize)
        }
        #[cfg(not(target_os = "windows"))]
        {
            let _ = &app;
            None
        }
    };
    tauri::async_runtime::spawn_blocking(move || {
        Ok(caelus_win32::pick_folder_dialog_with_owner(title.as_deref(), owner_hwnd))
    })
    .await
    .map_err(|e| format!("pick_folder join error: {e}"))?
}

#[tauri::command]
async fn get_hardware_profile(state: State<'_, AppState>) -> Result<serde_json::Value, String> {
    call_daemon_rpc(&state, "caelus.get_hardware_profile", serde_json::json!({}), 10).await
}

#[tauri::command]
async fn pull_ollama_model(state: State<'_, AppState>, model: String) -> Result<serde_json::Value, String> {
    let clean = model.trim().to_string();
    if clean.is_empty() {
        return Err("Model name cannot be empty".to_string());
    }
    call_daemon_rpc(&state, "caelus.pull_model", serde_json::json!({ "model": clean }), 600).await
}

#[tauri::command]
async fn update_inference_config(state: State<'_, AppState>, params: serde_json::Value) -> Result<serde_json::Value, String> {
    call_daemon_rpc(&state, "caelus.update_inference_config", params, 10).await
}

#[tauri::command]
async fn set_gateway_policy(state: State<'_, AppState>, policy: String) -> Result<serde_json::Value, String> {
    call_daemon_rpc(&state, "caelus.set_policy", serde_json::json!({ "policy": policy }), 10).await
}

#[tauri::command]
async fn set_cloud_provider(
    state: State<'_, AppState>,
    provider: String,
    model: Option<String>,
    base_url: Option<String>,
) -> Result<serde_json::Value, String> {
    call_daemon_rpc(
        &state,
        "caelus.set_cloud_provider",
        serde_json::json!({ "provider": provider, "model": model, "base_url": base_url }),
        10,
    )
    .await
}

#[tauri::command]
async fn set_api_key(state: State<'_, AppState>, provider: String, api_key: String) -> Result<serde_json::Value, String> {
    call_daemon_rpc(
        &state,
        "caelus.set_api_key",
        serde_json::json!({ "provider": provider, "api_key": api_key }),
        10,
    )
    .await
}

#[tauri::command]
async fn test_cloud_provider(
    state: State<'_, AppState>,
    provider: Option<String>,
    model: Option<String>,
    base_url: Option<String>,
) -> Result<serde_json::Value, String> {
    call_daemon_rpc(
        &state,
        "caelus.test_cloud_provider",
        serde_json::json!({ "provider": provider, "model": model, "base_url": base_url }),
        20,
    )
    .await
}

#[tauri::command]
async fn get_onboarding_state(state: State<'_, AppState>) -> Result<serde_json::Value, String> {
    call_daemon_rpc(&state, "caelus.get_onboarding_state", serde_json::json!({}), 10).await
}

#[tauri::command]
async fn complete_onboarding(state: State<'_, AppState>, payload: serde_json::Value) -> Result<serde_json::Value, String> {
    call_daemon_rpc(&state, "caelus.complete_onboarding", payload, 35).await
}

#[tauri::command]
async fn list_specialist_roles(state: State<'_, AppState>) -> Result<serde_json::Value, String> {
    call_daemon_rpc(&state, "caelus.list_roles", serde_json::json!({}), 10).await
}

#[tauri::command]
async fn get_active_role(state: State<'_, AppState>, session_id: Option<String>) -> Result<serde_json::Value, String> {
    call_daemon_rpc(&state, "caelus.get_role", serde_json::json!({ "session_id": session_id }), 10).await
}

#[tauri::command]
async fn set_active_role(
    state: State<'_, AppState>,
    role_id: String,
    session_id: Option<String>,
) -> Result<serde_json::Value, String> {
    call_daemon_rpc(
        &state,
        "caelus.set_role",
        serde_json::json!({ "role_id": role_id, "session_id": session_id }),
        10,
    )
    .await
}

#[tauri::command]
async fn reset_session_tools(
    state: State<'_, AppState>,
    session_id: Option<String>,
) -> Result<serde_json::Value, String> {
    call_daemon_rpc(
        &state,
        "caelus.reset_session_tools",
        serde_json::json!({ "session_id": session_id.unwrap_or_else(|| "default".to_string()) }),
        10,
    )
    .await
}

#[tauri::command]
async fn clear_session(
    state: State<'_, AppState>,
    session_id: Option<String>,
) -> Result<serde_json::Value, String> {
    call_daemon_rpc(
        &state,
        "caelus.clear_session",
        serde_json::json!({ "session_id": session_id.unwrap_or_else(|| "default".to_string()) }),
        15,
    )
    .await
}

#[tauri::command]
async fn list_subagent_runs(
    state: State<'_, AppState>,
    limit: Option<u32>,
    parent_session_id: Option<String>,
) -> Result<serde_json::Value, String> {
    call_daemon_rpc(
        &state,
        "caelus.list_subagent_runs",
        serde_json::json!({ "limit": limit.unwrap_or(50), "parent_session_id": parent_session_id }),
        10,
    )
    .await
}

#[tauri::command]
async fn delegate_subtasks(
    state: State<'_, AppState>,
    specs: serde_json::Value,
    parent_session_id: Option<String>,
    parent_role_id: Option<String>,
) -> Result<serde_json::Value, String> {
    call_daemon_rpc(
        &state,
        "caelus.delegate_subtasks",
        serde_json::json!({
            "specs": specs,
            "parent_session_id": parent_session_id.unwrap_or_else(|| "desktop-client".to_string()),
            "parent_role_id": parent_role_id,
        }),
        180,
    )
    .await
}

#[tauri::command]
async fn get_usage_summary(state: State<'_, AppState>, since_ts: Option<f64>) -> Result<serde_json::Value, String> {
    call_daemon_rpc(
        &state,
        "caelus.get_usage_summary",
        serde_json::json!({ "since_ts": since_ts }),
        10,
    )
    .await
}

#[tauri::command]
async fn get_resource_status(state: State<'_, AppState>) -> Result<serde_json::Value, String> {
    call_daemon_rpc(&state, "caelus.get_resource_status", serde_json::json!({}), 10).await
}

#[tauri::command]
async fn unload_local_model(state: State<'_, AppState>, model: Option<String>) -> Result<serde_json::Value, String> {
    call_daemon_rpc(
        &state,
        "caelus.unload_local_model",
        serde_json::json!({ "model": model }),
        15,
    )
    .await
}

#[tauri::command]
async fn get_kg_subgraph(
    state: State<'_, AppState>,
    node_id: Option<String>,
    depth: Option<u32>,
    limit: Option<u32>,
) -> Result<serde_json::Value, String> {
    call_daemon_rpc(
        &state,
        "caelus.get_kg_subgraph",
        serde_json::json!({
            "entity": node_id.unwrap_or_default(),
            "depth": depth.unwrap_or(2),
            "limit": limit.unwrap_or(40),
        }),
        15,
    )
    .await
}

#[tauri::command]
async fn vault_audit(state: State<'_, AppState>) -> Result<serde_json::Value, String> {
    call_daemon_rpc(&state, "caelus.vault_audit", serde_json::json!({}), 30).await
}

#[tauri::command]
async fn get_obsidian_status(state: State<'_, AppState>) -> Result<serde_json::Value, String> {
    call_daemon_rpc(&state, "caelus.get_obsidian_status", serde_json::json!({}), 10).await
}

#[tauri::command]
async fn set_obsidian_sync_mode(state: State<'_, AppState>, sync_mode: String) -> Result<serde_json::Value, String> {
    call_daemon_rpc(
        &state,
        "caelus.set_obsidian_sync_mode",
        serde_json::json!({ "sync_mode": sync_mode }),
        10,
    )
    .await
}

#[tauri::command]
async fn set_role_model(
    state: State<'_, AppState>,
    role_id: String,
    model: Option<String>,
) -> Result<serde_json::Value, String> {
    call_daemon_rpc(
        &state,
        "caelus.set_role_model",
        serde_json::json!({ "role_id": role_id, "model": model }),
        10,
    )
    .await
}

#[tauri::command]
async fn run_memory_consolidation(state: State<'_, AppState>) -> Result<serde_json::Value, String> {
    call_daemon_rpc(&state, "caelus.run_consolidation", serde_json::json!({}), 60).await
}

#[tauri::command]
async fn list_proactive_rules(
    state: State<'_, AppState>,
    enabled_only: Option<bool>,
) -> Result<serde_json::Value, String> {
    call_daemon_rpc(
        &state,
        "caelus.list_proactive_rules",
        serde_json::json!({ "enabled_only": enabled_only.unwrap_or(false) }),
        10,
    )
    .await
}

#[tauri::command]
async fn create_proactive_rule(
    state: State<'_, AppState>,
    payload: serde_json::Value,
) -> Result<serde_json::Value, String> {
    call_daemon_rpc(&state, "caelus.create_proactive_rule", payload, 10).await
}

#[tauri::command]
async fn toggle_proactive_rule(
    state: State<'_, AppState>,
    rule_id: String,
    enabled: bool,
) -> Result<serde_json::Value, String> {
    call_daemon_rpc(
        &state,
        "caelus.toggle_proactive_rule",
        serde_json::json!({ "rule_id": rule_id, "enabled": enabled }),
        10,
    )
    .await
}

#[tauri::command]
async fn delete_proactive_rule(
    state: State<'_, AppState>,
    rule_id: String,
) -> Result<serde_json::Value, String> {
    call_daemon_rpc(
        &state,
        "caelus.delete_proactive_rule",
        serde_json::json!({ "rule_id": rule_id }),
        10,
    )
    .await
}

#[tauri::command]
async fn list_proactive_notifications(
    state: State<'_, AppState>,
    limit: Option<i64>,
    status: Option<String>,
) -> Result<serde_json::Value, String> {
    call_daemon_rpc(
        &state,
        "caelus.list_proactive_notifications",
        serde_json::json!({ "limit": limit.unwrap_or(50), "status": status }),
        10,
    )
    .await
}

#[tauri::command]
async fn ack_proactive_notification(
    state: State<'_, AppState>,
    notification_id: String,
    status: Option<String>,
) -> Result<serde_json::Value, String> {
    call_daemon_rpc(
        &state,
        "caelus.ack_proactive_notification",
        serde_json::json!({
            "notification_id": notification_id,
            "status": status.unwrap_or_else(|| "read".to_string())
        }),
        10,
    )
    .await
}

#[tauri::command]
async fn trigger_proactive_tick(
    state: State<'_, AppState>,
    force: Option<bool>,
) -> Result<serde_json::Value, String> {
    call_daemon_rpc(
        &state,
        "caelus.trigger_proactive_tick",
        serde_json::json!({ "force": force.unwrap_or(false) }),
        30,
    )
    .await
}

#[tauri::command]
async fn list_mcp_servers(state: State<'_, AppState>) -> Result<serde_json::Value, String> {
    call_daemon_rpc(&state, "caelus.list_mcp_servers", serde_json::json!({}), 10).await
}

#[tauri::command]
async fn list_mcp_tools(state: State<'_, AppState>) -> Result<serde_json::Value, String> {
    call_daemon_rpc(&state, "caelus.list_mcp_tools", serde_json::json!({}), 10).await
}

#[tauri::command]
async fn connect_mcp_server(
    state: State<'_, AppState>,
    payload: serde_json::Value,
) -> Result<serde_json::Value, String> {
    call_daemon_rpc(&state, "caelus.connect_mcp_server", payload, 30).await
}

#[tauri::command]
async fn disconnect_mcp_server(
    state: State<'_, AppState>,
    name: String,
) -> Result<serde_json::Value, String> {
    call_daemon_rpc(
        &state,
        "caelus.disconnect_mcp_server",
        serde_json::json!({ "name": name }),
        15,
    )
    .await
}

#[tauri::command]
async fn query_knowledge_graph(
    state: State<'_, AppState>,
    query: String,
    max_hops: Option<i64>,
    limit: Option<i64>,
) -> Result<serde_json::Value, String> {
    call_daemon_rpc(
        &state,
        "caelus.query_knowledge_graph",
        serde_json::json!({
            "query": query,
            "max_hops": max_hops.unwrap_or(2),
            "limit": limit.unwrap_or(12)
        }),
        20,
    )
    .await
}

#[tauri::command]
async fn list_procedural_skills(
    state: State<'_, AppState>,
    limit: Option<i64>,
) -> Result<serde_json::Value, String> {
    call_daemon_rpc(
        &state,
        "caelus.list_procedural_skills",
        serde_json::json!({ "limit": limit.unwrap_or(50) }),
        10,
    )
    .await
}

#[tauri::command]
async fn replay_procedural_skill(
    state: State<'_, AppState>,
    skill_id: String,
    session_id: Option<String>,
) -> Result<serde_json::Value, String> {
    call_daemon_rpc(
        &state,
        "caelus.replay_procedural_skill",
        serde_json::json!({
            "skill_id": skill_id,
            "session_id": session_id.unwrap_or_else(|| "procedural-ui".to_string())
        }),
        60,
    )
    .await
}

#[tauri::command]
async fn capture_screen_context(
    state: State<'_, AppState>,
    monitor_index: Option<i64>,
) -> Result<serde_json::Value, String> {
    call_daemon_rpc(
        &state,
        "caelus.capture_screen_context",
        serde_json::json!({ "monitor_index": monitor_index.unwrap_or(0) }),
        20,
    )
    .await
}

#[tauri::command]
async fn list_learnings(
    state: State<'_, AppState>,
    kind: Option<String>,
    limit: Option<i64>,
) -> Result<serde_json::Value, String> {
    call_daemon_rpc(
        &state,
        "caelus.list_learnings",
        serde_json::json!({ "kind": kind, "limit": limit.unwrap_or(50) }),
        10,
    )
    .await
}

#[tauri::command]
async fn export_trajectories(
    state: State<'_, AppState>,
    limit: Option<i64>,
) -> Result<serde_json::Value, String> {
    call_daemon_rpc(
        &state,
        "caelus.export_trajectories",
        serde_json::json!({ "limit": limit.unwrap_or(50) }),
        10,
    )
    .await
}

#[tauri::command]
async fn get_core_scratchpad(state: State<'_, AppState>) -> Result<serde_json::Value, String> {
    call_daemon_rpc(&state, "caelus.get_core_scratchpad", serde_json::json!({}), 10).await
}

#[tauri::command]
async fn update_core_scratchpad(
    state: State<'_, AppState>,
    user_md: Option<String>,
    memory_md: Option<String>,
) -> Result<serde_json::Value, String> {
    call_daemon_rpc(
        &state,
        "caelus.update_core_scratchpad",
        serde_json::json!({ "user_md": user_md, "memory_md": memory_md }),
        10,
    )
    .await
}

#[tauri::command]
async fn get_telegram_settings(state: State<'_, AppState>) -> Result<serde_json::Value, String> {
    call_daemon_rpc(&state, "caelus.get_telegram_settings", serde_json::json!({}), 10).await
}

#[tauri::command]
async fn update_telegram_settings(
    state: State<'_, AppState>,
    telegram_enabled: Option<bool>,
    allowed_chat_ids: Option<Vec<i64>>,
    bot_token: Option<String>,
) -> Result<serde_json::Value, String> {
    call_daemon_rpc(
        &state,
        "caelus.update_telegram_settings",
        serde_json::json!({
            "telegram_enabled": telegram_enabled,
            "allowed_chat_ids": allowed_chat_ids,
            "bot_token": bot_token
        }),
        15,
    )
    .await
}

#[tauri::command]
async fn preview_obsidian_vault(path: String) -> Result<serde_json::Value, String> {
    let trimmed = path.trim().to_string();
    if trimmed.is_empty() {
        return Ok(serde_json::json!({ "valid": false, "note_count": 0 }));
    }
    tauri::async_runtime::spawn_blocking(move || {
        let p = std::path::PathBuf::from(&trimmed);
        if !p.is_dir() {
            return serde_json::json!({ "valid": false, "note_count": 0, "error": "Folder does not exist" });
        }
        let has_dot_obsidian = p.join(".obsidian").is_dir();
        let mut count: usize = 0;
        fn count_md(dir: &std::path::Path, acc: &mut usize, depth: u8) {
            if depth > 4 || *acc >= 5000 {
                return;
            }
            if let Ok(entries) = std::fs::read_dir(dir) {
                for ent in entries.flatten() {
                    let path = ent.path();
                    if let Some(name) = path.file_name().and_then(|n| n.to_str()) {
                        if name.starts_with('.') {
                            continue;
                        }
                    }
                    if path.is_dir() {
                        count_md(&path, acc, depth + 1);
                    } else if path.extension().and_then(|e| e.to_str()).map(|e| e.eq_ignore_ascii_case("md")).unwrap_or(false) {
                        *acc += 1;
                    }
                }
            }
        }
        count_md(&p, &mut count, 0);
        serde_json::json!({
            "valid": true,
            "has_obsidian_dir": has_dot_obsidian,
            "note_count": count
        })
    })
    .await
    .map_err(|e| format!("preview_obsidian_vault join error: {e}"))
}

#[tauri::command]
async fn list_obsidian_notes(vault_path: String) -> Result<serde_json::Value, String> {
    let trimmed = vault_path.trim().to_string();
    if trimmed.is_empty() {
        return Ok(serde_json::json!({ "notes": [] }));
    }
    tauri::async_runtime::spawn_blocking(move || {
        let root = std::path::PathBuf::from(&trimmed);
        if !root.is_dir() {
            return serde_json::json!({ "notes": [], "error": "Vault folder not found" });
        }

        fn extract_links_and_tags(text: &str) -> (Vec<String>, Vec<String>, Option<String>) {
            let mut links = Vec::new();
            let mut tags = Vec::new();
            let mut heading: Option<String> = None;

            for line in text.lines() {
                if heading.is_none() {
                    let t = line.trim();
                    if let Some(rest) = t.strip_prefix("# ") {
                        let h = rest.trim();
                        if !h.is_empty() {
                            heading = Some(h.to_string());
                        }
                    }
                }
            }

            // Extract [[wikilinks]]
            let mut rest = text;
            while let Some(start) = rest.find("[[") {
                let after = &rest[start + 2..];
                if let Some(end) = after.find("]]") {
                    let raw = &after[..end];
                    let target = raw.split('|').next().unwrap_or(raw).split('#').next().unwrap_or(raw).trim();
                    if !target.is_empty() && !links.contains(&target.to_string()) {
                        links.push(target.to_string());
                    }
                    rest = &after[end + 2..];
                } else {
                    break;
                }
            }

            // Extract #tags (simple whitespace-delimited)
            for word in text.split_whitespace() {
                if let Some(tag) = word.strip_prefix('#') {
                    let clean: String = tag
                        .chars()
                        .take_while(|c| c.is_alphanumeric() || *c == '-' || *c == '_' || *c == '/')
                        .collect();
                    if !clean.is_empty() && !clean.chars().all(|c| c.is_numeric()) && !tags.contains(&clean) {
                        tags.push(clean);
                    }
                }
            }

            (links, tags, heading)
        }

        fn walk_vault(
            root: &std::path::Path,
            dir: &std::path::Path,
            depth: u8,
            out: &mut Vec<serde_json::Value>,
        ) {
            if depth > 5 || out.len() >= 400 {
                return;
            }
            if let Ok(entries) = std::fs::read_dir(dir) {
                for ent in entries.flatten() {
                    if out.len() >= 400 {
                        break;
                    }
                    let path = ent.path();
                    if let Some(name) = path.file_name().and_then(|n| n.to_str()) {
                        if name.starts_with('.') {
                            continue;
                        }
                    }
                    if path.is_dir() {
                        walk_vault(root, &path, depth + 1, out);
                    } else if path
                        .extension()
                        .and_then(|e| e.to_str())
                        .map(|e| e.eq_ignore_ascii_case("md"))
                        .unwrap_or(false)
                    {
                        let rel = path
                            .strip_prefix(root)
                            .map(|p| p.to_string_lossy().replace('\\', "/"))
                            .unwrap_or_default();
                        let stem = path
                            .file_stem()
                            .and_then(|s| s.to_str())
                            .unwrap_or("Untitled")
                            .to_string();
                        let folder = path
                            .parent()
                            .and_then(|p| p.strip_prefix(root).ok())
                            .map(|p| p.to_string_lossy().replace('\\', "/"))
                            .unwrap_or_default();
                        let content = std::fs::read_to_string(&path).unwrap_or_default();
                        let (links, tags, heading) = extract_links_and_tags(&content);
                        out.push(serde_json::json!({
                            "id": stem,
                            "title": heading.unwrap_or_else(|| stem.clone()),
                            "rel_path": rel,
                            "folder": if folder.is_empty() { "Root".to_string() } else { folder },
                            "links": links,
                            "tags": tags,
                        }));
                    }
                }
            }
        }

        let mut notes = Vec::new();
        walk_vault(&root, &root, 0, &mut notes);
        serde_json::json!({ "notes": notes })
    })
    .await
    .map_err(|e| format!("list_obsidian_notes join error: {e}"))
}

#[tauri::command]
async fn read_obsidian_note(vault_path: String, rel_path: String) -> Result<serde_json::Value, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let root = std::fs::canonicalize(vault_path.trim())
            .map_err(|e| format!("Invalid vault path: {e}"))?;
        let target = std::fs::canonicalize(root.join(rel_path.trim()))
            .map_err(|e| format!("Note not found: {e}"))?;
        if !target.starts_with(&root) {
            return Err("Access denied: path outside Obsidian vault".to_string());
        }
        let content = std::fs::read_to_string(&target)
            .map_err(|e| format!("Could not read note: {e}"))?;
        let title = target
            .file_stem()
            .and_then(|s| s.to_str())
            .unwrap_or("Untitled")
            .to_string();
        Ok(serde_json::json!({
            "title": title,
            "rel_path": rel_path,
            "content": content,
        }))
    })
    .await
    .map_err(|e| format!("read_obsidian_note join error: {e}"))?
}

#[tauri::command]
async fn set_workspace_root(
    state: State<'_, AppState>,
    path: String,
) -> Result<serde_json::Value, String> {
    let clean = path.trim().to_string();
    if clean.is_empty() {
        return Err("Workspace folder path cannot be empty".to_string());
    }
    call_daemon_rpc(
        &state,
        "caelus.set_workspace_root",
        serde_json::json!({ "workspace_root": clean }),
        10,
    )
    .await
}

#[tauri::command]
async fn list_workspace_files(
    state: State<'_, AppState>,
    max_results: Option<u32>,
) -> Result<serde_json::Value, String> {
    let client = Arc::clone(&state.client);
    let max_res = max_results.unwrap_or(1000);
    tauri::async_runtime::spawn_blocking(move || {
        client.call_rpc(
            "caelus.list_workspace_files",
            serde_json::json!({ "max_results": max_res }),
        )
    })
    .await
    .map_err(|e| format!("list_workspace_files join error: {e}"))?
}

#[tauri::command]
fn start_drag_companion(window: tauri::WebviewWindow) -> Result<(), String> {
    window.start_dragging().map_err(|e| e.to_string())
}

#[tauri::command]
fn center_companion(window: tauri::WebviewWindow) -> Result<(), String> {
    window.center().map_err(|e| e.to_string())
}

#[tauri::command]
fn clamp_companion(window: tauri::WebviewWindow) -> Result<(), String> {
    clamp_window_in_place(&window);
    Ok(())
}

#[tauri::command]
fn broadcast_character_family(
    app: AppHandle,
    state: State<'_, AppState>,
    family: String,
) -> Result<(), String> {
    let clean = family.trim().to_lowercase();
    let _ = app.emit("caelus://set-character-family", &clean);
    let client = Arc::clone(&state.client);
    std::thread::spawn(move || {
        if client.probe_pipe_exists() {
            let _ = client.call_rpc(
                "caelus.set_companion",
                serde_json::json!({ "companion_id": clean }),
            );
        }
    });
    Ok(())
}

fn get_caelus_data_dir() -> std::path::PathBuf {
    if let Ok(profile) = std::env::var("USERPROFILE") {
        std::path::PathBuf::from(profile).join(".caelus")
    } else if let Ok(home) = std::env::var("HOME") {
        std::path::PathBuf::from(home).join(".caelus")
    } else {
        std::path::PathBuf::from(".caelus")
    }
}

fn resolve_ollama_url(explicit: Option<&str>) -> String {
    if let Some(u) = explicit {
        let trimmed = u.trim();
        if !trimmed.is_empty() {
            return trimmed.trim_end_matches('/').to_string();
        }
    }
    let cfg_path = get_caelus_config_path();
    if let Ok(raw) = std::fs::read_to_string(cfg_path) {
        if let Ok(val) = serde_json::from_str::<serde_json::Value>(&raw) {
            if let Some(u) = val.get("ollama_url").and_then(|v| v.as_str()) {
                let trimmed = u.trim();
                if !trimmed.is_empty() {
                    return trimmed.trim_end_matches('/').to_string();
                }
            }
        }
    }
    "http://127.0.0.1:11434".to_string()
}

fn parse_host_port(url: &str) -> (String, u16) {
    let without_scheme = url
        .split_once("://")
        .map(|(_, rest)| rest)
        .unwrap_or(url);
    let authority = without_scheme.split('/').next().unwrap_or(without_scheme);
    if authority.starts_with('[') {
        if let Some(end_bracket) = authority.find(']') {
            let host = &authority[1..end_bracket];
            let rest = &authority[end_bracket + 1..];
            if let Some(port_str) = rest.strip_prefix(':') {
                if let Ok(port) = port_str.parse::<u16>() {
                    return (host.to_string(), port);
                }
            }
            return (host.to_string(), 11434);
        }
    }
    if let Some((host, port_str)) = authority.rsplit_once(':') {
        let port = port_str.parse::<u16>().unwrap_or(11434);
        let clean_host = if host.eq_ignore_ascii_case("localhost") {
            "127.0.0.1"
        } else {
            host
        };
        return (clean_host.to_string(), port);
    }
    let clean_host = if authority.eq_ignore_ascii_case("localhost") {
        "127.0.0.1"
    } else if authority.is_empty() {
        "127.0.0.1"
    } else {
        authority
    };
    (clean_host.to_string(), 11434)
}

fn is_embedding_model_name(name: &str) -> bool {
    let lower = name.to_lowercase();
    lower.contains("embed")
        || lower.contains("nomic-embed")
        || lower.contains("mxbai-embed")
        || lower.contains("bge-")
        || lower.contains("/bge")
        || lower.contains("snowflake-arctic-embed")
        || lower.contains("all-minilm")
}

fn connect_ollama_tcp(host: &str, port: u16, timeout_ms: u64) -> Result<std::net::TcpStream, String> {
    use std::net::ToSocketAddrs;
    let target = format!("{}:{}", host, port);
    let addrs = target
        .to_socket_addrs()
        .map_err(|e| format!("Invalid Ollama host '{}': {}", target, e))?;
    let mut last_err = "Unreachable".to_string();
    for addr in addrs {
        match std::net::TcpStream::connect_timeout(&addr, std::time::Duration::from_millis(timeout_ms)) {
            Ok(s) => return Ok(s),
            Err(e) => last_err = e.to_string(),
        }
    }
    Err(last_err)
}

#[tauri::command]
fn get_daemon_diagnostics(state: State<'_, AppState>) -> Result<DaemonBootStatus, String> {
    let mut st = state.daemon_boot.lock().unwrap().clone();
    if state.client.probe_pipe_exists() {
        st.status = "connected".to_string();
        st.error = None;
    }
    Ok(st)
}

#[tauri::command]
async fn check_provider_status(state: State<'_, AppState>, url: String) -> Result<serde_json::Value, String> {
    let trimmed_url = url.trim();
    let clean_url = resolve_ollama_url(Some(trimmed_url));
    let (host, port) = parse_host_port(&clean_url);
    let is_local = host == "127.0.0.1" || host == "localhost" || host == "::1" || trimmed_url.contains(":11434");
    let looks_like_ollama = trimmed_url.is_empty() || clean_url.contains(":11434") || (is_local && !trimmed_url.contains("/v1"));
    if looks_like_ollama {
        tauri::async_runtime::spawn_blocking(move || {
            let t0 = std::time::Instant::now();
            match connect_ollama_tcp(&host, port, 350) {
                Ok(_) => serde_json::json!({
                    "status": "online",
                    "provider": format!("Ollama ({}:{})", host, port),
                    "latency_ms": t0.elapsed().as_secs_f64() * 1000.0
                }),
                Err(e) => serde_json::json!({
                    "status": "quiescent",
                    "provider": format!("Ollama ({}:{})", host, port),
                    "error": e
                }),
            }
        })
        .await
        .map_err(|e| format!("Provider probe task error: {e}"))
    } else if state.client.probe_pipe_exists() {
        let provider_id = if url.contains("generativelanguage.googleapis.com") {
            "gemini"
        } else if url.contains("integrate.api.nvidia.com") {
            "nvidia"
        } else if url.contains("openrouter.ai") {
            "openrouter"
        } else {
            "freellmapi"
        };
        call_daemon_rpc(
            &state,
            "caelus.test_cloud_provider",
            serde_json::json!({ "provider": provider_id, "base_url": url }),
            20,
        )
        .await
    } else {
        Ok(serde_json::json!({
            "status": "offline",
            "provider": url,
            "message": "Daemon quiescent; start daemon to test cloud credentials"
        }))
    }
}

#[tauri::command]
async fn start_ollama(url: Option<String>) -> Result<serde_json::Value, String> {
    let target_url = resolve_ollama_url(url.as_deref());
    let (host, port) = parse_host_port(&target_url);
    tauri::async_runtime::spawn_blocking(move || {
        if connect_ollama_tcp(&host, port, 300).is_ok() {
            return Ok(serde_json::json!({ "status": "online", "message": "Ollama already running" }));
        }

        #[cfg(target_os = "windows")]
        {
            use std::os::windows::process::CommandExt;
            const CREATE_NO_WINDOW: u32 = 0x0800_0000;
            let mut candidates: Vec<String> = Vec::new();
            if let Ok(local_app) = std::env::var("LOCALAPPDATA") {
                candidates.push(format!(r"{}\Programs\Ollama\ollama.exe", local_app));
            }
            if let Ok(pf) = std::env::var("ProgramFiles") {
                candidates.push(format!(r"{}\Ollama\ollama.exe", pf));
            }
            candidates.push("ollama.exe".to_string());
            candidates.push("ollama".to_string());

            let mut spawned = false;
            for exe in &candidates {
                if (exe.contains('\\') || exe.contains('/')) && !std::path::Path::new(exe).exists() {
                    continue;
                }
                if std::process::Command::new(exe)
                    .args(["serve"])
                    .stdin(std::process::Stdio::null())
                    .stdout(std::process::Stdio::null())
                    .stderr(std::process::Stdio::null())
                    .creation_flags(CREATE_NO_WINDOW)
                    .spawn()
                    .is_ok()
                {
                    spawned = true;
                    break;
                }
            }
            if !spawned {
                return Ok(serde_json::json!({
                    "status": "offline",
                    "message": "Ollama executable not found in standard Windows paths or PATH"
                }));
            }
        }

        for _ in 0..8 {
            std::thread::sleep(std::time::Duration::from_millis(400));
            if connect_ollama_tcp(&host, port, 300).is_ok() {
                return Ok(serde_json::json!({ "status": "online", "message": "Ollama started" }));
            }
        }

        Ok(serde_json::json!({
            "status": "offline",
            "message": format!("Ollama process launched but {}:{} not ready yet", host, port)
        }))
    })
    .await
    .map_err(|e| format!("Start Ollama task error: {e}"))?
}

#[tauri::command]
async fn list_ollama_models(url: Option<String>) -> Result<Vec<String>, String> {
    let target_url = resolve_ollama_url(url.as_deref());
    let (host, port) = parse_host_port(&target_url);
    tauri::async_runtime::spawn_blocking(move || {
        use std::io::{Read, Write};
        let mut stream = connect_ollama_tcp(&host, port, 600)
            .map_err(|e| format!("Ollama unreachable at {}:{}: {e}", host, port))?;
        let _ = stream.set_read_timeout(Some(std::time::Duration::from_secs(2)));
        let req = format!(
            "GET /api/tags HTTP/1.1\r\nHost: {}:{}\r\nConnection: close\r\n\r\n",
            host, port
        );
        stream
            .write_all(req.as_bytes())
            .map_err(|e| format!("HTTP write failed: {e}"))?;
        let mut resp = String::new();
        stream
            .read_to_string(&mut resp)
            .map_err(|e| format!("HTTP read failed: {e}"))?;
        let body = resp
            .split_once("\r\n\r\n")
            .map(|(_, b)| b)
            .unwrap_or(&resp);
        let json_start = body.find('{').unwrap_or(0);
        let json_end = body.rfind('}').map(|i| i + 1).unwrap_or(body.len());
        let parsed: serde_json::Value = serde_json::from_str(&body[json_start..json_end])
            .map_err(|e| format!("Invalid Ollama JSON: {e}"))?;
        let models = parsed
            .get("models")
            .and_then(|v| v.as_array())
            .map(|arr| {
                arr.iter()
                    .filter_map(|m| m.get("name").and_then(|n| n.as_str()).map(|s| s.to_string()))
                    .filter(|name| !is_embedding_model_name(name))
                    .collect::<Vec<String>>()
            })
            .unwrap_or_default();
        Ok(models)
    })
    .await
    .map_err(|e| format!("List models task error: {e}"))?
}

fn get_caelus_config_path() -> std::path::PathBuf {
    if let Ok(profile) = std::env::var("USERPROFILE") {
        std::path::PathBuf::from(profile).join(".caelus").join("config.json")
    } else if let Ok(home) = std::env::var("HOME") {
        std::path::PathBuf::from(home).join(".caelus").join("config.json")
    } else {
        std::path::PathBuf::from("config.json")
    }
}

#[tauri::command]
fn get_local_model() -> Result<String, String> {
    let path = get_caelus_config_path();
    if path.exists() {
        if let Ok(content) = std::fs::read_to_string(&path) {
            if let Ok(val) = serde_json::from_str::<serde_json::Value>(&content) {
                if let Some(m) = val.get("local_model").and_then(|v| v.as_str()) {
                    return Ok(m.to_string());
                }
            }
        }
    }
    Ok("llama3.2:3b".to_string())
}

#[tauri::command]
async fn set_local_model(state: State<'_, AppState>, model: String) -> Result<String, String> {
    let clean = model.trim().to_string();
    if clean.is_empty() {
        return Err("Model name cannot be empty".to_string());
    }
    let client = Arc::clone(&state.client);
    let model_for_ipc = clean.clone();
    let ipc_res = tauri::async_runtime::spawn_blocking(move || -> Result<(), String> {
        if client.probe_pipe_exists() {
            client.call_rpc_with_timeout(
                "caelus.set_model",
                serde_json::json!({ "model": model_for_ipc }),
                std::time::Duration::from_secs(2),
            )?;
        }
        Ok(())
    })
    .await
    .map_err(|e| format!("set_local_model task error: {e}"))?;
    ipc_res?;

    // Also update ~/.caelus/config.json atomically in case daemon is quiescent
    let path = get_caelus_config_path();
    if let Some(parent) = path.parent() {
        let _ = std::fs::create_dir_all(parent);
    }
    let mut cfg_val = if path.exists() {
        std::fs::read_to_string(&path)
            .ok()
            .and_then(|s| serde_json::from_str::<serde_json::Value>(&s).ok())
            .unwrap_or_else(|| serde_json::json!({}))
    } else {
        serde_json::json!({})
    };
    if let Some(obj) = cfg_val.as_object_mut() {
        obj.insert("local_model".to_string(), serde_json::json!(clean));
    }
    if let Ok(pretty) = serde_json::to_string_pretty(&cfg_val) {
        let tmp_path = path.with_extension("json.tmp");
        if std::fs::write(&tmp_path, pretty).is_ok() {
            let _ = std::fs::rename(&tmp_path, &path);
        }
    }
    Ok(clean)
}

fn load_saved_hotkeys() -> HotkeyConfig {
    let path = get_caelus_config_path();
    let mut summon = "ctrl+space".to_string();
    let mut cycle = "alt+shift+c".to_string();
    if path.exists() {
        if let Ok(content) = std::fs::read_to_string(&path) {
            if let Ok(val) = serde_json::from_str::<serde_json::Value>(&content) {
                if let Some(s) = val.get("summon_hotkey").and_then(|v| v.as_str()) {
                    if !s.trim().is_empty() {
                        summon = s.trim().to_lowercase();
                    }
                }
                if let Some(c) = val.get("cycle_companion_hotkey").and_then(|v| v.as_str()) {
                    if !c.trim().is_empty() {
                        cycle = c.trim().to_lowercase();
                    }
                }
            }
        }
    }
    HotkeyConfig {
        summon_hotkey: summon,
        cycle_hotkey: cycle,
    }
}

fn save_hotkeys_to_config(cfg: &HotkeyConfig) {
    let path = get_caelus_config_path();
    if let Some(parent) = path.parent() {
        let _ = std::fs::create_dir_all(parent);
    }
    let mut cfg_val = if path.exists() {
        std::fs::read_to_string(&path)
            .ok()
            .and_then(|s| serde_json::from_str::<serde_json::Value>(&s).ok())
            .unwrap_or_else(|| serde_json::json!({}))
    } else {
        serde_json::json!({})
    };
    if let Some(obj) = cfg_val.as_object_mut() {
        obj.insert("summon_hotkey".to_string(), serde_json::json!(cfg.summon_hotkey));
        obj.insert("cycle_companion_hotkey".to_string(), serde_json::json!(cfg.cycle_hotkey));
    }
    if let Ok(pretty) = serde_json::to_string_pretty(&cfg_val) {
        let _ = std::fs::write(&path, pretty);
    }
}

#[tauri::command]
fn get_hotkeys(state: State<'_, AppState>) -> HotkeyConfig {
    state.hotkeys.lock().unwrap().clone()
}

#[tauri::command]
fn set_summon_hotkey(app: AppHandle, state: State<'_, AppState>, hotkey: String) -> Result<HotkeyConfig, String> {
    let clean = hotkey.trim().to_lowercase();
    let new_sc = clean.parse::<Shortcut>().map_err(|e| format!("Invalid shortcut '{clean}': {e}"))?;
    let mut guard = state.hotkeys.lock().unwrap();
    if let Ok(old_sc) = guard.summon_hotkey.parse::<Shortcut>() {
        let _ = app.global_shortcut().unregister(old_sc);
    }
    app.global_shortcut()
        .register(new_sc)
        .map_err(|e| format!("Could not register '{clean}': {e}"))?;
    guard.summon_hotkey = clean;
    save_hotkeys_to_config(&guard);
    Ok(guard.clone())
}

#[tauri::command]
fn set_cycle_hotkey(app: AppHandle, state: State<'_, AppState>, hotkey: String) -> Result<HotkeyConfig, String> {
    let clean = hotkey.trim().to_lowercase();
    let new_sc = clean.parse::<Shortcut>().map_err(|e| format!("Invalid shortcut '{clean}': {e}"))?;
    let mut guard = state.hotkeys.lock().unwrap();
    if let Ok(old_sc) = guard.cycle_hotkey.parse::<Shortcut>() {
        let _ = app.global_shortcut().unregister(old_sc);
    }
    app.global_shortcut()
        .register(new_sc)
        .map_err(|e| format!("Could not register '{clean}': {e}"))?;
    guard.cycle_hotkey = clean;
    save_hotkeys_to_config(&guard);
    Ok(guard.clone())
}

#[tauri::command]
fn get_pending_approvals(state: State<'_, AppState>) -> Vec<serde_json::Value> {
    state
        .pending_approvals
        .lock()
        .map(|g| g.clone())
        .unwrap_or_default()
}

#[tauri::command]
async fn submit_security_approval(
    app: AppHandle,
    state: State<'_, AppState>,
    id: String,
    decision: Option<String>,
    approved: Option<bool>,
    double_confirmed: Option<bool>,
) -> Result<bool, String> {
    let decision_str = decision.unwrap_or_else(|| {
        if approved.unwrap_or(false) {
            "allow_once".to_string()
        } else {
            "deny".to_string()
        }
    });
    let is_approved = decision_str == "allow_once" || decision_str == "allow_session";
    let is_double_confirmed = double_confirmed.unwrap_or(false);
    let client = Arc::clone(&state.client);
    let id_clone = id.clone();
    let dec_clone = decision_str.clone();
    let send_res = tauri::async_runtime::spawn_blocking(move || {
        client.send_approval_response(&id_clone, &dec_clone, is_double_confirmed)
    })
    .await
    .map_err(|e| format!("Approval task join error: {e}"))?;

    if let Ok(mut pending) = state.pending_approvals.lock() {
        pending.retain(|item| {
            item.get("approval_id").and_then(|v| v.as_str()) != Some(id.as_str())
                && item.get("id").and_then(|v| v.as_str()) != Some(id.as_str())
        });
    }
    send_res?;
    if let Some(ov) = app.get_webview_window("overlay") {
        let _ = ov.hide();
    }

    let _ = app.emit(
        "caelus://approval-resolved",
        serde_json::json!({
            "id": id,
            "decision": decision_str,
            "approved": is_approved,
            "double_confirmed": is_double_confirmed
        }),
    );
    Ok(is_approved)
}

#[tauri::command]
async fn cancel_turn(state: State<'_, AppState>, session_id: Option<String>) -> Result<(), String> {
    let client = Arc::clone(&state.client);
    let sid = session_id.unwrap_or_else(|| "desktop-client".to_string());
    tauri::async_runtime::spawn_blocking(move || client.cancel_turn(&sid))
        .await
        .map_err(|e| format!("Task join error: {}", e))?
}

fn shutdown_daemon_gracefully(app: &AppHandle) {
    if let Some(st) = app.try_state::<AppState>() {
        let client = Arc::clone(&st.client);
        let handle = std::thread::spawn(move || {
            if client.probe_pipe_exists() {
                let _ = client.call_rpc_with_timeout(
                    "caelus.stop",
                    serde_json::json!({}),
                    std::time::Duration::from_millis(800),
                );
            }
        });
        let _ = handle.join();
    }
}

#[tauri::command]
fn exit_application(app: AppHandle) -> Result<(), String> {
    shutdown_daemon_gracefully(&app);
    app.exit(0);
    Ok(())
}

#[tauri::command]
fn trigger_ptt(app: AppHandle) -> Result<(), String> {
    let _ = app.emit("caelus://ptt-triggered", ());
    Ok(())
}

#[tauri::command]
async fn voice_ptt_start(
    state: State<'_, AppState>,
    session_id: Option<String>,
) -> Result<serde_json::Value, String> {
    call_daemon_rpc(
        &state,
        "caelus.voice_ptt_start",
        serde_json::json!({ "session_id": session_id.unwrap_or_else(|| "voice-ptt".to_string()) }),
        10,
    )
    .await
}

#[tauri::command]
async fn voice_ptt_stop(state: State<'_, AppState>) -> Result<serde_json::Value, String> {
    call_daemon_rpc(&state, "caelus.voice_ptt_stop", serde_json::json!({}), 10).await
}

#[tauri::command]
async fn list_audio_devices(state: State<'_, AppState>) -> Result<serde_json::Value, String> {
    call_daemon_rpc(&state, "caelus.list_audio_devices", serde_json::json!({}), 10).await
}

#[tauri::command]
async fn list_voices(state: State<'_, AppState>) -> Result<serde_json::Value, String> {
    call_daemon_rpc(&state, "caelus.list_voices", serde_json::json!({}), 10).await
}

#[tauri::command]
async fn get_voice_settings(state: State<'_, AppState>) -> Result<serde_json::Value, String> {
    call_daemon_rpc(&state, "caelus.get_voice_settings", serde_json::json!({}), 10).await
}

#[tauri::command]
async fn update_voice_settings(
    state: State<'_, AppState>,
    updates: serde_json::Value,
) -> Result<serde_json::Value, String> {
    call_daemon_rpc(&state, "caelus.update_voice_settings", updates, 10).await
}

#[tauri::command]
async fn speak_test(
    state: State<'_, AppState>,
    voice: Option<String>,
    speed: Option<f64>,
    output_device: Option<i64>,
    text: Option<String>,
) -> Result<serde_json::Value, String> {
    call_daemon_rpc(
        &state,
        "caelus.speak_test",
        serde_json::json!({
            "voice": voice,
            "speed": speed,
            "output_device": output_device,
            "text": text.unwrap_or_else(|| "Hello, this is a Caelus voice test.".to_string()),
        }),
        30,
    )
    .await
}

fn daemon_candidates_from_exe_dir(dir: Option<&std::path::Path>) -> Vec<(std::path::PathBuf, Vec<String>)> {
    let mut candidates: Vec<(std::path::PathBuf, Vec<String>)> = Vec::new();
    if let Some(dir) = dir {
        let sidecar_exe = dir.join("caelus-daemon.exe");
        if sidecar_exe.is_file() {
            candidates.push((sidecar_exe, vec![]));
        }
        let sidecar_dir = dir.join("caelus-daemon").join("caelus-daemon.exe");
        if sidecar_dir.is_file() {
            candidates.push((sidecar_dir, vec![]));
        }
        let venv_walk = dir.ancestors().take(7).find_map(|p| {
            let v = p.join(".venv").join("Scripts").join("python.exe");
            if v.is_file() { Some(v) } else { None }
        });
        if let Some(v) = venv_walk {
            candidates.push((v, vec!["-m".into(), "caelus".into(), "daemon".into(), "start".into()]));
        }
    }
    candidates.push((std::path::PathBuf::from("caelus.exe"), vec!["daemon".into(), "start".into()]));
    candidates.push((std::path::PathBuf::from("python.exe"), vec!["-m".into(), "caelus".into(), "daemon".into(), "start".into()]));
    candidates.push((std::path::PathBuf::from("py.exe"), vec!["-m".into(), "caelus".into(), "daemon".into(), "start".into()]));
    candidates
}

fn find_valid_daemon_candidates() -> Vec<(std::path::PathBuf, Vec<String>)> {
    let cur_exe = std::env::current_exe().ok();
    daemon_candidates_from_exe_dir(cur_exe.as_deref().and_then(|p| p.parent()))
}

fn validate_daemon_candidate(exe: &std::path::Path) -> bool {
    let fname = exe.file_name().and_then(|n| n.to_str()).unwrap_or("").to_lowercase();
    if fname == "caelus-daemon.exe" || fname == "caelus.exe" {
        if exe.is_absolute() {
            return exe.is_file();
        }
        #[cfg(target_os = "windows")]
        {
            use std::os::windows::process::CommandExt;
            const CREATE_NO_WINDOW: u32 = 0x0800_0000;
            return std::process::Command::new(exe)
                .arg("--version")
                .stdin(std::process::Stdio::null())
                .stdout(std::process::Stdio::null())
                .stderr(std::process::Stdio::null())
                .creation_flags(CREATE_NO_WINDOW)
                .status()
                .map(|s| s.success())
                .unwrap_or(false);
        }
        #[cfg(not(target_os = "windows"))]
        {
            return false;
        }
    }
    #[cfg(target_os = "windows")]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        std::process::Command::new(exe)
            .args(["-c", "import caelus.core.service"])
            .stdin(std::process::Stdio::null())
            .stdout(std::process::Stdio::null())
            .stderr(std::process::Stdio::null())
            .creation_flags(CREATE_NO_WINDOW)
            .status()
            .map(|s| s.success())
            .unwrap_or(false)
    }
    #[cfg(not(target_os = "windows"))]
    {
        false
    }
}

fn spawn_daemon_if_absent(client: &Arc<CaelusIpcClient>, boot_state: &Arc<std::sync::Mutex<DaemonBootStatus>>) {
    if client.probe_pipe_exists() {
        let mut st = boot_state.lock().unwrap();
        st.status = "connected".to_string();
        st.error = None;
        return;
    }
    #[cfg(target_os = "windows")]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        let logs_dir = get_caelus_data_dir().join("logs");
        let _ = std::fs::create_dir_all(&logs_dir);
        let boot_log = logs_dir.join("daemon_boot.log");

        for (exe, args) in find_valid_daemon_candidates() {
            if !validate_daemon_candidate(&exe) {
                continue;
            }
            let stderr_cfg = match std::fs::File::create(&boot_log) {
                Ok(f) => std::process::Stdio::from(f),
                Err(_) => std::process::Stdio::null(),
            };
            if let Ok(mut child) = std::process::Command::new(&exe)
                .args(&args)
                .env("CAELUS_DAEMON_QUIET_STDERR", "1")
                .stdin(std::process::Stdio::null())
                .stdout(std::process::Stdio::null())
                .stderr(stderr_cfg)
                .creation_flags(CREATE_NO_WINDOW)
                .spawn()
            {
                let pid = child.id();
                let interp = exe.to_string_lossy().to_string();
                {
                    let mut st = boot_state.lock().unwrap();
                    st.status = "booting".to_string();
                    st.error = None;
                    st.pid = Some(pid);
                    st.interpreter = Some(interp);
                }
                let client_ref = Arc::clone(client);
                let boot_ref = Arc::clone(boot_state);
                let log_ref = boot_log.clone();
                std::thread::spawn(move || {
                    for _ in 0..60 {
                        if client_ref.probe_pipe_exists() {
                            let mut st = boot_ref.lock().unwrap();
                            st.status = "connected".to_string();
                            st.error = None;
                            return;
                        }
                        if let Ok(Some(exit_status)) = child.try_wait() {
                            let tail = std::fs::read_to_string(&log_ref)
                                .ok()
                                .map(|s| s.lines().rev().take(8).collect::<Vec<_>>().into_iter().rev().collect::<Vec<_>>().join(" | "))
                                .unwrap_or_default();
                            let mut st = boot_ref.lock().unwrap();
                            st.status = "boot_error".to_string();
                            st.error = Some(format!(
                                "Daemon exited during startup ({}). {}",
                                exit_status,
                                if tail.is_empty() { "Check ~/.caelus/logs/caelus.log".to_string() } else { tail }
                            ));
                            return;
                        }
                        std::thread::sleep(std::time::Duration::from_millis(250));
                    }
                    let mut st = boot_ref.lock().unwrap();
                    if st.status == "booting" {
                        st.status = "boot_error".to_string();
                        st.error = Some("Daemon startup timed out after 15s waiting for Named Pipe.".to_string());
                    }
                });
                return;
            }
        }
        let mut st = boot_state.lock().unwrap();
        st.status = "boot_error".to_string();
        st.error = Some("No valid CAELUS daemon executable or Python environment found.".to_string());
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
#[tauri::command]
async fn list_task_plans(state: State<'_, AppState>, limit: Option<u32>) -> Result<serde_json::Value, String> {
    call_daemon_rpc(
        &state,
        "caelus.list_plans",
        serde_json::json!({ "limit": limit.unwrap_or(50) }),
        10,
    )
    .await
}

#[tauri::command]
async fn create_task_plan(state: State<'_, AppState>, objective: String) -> Result<serde_json::Value, String> {
    call_daemon_rpc(
        &state,
        "caelus.plan_task",
        serde_json::json!({ "objective": objective }),
        120,
    )
    .await
}

#[tauri::command]
async fn execute_task_plan(
    state: State<'_, AppState>,
    plan_id: String,
    session_id: Option<String>,
) -> Result<serde_json::Value, String> {
    let sid = session_id.unwrap_or_else(|| format!("task:{}", plan_id));
    call_daemon_rpc(
        &state,
        "caelus.execute_plan",
        serde_json::json!({ "plan_id": plan_id, "session_id": sid, "approve": true }),
        300,
    )
    .await
}

#[tauri::command]
async fn cancel_task_plan(state: State<'_, AppState>, plan_id: String) -> Result<serde_json::Value, String> {
    call_daemon_rpc(
        &state,
        "caelus.cancel_plan",
        serde_json::json!({ "plan_id": plan_id }),
        15,
    )
    .await
}

#[tauri::command]
async fn get_security_telemetry(state: State<'_, AppState>, limit: Option<u32>) -> Result<serde_json::Value, String> {
    call_daemon_rpc(
        &state,
        "caelus.get_security_telemetry",
        serde_json::json!({ "limit": limit.unwrap_or(30) }),
        10,
    )
    .await
}

#[tauri::command]
async fn query_memory(
    state: State<'_, AppState>,
    query: Option<String>,
    category: Option<String>,
    limit: Option<u32>,
) -> Result<serde_json::Value, String> {
    call_daemon_rpc(
        &state,
        "caelus.query_memory",
        serde_json::json!({ "query": query.unwrap_or_default(), "category": category, "limit": limit.unwrap_or(20) }),
        15,
    )
    .await
}

#[tauri::command]
async fn delete_memory(state: State<'_, AppState>, record_id: String) -> Result<serde_json::Value, String> {
    call_daemon_rpc(
        &state,
        "caelus.delete_memory",
        serde_json::json!({ "record_id": record_id }),
        15,
    )
    .await
}

#[tauri::command]
async fn export_diagnostics(state: State<'_, AppState>, output_path: Option<String>) -> Result<serde_json::Value, String> {
    call_daemon_rpc(
        &state,
        "caelus.export_diagnostics",
        serde_json::json!({ "output_path": output_path }),
        30,
    )
    .await
}

#[tauri::command]
async fn export_memories(state: State<'_, AppState>) -> Result<serde_json::Value, String> {
    call_daemon_rpc(&state, "caelus.export_memories", serde_json::json!({}), 30).await
}

pub fn run() {
    let client = Arc::new(CaelusIpcClient::new(None));
    let daemon_boot = Arc::new(std::sync::Mutex::new(DaemonBootStatus {
        status: "booting".to_string(),
        error: None,
        pid: None,
        interpreter: None,
    }));
    {
        let boot_client = Arc::clone(&client);
        let boot_state = Arc::clone(&daemon_boot);
        std::thread::Builder::new()
            .name("caelus-daemon-bootstrap".to_string())
            .spawn(move || {
                spawn_daemon_if_absent(&boot_client, &boot_state);
            })
            .ok();
    }
    let initial_hotkeys = load_saved_hotkeys();
    let app_state = AppState {
        client,
        hotkeys: std::sync::Mutex::new(initial_hotkeys.clone()),
        pending_approvals: std::sync::Mutex::new(Vec::new()),
        daemon_boot,
        active_sessions: Arc::new(std::sync::Mutex::new(std::collections::HashSet::new())),
        ptt_held: Arc::new(std::sync::atomic::AtomicBool::new(false)),
        double_esc_abort: Arc::new(std::sync::atomic::AtomicBool::new(load_double_esc_abort())),
    };

    tauri::Builder::default()
        .plugin(
            tauri_plugin_global_shortcut::Builder::new()
                .with_handler(|app, shortcut, event| {
                    let ptt_sc = "ctrl+shift+space".parse::<Shortcut>().ok();
                    if event.state() == ShortcutState::Released {
                        if Some(*shortcut) == ptt_sc {
                            if let Some(st) = app.try_state::<AppState>() {
                                if st.ptt_held.swap(false, std::sync::atomic::Ordering::SeqCst) {
                                    let c = Arc::clone(&st.client);
                                    std::thread::spawn(move || {
                                        if c.probe_pipe_exists() {
                                            let _ = c.call_rpc("caelus.voice_ptt_stop", serde_json::json!({}));
                                        }
                                    });
                                    let _ = app.emit("caelus://ptt-released", ());
                                }
                            }
                        }
                        return;
                    }
                    if event.state() == ShortcutState::Pressed {
                        let abort_sc = "ctrl+alt+escape".parse::<Shortcut>().ok();
                        let cycle_sc = app
                            .try_state::<AppState>()
                            .and_then(|st| st.hotkeys.lock().ok().and_then(|g| g.cycle_hotkey.parse::<Shortcut>().ok()));

                        if Some(*shortcut) == abort_sc {
                            trigger_emergency_abort(app);
                        } else if Some(*shortcut) == ptt_sc {
                            // Debounce against OS auto-repeat while key is held down
                            let rising_edge = app
                                .try_state::<AppState>()
                                .map(|st| !st.ptt_held.swap(true, std::sync::atomic::Ordering::SeqCst))
                                .unwrap_or(true);
                            if rising_edge {
                                if let Some(st) = app.try_state::<AppState>() {
                                    let c = Arc::clone(&st.client);
                                    std::thread::spawn(move || {
                                        if c.probe_pipe_exists() {
                                            let _ = c.call_rpc("caelus.voice_ptt_start", serde_json::json!({ "session_id": "voice-ptt" }));
                                        }
                                    });
                                }
                                let _ = app.emit("caelus://ptt-triggered", ());
                            }
                        } else if cycle_sc.is_some() && Some(*shortcut) == cycle_sc {
                            let _ = app.emit("caelus://cycle-companion", ());
                        } else if let Some(companion) = app.get_webview_window("companion") {
                            // Signal companion to summon/toggle prompt pill and focus
                            let _ = companion.unminimize();
                            clamp_window_in_place(&companion);
                            let _ = companion.show();
                            let _ = companion.set_focus();
                            let _ = companion.emit("caelus://companion-summoned", ());
                            let _ = companion.emit("caelus://toggle-prompt-pill", ());
                        }
                    }
                })
                .build(),
        )
        .setup(|app| {
            let hk = app
                .try_state::<AppState>()
                .map(|st| st.hotkeys.lock().unwrap().clone())
                .unwrap_or_else(load_saved_hotkeys);

            // Register user-selected summon hotkey (+ ctrl+shift+c fallback if ctrl+space conflicts with Windows IME)
            if let Ok(shortcut) = hk.summon_hotkey.parse::<Shortcut>() {
                if let Err(e) = app.global_shortcut().register(shortcut) {
                    eprintln!("[CAELUS] Summon shortcut ({}) registration notice: {e}", hk.summon_hotkey);
                }
            }
            if hk.summon_hotkey != "ctrl+shift+c" {
                if let Ok(fallback) = "ctrl+shift+c".parse::<Shortcut>() {
                    let _ = app.global_shortcut().register(fallback);
                }
            }
            if let Ok(cycle_sc) = hk.cycle_hotkey.parse::<Shortcut>() {
                if let Err(e) = app.global_shortcut().register(cycle_sc) {
                    eprintln!("[CAELUS] Cycle companion shortcut ({}) registration notice: {e}", hk.cycle_hotkey);
                }
            }
            if let Ok(ptt_shortcut) = "ctrl+shift+space".parse::<Shortcut>() {
                if let Err(e) = app.global_shortcut().register(ptt_shortcut) {
                    eprintln!("[CAELUS] PTT shortcut registration notice: {e}");
                }
            }
            if let Ok(abort_shortcut) = "ctrl+alt+escape".parse::<Shortcut>() {
                if let Err(e) = app.global_shortcut().register(abort_shortcut) {
                    eprintln!("[CAELUS] Emergency UIA abort shortcut registration notice: {e}");
                }
            }

            // Apply WDA_EXCLUDEFROMCAPTURE to floating windows only (keep "main" capturable) and make overlay click-through
            for label in ["companion", "overlay"] {
                if let Some(w) = app.get_webview_window(label) {
                    apply_capture_exclusion(&w);
                    if label == "overlay" {
                        let _ = w.set_ignore_cursor_events(true);
                    }
                }
            }

            // Set up System Tray menu
            let chat_item = MenuItem::with_id(app, "open_chat", "Open SATURA Chat", true, None::<&str>)?;
            let workspace_item = MenuItem::with_id(app, "open_workspace", "Open Workspace", true, None::<&str>)?;
            let toggle_companion_item = MenuItem::with_id(app, "toggle_companion", "Toggle Floating Companion", true, None::<&str>)?;
            let quit_item = MenuItem::with_id(app, "quit", "Quit CAELUS", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&chat_item, &workspace_item, &toggle_companion_item, &quit_item])?;

            let mut tray_builder = TrayIconBuilder::new()
                .menu(&menu)
                .tooltip("CAELUS Intelligence System")
                .on_menu_event(|app, event| {
                    match event.id().as_ref() {
                        "open_chat" => {
                            if let Some(companion) = app.get_webview_window("companion") {
                                let _ = companion.unminimize();
                                clamp_window_in_place(&companion);
                                let _ = companion.show();
                                let _ = companion.set_focus();
                                let _ = companion.emit("caelus://companion-summoned", ());
                                let _ = companion.emit("caelus://toggle-prompt-pill", ());
                            }
                        }
                        "open_workspace" => {
                            let _ = open_or_focus_main_dashboard(app);
                        }
                        "toggle_companion" => {
                            if let Some(companion) = app.get_webview_window("companion") {
                                if companion.is_visible().unwrap_or(false) {
                                    let _ = companion.hide();
                                } else {
                                    let _ = companion.unminimize();
                                    clamp_window_in_place(&companion);
                                    let _ = companion.show();
                                    let _ = companion.set_focus();
                                    let _ = companion.emit("caelus://companion-summoned", ());
                                }
                            }
                        }
                        "quit" => {
                            shutdown_daemon_gracefully(app);
                            app.exit(0);
                        }
                        _ => {}
                    }
                });

            if let Some(icon) = app.default_window_icon() {
                tray_builder = tray_builder.icon(icon.clone());
            }

            let _ = tray_builder.build(app)?;

            // Place companion in center of screen
            if let Some(companion) = app.get_webview_window("companion") {
                let _ = companion.center();
            }

            if let Some(st) = app.try_state::<AppState>() {
                spawn_double_esc_monitor(app.handle().clone(), Arc::clone(&st.double_esc_abort));
            }

            // Forward unsolicited daemon push frames (ApprovalRequest, EventPush) to frontend
            let app_handle_push = app.handle().clone();
            if let Some(st) = app.try_state::<AppState>() {
                st.client.set_push_handler(move |frame| {
                    if let Ok(json_val) = serde_json::from_slice::<serde_json::Value>(&frame.payload) {
                        match frame.frame_type {
                            ipc::FrameType::ApprovalRequest => {
                                if let Some(st) = app_handle_push.try_state::<AppState>() {
                                    if let Ok(mut pending) = st.pending_approvals.lock() {
                                        pending.push(json_val.clone());
                                    }
                                }
                                let app_ui = app_handle_push.clone();
                                let json_ui = json_val.clone();
                                let _ = app_handle_push.run_on_main_thread(move || {
                                    let _ = open_or_focus_main_dashboard(&app_ui);
                                    let tname = json_ui.get("tool_name").and_then(|v| v.as_str()).unwrap_or("");
                                    if matches!(tname, "uia_click_element" | "uia_type_field" | "uia_click_mark") {
                                        if let Some(args) = json_ui.get("arguments") {
                                            if let (Some(x), Some(y)) = (
                                                args.get("x").and_then(|v| v.as_i64()),
                                                args.get("y").and_then(|v| v.as_i64()),
                                            ) {
                                                let mut local_x = x;
                                                let mut local_y = y;
                                                if let Some(ov) = app_ui.get_webview_window("overlay") {
                                                    if let Ok(monitors) = ov.available_monitors() {
                                                        for m in monitors {
                                                            let mp = m.position();
                                                            let ms = m.size();
                                                            if x >= mp.x as i64
                                                                && x < (mp.x as i64 + ms.width as i64)
                                                                && y >= mp.y as i64
                                                                && y < (mp.y as i64 + ms.height as i64)
                                                            {
                                                                let _ = ov.set_position(tauri::Position::Physical(*mp));
                                                                let _ = ov.set_size(tauri::Size::Physical(*ms));
                                                                local_x = x - mp.x as i64;
                                                                local_y = y - mp.y as i64;
                                                                break;
                                                            }
                                                        }
                                                    }
                                                    let _ = ov.show();
                                                }
                                                let _ = app_ui.emit(
                                                    "caelus://overlay-annotate",
                                                    serde_json::json!({
                                                        "tool": tname,
                                                        "x": local_x,
                                                        "y": local_y
                                                    }),
                                                );
                                            }
                                        }
                                    }
                                });
                                let _ = app_handle_push.emit("caelus://approval-request", json_val);
                            }
                            ipc::FrameType::EventPush => {
                                let ev_name = json_val.get("event").and_then(|v| v.as_str()).unwrap_or("");
                                if let Some(data) = json_val.get("data") {
                                    match ev_name {
                                        "telemetry" => {
                                            let _ = app_handle_push.emit("caelus://telemetry", data.clone());
                                        }
                                        "model_pull_progress" => {
                                            let _ = app_handle_push.emit("caelus://model-pull-progress", data.clone());
                                        }
                                        "quarantine" => {
                                            let _ = app_handle_push.emit("caelus://quarantine", data.clone());
                                        }
                                        "task_event" => {
                                            let _ = app_handle_push.emit("caelus://task-event", data.clone());
                                        }
                                        "voice_state" => {
                                            let _ = app_handle_push.emit("caelus://voice-state", data.clone());
                                        }
                                        "voice_transcript" => {
                                            let _ = app_handle_push.emit("caelus://voice-transcript", data.clone());
                                        }
                                        "voice_reply" => {
                                            let _ = app_handle_push.emit("caelus://voice-reply", data.clone());
                                        }
                                        "PROACTIVE_NOTIFICATION" | "proactive_notification" => {
                                            let _ = app_handle_push.emit("caelus://proactive-notification", data.clone());
                                        }
                                        "overlay_guide" => {
                                            let app_ui = app_handle_push.clone();
                                            let guide_val = data.clone();
                                            let _ = app_handle_push.run_on_main_thread(move || {
                                                let x = guide_val.get("x").and_then(|v| v.as_i64());
                                                let y = guide_val.get("y").and_then(|v| v.as_i64());
                                                let end_x = guide_val.get("end_x").and_then(|v| v.as_i64());
                                                let end_y = guide_val.get("end_y").and_then(|v| v.as_i64());
                                                let mut local_x = x;
                                                let mut local_y = y;
                                                let mut local_end_x = end_x;
                                                let mut local_end_y = end_y;

                                                if let Some(ov) = app_ui.get_webview_window("overlay") {
                                                    if let (Some(px), Some(py)) = (x, y) {
                                                        if let Ok(monitors) = ov.available_monitors() {
                                                            for m in monitors {
                                                                let mp = m.position();
                                                                let ms = m.size();
                                                                if px >= mp.x as i64
                                                                    && px < (mp.x as i64 + ms.width as i64)
                                                                    && py >= mp.y as i64
                                                                    && py < (mp.y as i64 + ms.height as i64)
                                                                {
                                                                    let _ = ov.set_position(tauri::Position::Physical(*mp));
                                                                    let _ = ov.set_size(tauri::Size::Physical(*ms));
                                                                    local_x = Some(px - mp.x as i64);
                                                                    local_y = Some(py - mp.y as i64);
                                                                    if let (Some(ex), Some(ey)) = (end_x, end_y) {
                                                                        local_end_x = Some(ex - mp.x as i64);
                                                                        local_end_y = Some(ey - mp.y as i64);
                                                                    }
                                                                    break;
                                                                }
                                                            }
                                                        }
                                                    } else if let Ok(Some(m)) = ov.primary_monitor() {
                                                        let _ = ov.set_position(tauri::Position::Physical(*m.position()));
                                                        let _ = ov.set_size(tauri::Size::Physical(*m.size()));
                                                    }
                                                    let _ = ov.show();
                                                }

                                                let payload = serde_json::json!({
                                                    "mode": guide_val.get("mode").and_then(|v| v.as_str()).unwrap_or("guide"),
                                                    "tool": guide_val.get("tool").and_then(|v| v.as_str()).unwrap_or(""),
                                                    "label": guide_val.get("label").and_then(|v| v.as_str()).unwrap_or(""),
                                                    "x": local_x,
                                                    "y": local_y,
                                                    "end_x": local_end_x,
                                                    "end_y": local_end_y,
                                                });
                                                let _ = app_ui.emit("caelus://overlay-guide", payload);
                                            });
                                        }
                                        _ => {}
                                    }
                                }
                                let _ = app_handle_push.emit("caelus://daemon-event", json_val);
                            }
                            _ => {}
                        }
                    }
                });
            }

            Ok(())
        })
        .on_window_event(|window, event| {
            match event {
                tauri::WindowEvent::CloseRequested { api, .. } => {
                    let label = window.label();
                    if label == "companion" {
                        // Closing companion hides it so it can be summoned via hotkey
                        api.prevent_close();
                        let _ = window.hide();
                    } else if label == "main" {
                        // Allow dashboard WebView to unload on close when companion stays resident in tray;
                        // open_or_focus_main_dashboard recreates it on demand.
                    }
                }
                tauri::WindowEvent::Moved(pos) => {
                    if window.label() == "companion" && pos.x > -16000 && pos.y > -16000 {
                        if let Some(webview) = window.app_handle().get_webview_window("companion") {
                            if let Some(clamped) = clamp_pos_to_monitor(&webview, *pos) {
                                let _ = save_companion_position(clamped.x, clamped.y);
                                return;
                            }
                        }
                        let _ = save_companion_position(pos.x, pos.y);
                    }
                }
                _ => {}
            }
        })
        .manage(app_state)
        .invoke_handler(tauri::generate_handler![
            get_daemon_diagnostics,
            get_daemon_health,
            send_prompt,
            toggle_companion,
            focus_main_dashboard,
            set_companion_mode,
            save_companion_position,
            load_companion_position,
            start_drag_companion,
            center_companion,
            clamp_companion,
            broadcast_character_family,
            check_provider_status,
            start_ollama,
            list_ollama_models,
            get_local_model,
            set_local_model,
            get_hotkeys,
            set_summon_hotkey,
            set_cycle_hotkey,
            get_pending_approvals,
            submit_security_approval,
            cancel_turn,
            set_workspace_root,
            list_workspace_files,
            list_backups,
            backup_create,
            backup_verify,
            backup_restore,
            set_quarantine_mode,
            pick_folder,
            preview_obsidian_vault,
            list_obsidian_notes,
            read_obsidian_note,
            get_hardware_profile,
            pull_ollama_model,
            update_inference_config,
            set_gateway_policy,
            set_cloud_provider,
            set_api_key,
            test_cloud_provider,
            get_onboarding_state,
            complete_onboarding,
            list_specialist_roles,
            get_active_role,
            set_active_role,
            reset_session_tools,
            clear_session,
            list_subagent_runs,
            delegate_subtasks,
            get_usage_summary,
            get_resource_status,
            unload_local_model,
            get_kg_subgraph,
            vault_audit,
            get_obsidian_status,
            set_obsidian_sync_mode,
            set_role_model,
            run_memory_consolidation,
            list_proactive_rules,
            create_proactive_rule,
            toggle_proactive_rule,
            delete_proactive_rule,
            list_proactive_notifications,
            ack_proactive_notification,
            trigger_proactive_tick,
            list_mcp_servers,
            list_mcp_tools,
            connect_mcp_server,
            disconnect_mcp_server,
            query_knowledge_graph,
            list_procedural_skills,
            replay_procedural_skill,
            capture_screen_context,
            list_learnings,
            export_trajectories,
            get_core_scratchpad,
            update_core_scratchpad,
            get_telegram_settings,
            update_telegram_settings,
            list_task_plans,
            create_task_plan,
            execute_task_plan,
            cancel_task_plan,
            get_security_telemetry,
            query_memory,
            delete_memory,
            export_memories,
            export_diagnostics,
            trigger_ptt,
            voice_ptt_start,
            voice_ptt_stop,
            list_audio_devices,
            list_voices,
            get_voice_settings,
            update_voice_settings,
            speak_test,
            hide_overlay,
            get_desktop_control,
            update_desktop_control,
            exit_application
        ])
        .run(tauri::generate_context!())
        .expect("error while running Caelus Desktop application");
}

#[cfg(test)]
mod daemon_discovery_tests {
    use super::*;

    #[test]
    fn test_discovers_bundled_nsis_sidecar_without_venv() {
        let unique = format!(
            "caelus-nsis-test-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap_or_default()
                .as_nanos()
        );
        let install_dir = std::env::temp_dir().join(unique);
        let sidecar_exe = install_dir.join("caelus-daemon").join("caelus-daemon.exe");
        std::fs::create_dir_all(sidecar_exe.parent().unwrap()).expect("create sidecar dir");
        std::fs::write(&sidecar_exe, b"").expect("create placeholder sidecar exe");

        let candidates = daemon_candidates_from_exe_dir(Some(&install_dir));
        let _ = std::fs::remove_dir_all(&install_dir);

        assert_eq!(
            candidates.first(),
            Some(&(sidecar_exe, Vec::new())),
            "expected bundled caelus-daemon/caelus-daemon.exe to be the first candidate"
        );
    }
}
