"""FastAPI server for BhavTohBata — 100% Sarvam AI Indian haggling arena."""

from __future__ import annotations

import asyncio
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

load_dotenv()

from engine import (  # noqa: E402
    ALLOWED_FEEDBACK_TAGS,
    BOSS_LIST,
    BOSSES,
    SessionStore,
    TurnRecord,
    accept_deal,
    apply_turn,
    build_feedback_markdown,
    build_receipt_text,
    build_session_memory,
    public_boss_dict,
    public_session_dict,
)
from sarvam_client import (  # noqa: E402
    DEFAULT_TTS_MODEL,
    LATEST_TTS_PUBLIC_LABEL,
    SUPPORTED_RECEIPT_LANGUAGES,
    V4_FLASH_PUBLIC_LABEL,
    AudioValidationError,
    DailyCapExceededError,
    SarvamAdapter,
    SarvamConfigError,
    compute_prosody,
    compute_tts_temperature,
    get_primary_tts_model,
    get_tts_public_label,
)

BASE_DIR = Path(__file__).resolve().parent
INDEX_HTML = BASE_DIR / "static" / "index.html"
MISSING_KEY_MESSAGE = (
    "Live Sarvam API key is not configured. Set SARVAM_API_KEY in .env and restart the server."
)

app = FastAPI(title="BhavTohBata", version="1.0.0")
store = SessionStore()
adapter = SarvamAdapter()


def _scrub_secret_model(message: str) -> str:
    """Ensure raw custom SARVAM_TTS_MODEL or SARVAM_API_KEY never leaks in API errors."""
    raw = os.getenv("SARVAM_TTS_MODEL", "").strip()
    if raw and raw != DEFAULT_TTS_MODEL:
        message = re.sub(re.escape(raw), LATEST_TTS_PUBLIC_LABEL, message, flags=re.IGNORECASE)
    env_key = os.getenv("SARVAM_API_KEY", "").strip()
    if env_key:
        message = message.replace(env_key, "[redacted]")
    return message


def _require_live_ready() -> None:
    if not adapter.is_live_ready():
        raise HTTPException(status_code=503, detail=MISSING_KEY_MESSAGE)


@app.exception_handler(DailyCapExceededError)
async def _handle_daily_cap(_request: Request, exc: DailyCapExceededError) -> JSONResponse:
    return JSONResponse(
        status_code=429,
        content={"detail": _scrub_secret_model(str(exc) or "Daily live Sarvam call cap reached.")},
    )


@app.exception_handler(SarvamConfigError)
async def _handle_sarvam_config(_request: Request, exc: SarvamConfigError) -> JSONResponse:
    return JSONResponse(
        status_code=503,
        content={"detail": _scrub_secret_model(str(exc) or MISSING_KEY_MESSAGE)},
    )


@app.exception_handler(AudioValidationError)
async def _handle_audio_validation(_request: Request, exc: AudioValidationError) -> JSONResponse:
    return JSONResponse(
        status_code=400,
        content={"detail": _scrub_secret_model(str(exc) or "Invalid audio upload.")},
    )


@app.exception_handler(KeyError)
async def _handle_key_error(_request: Request, exc: KeyError) -> JSONResponse:
    msg = str(exc.args[0]) if exc.args else "Resource not found."
    return JSONResponse(status_code=404, content={"detail": _scrub_secret_model(msg)})


class StartSessionRequest(BaseModel):
    boss_id: str = Field(..., min_length=1)
    synthesize_intro: bool = True


class AcceptDealRequest(BaseModel):
    session_id: str = Field(..., min_length=1)


class TtsAbRequest(BaseModel):
    session_id: str = Field(..., min_length=1)
    turn_id: str = Field(..., min_length=1)
    feedback_tag: str | None = None


class ReceiptTranslateRequest(BaseModel):
    session_id: str = Field(..., min_length=1)
    target_language_code: str = Field(..., min_length=1)


class ExportFeedbackRequest(BaseModel):
    session_id: str = Field(..., min_length=1)


