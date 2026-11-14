# S.H.A.M.U. — Architecture Executive Contribution for 01_EXECUTIVE_CORRECTION_SUMMARY.md

**Document ID:** `01_ARCHITECTURE_EXECUTIVE_CONTRIBUTION`  
**Contribution Area:** Mandatory Area F — Architecture Contradictions, Tradeoffs & Hardware Feasibility  
**Author:** Specialist F1-D (Architecture & Architectural Decision Review)  
**Swarm Operation:** Swarm F.1 — Independent Blueprint Challenge & Correction  
**Baseline Git Baseline:** `remediation/swarm-c` at `b33ddb03f31a9979a06bd278d8ef8585d6970c9b`  
**Status:** Complete & Empirically Verified  

---

### Executive Contribution: Resolution of Mandatory Area F (Architecture Contradictions & Tradeoffs)

#### 1. Resolution of Contradiction 1: UI Automation Classification
* **The Contradiction:** Swarm F simultaneously classified UI Automation as a production Tier 3 capability in `01_EXECUTIVE_DECISIONS.md:53` and ADR-06 (`08_ARCHITECTURAL_DECISIONS_AND_TRADEOFFS.md:185`), while deferring it to Tier 4 speculative research in `07_DEPENDENCY_DRIVEN_ROADMAP.md:32, 156`.
* **Root Cause:** Conflation of **Security Permission Tiers** (Firewall Tiers 1–3) with **Product Roadmap Tiers** (Milestones 1–4).
* **Repository Reality:** Exactly **0 lines of implementation code** and **0 unit tests** exist. `uiautomation` is merely an uninstalled optional dependency in `pyproject.toml:40`.
* **Corrected Canonical Classification:**
  * **Interactive UI Automation is strictly Tier 4 Speculative Research (Milestone 7).** It is not a production deliverable for Milestones 1–4.
  * **Read-only Desktop Context Inspection** (`GetForegroundWindow`, window titles) is categorized under **Tier 3 Desktop Awareness** and enforced as **Security Tier 1** (safe telemetry).
  * **Arbitrary screen clicking and keystroke injection (`SendInput`) are permanently rejected** due to extreme vulnerability to prompt injection and screen-scaling fragility.

#### 2. Resolution of Contradiction 2: Process Guard Memory Cap
* **The Contradiction:** Swarm D reported a 1 GB Win32 Job Object memory cap; Swarm F reported a 512 MB cap.
* **Empirical Kernel Evidence:** A live kernel probe using `QueryInformationJobObject` against `src/shamu/security/process_guard.py:411` proved:
  $$\text{JobMemoryLimit} = 2,147,483,648\text{ bytes } (\mathbf{2.0\text{ GB}}), \quad \text{LimitFlags} = \mathbf{0x2200} \text{ (KILL\_ON\_JOB\_CLOSE | JOB\_MEMORY)}$$
* **Root Cause:** Swarm D saw the standalone fallback limit in `src/shamu/speech/tts.py:165` (1 GB) and falsely generalized it. Swarm F uncritically transcribed "512 MB" from an early research document (`09_SELF_DEVELOPMENT_AND_SKILL_STRATEGY.md:75`) without reading code. In production, `TextToSpeech` inherits `WindowsProcessGuard`'s 2 GB limit.
* **Sandbox Verification:** Verified `CREATE_SUSPENDED` (flag `0x04`) process spawning, pre-execution Job Object assignment via `AssignProcessToJobObject`, fail-closed process termination, 15.0s timeout, and 64 KB per-stream output buffer caps.

#### 3. Resolution of Contradiction 3: Hardware Assumptions & Squeeze
* **The Contradiction:** Swarm F blueprints fabricated a high-spec development environment: "NVIDIA RTX 3060 6GB, Intel Core i7, Windows 11 Pro".
* **Empirical Host Telemetry:** Live WMI/CIM queries on the physical development host confirmed:
  * **GPU:** `NVIDIA GeForce RTX 3050 6GB Laptop GPU` (6,144 MiB GDDR6, ~5.3 GB usable) — *NOT RTX 3060*.
  * **CPU:** `12th Gen Intel(R) Core(TM) i5-12450HX` (8 Cores / 12 Threads: 4 P-cores up to 4.4 GHz, 4 E-cores up to 3.1 GHz) — *NOT Core i7*.
  * **OS:** `Microsoft Windows 11 Home Single Language` (Build 26300, 64-bit) — *NOT Windows 11 Pro*.
  * **RAM & Storage:** 16.48 GB RAM; NVMe SSD with tight storage (~19.9 GB free on `C:`, ~38.6 GB free on `D:`).
