# Architecture & Engineering Design

**BhavTohBata** is intentionally lean: a single Python FastAPI container serving one self-contained HTML frontend, zero database, zero Node build step, and **100% Sarvam AI** across five model families.

---

## 1. Module Responsibilities

| File | Responsibility | Key Exports / Contracts |
| --- | --- | --- |
| `sarvam_client.py` | Async wrapper around `AsyncSarvamAI` for all 5 Sarvam APIs, retry/backoff (`429`/`502`/`503`), daily UTC call cap, audio validation, prosody/temperature computation, and secret scrubbing. | `SarvamAdapter`, `DailyCallBudget`, `compute_prosody`, `compute_tts_temperature`, `validate_audio_bytes`, `STT_KEYTERMS`, `SUPPORTED_RECEIPT_LANGUAGES` |
| `engine.py` | Pure Python deterministic state machine: 4 boss definitions, integer `₹` concession math, hidden floor invariants, patience HP rules, conversational memory extraction, receipt/feedback formatters, and bounded in-memory sessions. | `BOSS_LIST`, `BOSSES`, `SessionStore`, `apply_turn`, `accept_deal`, `extract_mentioned_prices`, `build_session_memory`, `build_receipt_text`, `build_feedback_markdown` |
| `app.py` | Thin FastAPI transport layer exposing 9 routes, parsing both `multipart/form-data` voice uploads and JSON turns, running TTS + subtitle concurrently via `asyncio.gather`, and scrubbing errors. | `app`, `store`, `adapter` |
| `static/index.html` | Zero-build single-page UI (Tailwind CDN v3, `Plus Jakarta Sans` + `JetBrains Mono`), persistent Web Audio `AudioContext` unlock, real-time `AnalyserNode` waveforms, 2-column arena, per-boss tab snapshot persistence, and thermal-paper receipt modal. | Self-contained HTML/CSS/JS |

---

## 2. Deterministic Pricing & Patience Engine (`engine.py`)

LLMs never invent or modify prices. On every turn:

1. **`sarvam-prism`** evaluates the buyer's latest utterance + state in a single forward pass with three typed questions:
   - `tactic` (`choice`): `walk_away_bluff`, `competitor_quote`, `emotional_appeal`, `bulk_cash_offer`, `lowball_insult`, `fair_counter`
   - `persuasion` (`score`): **6 ordered levels** (indexed `0..5`) so Prism's expected score naturally spans `0.0–5.0`
   - `boss_offended` (`noul`): calibrated yes/no probability (`0.0–1.0`)

2. **`apply_turn()`** computes the exact integer `₹` movement from remaining headroom (`current_price - floor_price`):

   | Condition | Price Drop Formula |
   | --- | --- |
   | `boss_offended >= 0.75` or `tactic == "lowball_insult"` | `0` (boss refuses to budge) |
   | Otherwise | `base_frac = 0.08 + 0.30 × (persuasion / 5.0)`<br/>`raw_drop = headroom × base_frac × TACTIC_MULTIPLIERS[tactic]` |

   **Tactic Multipliers:**

   | Tactic | Multiplier |
   | --- | ---: |
   | `bulk_cash_offer` | `1.20×` |
   | `competitor_quote` | `1.15×` |
   | `walk_away_bluff` | `1.10×` |
   | `fair_counter` | `1.05×` |
   | `emotional_appeal` | `0.95×` |
   | `lowball_insult` | `0.00×` |

   `raw_drop` is snapped to the boss's `price_step` (`₹5`, `₹10`, `₹250`, or `₹100`) and strictly clamped so **`floor_price <= new_price <= previous_price`**.

3. **Patience HP (`0–100`):**

   | Condition | Patience Delta |
   | --- | ---: |
   | `boss_offended >= 0.65` | `-8 - round(24 × boss_offended)` (extra `-8` if `lowball_insult`) |
   | `tactic == "lowball_insult"` *(not already >= 0.65 offended)* | `-16` |
   | `persuasion >= 4.3` and `boss_offended < 0.45` | `+3` (charm bonus) |
   | `persuasion >= 3.5` and `boss_offended < 0.45` | `-3` |
   | Otherwise | `-8` |

   Patience is clamped to `[0, 100]`. Reaching `0` immediately transitions `status` to `"kicked_out"`. Clicking **Accept Deal** transitions `status` to `"deal_locked"`.

4. **Hidden Floor Invariant:**
   `public_boss_dict()` and active `public_session_dict()` **never** include `floor_price`, `max_possible_savings`, `extraction_pct`, or `persona_prompt`. Floor metrics are serialized **only** when `status in ("deal_locked", "kicked_out")`.

---

## 3. Emotion-Driven 48 kHz TTS & Safeguard #3 (`sarvam_client.py`)

