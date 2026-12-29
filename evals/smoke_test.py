"""Live smoke evaluation against all 5 Sarvam AI products.

Run manually only after adding SARVAM_API_KEY to .env:
    python evals/smoke_test.py

Writes zero audio or log files to disk and never prints raw SARVAM_TTS_MODEL IDs.
"""

from __future__ import annotations

import asyncio
import base64
import os
import re
import sys
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine import BOSSES
from sarvam_client import (
    DEFAULT_TTS_MODEL,
    V4_FLASH_PUBLIC_LABEL,
    DailyCallBudget,
    SarvamAdapter,
    get_primary_tts_model,
    get_tts_public_label,
)


def _scrub(text: str) -> str:
    """Ensure raw SARVAM_TTS_MODEL, SARVAM_API_KEY, and table pipes never break/leak output."""
    secret_model = os.getenv("SARVAM_TTS_MODEL", "").strip()
    secret_key = os.getenv("SARVAM_API_KEY", "").strip()
    cleaned = text.replace("\n", " ").replace("|", "—").strip()
    if secret_model and secret_model != DEFAULT_TTS_MODEL:
        cleaned = re.sub(
            re.escape(secret_model),
            get_tts_public_label(secret_model),
            cleaned,
            flags=re.IGNORECASE,
        )
    if secret_key:
        cleaned = cleaned.replace(secret_key, "[redacted]")
    return cleaned[:120]


def _row(product: str, label: str, status: str, latency_ms: float | str, detail: str) -> str:
    lat = f"{latency_ms:.1f}" if isinstance(latency_ms, (int, float)) else str(latency_ms)
    return f"| {product} | {_scrub(label)} | {status} | {lat} | {_scrub(detail)} |"