* **Hardware Feasibility Reconciled:** Matches baseline in `docs/research/06_HARDWARE_DEPLOYMENT_PERFORMANCE_PLAN.md:10-22`.
* **VRAM Squeeze Rule:** Windows DWM consumes 600–800 MB VRAM, leaving ~5,340 MB usable. A 7B Q4_K_M model (4,500 MB) with standard FP16 KV cache (1,250 MB) totals 5,750 MB, causing instant OOM crashes. Enforced mandatory **8-bit Quantized KV Cache (`q8_0`)** (420 MB at 8k context) to fit within 5,120 MB. FastEmbed embeddings and Whisper STT are pinned strictly to **CPU**, preserving 100% of usable GPU VRAM for Ollama.

#### 4. Resolution of Contradiction 4: Windows Service & Background Residency
* **The Contradiction:** Early swarms advocated a 24/7 Session 0 Windows Service (`services.msc`). Swarm F rejected Windows Service but overcorrected by mandating an auto-starting system tray resident daemon (`SHAMU --tray` in Windows `Run` registry key).
* **Technical Constraints of Session 0:** Windows Vista through 11 enforces strict Session 0 isolation:
  * WASAPI physical audio endpoints fail with `E_NOTFOUND` or `AUDCLNT_E_DEVICE_INVALIDATED`.
  * Interactive PySide6 windows and approval modals cannot be displayed.
  * UI Automation cannot inspect Session 1+ user desktop trees.
  * Windows DPAPI user-scoped master keys cannot be accessed by `LocalSystem`.
* **Preserving Owner Intent:** The owner explicitly mandated that S.H.A.M.U. **must NOT run continuously in the background**, but should operate on-demand when actively using the laptop.
* **Reconciled Architecture:** Established **On-Demand Desktop Application** as the primary, default architecture. When the user closes the window, the process terminates completely (0 MB RAM, 0% CPU). System tray minimization and autostart are decoupled into **optional, user-configured settings**.

#### 5. Resolution of Contradiction 5: Git & Deliverable State
* **The Contradiction:** Swarm F Report 12 claimed that the Git working tree "remains clean" while all reports were "committed to disk".
* **Empirical Git Reality:** `git status --porcelain` reveals 6 untracked directory trees containing over 50 markdown files (`SWARM_B_REPORTS/`, `SWARM_D_REPORTS/`, `docs/research/09_...`, `10_...`, `11_...`, `12_...`).
* **Operational Risk:** Tracked code at `b33ddb0` is clean, but all research and specification deliverables exist purely as uncommitted local files. A routine `git clean -fd` would permanently delete all audit reports. Remote clones contain zero blueprint files.
* **Remediation Action:** All audit and corrected blueprint deliverables must be committed to a dedicated documentation branch (`docs/swarm-audits-and-blueprints`) to ensure permanent version control.

---

### Core Architectural Decisions Summary (ADR Reconciliation)

| ADR | Title | Decision | Status | Justification |
| :--- | :--- | :--- | :--- | :--- |
| **ADR-01** | System Residency & Lifecycle | **On-Demand Desktop Application (Primary)**; Optional Minimize-to-Tray | **RECONCILED** | Aligns with owner mandate; clean exit on close; rejects Session 0 Windows Service. |
| **ADR-02** | Cognitive Execution Model | **Single-Agent Bounded ReAct Loop (max 5 hops)** in `orchestrator.py` | **CONFIRMED** | Multi-agent DAGs cause severe context thrashing and high latency on 6GB consumer GPUs. |
| **ADR-03** | Security Defense-in-Depth | XML delimiters are **formatting hints**, not security boundaries | **RECONCILED** | Enforces out-of-band application and OS boundaries; establishes Anti-Exfiltration Invariant. |
| **ADR-04** | Process Sandboxing & Job Limits | Win32 Job Objects with `CREATE_SUSPENDED`, 2GB cap, and 15s timeout | **RECONCILED** | Verified via live kernel probe; replaces fabricated 512 MB claim; fail-closed isolation. |
| **ADR-05** | Speech Pipeline Modality | **Unified Cognitive Loop** for both speech and text modalities | **CONFIRMED** | Spoken queries share identical tool-calling and firewall protections as typed text. |
| **ADR-06** | Desktop Automation Scope | **Guarded Read-Only Context Inspection** (Tier 3); Interactive UIA (Tier 4) | **RECONCILED** | Bounded to window titles; arbitrary mouse coordinate clicking permanently excluded. |