@app.get("/")
async def serve_index() -> FileResponse:
    if not INDEX_HTML.exists():
        raise HTTPException(status_code=404, detail="Frontend static/index.html not found.")
    return FileResponse(
        INDEX_HTML,
        media_type="text/html; charset=utf-8",
        headers={"Cache-Control": "no-cache"},
    )


@app.get("/api/health")
async def health() -> dict[str, Any]:
    snap = adapter.budget_snapshot()
    primary_label = get_tts_public_label(get_primary_tts_model())
    return {
        "status": "ok",
        "live_ready": adapter.is_live_ready(),
        "models": {
            "stt": "saaras:v4",
            "prism": "sarvam-prism",
            "chat": "sarvam-105b-conversations",
            "tts_primary_label": primary_label,
            "tts_compare_label": V4_FLASH_PUBLIC_LABEL,
            "subtitle": "mayura:v1",
            "translate": "sarvam-translate:v1",
        },
        "daily_calls_used": snap["used"],
        "daily_call_cap": snap["cap"],
        "daily_calls_remaining": snap["remaining"],
    }


@app.get("/api/bosses")
async def list_bosses() -> dict[str, Any]:
    return {
        "bosses": [public_boss_dict(b) for b in BOSS_LIST],
        "receipt_languages": [
            {"code": code, "label": label}
            for code, label in SUPPORTED_RECEIPT_LANGUAGES.items()
        ],
    }


@app.post("/api/session/start")
async def start_session(req: StartSessionRequest) -> dict[str, Any]:
    if req.boss_id not in BOSSES:
        raise HTTPException(status_code=404, detail=f"Unknown boss_id: {req.boss_id}")

    if req.synthesize_intro:
        _require_live_ready()

    boss = BOSSES[req.boss_id]
    session = store.create(req.boss_id)
    turn_id = uuid.uuid4().hex

    audio_base64 = ""
    mime_type = "audio/wav"
    tts_label = ""
    tts_ms = 0.0
    intro_pitch = -0.05 if boss.id == "guntur_dalal" else 0.0
    intro_temp = 0.85
    sample_rate = 48000
    speaker_used = ""

    if req.synthesize_intro:
        try:
            tts_res = await adapter.synthesize_speech(
                text=boss.opening_line,
                language_code=boss.language_code,
                speaker=boss.speaker,
                pace=1.0,
                pitch=intro_pitch,
                temperature=intro_temp,
                engine="primary",
            )
        except Exception:
            store.delete(session.session_id)
            raise
        audio_base64 = str(tts_res.get("audio_base64", ""))
        mime_type = str(tts_res.get("mime_type", "audio/wav"))
        tts_label = str(tts_res.get("engine_label", ""))
        tts_ms = float(tts_res.get("latency_ms", 0.0))
        sample_rate = int(tts_res.get("sample_rate", 48000))
        intro_temp = float(tts_res.get("temperature", intro_temp))
        speaker_used = str(tts_res.get("speaker") or "")

    opening = TurnRecord(
        turn_id=turn_id,
        turn_number=0,
        input_mode="intro",
        user_text="",
        boss_reply=boss.opening_line,
        english_subtitle=boss.opening_subtitle,
        pace=1.0,
        pitch=intro_pitch,
        previous_price=boss.start_price,
        new_price=boss.start_price,
        price_delta=0,
        patience_delta=0,
        prism=None,
        telemetry={"tts_ms": tts_ms},
        tts_label=tts_label,
        temperature=intro_temp,
        sample_rate=sample_rate,
        speaker_used=speaker_used,
    )
    session.turns.append(opening)
    session.history.append({"role": "assistant", "content": boss.opening_line})

    snap = adapter.budget_snapshot()
    return {
        "session": public_session_dict(session),
        "opening_turn": {
            "turn_id": opening.turn_id,
            "turn_number": opening.turn_number,
            "input_mode": opening.input_mode,
            "user_text": opening.user_text,
            "boss_reply": opening.boss_reply,
            "english_subtitle": opening.english_subtitle,
            "audio_base64": audio_base64,
            "mime_type": mime_type,
            "tts_label": opening.tts_label,
            "pace": opening.pace,
            "pitch": opening.pitch,
            "temperature": opening.temperature,
            "sample_rate": opening.sample_rate,
            "speaker": opening.speaker_used,
            "previous_price": opening.previous_price,
            "new_price": opening.new_price,
            "price_delta": opening.price_delta,
            "patience_delta": opening.patience_delta,
            "prism": None,
            "telemetry": {"tts_ms": tts_ms},
            "feedback_tags": [],
            "detected_language": None,
        },
        "daily_calls_used": snap["used"],
        "daily_call_cap": snap["cap"],
    }


