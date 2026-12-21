# How to Run CAELUS on This Laptop

This guide is written for a complete beginner. Copy and paste the exact commands into **PowerShell** (press the Windows key, type `PowerShell`, and press Enter).

---

## 1. Go to the Project Folder

Every command below assumes you are in the project folder. Start by typing:

```powershell
cd D:\PROJECTS\CAELUS
```

You should see `PS D:\PROJECTS\CAELUS>` at the start of the line.

---

## 2. Start Ollama (Required for Local-Only Mode)

Your current config (`C:\Users\SUDHAN D\.caelus\config.json`) is set to:
- **Mode:** `local_only` (nothing is sent to Gemini or any cloud provider)
- **Local model:** `qwen3.5:4b` (installed in `D:\Ollama\models`)

1. Open a separate PowerShell window and start Ollama (it can be run from any folder):
   ```powershell
   D:\Ollama\ollama.exe serve
   ```
   Leave that window open while you use CAELUS.

2. Check that your local model is available (in a second PowerShell window, any folder):
   ```powershell
   D:\Ollama\ollama.exe list
   ```
   You should see **`qwen3.5:4b`** in the list.

---

## 3. Start CAELUS (Desktop App + Background Service)

In PowerShell, inside **`D:\PROJECTS\CAELUS`**, run:

```powershell
.venv\Scripts\python.exe -m caelus
```

### What You Should See When It Works
- The **CAELUS desktop window** opens on screen (and a **CAELUS icon** appears in your Windows system tray near the clock).
- You may also see the floating companion orb on your desktop.
- In a second PowerShell window (inside **`D:\PROJECTS\CAELUS`**), you can confirm the background service is healthy by running:
  ```powershell
  .venv\Scripts\python.exe -m caelus daemon status
  ```
  It should print:
  ```text
  CAELUS Core daemon is running (SID: ..., Policy: local_only)
  ```

> **Note about the desktop build:** `python -m caelus` launches the standalone release build at `desktop\src-tauri\target\release\caelus-desktop.exe`, which includes the bundled UI (no Vite dev server needed). After changing frontend/Rust code, rebuild it inside **`D:\PROJECTS\CAELUS`** with:
> ```powershell
> npm run tauri build --prefix desktop -- --no-bundle
> ```
> *(Do not use plain `cargo build --release`, because that omits the bundled frontend and causes a "could not load" page.)*
> For live development mode instead, run:
> ```powershell
> npm run tauri dev --prefix desktop
> ```

---

## 4. Optional: Use CAELUS in the Terminal (CLI)

With the background service already running, open PowerShell inside **`D:\PROJECTS\CAELUS`** and run:

```powershell
.\caelus.ps1 --repl
```

Type `/status` to see your active model and policy, `/clear` to clear the current chat history, and `/exit` to leave the terminal chat.

---

## 5. Stop CAELUS

1. **Close the Desktop app:** Right-click the **CAELUS icon** in your Windows system tray (near the clock) and click **Quit CAELUS**.
2. **Make sure the background service stopped:** In PowerShell inside **`D:\PROJECTS\CAELUS`**, run:
   ```powershell
   .venv\Scripts\python.exe -m caelus daemon stop
   ```
   Then check:
   ```powershell
   .venv\Scripts\python.exe -m caelus daemon status
   ```
   It should print:
   ```text
   CAELUS Core daemon is quiescent (not running).
   ```
3. If you started `ollama serve` in another window, press `Ctrl + C` in that window to stop it.

---

## 6. If Something Goes Wrong

- **Startup logs:** Open `C:\Users\SUDHAN D\.caelus\logs\caelus.log` or `C:\Users\SUDHAN D\.caelus\logs\daemon_boot.log` in Notepad.
- **Check audit ledger integrity:** In PowerShell inside **`D:\PROJECTS\CAELUS`**, run:
  ```powershell
  .venv\Scripts\python.exe -c "from caelus.security.audit_ledger import AuditLedger; l=AuditLedger(auto_verify=False); print(l.verify_integrity()); l.close()"
  ```
  You should see `is_valid=True`.
