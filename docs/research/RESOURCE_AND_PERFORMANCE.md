# Resource Optimization & Hardware Performance Engineering

> **Document:** `RESOURCE_AND_PERFORMANCE.md`  
> **Date Verified:** October 29, 2026  
> **Target Machine Profile:**  
> - **OS:** Microsoft Windows 11 Home Single Language 64-bit  
> - **Processor:** 12th Gen Intel Core i5-12450HX (8C/12T, 4P + 4E cores up to 4.40 GHz)  
> - **System RAM:** 16.48 GB (DDR4/DDR5) — ~7.2 GB free at idle  
> - **Discrete GPU:** NVIDIA GeForce RTX 3050 Laptop GPU (6,144 MiB / 6.0 GB VRAM, 75W TGP, Driver 621.01, CUDA 13.5)  
> - **Storage:** 476 GB NVMe SSD (Partition C: 200.6 GB w/ 26.41 GB free | Partition D: 274.11 GB w/ 39.16 GB free)  
> - **Operating Mode:** Launch-on-demand desktop assistant (Zero background daemon footprint)

---

## 1. Hardware Bottlenecks & Resource Constraints

### A. VRAM Hard Boundary (6,144 MiB)
The single most critical hardware bottleneck is the **6 GB VRAM capacity** of the RTX 3050 Laptop GPU.
* When Windows 11 runs with Desktop Window Manager (WDM), hardware-accelerated browsers (Brave, Chrome), and system apps, the base operating system occupies **~450 MiB to 650 MiB of VRAM**.
* **Actual Usable VRAM for Inference:** **~5.3 GB to 5.5 GB maximum**.
* Exceeding this boundary triggers CUDA out-of-memory errors (`CUDA out of memory`), or forces Windows to spill GPU tensors into slow system RAM (Shared GPU Memory over PCIe), causing inference speed to collapse from ~40 tok/s to <2 tok/s.

### B. System RAM Ceiling (16.48 GB)
* With Windows 11 and background developer apps running, the baseline memory load sits at **~9.2 GB**, leaving **~7.2 GB of free physical RAM**.
* If SHAMU attempts to run large 14B models split across CPU and GPU, the model weights alone consume 4–6 GB of system RAM. This leaves less than 1.5 GB of free RAM for the OS, inducing aggressive disk pagefile swapping and system stutter.

### C. Storage Partitioning & Free Disk Budget (~65 GB Total Free)
* Drive `C:` has **26.41 GB free**. Drive `D:` (where SHAMU resides) has **39.16 GB free**.
* By default, Ollama and HuggingFace cache models in `C:\Users\<User>\.ollama\models` and `C:\Users\<User>\.cache\huggingface`.
* Downloading multiple 7B models (each 4–5 GB) onto `C:` risks filling the Windows system drive completely.
* **Mandatory Optimization:** Ollama's model storage must be configured via environment variable `OLLAMA_MODELS=D:\ollama_models` to store model weights on Partition `D:`.

---

## 2. Realistic Model Sizing & Quantization Strategies

To operate reliably without crashes or memory pressure, model selections must follow rigorous mathematical sizing:

$$\text{Total VRAM Required} = \text{Model Weight Size} + \text{KV Cache Size} + \text{CUDA Context Overhead}$$

* **Model Weight Size:** $\approx \text{Parameters} \times \frac{\text{Bits per weight}}{8}$
* **KV Cache Size:** For 4,096 context length at FP16: $\approx 0.6 \text{ GB}$ to $0.8 \text{ GB}$.
* **CUDA Runtime Overhead:** $\approx 0.3 \text{ GB}$.

### Mathematical Feasibility Matrix