@app.post("/api/session/accept")
async def accept_session_deal(req: AcceptDealRequest) -> dict[str, Any]:
    session = store.get(req.session_id)
    try:
        accept_deal(session)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {
        "session": public_session_dict(session),
        "receipt_english": build_receipt_text(session),
    }


@app.post("/api/turn")
async def play_turn(request: Request) -> dict[str, Any]:
    content_type = (request.headers.get("content-type") or "").lower()
    is_multipart = "multipart/form-data" in content_type

    session_id = ""
    input_mode = "text"
    user_text = ""
    audio_bytes: bytes | None = None
    audio_filename = "haggle.webm"

    if is_multipart:
        form = await request.form()
        session_id = str(form.get("session_id") or "").strip()
        upload = form.get("audio")
        if upload is None or not hasattr(upload, "read"):
            raise HTTPException(status_code=400, detail="Missing 'audio' file upload.")
        audio_filename = str(getattr(upload, "filename", None) or "haggle.webm")
        audio_bytes = await upload.read()
        input_mode = "voice"
    else:
        try:
            body = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON request body.") from exc
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="JSON body must be an object.")
        session_id = str(body.get("session_id") or "").strip()
        user_text = str(body.get("text") or "").strip()
        if not user_text:
            raise HTTPException(status_code=400, detail="Message text cannot be empty.")
        if len(user_text) > 1000:
            raise HTTPException(status_code=400, detail="Message text must be 1000 characters or fewer.")
        input_mode = "text"

    if not session_id:
        raise HTTPException(status_code=400, detail="Missing 'session_id'.")

    session = store.get(session_id)
    if session.status != "active":
        raise HTTPException(
            status_code=409,
            detail=f"Round is already finished ({session.status}). Start a new round.",
        )

    _require_live_ready()

    boss = BOSSES[session.boss_id]
    t_total = time.perf_counter()

    stt_ms: float | None = None
    detected_language: str | None = None
    if input_mode == "voice":
        assert audio_bytes is not None
        stt_res = await adapter.transcribe_audio(
            audio_bytes=audio_bytes,
            filename=audio_filename,
            language_code=None,
        )
        stt_ms = float(stt_res.get("latency_ms", 0.0))
        raw_detected = stt_res.get("language_code")
        detected_language = str(raw_detected).strip() if raw_detected else None
        user_text = str(stt_res.get("transcript") or "").strip()
        if not user_text:
            raise HTTPException(
                status_code=400,
                detail="Could not transcribe any speech from the audio. Please try again.",
            )

    prism_state = {
        "boss_name": boss.name,
        "item": boss.item,
        "language": boss.language_label,
        "start_price": boss.start_price,
        "current_price": session.current_price,
        "patience": session.patience,
        "turn_number": session.turn_number + 1,
        "user_message": user_text,
        "recent_history": session.history[-12:],
    }
    prism_res = await adapter.evaluate_haggle(prism_state)
    tactic = str(prism_res.get("tactic", "fair_counter"))
    persuasion = float(prism_res.get("persuasion", 0.0))
    boss_offended = float(prism_res.get("boss_offended", 0.0))
    tactic_confidence = float(prism_res.get("tactic_confidence", 0.0))
    prism_ms = float(prism_res.get("latency_ms", 0.0))

    prism_public = {
        "tactic": tactic,
        "persuasion": round(persuasion, 2),
        "boss_offended": round(boss_offended, 3),
        "tactic_confidence": round(tactic_confidence, 3),
    }

    pre_turn_memory = build_session_memory(session)
    outcome = apply_turn(
        state=session,
        tactic=tactic,
        persuasion=persuasion,
        boss_offended=boss_offended,
    )

    chat_res = await adapter.generate_boss_reply(
        boss_prompt=boss.persona_prompt,
        history=list(session.history),
        user_text=user_text,
        new_price=outcome["new_price"],
        previous_price=outcome["previous_price"],
        patience=outcome["new_patience"],
        outcome=outcome["status"],
        prism=prism_public,
        session_memory=pre_turn_memory,
    )
    boss_reply = str(chat_res.get("reply") or "").strip()
    chat_ms = float(chat_res.get("latency_ms", 0.0))

    pace, pitch = compute_prosody(persuasion, boss_offended)
    temperature = compute_tts_temperature(persuasion, boss_offended)

    tts_res, subtitle_res = await asyncio.gather(
        adapter.synthesize_speech(
            text=boss_reply,
            language_code=boss.language_code,
            speaker=boss.speaker,
            pace=pace,
            pitch=pitch,
            temperature=temperature,
            engine="primary",
        ),
        adapter.translate_subtitle(text=boss_reply),
    )

    audio_base64 = str(tts_res.get("audio_base64", ""))
    mime_type = str(tts_res.get("mime_type", "audio/wav"))
    tts_label = str(tts_res.get("engine_label", get_tts_public_label(get_primary_tts_model())))
    tts_ms = float(tts_res.get("latency_ms", 0.0))
    sample_rate = int(tts_res.get("sample_rate", 48000))
    temperature_used = float(tts_res.get("temperature", temperature))
    speaker_used = str(tts_res.get("speaker") or "")
    english_subtitle = str(subtitle_res.get("translated_text") or "").strip()
    subtitle_ms = float(subtitle_res.get("latency_ms", 0.0))
    total_ms = round((time.perf_counter() - t_total) * 1000, 1)

    telemetry = {
        "stt_ms": stt_ms,
        "prism_ms": prism_ms,
        "chat_ms": chat_ms,
        "tts_ms": tts_ms,
        "subtitle_ms": subtitle_ms,
        "total_ms": total_ms,
    }

    turn = TurnRecord(
        turn_id=uuid.uuid4().hex,
        turn_number=session.turn_number,
        input_mode=input_mode,
        user_text=user_text,
        boss_reply=boss_reply,
        english_subtitle=english_subtitle,
        pace=pace,
        pitch=pitch,
        previous_price=outcome["previous_price"],
        new_price=outcome["new_price"],
        price_delta=outcome["price_delta"],
        patience_delta=outcome["patience_delta"],
        prism=prism_public,
        telemetry=telemetry,
        tts_label=tts_label,
        detected_language=detected_language,
        temperature=temperature_used,
        sample_rate=sample_rate,
        speaker_used=speaker_used,
    )
    session.turns.append(turn)
    session.history.append({"role": "user", "content": user_text})
    session.history.append({"role": "assistant", "content": boss_reply})

    snap = adapter.budget_snapshot()
    return {
        "session": public_session_dict(session),
        "turn": {
            "turn_id": turn.turn_id,
            "turn_number": turn.turn_number,
            "input_mode": turn.input_mode,
            "user_text": turn.user_text,
            "boss_reply": turn.boss_reply,
            "english_subtitle": turn.english_subtitle,
            "audio_base64": audio_base64,
            "mime_type": mime_type,
            "tts_label": turn.tts_label,
            "pace": turn.pace,
            "pitch": turn.pitch,
            "temperature": turn.temperature,
            "sample_rate": turn.sample_rate,
            "speaker": turn.speaker_used,
            "previous_price": turn.previous_price,
            "new_price": turn.new_price,
            "price_delta": turn.price_delta,
            "patience_delta": turn.patience_delta,
            "prism": prism_public,
            "telemetry": telemetry,
            "feedback_tags": [],
            "detected_language": turn.detected_language,
        },
        "receipt_english": build_receipt_text(session) if session.status != "active" else None,
        "daily_calls_used": snap["used"],
        "daily_call_cap": snap["cap"],
    }