async def run_smoke() -> int:
    load_dotenv()

    if not os.getenv("SARVAM_API_KEY", "").strip():
        print("SARVAM_API_KEY is not set.")
        print("1. Copy .env.example to .env")
        print("2. Add your real SARVAM_API_KEY (and optional SARVAM_TTS_MODEL / SARVAM_TTS_SPEAKER)")
        print("3. Re-run: python evals/smoke_test.py")
        return 1

    budget = DailyCallBudget(cap=20)
    adapter = SarvamAdapter(budget=budget)
    rows: list[str] = []
    failures = 0

    primary_label = get_tts_public_label(get_primary_tts_model())
    hindi_line = "अरे भाई, Sarojini market mein ₹320 final price hai, isse kam nahi hoga."
    auto_boss = BOSSES["auto_anna"]
    sarojini_boss = BOSSES["sarojini_aunty"]
    tts_wav_bytes: bytes = b""

    # 1a. TTS (Primary: Sarvam's latest TTS model or Bulbul v4 Flash default)
    try:
        tts_primary = await adapter.synthesize_speech(
            text=hindi_line,
            language_code="hi-IN",
            speaker=sarojini_boss.speaker,
            pace=1.0,
            pitch=0.0,
            engine="primary",
        )
        tts_wav_bytes = base64.b64decode(tts_primary["audio_base64"])
        rows.append(
            _row(
                "TTS (Primary)",
                tts_primary["engine_label"],
                "PASS",
                tts_primary["latency_ms"],
                f"{len(tts_wav_bytes):,} WAV bytes",
            )
        )
    except Exception as exc:
        failures += 1
        rows.append(_row("TTS (Primary)", primary_label, "FAIL", "-", str(exc)))

    # 1b. TTS (Compare: Bulbul v4 Flash)
    try:
        tts_compare = await adapter.synthesize_speech(
            text=hindi_line,
            language_code="hi-IN",
            speaker=sarojini_boss.speaker,
            pace=1.0,
            pitch=0.0,
            engine="v4-flash",
        )
        cmp_bytes = base64.b64decode(tts_compare["audio_base64"])
        if not tts_wav_bytes:
            tts_wav_bytes = cmp_bytes
        rows.append(
            _row(
                "TTS (Compare)",
                V4_FLASH_PUBLIC_LABEL,
                "PASS",
                tts_compare["latency_ms"],
                f"{len(cmp_bytes):,} WAV bytes",
            )
        )
    except Exception as exc:
        failures += 1
        rows.append(_row("TTS (Compare)", V4_FLASH_PUBLIC_LABEL, "FAIL", "-", str(exc)))

    # 2. STT (saaras:v4) round-trip on the in-memory WAV synthesized above
    if tts_wav_bytes:
        try:
            stt = await adapter.transcribe_audio(
                audio_bytes=tts_wav_bytes,
                filename="smoke_roundtrip.wav",
                language_code="hi-IN",
            )
            rows.append(
                _row(
                    "STT",
                    "saaras:v4",
                    "PASS",
                    stt["latency_ms"],
                    f'"{stt["transcript"][:60]}"',
                )
            )
        except Exception as exc:
            failures += 1
            rows.append(_row("STT", "saaras:v4", "FAIL", "-", str(exc)))
    else:
        failures += 1
        rows.append(_row("STT", "saaras:v4", "SKIP", "-", "No WAV bytes from TTS step"))

    # 3. Decisions (sarvam-prism)
    prism_result: dict[str, Any] = {
        "tactic": "competitor_quote",
        "persuasion": 3.5,
        "boss_offended": 0.2,
    }
    try:
        prism_state = {
            "boss": auto_boss.name,
            "item": auto_boss.item,
            "current_price_inr": 480,
            "patience_hp": 100,
            "player_utterance": (
                "Anna, Secunderabad station bayata meter ki ₹280 chupisthundi, "
                "cash ippude isthanu, ₹320 ki vellama?"
            ),
        }
        prism_result = await adapter.evaluate_haggle(prism_state)
        detail = (
            f"tactic={prism_result['tactic']}, "
            f"persuasion={prism_result['persuasion']:.2f}, "
            f"offended={prism_result['boss_offended']:.2f}"
        )
        rows.append(_row("Decisions", "sarvam-prism", "PASS", prism_result["latency_ms"], detail))
    except Exception as exc:
        failures += 1
        rows.append(_row("Decisions", "sarvam-prism", "FAIL", "-", str(exc)))

    # 4. Chat (sarvam-105b-conversations) quoting exact integer ₹320
    boss_reply = "సరే బాబు, ₹320 final, ఎక్కేయండి."
    try:
        chat = await adapter.generate_boss_reply(
            boss_prompt=auto_boss.persona_prompt,
            history=[],
            user_text="Anna cash ippude isthanu, meter prakaram ₹320 ki veldam.",
            new_price=320,
            previous_price=480,
            patience=92,
            outcome="active",
            prism=prism_result,
        )
        boss_reply = chat["reply"]
        has_320 = "320" in boss_reply
        status = "PASS" if has_320 else "WARN"
        rows.append(
            _row(
                "Chat",
                "sarvam-105b-conversations",
                status,
                chat["latency_ms"],
                f"quotes_320={has_320} — {boss_reply[:55]}",
            )
        )
    except Exception as exc:
        failures += 1
        rows.append(_row("Chat", "sarvam-105b-conversations", "FAIL", "-", str(exc)))

    # 5a. Subtitle Translation (mayura:v1)
    try:
        sub = await adapter.translate_subtitle(text=boss_reply, source_language_code="auto")
        rows.append(
            _row(
                "Translation (Subtitle)",
                "mayura:v1",
                "PASS",
                sub["latency_ms"],
                sub["translated_text"][:70],
            )
        )
    except Exception as exc:
        failures += 1
        rows.append(_row("Translation (Subtitle)", "mayura:v1", "FAIL", "-", str(exc)))

    # 5b. Receipt Translation (sarvam-translate:v1) into te-IN and hi-IN
    sample_receipt = (
        "BHAVTOHBATA DEAL RECEIPT\n"
        "Boss: Hyderabad Auto Anna\n"
        "Item: Secunderabad to Hitech City auto ride\n"
        "Outcome: DEAL LOCKED\n"
        "Starting Quote: ₹480 | Final Price: ₹320 | Total Saved: ₹160 (33.3%)"
    )
    for lang in ("te-IN", "hi-IN"):
        try:
            tr = await adapter.translate_receipt(text=sample_receipt, target_language_code=lang)
            rows.append(
                _row(
                    f"Translation ({lang})",
                    "sarvam-translate:v1",
                    "PASS",
                    tr["latency_ms"],
                    tr["translated_text"][:60],
                )
            )
        except Exception as exc:
            failures += 1
            rows.append(_row(f"Translation ({lang})", "sarvam-translate:v1", "FAIL", "-", str(exc)))

    print("\n## BhavTohBata Live Sarvam Smoke Eval\n")
    print("| Product | Model / Label | Status | Latency (ms) | Detail |")
    print("| --- | --- | --- | ---: | --- |")
    for line in rows:
        print(line)

    snap = adapter.budget_snapshot()
    print(f"\nLive calls used: {snap['used']} / {snap['cap']} (UTC {snap['utc_date']})")
    return 0 if failures == 0 else 2


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run_smoke()))