| Model Candidate | Parameters | Quantization Format | Weight Size on Disk | KV Cache (4k tokens) | Total VRAM Footprint | Offload Feasibility (6 GB VRAM) | Est. Tokens / Sec | Suitability |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Qwen 2.5 Instruct** | **7.6B** | **Q4_K_M (4-bit Medium)** | **4.68 GB** | **0.65 GB** | **~5.33 GB** | **100% GPU VRAM** | **35–42 tok/s** | **RECOMMENDED PRIMARY** |
| **Qwen 2.5 Instruct** | 7.6B | Q4_K_S (4-bit Small) | 4.35 GB | 0.65 GB | ~5.00 GB | 100% GPU VRAM (Headroom) | 38–46 tok/s | Alternative Primary |
| **Llama 3.2 Instruct** | **3.2B** | **Q4_K_M** | **2.02 GB** | **0.40 GB** | **~2.42 GB** | **100% GPU VRAM (Lightweight)**| **75–95 tok/s** | **RECOMMENDED FAST TIER** |
| **Phi-3.5-mini Instruct**| 3.8B | Q4_K_M | 2.39 GB | 0.50 GB | ~2.89 GB | 100% GPU VRAM | 60–75 tok/s | Excellent Reasoning |
| **Mistral 7B Instruct** | 7.2B | Q4_K_M | 4.30 GB | 0.70 GB | ~5.00 GB | 100% GPU VRAM | 35–40 tok/s | Good (Tool calling lags Qwen) |
| **DeepSeek-R1-Distill-Qwen**| 7.0B | Q4_K_M | 4.68 GB | 0.65 GB | ~5.33 GB | 100% GPU VRAM | 30–38 tok/s | Strong Reasoning / Slow Output |
| **Qwen 2.5 Instruct** | 14.7B | Q4_K_M | 9.00 GB | 1.20 GB | ~10.20 GB | Partial (5 GB VRAM + 5.2 GB RAM)| 6–9 tok/s | Unacceptable Latency / High RAM load |
| **Llama 3.1 Instruct** | 8.0B | Q4_K_M | 4.92 GB | 0.80 GB | ~5.72 GB | Borderline (Risks OOM on 6 GB) | 28–35 tok/s | Marginal Safety Margin |

> **Conclusion:** **`Qwen2.5-7B-Instruct-Q4_K_M`** represents the sweet spot of maximum intelligence, top-tier JSON function calling, and total fit inside 5.33 GB of VRAM. For users prioritizing battery conservation or instantaneous responses, **`Llama-3.2-3B-Instruct`** runs at blazing ~85 tok/s consuming only 2.4 GB VRAM.

---

## 3. Subsystem Hardware Allocation (The CPU Offload Strategy)

A classic architectural failure in desktop AI assistants is attempting to run Speech-to-Text (Whisper), Text-to-Speech (Piper), and the Large Language Model all on the GPU at the same time. On a 6 GB card, this guarantees Out-Of-Memory crashes.

