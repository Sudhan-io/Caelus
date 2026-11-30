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

pub struct AppState {
    pub client: Arc<CaelusIpcClient>,
    pub hotkeys: std::sync::Mutex<HotkeyConfig>,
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
async fn send_prompt(
    app: AppHandle,
    state: State<'_, AppState>,
    prompt: String,
    companion_id: Option<String>,
) -> Result<String, String> {
    let client = Arc::clone(&state.client);
    tauri::async_runtime::spawn_blocking(move || {
        client.dispatch_turn(&prompt, companion_id.as_deref(), move |delta| {
            let _ = app.emit("caelus://stream-delta", serde_json::json!({ "delta": delta }));
        })
    })
    .await
    .map_err(|e| format!("Dispatch task join error: {e}"))?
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
fn broadcast_character_family(app: AppHandle, family: String) -> Result<(), String> {
    let _ = app.emit("caelus://set-character-family", &family);
    Ok(())
}

#[tauri::command]
async fn check_provider_status(url: String) -> Result<serde_json::Value, String> {
    if url.contains("127.0.0.1:11434") || url.contains("localhost:11434") {
        tauri::async_runtime::spawn_blocking(move || {
            let addr: std::net::SocketAddr = "127.0.0.1:11434".parse().unwrap();
            match std::net::TcpStream::connect_timeout(&addr, std::time::Duration::from_millis(250)) {
                Ok(_) => serde_json::json!({
                    "status": "online",
                    "provider": "Ollama Local Engine",
                    "latency_ms": 1.2
                }),
                Err(e) => serde_json::json!({
                    "status": "quiescent",
                    "provider": "Ollama Local Engine",
                    "error": e.to_string()
                }),
            }
        })
        .await
        .map_err(|e| format!("Provider probe task error: {e}"))
    } else {
        Ok(serde_json::json!({
            "status": "configured",
            "provider": url
        }))
    }
}

#[tauri::command]
async fn start_ollama() -> Result<serde_json::Value, String> {
    tauri::async_runtime::spawn_blocking(|| {
        let addr: std::net::SocketAddr = "127.0.0.1:11434".parse().unwrap();
        if std::net::TcpStream::connect_timeout(&addr, std::time::Duration::from_millis(250)).is_ok() {
            return Ok(serde_json::json!({ "status": "online", "message": "Ollama already running" }));
        }

        #[cfg(target_os = "windows")]
        {
            use std::os::windows::process::CommandExt;
            const CREATE_NO_WINDOW: u32 = 0x0800_0000;
            let mut spawned = false;
            for exe in [r"D:\Ollama\ollama.exe", "ollama.exe", "ollama"] {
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
                    "message": "Ollama executable not found in D:\\Ollama\\ollama.exe or PATH"
                }));
            }
        }

        for _ in 0..8 {
            std::thread::sleep(std::time::Duration::from_millis(400));
            if std::net::TcpStream::connect_timeout(&addr, std::time::Duration::from_millis(250)).is_ok() {
                return Ok(serde_json::json!({ "status": "online", "message": "Ollama started" }));
            }
        }

        Ok(serde_json::json!({
            "status": "offline",
            "message": "Ollama process launched but port 11434 not ready yet"
        }))
    })
    .await
    .map_err(|e| format!("Start Ollama task error: {e}"))?
}

#[tauri::command]
async fn list_ollama_models() -> Result<Vec<String>, String> {
    tauri::async_runtime::spawn_blocking(|| {
        use std::io::{Read, Write};
        let addr: std::net::SocketAddr = "127.0.0.1:11434".parse().unwrap();
        let mut stream = std::net::TcpStream::connect_timeout(&addr, std::time::Duration::from_millis(600))
            .map_err(|e| format!("Ollama unreachable: {e}"))?;
        let _ = stream.set_read_timeout(Some(std::time::Duration::from_secs(2)));
        stream
            .write_all(b"GET /api/tags HTTP/1.1\r\nHost: 127.0.0.1:11434\r\nConnection: close\r\n\r\n")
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
    let ipc_res = tauri::async_runtime::spawn_blocking(move || {
        if client.probe_pipe_exists() {
            let _ = client.call_rpc_with_timeout(
                "caelus.set_model",
                serde_json::json!({ "model": model_for_ipc }),
                std::time::Duration::from_secs(2),
            );
        }
    })
    .await;
    let _ = ipc_res;

    // Also update ~/.caelus/config.json directly in case daemon is quiescent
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
        let _ = std::fs::write(&path, pretty);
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
fn submit_security_approval(app: AppHandle, id: String, approved: bool) -> Result<bool, String> {
    let _ = app.emit("caelus://approval-resolved", serde_json::json!({
        "id": id,
        "approved": approved
    }));
    Ok(approved)
}

#[tauri::command]
fn exit_application(app: AppHandle) -> Result<(), String> {
    app.exit(0);
    Ok(())
}

#[tauri::command]
fn trigger_ptt(app: AppHandle) -> Result<(), String> {
    let _ = app.emit("caelus://ptt-triggered", ());
    Ok(())
}

fn spawn_daemon_if_absent(client: &CaelusIpcClient) {
    if client.probe_pipe_exists() {
        return;
    }
    #[cfg(target_os = "windows")]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        for exe in ["caelus.exe", "python.exe", "py.exe"] {
            let args: &[&str] = if exe == "caelus.exe" {
                &["daemon", "start"]
            } else {
                &["-m", "caelus", "daemon", "start"]
            };
            if std::process::Command::new(exe)
                .args(args)
                .stdin(std::process::Stdio::null())
                .stdout(std::process::Stdio::null())
                .stderr(std::process::Stdio::null())
                .creation_flags(CREATE_NO_WINDOW)
                .spawn()
                .is_ok()
            {
                break;
            }
        }
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let client = Arc::new(CaelusIpcClient::new(None));
    spawn_daemon_if_absent(&client);
    let initial_hotkeys = load_saved_hotkeys();
    let app_state = AppState {
        client,
        hotkeys: std::sync::Mutex::new(initial_hotkeys.clone()),
    };

    tauri::Builder::default()
        .plugin(
            tauri_plugin_global_shortcut::Builder::new()
                .with_handler(|app, shortcut, event| {
                    if event.state() == ShortcutState::Pressed {
                        let ptt_sc = "ctrl+shift+space".parse::<Shortcut>().ok();
                        let cycle_sc = app
                            .try_state::<AppState>()
                            .and_then(|st| st.hotkeys.lock().ok().and_then(|g| g.cycle_hotkey.parse::<Shortcut>().ok()));

                        if Some(*shortcut) == ptt_sc {
                            let _ = app.emit("caelus://ptt-triggered", ());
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
            submit_security_approval,
            trigger_ptt,
            exit_application
        ])
        .run(tauri::generate_context!())
        .expect("error while running Caelus Desktop application");
}