Both **Sarvam's latest TTS model** (`SARVAM_TTS_MODEL`) and **`bulbul:v4-flash`** synthesize uncompressed **`48,000 Hz` mono WAV** with `enable_preprocessing=True` so Indian currency symbols (`₹18,500`) and mixed-script words normalize naturally.

| Prism State | `pace` | `pitch` | `temperature` | Delivery Feel |
| --- | ---: | ---: | ---: | --- |
| `boss_offended >= 0.65` | `1.16×` | `+0.12` | `0.90` | Brisk, sharper, agitated pushback |
| `persuasion >= 3.50` | `0.96×` | `-0.04` | `0.82` | Slower, warmer, grudgingly impressed |
| Neutral | `1.00×` | `0.00` | `0.85` | Expressive street conversation |

*(Note: `guntur_dalal` starts with intro `pitch=-0.05` for a deeper mandi-trader voice.)*

### Speaker Compatibility & Same-Language Fallback (Safeguard #3)

All four default boss speakers (`tarun_te_narration`, `roopa_hi_market`, `chetan_kn_conversation`) belong to the verified intersection of both TTS engines, yielding **zero HTTP 400 fallbacks**.

If an operator sets a custom `SARVAM_TTS_MODEL` or `SARVAM_TTS_SPEAKER` that triggers HTTP `400` speaker incompatibility:
1. If the API response lists `Available speakers`, `_pick_preferred_speaker()` selects a **same-language speaker** (`_<lang>_`, preferring `_conversational`, `_conversation`, `_market`, `_character`, `_expressive`, `_narration`) and retries once.
2. Otherwise it retries cleanly with `speaker` omitted (API default).
3. Only **1 budget unit** is charged per `synthesize_speech()` call, and any custom model ID or API key is scrubbed (`[redacted]` / `"Sarvam's latest TTS model"`) before surfacing errors.

---

## 4. Per-Session Conversational Memory & Spoken Realism

- **`extract_mentioned_prices(text)`** parses buyer offers (`₹280`, `250`, `34k`, `35,000`) while filtering out single digits and years (`2024–2027`).
- **`build_session_memory(state)`** compiles:
  - `price_journey` (e.g., `[480, 385, 325]`)
  - `total_conceded` (`start_price - current_price`)
  - `buyer_offers` (deduplicated chronological list)
  - `tactics_used` & `repeated_tactics` (any tactic used `>= 2` times)
  - `prior_exchanges` (last 5 turns)
- **`generate_boss_reply()`** sends up to 40 conversation messages plus this compact `SESSION MEMORY` block into `sarvam-105b-conversations` (`temperature=0.80`, `max_tokens=150`):
  - Bans corporate/AI filler (*"I understand"*, *"however"*, *"I appreciate"*).
  - Enforces 1–2 short spoken beats (~15–32 words) with TTS breathing punctuation (`,`, `…`, `?`, `!`, `।`).
  - Explicitly instructs the boss to tease or remind the buyer about an earlier offer, bluff, or repeated tactic.
  - Appends a minimal `₹{new_price:,} final.` anchor **only** if an active-round reply omitted the authoritative price.
- **UI Tab Persistence:** `static/index.html` saves each boss's full snapshot in `state.bossSessions[bossId]`, so switching tabs preserves conversation history, price, patience HP, A/B audio, and inspector telemetry with **0 redundant API calls**.

---

## 5. Audio Validation, Retry & Resource Bounds

- **Audio validation (`validate_audio_bytes`):** Rejects empty files, payloads `> 6 MB`, corrupted WAV headers, and WAV durations `> 30.0s` **before** consuming call budget.
- **Retry policy (`_retry_async`):** Up to 3 attempts with backoff (`0.4s`, `1.0s`) strictly on HTTP `429`, `502`, and `503`. Never retries `400`, `402`, `403`, or `422`.
- **Daily call budget (`DailyCallBudget`):** Async-lock guarded counter keyed to UTC date (`YYYY-MM-DD`), defaulting to `200` calls/day (`DAILY_LIVE_CALL_CAP`).
- **Memory footprint (`<= 512 MB` Render Free):** `SessionStore` uses a bounded `OrderedDict(max_sessions=200)`, evicting the oldest session automatically. Combined with `python:3.11-slim` and a single Uvicorn worker, RSS stays comfortably below `250 MB`.
- **Confidentiality:** Raw `SARVAM_TTS_MODEL` values are never logged, serialized, or included in `/api/health`, `/api/tts-ab`, `/api/export-feedback`, or error bodies. Case-insensitive scrubbing runs inside `sarvam_client.py`, `app.py`, and `evals/smoke_test.py`.
- **DOM Safety:** `static/index.html` constructs every dynamic node via `document.createElement` and `textContent` — zero `innerHTML`, `outerHTML`, or `document.write`.