@app.post("/api/tts-ab")
async def tts_ab(req: TtsAbRequest) -> dict[str, Any]:
    session = store.get(req.session_id)
    turn = store.get_turn(session, req.turn_id)

    if req.feedback_tag is not None:
        tag = req.feedback_tag.strip()
        if tag not in ALLOWED_FEEDBACK_TAGS:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid feedback_tag. Allowed: {', '.join(ALLOWED_FEEDBACK_TAGS)}.",
            )
        if tag in turn.feedback_tags:
            turn.feedback_tags.remove(tag)
            active = False
        else:
            turn.feedback_tags.append(tag)
            active = True
        return {
            "recorded": True,
            "active": active,
            "turn_id": turn.turn_id,
            "tags": list(turn.feedback_tags),
        }

    _require_live_ready()
    boss = BOSSES[session.boss_id]

    primary_res, compare_res = await asyncio.gather(
        adapter.synthesize_speech(
            text=turn.boss_reply,
            language_code=boss.language_code,
            speaker=boss.speaker,
            pace=turn.pace,
            pitch=turn.pitch,
            temperature=turn.temperature,
            engine="primary",
        ),
        adapter.synthesize_speech(
            text=turn.boss_reply,
            language_code=boss.language_code,
            speaker=boss.speaker,
            pace=turn.pace,
            pitch=turn.pitch,
            temperature=turn.temperature,
            engine="v4-flash",
        ),
    )

    primary_ms = float(primary_res.get("latency_ms", 0.0))
    compare_ms = float(compare_res.get("latency_ms", 0.0))
    turn.ab_primary_ms = primary_ms
    turn.ab_compare_ms = compare_ms

    snap = adapter.budget_snapshot()
    return {
        "turn_id": turn.turn_id,
        "primary": {
            "label": str(
                primary_res.get("engine_label", get_tts_public_label(get_primary_tts_model()))
            ),
            "audio_base64": str(primary_res.get("audio_base64", "")),
            "mime_type": str(primary_res.get("mime_type", "audio/wav")),
            "latency_ms": primary_ms,
            "sample_rate": int(primary_res.get("sample_rate", 48000)),
            "temperature": float(primary_res.get("temperature", turn.temperature)),
            "speaker": str(primary_res.get("speaker") or ""),
        },
        "compare": {
            "label": V4_FLASH_PUBLIC_LABEL,
            "audio_base64": str(compare_res.get("audio_base64", "")),
            "mime_type": str(compare_res.get("mime_type", "audio/wav")),
            "latency_ms": compare_ms,
            "sample_rate": int(compare_res.get("sample_rate", 48000)),
            "temperature": float(compare_res.get("temperature", turn.temperature)),
            "speaker": str(compare_res.get("speaker") or ""),
        },
        "latency_diff_ms": round(primary_ms - compare_ms, 1),
        "tags": list(turn.feedback_tags),
        "daily_calls_used": snap["used"],
        "daily_call_cap": snap["cap"],
    }


