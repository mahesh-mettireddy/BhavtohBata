# BhavTohBata

**The Indian Voice Haggling Arena — 100% Sarvam AI, deployable on Render Free.**

[![100% Sarvam AI](https://img.shields.io/badge/AI-100%25%20Sarvam%20AI-0F172A?style=flat-square)](https://www.sarvam.ai/)
[![Sarvam Products](https://img.shields.io/badge/Sarvam%20Products-5%20APIs-059669?style=flat-square)](#5-sarvam-ai-products-used)
[![Studio Audio](https://img.shields.io/badge/TTS%20Audio-48%20kHz%20WAV-0F172A?style=flat-square)](#key-engineering-highlights)
[![Languages](https://img.shields.io/badge/Receipts-11%20Languages%20(EN%20%2B%2010%20Indic)-D97706?style=flat-square)](#11-language-deal-receipt-en--10-indic)
[![Render Free](https://img.shields.io/badge/Deploy-Render%20Free%20Docker-0F172A?style=flat-square)](docs/DEPLOYMENT.md)
[![Tests](https://img.shields.io/badge/pytest-16%20passed-059669?style=flat-square)](#local-quickstart)

Haggle by live voice or text in **Telglish**, **Hinglish**, **Kanglish**, and **Telugu/Hindi mandi slang** against four iconic Indian bosses. Every rupee drop is deterministic integer math driven by single-pass System-1 decision scoring — **the LLM brings the street wit, Python enforces the market floor.**

Built with zero third-party LLM SDKs, zero database dependencies, and zero frontend build steps for the **Sarvam Year-End Hackathon (`Beta Testers` track)**.

---

## Why It Exists

Most voice agents feel sluggish, robotic, and unreliable when money is on the line:
- Asking an LLM to invent prices leads to hallucinated discounts and broken arithmetic.
- Generic TTS defaults flatten Indian code-mixed speech (`Telglish`, `Hinglish`, `Kanglish`) into monotone IVR reads.
- Single-turn demos forget what you just threatened two seconds ago.

**BhavTohBata** solves all three cleanly:
1. **`sarvam-prism` decides** your haggle tactic, persuasion (`0–5`), and offense probability (`0–1`) in one calibrated forward pass (~127 ms).
2. **`engine.py` computes** the exact integer `₹` price drop and boss patience HP with strict floor invariants (`floor_price <= new_price <= current_price`).
3. **`sarvam-105b-conversations` improvises** a punchy 1–2 beat comeback quoting that exact `₹` figure while remembering your earlier offers, bluffs, and repeated tactics.
4. **Sarvam's latest TTS model + `Bulbul v4 Flash`** speak it back at **48 kHz** with emotion-driven `pace`, `pitch`, and `temperature` — with an inline **TTS A/B Voice Lab** for side-by-side quality evaluation.

---

## Architecture

### System Overview

```mermaid
flowchart LR
    U["Browser UI (static/index.html)<br/>Web Audio + Live Mic + 2-Col Arena"] -->|"POST /api/turn"| API["FastAPI Server (app.py)<br/>In-Memory Sessions + Daily Cap"]
    API -->|"WAV/WebM <= 30s"| STT["Saaras v4<br/>(saaras:v4, codemix + keyterms)"]
    STT --> PRISM["Sarvam Prism<br/>(sarvam-prism, decisions.create)"]
    U -->|"Text / Starter Pill"| PRISM
    PRISM --> ENG["Deterministic Engine (engine.py)<br/>Integer ₹ Math + Session Memory"]
    ENG -->|"Exact ₹ + HP + Memory"| CHAT["Sarvam 105B Conversations<br/>(sarvam-105b-conversations)"]
    CHAT -->|"Spoken Reply + Prosody"| TTS["Sarvam's latest TTS model<br/>(48 kHz WAV)"]
    CHAT -->|"Spoken Reply"| SUB["Mayura v1<br/>(modern-colloquial EN subtitle)"]
    TTS --> API
    SUB --> API
    API -->|"POST /api/tts-ab"| CMP["Bulbul v4 Flash<br/>(48 kHz A/B Compare)"]
    API -->|"POST /api/receipt-translate"| TR["Sarvam Translate v1<br/>(Formal, 10 Indic Languages)"]
```

### Live Voice Turn Sequence

```mermaid
sequenceDiagram
    participant User as Buyer (Browser)
    participant API as FastAPI (app.py)
    participant STT as Saaras v4
    participant Prism as Sarvam Prism
    participant Engine as engine.py
    participant Chat as Sarvam 105B
    participant TTS as TTS (48 kHz)
    participant Sub as Mayura v1

    User->>API: POST /api/turn (audio/webm <= 30s)
    API->>STT: Transcribe (mode="codemix", keyterms)
    STT-->>API: Verbatim transcript + detected_language + stt_ms
    API->>Prism: Single-pass tactic, persuasion (0-5), offended (0-1)
    Prism-->>API: Calibrated scores + prism_ms
    API->>Engine: build_session_memory() + apply_turn()
    Engine-->>API: Exact new ₹ price, HP delta, status
    API->>Chat: History (up to 40 msgs) + Session Memory + exact ₹
    Chat-->>API: Punchy 1-2 beat comeback + chat_ms
    par Parallel Voice & Subtitle
        API->>TTS: Synthesize 48 kHz WAV (pace, pitch, temp)
        API->>Sub: Translate to English (modern-colloquial)
    end
    TTS-->>API: Base64 WAV + tts_ms
    Sub-->>API: English subtitle + subtitle_ms
    API-->>User: Reply, auto-play audio, telemetry & memory strip
```

---

## 5 Sarvam AI Products Used

| Product Area | Model / Public Label | Endpoint / Method | Role in BhavTohBata |
| --- | --- | --- | --- |
| **Speech-to-Text** | `saaras:v4` | `speech_to_text.transcribe` | Code-mix voice transcription (`mode="codemix"`) with 12 Indian haggling `keyterms` |
| **Structured Decisions** | `sarvam-prism` | `decisions.create` | Single-pass scoring: `tactic` (`choice`), `persuasion` `0–5` (`score`), and `boss_offended` (`noul`) |
| **Conversation** | `sarvam-105b-conversations` | `chat.completions_v2` | Unscripted 1–2 beat native-script + English code-mix comebacks with session memory |
| **Text-to-Speech** | **Sarvam's latest TTS model** + `Bulbul v4 Flash` | `text_to_speech.convert` | Emotion-driven `48 kHz` WAV replies (`pace`, `pitch`, `temperature`) + live A/B comparison |
| **Translation** | `mayura:v1` & `sarvam-translate:v1` | `text.translate` | Live colloquial English subtitles mid-round and formal Deal Receipts in 10 Indian languages |

---

## 4 Iconic Indian Bosses

All four bosses use verified native-language persona speakers shared across both **Sarvam's latest TTS model** and **Bulbul v4 Flash** (zero HTTP 400 fallback mismatches). Secret floor prices remain hidden on the server until the round ends (`DEAL LOCKED` or `KICKED OUT`).

| Tag | Boss | Language | Verified Speaker | Item / Route | Start Quote | Step | Floor |
| --- | --- | --- | --- | --- | ---: | ---: | --- |
| `AUTO` | Hyderabad Auto Anna | Telglish (`te-IN`) | `tarun_te_narration` | Secunderabad to Hitech City auto ride | `₹480` | `₹5` | Hidden |
| `DENIM` | Sarojini Nagar Shopkeeper Aunty | Hinglish (`hi-IN`) | `roopa_hi_market` | Export surplus denim jacket | `₹1,400` | `₹10` | Hidden |
| `2BHK` | Bengaluru Landlord Uncle | Kanglish (`kn-IN`) | `chetan_kn_conversation` | 2BHK Indiranagar monthly rent | `₹42,000` | `₹250` | Hidden |
| `MANDI` | Guntur Chilli Mandi Dalal | Telugu/Hindi (`te-IN`) | `tarun_te_narration` *(intro pitch `-0.05`)* | 1 quintal Guntur Sannam chilli | `₹18,500` | `₹100` | Hidden |

---

## Key Engineering Highlights

- **Studio 48 kHz Voice & Live Waveforms:** Persistent Web Audio `AudioContext` unlock guarantees boss replies auto-play after async API calls, with real-time `AnalyserNode` speaking bars and a 12-bar live mic level meter (`0:00 / 0:30` auto-stop).
- **Emotion-Driven Prosody:** `sarvam-prism` drives real-time TTS delivery — offended (`>= 0.65`) → `pace 1.16×, pitch +0.12, temp 0.90`; persuaded (`>= 3.5`) → `pace 0.96×, pitch -0.04, temp 0.82`; neutral → `pace 1.00×, pitch 0.00, temp 0.85`.
- **Per-Session Conversational Memory:** `extract_mentioned_prices()` and `build_session_memory()` track price journeys (`₹480 → ₹385 → ₹325`), earlier buyer quotes, and repeated tactics so bosses tease you about prior bluffs. Switching boss tabs saves and restores each boss's full conversation with zero extra API calls.
- **Built-in TTS A/B Voice Lab (`Beta Testers` Track):** Compare **Sarvam's latest TTS model** vs **Bulbul v4 Flash** side-by-side on any boss line with real `ms` latency deltas, toggleable quality tags (`Natural prosody`, `Great code-mix`, `Number glitch`, `Pacing off`), and 1-click Markdown feedback export.
- **Thermal-Paper Bazaar Receipt:** Settle any round to reveal the hidden floor and margin extraction `%` on a crisp serrated receipt slip translatable live into 10 Indian languages + English.
- **Credit & Confidentiality Guardrails:** Bounded UTC `DAILY_LIVE_CALL_CAP` (default `200`), bounded in-memory `OrderedDict` session store (`max_sessions=200`, `< 250 MB` RAM), strict zero-leak scrubbing of `SARVAM_API_KEY` and custom `SARVAM_TTS_MODEL` across all responses, logs, and errors.

---

## 11-Language Deal Receipt (EN + 10 Indic)

Translate the canonical English settlement slip via `sarvam-translate:v1` (`mode="formal"`):

| Language | BCP-47 Code | Native Label | Notes |
| --- | --- | --- | --- |
| English | `en-IN` | English | Canonical source (0 API calls) |
| Hindi | `hi-IN` | हिन्दी | Formal translation |
| Telugu | `te-IN` | తెలుగు | Formal translation |
| Tamil | `ta-IN` | தமிழ் | Formal translation |
| Kannada | `kn-IN` | ಕನ್ನಡ | Formal translation |
| Malayalam | `ml-IN` | മലയാളം | Formal translation |
| Marathi | `mr-IN` | मराठी | Formal translation |
| Gujarati | `gu-IN` | ગુજરાતી | Formal translation |
| Bengali | `bn-IN` | বাংলা | Formal translation |
| Punjabi | `pa-IN` | ਪੰਜਾਬੀ | Formal translation |
| Odia | `od-IN` | ଓଡ଼ିଆ | Formal translation (`od-IN`) |

---

## Live Evaluation & Latency Benchmarks

### 5-Product Live Smoke Eval (`python evals/smoke_test.py`)

Verified live against all 5 Sarvam AI products on `2026-12-29` (`8 / 8` live calls passed, zero stray files written):

| Product | Model / Label | Status | Latency (ms) | Detail |
| --- | --- | --- | ---: | --- |
| TTS (Primary) | Sarvam's latest TTS model | PASS | 2385.1 | 229,364 WAV bytes |
| TTS (Compare) | Bulbul v4 Flash | PASS | 2052.1 | 243,476 WAV bytes |
| STT | `saaras:v4` | PASS | 598.1 | `"अरे भाई, Sarojini Market में ₹320 final price है, इससे कम नह"` |
| Decisions | `sarvam-prism` | PASS | 127.4 | `tactic=bulk_cash_offer, persuasion=3.91, offended=0.12` |
| Chat | `sarvam-105b-conversations` | PASS | 353.5 | `quotes_320=True — అరె బాస్, Banjara Hills ఇంకా Madhapur traffic లో ఆటో తి` |
| Translation (Subtitle) | `mayura:v1` | PASS | 1978.3 | `Hey boss, if I take an auto to Banjara Hills and Madhapur traffic, my` |
| Translation (`te-IN`) | `sarvam-translate:v1` | PASS | 1055.6 | `భావ్‌తోహబాటా ఒప్పందపు రసీదు బాస్: హైదరాబాద్ ఆటో అన్నా వస్తువ` |
| Translation (`hi-IN`) | `sarvam-translate:v1` | PASS | 920.5 | `भावटोहबाटा डील रसीद बॉस: हैदराबाद ऑटो अन्ना आइटम: सिकंदराबाद` |

### 4-Boss 48 kHz Dual-Engine TTS Matrix (`0` HTTP 400 Speaker Fallbacks)

| Boss | Engine | Speaker Match | Sample Rate | Duration (s) | Temp | Latency (ms) |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| `auto_anna` | Sarvam's latest TTS model | `tarun_te_narration` | `48000 Hz` | 8.56 | 0.85 | 4355.9 |
| `auto_anna` | Bulbul v4 Flash | `tarun_te_narration` | `48000 Hz` | 8.32 | 0.85 | 1888.5 |
| `sarojini_aunty` | Sarvam's latest TTS model | `roopa_hi_market` | `48000 Hz` | 7.52 | 0.85 | 2114.4 |
| `sarojini_aunty` | Bulbul v4 Flash | `roopa_hi_market` | `48000 Hz` | 7.84 | 0.85 | 2104.1 |
| `bengaluru_landlord` | Sarvam's latest TTS model | `chetan_kn_conversation` | `48000 Hz` | 8.88 | 0.85 | 2526.5 |
| `bengaluru_landlord` | Bulbul v4 Flash | `chetan_kn_conversation` | `48000 Hz` | 7.52 | 0.85 | 2516.8 |
| `guntur_dalal` | Sarvam's latest TTS model | `tarun_te_narration` | `48000 Hz` | 10.40 | 0.85 | 2513.3 |
| `guntur_dalal` | Bulbul v4 Flash | `tarun_te_narration` | `48000 Hz` | 9.68 | 0.85 | 2117.8 |

*(All 10 non-English receipt languages and WebM/Opus voice upload were also verified live end-to-end.)*

---

## Repository Structure

```text
BhavtohBata/
├── app.py                  # FastAPI server & 9 REST routes
├── engine.py               # Boss configs, deterministic ₹ math, patience & memory engine
├── sarvam_client.py        # Async 5-product Sarvam SDK adapter, retry, budget & scrubbing
├── static/
│   └── index.html          # Single-file Tailwind + Web Audio 2-column arena UI
├── evals/
│   └── smoke_test.py       # Live 5-product round-trip smoke benchmark
├── tests/
│   └── test_engine.py      # 16 offline pytest unit & contract tests
├── docs/
│   ├── ARCHITECTURE.md     # Pricing formulas, prosody, memory & security design
│   ├── API_REFERENCE.md    # Complete REST API schema & curl examples
│   └── DEPLOYMENT.md       # Render Free Docker & Blueprint deployment runbook
├── Dockerfile              # Lean single-stage python:3.11-slim image (< 250 MB RAM)
├── render.yaml             # Render Free Blueprint specification
├── requirements.txt        # Minimal Python dependencies
└── .env.example            # Safe environment variable template
```

---

## Local Quickstart

```bash
# 1. Create & activate virtual environment
python -m venv .venv
# Windows PowerShell:
.venv\Scripts\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Configure environment
cp .env.example .env
# Add your SARVAM_API_KEY inside .env

# 4. Run offline unit tests (16 tests)
pytest -v

# 5. (Optional) Run live 5-product smoke benchmark
python evals/smoke_test.py

# 6. Start the server
uvicorn app:app --reload --port 8000
```

Open **`http://127.0.0.1:8000`**. Without `SARVAM_API_KEY`, the UI boots cleanly with a configuration banner and `/api/health` reports `live_ready: false` (never fabricating responses or latencies).

---

## Environment Variables

| Variable | Required | Default | Description |
| --- | --- | --- | --- |
| `SARVAM_API_KEY` | Yes *(live play)* | — | Sarvam AI API subscription key |
| `SARVAM_TTS_MODEL` | No | `bulbul:v4-flash` | Optional override for Sarvam's latest TTS model |
| `SARVAM_TTS_SPEAKER` | No | Boss persona speaker | Optional speaker override when `SARVAM_TTS_MODEL` is set |
| `DAILY_LIVE_CALL_CAP` | No | `200` | Daily UTC cap protecting live Sarvam API credits |
| `PORT` | No | `8000` local / `10000` Docker | HTTP listen port |

---

## Render Free Deployment

1. In Render, select **New → Blueprint** and connect `mahesh-mettireddy/BhavtohBata` (Render automatically reads [`render.yaml`](render.yaml)).
2. Add your secret env vars (`SARVAM_API_KEY`, and optionally `SARVAM_TTS_MODEL` / `SARVAM_TTS_SPEAKER`).
3. Deploy and verify `GET /api/health` returns `{"status": "ok", "live_ready": true, ...}`.

Full step-by-step instructions and troubleshooting live in [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md).

---

## Documentation

- [**Architecture & Game Engine**](docs/ARCHITECTURE.md) — module boundaries, deterministic pricing/patience math, dynamic prosody, session memory, and confidentiality guardrails.
- [**REST API Reference**](docs/API_REFERENCE.md) — every route, request/response JSON schema, error code, and `curl` example.
- [**Deployment Runbook**](docs/DEPLOYMENT.md) — Render Free Blueprint, Docker build, environment setup, HTTPS mic notes, and troubleshooting.
