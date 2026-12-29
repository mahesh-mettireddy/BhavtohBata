# Deployment Runbook — Render Free (Docker)

BhavTohBata is engineered to run comfortably within **Render Free (`<= 512 MB` RAM)** as a single-container Docker Web Service (`python:3.11-slim`, `< 250 MB` RSS, zero database, zero Node build pipeline).

---

## Option A: Deploy via Render Blueprint (`render.yaml`) — Recommended

1. Sign in to [Render](https://dashboard.render.com/).
2. Click **New → Blueprint**.
3. Connect the GitHub repository: **`mahesh-mettireddy/BhavtohBata`**.
4. Render detects [`render.yaml`](../render.yaml) automatically:
   - Service name: `bhavtohbata`
   - Runtime: `docker` (uses root [`Dockerfile`](../Dockerfile))
   - Plan: `free`
   - Health check path: `/api/health`
   - Auto deploy: `false` (manual deploys so you control credit usage)
5. Fill in the `sync: false` environment variables prompted by Render:
   - `SARVAM_API_KEY` *(required)*
   - `SARVAM_TTS_MODEL` *(optional — leave blank to use `bulbul:v4-flash`, or set to Sarvam's latest TTS model ID)*
   - `SARVAM_TTS_SPEAKER` *(optional — leave blank to use verified boss persona speakers)*
6. Click **Apply** to build and start the container.

---

## Option B: Manual Docker Web Service

1. Click **New → Web Service** → connect `mahesh-mettireddy/BhavtohBata`.
2. Configure:
   - **Language / Runtime:** Docker
   - **Branch:** `main`
   - **Instance Type:** Free
   - **Health Check Path:** `/api/health`
3. Add environment variables:

   | Key | Value | Notes |
   | --- | --- | --- |
   | `PORT` | `10000` | Matches `Dockerfile` `EXPOSE 10000` |
   | `DAILY_LIVE_CALL_CAP` | `200` | Protects Sarvam credits per UTC day |
   | `SARVAM_API_KEY` | `<secret>` | Required for live play |
   | `SARVAM_TTS_MODEL` | *(optional)* | Leave empty for `bulbul:v4-flash` |
   | `SARVAM_TTS_SPEAKER` | *(optional)* | Override speaker only if needed |

4. Deploy and wait for health check `GET /api/health` to return `200 OK`.

---

## Post-Deploy Verification

```bash
curl https://<your-service>.onrender.com/api/health
```

Expected response:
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
  "daily_calls_used": 0,
  "daily_call_cap": 200,
  "daily_calls_remaining": 200
}
```

Then open `https://<your-service>.onrender.com` in your browser and verify:
- **HTTPS Microphone:** Render provides HTTPS automatically, enabling browser `MediaRecorder` + `AnalyserNode` mic recording out of the box.
- **Audio Auto-Play:** Click anywhere on the page (or `Tap to unmute`) to unlock Web Audio playback across all turns.
- **A/B Voice Lab:** Trigger **Run A/B** on any boss line and verify both players play crisp `48 kHz` audio.
- **Receipt Translation:** Click **Accept Deal** and test translating the receipt across multiple Indic languages.

---

## Local Docker Test (Optional)

```bash
docker build -t bhavtohbata .
docker run --rm -p 10000:10000 --env-file .env bhavtohbata
# Visit http://localhost:10000
```

---

## Operational Notes & Troubleshooting

| Symptom | Cause & Fix |
| --- | --- |
| First load takes ~20–40s | Normal Render Free spin-down after ~15 min idle. Subsequent requests respond immediately. |
| `live_ready: false` or HTTP `503` | `SARVAM_API_KEY` is missing or blank in Render Environment settings. Add it and redeploy. |
| HTTP `429` from `/api/turn` | Daily UTC cap (`DAILY_LIVE_CALL_CAP`) reached. Raise the env var or wait for UTC midnight rollover. |
| HTTP `403` upstream error | Invalid or expired `SARVAM_API_KEY`. Rotate the key in Render Environment settings. |
| Active rounds disappear on restart | Expected — sessions live in a bounded in-memory `OrderedDict` (`max_sessions=200`) to keep RAM well under `512 MB` with zero database. |
| Mic permission blocked | Ensure you access the `https://` URL (not plain `http://`) and allow microphone access in site settings. |