@app.post("/api/receipt-translate")
async def receipt_translate(req: ReceiptTranslateRequest) -> dict[str, Any]:
    if req.target_language_code not in SUPPORTED_RECEIPT_LANGUAGES:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported target_language_code: {req.target_language_code}",
        )

    session = store.get(req.session_id)
    if req.target_language_code != "en-IN":
        _require_live_ready()

    english_receipt = build_receipt_text(session)
    res = await adapter.translate_receipt(
        text=english_receipt,
        target_language_code=req.target_language_code,
    )
    snap = adapter.budget_snapshot()
    return {
        "target_language_code": req.target_language_code,
        "language_label": SUPPORTED_RECEIPT_LANGUAGES[req.target_language_code],
        "translated_receipt": str(res.get("translated_text", "")),
        "latency_ms": float(res.get("latency_ms", 0.0)),
        "model": str(res.get("model", "")),
        "daily_calls_used": snap["used"],
        "daily_call_cap": snap["cap"],
    }


@app.post("/api/export-feedback")
async def export_feedback(req: ExportFeedbackRequest) -> dict[str, Any]:
    session = store.get(req.session_id)
    primary_label = get_tts_public_label(get_primary_tts_model())
    markdown, ab_sample_count, tags_summary = build_feedback_markdown(
        state=session,
        primary_label=primary_label,
    )
    return {
        "markdown": markdown,
        "ab_sample_count": ab_sample_count,
        "tags_summary": tags_summary,
    }