SHAMU solves this through **Asymmetrical Hardware Offloading**:

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                       SHAMU HARDWARE RESOURCE BUDGET                        │
├────────────────────────────────────────┬────────────────────────────────────┤
│ GPU: NVIDIA RTX 3050 (6.0 GB VRAM)    │ CPU: Intel i5-12450HX (8C/12T)     │
│ Dedicated Exclusively to:              │ Dedicated Exclusively to:          │
│  - Ollama LLM Runtime (~4.7 GB)        │  - Silero VAD (ONNX Runtime, <1%)  │
│  - KV Attention Cache (~0.65 GB)       │  - Faster-Whisper STT (INT8, ~15%) │
│  - Total VRAM Allocated: ~5.35 GB      │  - Piper Neural TTS (ONNX, ~10%)   │
│  - Headroom for OS Display: ~0.65 GB   │  - PySide6 Desktop GUI (<3%)       │
│                                        │  - SQLite FTS5 Memory Engine (<1%) │
│                                        │  - System RAM Allocated: ~1.2 GB   │
└────────────────────────────────────────┴────────────────────────────────────┘
```

### Why This Strategy Succeeds:
1. **Zero GPU Contention:** The LLM never competes with audio models for VRAM.
2. **Sub-Second Audio on CPU:** The 12th Gen Intel i5-12450HX has 4 Performance cores with AVX2 instruction sets. Running `faster-whisper` (base.en) in INT8 mode requires only **~280 ms** on CPU. Piper TTS generates speech at **0.18 Real-Time Factor** (~180 ms for 1s of speech).
3. **No Model Swapping Overhead:** Models do not need to be loaded into VRAM and dumped when the user speaks. The LLM stays permanently warm in VRAM while speech runs asynchronously on CPU.

---

## 4. Idle Resource Management & Zero-Daemon Operation

SHAMU is designed as an **on-demand desktop tool**, launched when needed and closed when finished.

### Strategies to Eliminate Idle Drain:
1. **No Polling Loops:** Background threads avoid infinite `time.sleep()` polling loops. Inter-process events and audio triggers use native OS wait primitives (`asyncio.Event`, Qt signals, Windows message pumps).
2. **Ollama Model Unloading Policy:**
   * In Ollama, models normally remain pinned in VRAM indefinitely.
   * SHAMU configures requests with an explicit inactivity timeout:
     ```json
     {"keep_alive": "5m"}
     ```
   * If the user does not interact with SHAMU for 5 minutes, Ollama automatically unloads the 4.7 GB model weights from VRAM, returning GPU memory to 0 MB so the user can play games or render video without closing SHAMU.
   * When the user activates Push-to-Talk again, Ollama reloads the weights in ~1.8 seconds from the fast NVMe SSD.
3. **Microphone Device Releasing:** The audio input device handle is closed immediately upon silence detection, releasing hardware audio resources back to Windows.

---

## 5. Graceful Degradation & Resilience Matrix

Desktop environments frequently experience network disconnects, provider rate limits, and memory pressures. SHAMU implements proactive fallback paths:

| Failure Mode | Detection Mechanism | Immediate Fallback Action | User Impact / Communication |
| :--- | :--- | :--- | :--- |
| **Local Ollama Not Running** | HTTP connection refused at `localhost:11434` (timeout 1.5s). | 1. Prompt user: "Ollama is stopped. Attempt auto-launch?"<br>2. Fall back to OpenRouter if API key configured. | Informative status icon in system tray; seamless transition. |
| **GPU Out of Memory (OOM)** | Ollama returns HTTP 500 with "out of memory" or CUDA error. | 1. Automatically retry with shorter context window (2k tokens).<br>2. If persistent, switch to lightweight `llama3.2:3b` model. | "Switched to lightweight model due to GPU memory constraints." |
| **Network Unavailable (Offline)** | `httpx.ConnectError` on external requests (OpenRouter/Web Search). | Disable cloud fallback; route 100% of tasks to local Ollama; inform tool executor that web browsing is unavailable. | "Running in complete offline mode. Web search unavailable." |
| **Tool Execution Error / Crash** | Subprocess timeout (>15s) or non-zero exit code. | Capture `stderr`, truncate output to 500 chars, pass structured error JSON back to LLM to explain issue to user. | Model explains error cleanly without crashing application loop. |
| **Microphone Disconnected / Inactive**| `sounddevice.PortAudioError` during capture start. | Gracefully disable voice input; toggle UI to text-only mode; alert user. | "Microphone unavailable. Switched to text input mode." |

---

## 6. Measurable Target Performance Metrics

*(Note: All metrics are engineering estimates based on hardware capabilities and will be empirically verified on the test bench in Phase 1).*

| Performance Metric | Component | Target Threshold (Estimated) | Acceptable Limit | Optimization Technique |
| :--- | :--- | :--- | :--- | :--- |
| **Cold Startup Time** | Application Launch | **< 1.5 seconds** | < 3.0 seconds | Lazy-loading PySide6 modules; deferred engine startup. |
| **Push-to-Talk Wake Latency** | Hotkey -> Mic Active | **< 80 ms** | < 150 ms | Pre-initialized audio buffer pools. |
| **Silence Detection Latency**| Silero VAD | **< 30 ms** | < 50 ms | 32 ms chunk analysis on CPU. |
| **Speech Transcription (STT)**| Faster-Whisper (3s clip) | **< 350 ms** | < 600 ms | CTranslate2 INT8 on Intel Performance cores. |
| **LLM Time-to-First-Token** | Qwen 2.5 7B (Local GPU) | **< 900 ms** | < 1,500 ms | Model pinned in VRAM (`keep_alive=5m`). |
| **LLM Generation Speed** | Qwen 2.5 7B (Local GPU) | **35–45 tokens/sec** | > 25 tokens/sec | FlashAttention + Q4_K_M quantization. |
| **TTS First Audio Chunk** | Piper Neural TTS | **< 200 ms** | < 350 ms | Sentence-boundary streaming; ONNX CPU. |
| **End-to-End Voice Latency** | Speech End -> Audio Start| **< 1.8 seconds** | < 2.5 seconds | Concurrent pipeline: STT + LLM stream + TTS stream. |
| **Idle RAM Consumption** | SHAMU UI + Background | **< 85 MB** | < 150 MB | PySide6 native C++ bindings; zero Electron overhead. |
| **Idle CPU / GPU Usage** | Quiescent State | **0.0% CPU / 0.0% GPU** | < 0.5% CPU | Event-driven architecture; zero polling loops. |

