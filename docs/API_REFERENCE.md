# REST API Reference

Base URL:
- **Local:** `http://127.0.0.1:8000`
- **Render:** `https://<your-service>.onrender.com`

All endpoints are served by [`app.py`](../app.py). Live Sarvam AI calls consume units from the UTC `DAILY_LIVE_CALL_CAP` counter (default `200`). Raw `SARVAM_TTS_MODEL` IDs and `SARVAM_API_KEY` values are **never** returned in any payload or error message.

---

## Endpoints Summary

| Method | Path | Purpose | Live API Calls |
| --- | --- | --- | ---: |
| `GET` | `/` | Serves single-page UI (`static/index.html`) | `0` |
| `GET` | `/api/health` | Liveness, active public model labels & call budget | `0` |
| `GET` | `/api/bosses` | Lists 4 public bosses (floors hidden) & 11 receipt languages | `0` |
| `POST` | `/api/session/start` | Starts a session & optionally synthesizes opening greeting | `1` *(or `0`)* |
| `POST` | `/api/turn` | Executes one voice (`multipart`) or text (`JSON`) haggle turn | `4` *(text)* / `5` *(voice)* |
| `POST` | `/api/session/accept` | Locks current price, reveals hidden floor, builds EN receipt | `0` |
| `POST` | `/api/tts-ab` | Runs dual-engine TTS A/B replay **or** toggles a feedback tag | `2` *(replay)* / `0` *(tag)* |
| `POST` | `/api/receipt-translate` | Translates final Deal Receipt (`sarvam-translate:v1`, formal) | `1` *(`0` for `en-IN`)* |
| `POST` | `/api/export-feedback` | Generates structured Markdown TTS feedback report | `0` |

---

## `GET /api/health`

Returns server readiness, public-safe model labels, and daily call budget.

**Response `200 OK`:**
```json
{
  "status": "ok",
  "live_ready": true,
  "models": {
    "stt": "saaras:v4",
    "prism": "sarvam-prism",
    "chat": "sarvam-105b-conversations",
    "tts_primary_label": "Sarvam's latest TTS model",
    "tts_compare_label": "Bulbul v4 Flash",
    "subtitle": "mayura:v1",
    "translate": "sarvam-translate:v1"
  },
  "daily_calls_used": 7,
  "daily_call_cap": 200,
  "daily_calls_remaining": 193
}
```

---

## `GET /api/bosses`

Returns public boss metadata (`floor_price` and `persona_prompt` are strictly omitted) and all 11 supported receipt languages.

**Response `200 OK`:**
```json
{
  "bosses": [
    {
      "id": "auto_anna",
      "name": "Hyderabad Auto Anna",
      "language_code": "te-IN",
      "language_label": "Telglish",
      "speaker": "tarun_te_narration",
      "item": "Secunderabad to Hitech City auto ride",
      "start_price": 480,
      "price_step": 5,
      "avatar_tag": "AUTO",
      "opening_line": "...",
      "opening_subtitle": "...",
      "quick_haggles": ["..."],
      "quick_haggle_labels": ["Instant GPay", "Uber quote", "Metro bluff"]
    }
  ],
  "receipt_languages": [
    { "code": "en-IN", "label": "English" },
    { "code": "hi-IN", "label": "हिन्दी" }
  ]
}
```

---

## `POST /api/session/start`

Creates a new negotiation session and synthesizes the boss's opening line at `48,000 Hz` (`temperature=0.85`). Set `synthesize_intro: false` only for offline smoke checks.

**Request Body:**
```json
{
  "boss_id": "auto_anna",
  "synthesize_intro": true
}
```

**Response `200 OK`:**
```json
{
  "session": {
    "session_id": "<hex>",
    "boss_id": "auto_anna",
    "boss_name": "Hyderabad Auto Anna",
    "item": "Secunderabad to Hitech City auto ride",
    "language_code": "te-IN",
    "language_label": "Telglish",
    "start_price": 480,
    "current_price": 480,
    "saved_amount": 0,
    "saved_pct": 0.0,
    "patience": 100,
    "status": "active",
    "turn_number": 0,
    "memory_summary": {
      "price_journey": [480],
      "buyer_offers": [],
      "tactics_used": [],
      "repeated_tactics": []
    }
  },
  "opening_turn": {
    "turn_id": "<hex>",
    "turn_number": 0,
    "input_mode": "intro",
    "boss_reply": "...",
    "english_subtitle": "...",
    "audio_base64": "<base64-wav>",
    "mime_type": "audio/wav",
    "tts_label": "Sarvam's latest TTS model",
    "pace": 1.0,
    "pitch": 0.0,
    "sample_rate": 48000,
    "temperature": 0.85,
    "speaker": "tarun_te_narration",
    "telemetry": { "tts_ms": 2385.1 },
    "feedback_tags": [],
    "detected_language": null
  },
  "daily_calls_used": 1,
  "daily_call_cap": 200
}
```

