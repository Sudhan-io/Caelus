# How to Run CAELUS

This guide is written for a complete beginner. Copy and paste the commands into **PowerShell** (press the Windows key, type `PowerShell`, and press Enter).

---

## 1. Go to the Project Folder

Every command below assumes you are in the repository folder (`<repo-root>`). Start by typing:

```powershell
cd <repo-root>
```

---

## 2. Start Ollama (Required for Local Mode)

Your configuration is stored at `%USERPROFILE%\.caelus\config.json`. The default `local_model` is `llama3.2:3b`, and CAELUS automatically picks another installed Ollama model if the default is not pulled.

1. Open a separate PowerShell window and start Ollama:
   ```powershell
   ollama serve
   ```
   Leave that window open while you use CAELUS.

2. In a second PowerShell window, check which models are installed:
   ```powershell
   ollama list
   ```
   If no model is listed, pull one that fits your hardware (for example):
   ```powershell
   ollama pull qwen3.5:4b
   # or:
   ollama pull llama3.2:3b
   ```

---

## 3. Start CAELUS (Desktop App + Background Service)

Inside `<repo-root>`, run:

```powershell
.venv\Scripts\python.exe -m caelus
```

### What You Should See When It Works
- The **CAELUS Workspace** desktop window opens (and a **CAELUS icon** appears in your Windows system tray near the clock).
- You may also see the floating companion orb on your desktop.
- In a second PowerShell window (inside `<repo-root>`), verify the background service is healthy:
  ```powershell
  .venv\Scripts\python.exe -m caelus daemon status
  ```
  It should print:
  ```text
  CAELUS Core daemon is running (SID: ..., Policy: local_only)
  ```

> **Note about the desktop build:** `python -m caelus` launches the release build at `desktop\src-tauri\target\release\caelus-desktop.exe`, which bundles the UI (no Vite dev server required). After changing frontend or Rust code, rebuild it inside `<repo-root>` with:
> ```powershell
> npm run tauri build --prefix desktop -- --no-bundle
> ```
> *(Do not use plain `cargo build --release`, because it omits the bundled frontend.)*
> For live development mode instead, run:
> ```powershell
> npm run tauri dev --prefix desktop
> ```

---

## 4. General Chat vs. Project Mode

- **+ New Chat:** Starts a **General Chat** with local filesystem and terminal tools disabled.
- **+ Project:** Opens the Windows File Explorer folder picker so you can bind a chat to a specific local folder with file, search, edit, and build/test tools sandboxed inside it.

---

## 5. Optional: Use CAELUS in the Terminal (CLI)

With the background service running, open PowerShell inside `<repo-root>` and run:

```powershell
.\.venv\Scripts\python.exe -m caelus --repl
```

Type `/status` to see your active model and policy, `/clear` to clear the current session history, and `/exit` to leave the terminal chat.

---

## 6. Stop CAELUS

1. **Close the Desktop app:** Right-click the **CAELUS icon** in your Windows system tray (near the clock) and click **Quit CAELUS**.
2. **Confirm the background service stopped:** Inside `<repo-root>`, run:
   ```powershell
   .venv\Scripts\python.exe -m caelus daemon stop
   .venv\Scripts\python.exe -m caelus daemon status
   ```
   It should print:
   ```text
   CAELUS Core daemon is quiescent (not running).
   ```
3. If you started `ollama serve` in another window, press `Ctrl + C` in that window to stop it.

---

## 7. Troubleshooting

- **Startup logs:** Open `%USERPROFILE%\.caelus\logs\caelus.log` or `%USERPROFILE%\.caelus\logs\daemon_boot.log` in Notepad.
- **Check audit ledger integrity:** Inside `<repo-root>`, run:
  ```powershell
  .venv\Scripts\python.exe -c "from caelus.security.audit_ledger import AuditLedger; l=AuditLedger(auto_verify=False); print(l.verify_integrity()); l.close()"
  ```
  You should see `is_valid=True`.