---

## `POST /api/turn`

Accepts **either** `application/json` (text turn) **or** `multipart/form-data` (voice turn, `<= 6 MB`, WAV `<= 30s`).

### Text Turn (`application/json`)
```bash
curl -X POST http://127.0.0.1:8000/api/turn \
  -H "Content-Type: application/json" \
  -d '{"session_id":"<hex>","text":"Anna, GPay immediate ga chestanu, ₹280 fix cheyyi!"}'
```

### Voice Turn (`multipart/form-data`)
```bash
curl -X POST http://127.0.0.1:8000/api/turn \
  -F "session_id=<hex>" \
  -F "audio=@haggle.webm"
```

**Response `200 OK`:**
- `session`: updated snapshot (`floor_price` included **only** if `status == "kicked_out"`).
- `turn`: includes `user_text`, `detected_language`, `boss_reply`, `english_subtitle`, `audio_base64`, `mime_type`, `tts_label`, `pace`, `pitch`, `sample_rate`, `temperature`, `speaker`, `previous_price`, `new_price`, `price_delta`, `patience_delta`, `prism` (`tactic`, `persuasion`, `boss_offended`, `tactic_confidence`), and `telemetry` (`stt_ms`, `prism_ms`, `chat_ms`, `tts_ms`, `subtitle_ms`, `total_ms`).
- `receipt_english`: canonical English receipt if `status == "kicked_out"`, else `null`.

---

## `POST /api/session/accept`

Locks the deal at `current_price` (`status = "deal_locked"`), reveals `floor_price`, `max_possible_savings`, and `extraction_pct`, and returns `receipt_english`.

```json
{ "session_id": "<hex>" }
```

---

## `POST /api/tts-ab`

Two modes depending on whether `feedback_tag` is provided:

1. **Dual-Engine A/B Replay** (`feedback_tag` omitted / `null`):
   Synthesizes the turn's `boss_reply` concurrently on **Sarvam's latest TTS model** and **Bulbul v4 Flash** (`48,000 Hz` WAV), recording latencies on the turn.
   ```json
   { "session_id": "<hex>", "turn_id": "<hex>" }
   ```
   Returns `primary` & `compare` objects (`label`, `audio_base64`, `mime_type`, `latency_ms`, `sample_rate`, `temperature`, `speaker`), `latency_diff_ms`, and `tags`.

2. **Toggle Feedback Tag** (`feedback_tag` provided):
   Allowed tags: `"Natural prosody"`, `"Great code-mix"`, `"Number glitch"`, `"Pacing off"`.
   Calling with a tag already present **removes** it (toggle off).
   ```json
   { "session_id": "<hex>", "turn_id": "<hex>", "feedback_tag": "Natural prosody" }
   ```
   Returns `{ "recorded": true, "active": true|false, "turn_id": "...", "tags": [...] }`.

---

## `POST /api/receipt-translate`

Translates the canonical English Deal Receipt into any of the 11 supported BCP-47 codes via `sarvam-translate:v1` (`mode="formal"`). Passing `"en-IN"` returns immediately with `model: "passthrough"` and `0.0 ms` (0 API calls).

```json
{
  "session_id": "<hex>",
  "target_language_code": "hi-IN"
}
```

Supported codes: `en-IN`, `hi-IN`, `te-IN`, `ta-IN`, `kn-IN`, `ml-IN`, `mr-IN`, `gu-IN`, `bn-IN`, `pa-IN`, `od-IN`.

---

## `POST /api/export-feedback`

Builds a structured Markdown report summarizing session boss/language, primary vs comparison labels, real A/B latency table, prosody settings, toggled quality tags, and sample code-mix utterances.

```json
{ "session_id": "<hex>" }
```

Returns `{ "markdown": "...", "ab_sample_count": int, "tags_summary": { ... } }`.

---

## Error Status Codes

| Status | Meaning |
| --- | --- |
| `400` | Empty/oversized/corrupt/over-30s audio, empty/too-long text, invalid `target_language_code`, or invalid `feedback_tag` |
| `404` | Unknown `boss_id`, `session_id`, or `turn_id` |
| `409` | Attempting `/api/turn` or `/api/session/accept` on a finished round (`deal_locked` / `kicked_out`) |
| `429` | `DAILY_LIVE_CALL_CAP` reached for the current UTC date |
| `503` | `SARVAM_API_KEY` not configured on the server |
