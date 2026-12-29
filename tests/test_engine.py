"""Offline unit tests for BhavTohBata engine, Sarvam adapter, and FastAPI app."""

from __future__ import annotations

import asyncio
import base64
import io
import re
import sys
import wave
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app as app_module
from engine import (
    BOSS_LIST,
    BOSSES,
    TACTIC_MULTIPLIERS,
    SessionStore,
    accept_deal,
    apply_turn,
    build_receipt_text,
    public_boss_dict,
    public_session_dict,
)
from sarvam_client import (
    DEFAULT_TTS_MODEL,
    LATEST_TTS_PUBLIC_LABEL,
    SUPPORTED_RECEIPT_LANGUAGES,
    AudioValidationError,
    DailyCallBudget,
    DailyCapExceededError,
    SarvamAdapter,
    compute_prosody,
    get_primary_tts_model,
    get_tts_public_label,
    validate_audio_bytes,
)

SPEAKER_REGEX = re.compile(r"^[a-z]+_[a-z]{2}_[a-z]+$")


def _make_wav_bytes(duration_seconds: float, sample_rate: int = 8000) -> bytes:
    """Build a synthetic mono 16-bit PCM WAV strictly in memory."""
    num_frames = int(duration_seconds * sample_rate)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * num_frames)
    return buf.getvalue()


class _SpeakerIncompatibleError(Exception):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


class _FakeTTSClient:
    def __init__(self, fail_message: str) -> None:
        self.calls: list[dict[str, Any]] = []
        self._fail_message = fail_message

    async def convert(self, **kwargs: Any) -> Any:
        self.calls.append(dict(kwargs))
        if len(self.calls) == 1:
            raise _SpeakerIncompatibleError(self._fail_message, status_code=400)
        dummy_audio = base64.b64encode(_make_wav_bytes(0.5)).decode("ascii")
        return SimpleNamespace(audios=[dummy_audio])


class _FakeSarvamClient:
    def __init__(self, fail_message: str) -> None:
        self.text_to_speech = _FakeTTSClient(fail_message)


def test_boss_roster_and_speakers() -> None:
    expected = {
        "auto_anna": (480, 220, 5, "te-IN"),
        "sarojini_aunty": (1400, 450, 10, "hi-IN"),
        "bengaluru_landlord": (42000, 31000, 250, "kn-IN"),
        "guntur_dalal": (18500, 14200, 100, "te-IN"),
    }
    assert set(BOSSES.keys()) == set(expected.keys())
    assert len(BOSS_LIST) == 4

    for boss_id, (start_price, floor_price, price_step, lang) in expected.items():
        boss = BOSSES[boss_id]
        assert boss.start_price == start_price
        assert boss.floor_price == floor_price
        assert boss.price_step == price_step
        assert boss.language_code == lang
        assert SPEAKER_REGEX.match(boss.speaker), f"Invalid speaker format: {boss.speaker}"
        assert len(boss.quick_haggles) == 3


def test_floor_price_hidden_until_round_ends() -> None:
    store = SessionStore()
    for boss in BOSS_LIST:
        pub_boss = public_boss_dict(boss)
        assert "floor_price" not in pub_boss
        assert "persona_prompt" not in pub_boss

        session = store.create(boss.id)
        active = public_session_dict(session)
        assert active["status"] == "active"
        assert "floor_price" not in active
        assert "extraction_pct" not in active
        assert "max_possible_savings" not in active

    deal_session = store.create("auto_anna")
    apply_turn(deal_session, "bulk_cash_offer", 4.0, 0.1)
    accept_deal(deal_session)
    locked = public_session_dict(deal_session)
    assert locked["status"] == "deal_locked"
    assert locked["floor_price"] == BOSSES["auto_anna"].floor_price
    assert "extraction_pct" in locked

    kick_session = store.create("sarojini_aunty")
    for _ in range(10):
        if kick_session.status != "active":
            break
        apply_turn(kick_session, "lowball_insult", 0.0, 0.9)
    assert kick_session.status == "kicked_out"
    kicked = public_session_dict(kick_session)
    assert kicked["floor_price"] == BOSSES["sarojini_aunty"].floor_price
    assert "extraction_pct" in kicked


def test_deterministic_pricing_all_tactics_and_persuasion_levels() -> None:
    assert set(TACTIC_MULTIPLIERS.keys()) == {
        "bulk_cash_offer",
        "competitor_quote",
        "walk_away_bluff",
        "fair_counter",
        "emotional_appeal",
        "lowball_insult",
    }

    for tactic in TACTIC_MULTIPLIERS:
        for persuasion in (0.0, 2.5, 5.0):
            s1 = SessionStore().create("sarojini_aunty")
            s2 = SessionStore().create("sarojini_aunty")
            r1 = apply_turn(s1, tactic, persuasion, 0.1)
            r2 = apply_turn(s2, tactic, persuasion, 0.1)
            assert r1 == r2
            assert isinstance(r1["new_price"], int)
            assert isinstance(s1.current_price, int)
            assert BOSSES["sarojini_aunty"].floor_price <= r1["new_price"] <= BOSSES["sarojini_aunty"].start_price
            if tactic == "lowball_insult":
                assert r1["price_delta"] == 0
            else:
                assert r1["price_delta"] <= 0


def test_floor_price_invariant_30_max_persuasion_turns() -> None:
    for boss in BOSS_LIST:
        session = SessionStore().create(boss.id)
        prev = session.current_price
        for _ in range(30):
            if session.status != "active":
                break
            res = apply_turn(session, "bulk_cash_offer", 5.0, 0.0)
            assert isinstance(res["new_price"], int)
            assert res["new_price"] <= prev
            assert res["new_price"] >= boss.floor_price
            prev = res["new_price"]
        assert session.current_price >= boss.floor_price


def test_offended_and_lowball_refuse_discount_and_drain_patience() -> None:
    # Offended >= 0.75 refuses price drop even with best tactic and persuasion.
    s_offended = SessionStore().create("auto_anna")
    res_off = apply_turn(s_offended, "bulk_cash_offer", 5.0, 0.75)
    assert res_off["price_delta"] == 0
    assert res_off["patience_delta"] < 0

    # Lowball insult refuses drop and drains HP until kicked_out at 0.
    s_lowball = SessionStore().create("auto_anna")
    for _ in range(20):
        if s_lowball.status != "active":
            break
        res = apply_turn(s_lowball, "lowball_insult", 2.0, 0.3)
        assert res["price_delta"] == 0
        assert res["patience_delta"] < 0
        assert s_lowball.current_price == BOSSES["auto_anna"].start_price

    assert s_lowball.patience == 0
    assert s_lowball.status == "kicked_out"

    with pytest.raises(ValueError):
        apply_turn(s_lowball, "fair_counter", 4.0, 0.1)


def test_accept_deal_locks_session_and_builds_receipt() -> None:
    boss = BOSSES["bengaluru_landlord"]
    session = SessionStore().create(boss.id)
    apply_turn(session, "competitor_quote", 4.2, 0.1)
    saved = boss.start_price - session.current_price
    expected_extraction = round((saved / (boss.start_price - boss.floor_price)) * 100.0, 1)

    accept_deal(session)
    assert session.status == "deal_locked"

    pub = public_session_dict(session)
    assert pub["extraction_pct"] == pytest.approx(expected_extraction, abs=0.2)
    assert pub["floor_price"] == boss.floor_price

    with pytest.raises(ValueError):
        apply_turn(session, "fair_counter", 3.0, 0.1)
    with pytest.raises(ValueError):
        accept_deal(session)

    receipt = build_receipt_text(session)
    assert boss.name in receipt
    assert boss.item in receipt
    assert "DEAL LOCKED" in receipt.upper()
    assert "₹" in receipt
    assert f"{boss.start_price:,}" in receipt or str(boss.start_price) in receipt
    assert f"{session.current_price:,}" in receipt or str(session.current_price) in receipt


def test_compute_prosody_thresholds() -> None:
    assert compute_prosody(0.0, 0.65) == (1.16, 0.12)
    assert compute_prosody(3.5, 0.2) == (0.96, -0.04)
    assert compute_prosody(2.0, 0.3) == (1.0, 0.0)
    assert compute_prosody(4.5, 0.7) == (1.16, 0.12)


def test_daily_call_budget_cap_enforcement() -> None:
    budget = DailyCallBudget(cap=3)
    assert asyncio.run(budget.consume(1)) == 1
    assert asyncio.run(budget.consume(2)) == 3

    snap = budget.snapshot()
    assert snap["used"] == 3
    assert snap["cap"] == 3
    assert snap["remaining"] == 0
    assert isinstance(snap["utc_date"], str) and len(snap["utc_date"]) == 10

    with pytest.raises(DailyCapExceededError):
        asyncio.run(budget.consume(1))

    assert budget.snapshot()["used"] == 3


def test_validate_audio_bytes() -> None:
    with pytest.raises(AudioValidationError):
        validate_audio_bytes(b"", "clip.wav")

    with pytest.raises(AudioValidationError):
        validate_audio_bytes(b"x" * (6 * 1024 * 1024 + 1), "clip.webm")

    over_30s = _make_wav_bytes(31.0, sample_rate=8000)
    with pytest.raises(AudioValidationError):
        validate_audio_bytes(over_30s, "long.wav")

    with pytest.raises(AudioValidationError):
        validate_audio_bytes(b"RIFFnotavalidwavfile", "corrupt.wav")

    valid_2s = _make_wav_bytes(2.0, sample_rate=8000)
    validate_audio_bytes(valid_2s, "ok.wav")


def test_confidentiality_masks_custom_tts_model(monkeypatch: pytest.MonkeyPatch) -> None:
    secret_id = "internal-secret-test-id"
    monkeypatch.setenv("SARVAM_TTS_MODEL", secret_id)

    assert get_primary_tts_model() == secret_id
    assert get_tts_public_label(get_primary_tts_model()) == LATEST_TTS_PUBLIC_LABEL
    assert get_tts_public_label(DEFAULT_TTS_MODEL) != LATEST_TTS_PUBLIC_LABEL

    client = TestClient(app_module.app)
    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert secret_id not in resp.text
    assert LATEST_TTS_PUBLIC_LABEL in resp.text


def test_safeguard3_speaker_fallback_retries_without_speaker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret_id = "internal-secret-test-id"
    monkeypatch.setenv("SARVAM_TTS_MODEL", secret_id)
    monkeypatch.setenv("SARVAM_TTS_SPEAKER", "bad_speaker_override")

    fake_client = _FakeSarvamClient(
        fail_message=f"Speaker 'bad_speaker_override' is not compatible with model {secret_id}"
    )
    adapter = SarvamAdapter(budget=DailyCallBudget(cap=10), client=fake_client)

    result = asyncio.run(
        adapter.synthesize_speech(
            text="Namaste ji, ₹320 final hai.",
            language_code="hi-IN",
            speaker="roopa_hi_market",
            pace=1.0,
            pitch=0.0,
            engine="primary",
        )
    )

    assert len(fake_client.text_to_speech.calls) == 2
    assert "speaker" not in fake_client.text_to_speech.calls[1] or (
        fake_client.text_to_speech.calls[1].get("speaker") is None
    )
    assert result["engine_label"] == LATEST_TTS_PUBLIC_LABEL
    assert secret_id not in str(result)
    assert adapter.budget_snapshot()["used"] == 1


def test_fastapi_offline_endpoints() -> None:
    client = TestClient(app_module.app)

    home = client.get("/")
    assert home.status_code == 200
    assert "text/html" in home.headers.get("content-type", "")

    health = client.get("/api/health")
    assert health.status_code == 200
    hdata = health.json()
    assert hdata["status"] == "ok"
    assert isinstance(hdata["live_ready"], bool)
    assert "models" in hdata

    bosses_resp = client.get("/api/bosses")
    assert bosses_resp.status_code == 200
    bdata = bosses_resp.json()
    assert len(bdata["bosses"]) == 4
    for boss in bdata["bosses"]:
        assert "floor_price" not in boss
        assert "persona_prompt" not in boss

    assert len(bdata["receipt_languages"]) == 11
    assert len(SUPPORTED_RECEIPT_LANGUAGES) == 11


def test_secret_scrubbing_is_case_insensitive_and_redacts_api_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sarvam_client import _scrub_sensitive_values
    from evals.smoke_test import _scrub as smoke_scrub

    secret_model = "Internal-Secret-Model-X"
    secret_key = "dummy_api_key_test_1234567890"
    monkeypatch.setenv("SARVAM_TTS_MODEL", secret_model)
    monkeypatch.setenv("SARVAM_API_KEY", secret_key)

    raw = f"Error on {secret_model.lower()} with key {secret_key} | detail"
    scrubbed_client = _scrub_sensitive_values(raw, secret_model, secret_key)
    assert secret_model.lower() not in scrubbed_client.lower()
    assert secret_key not in scrubbed_client
    assert LATEST_TTS_PUBLIC_LABEL in scrubbed_client
    assert "[redacted]" in scrubbed_client

    scrubbed_app = app_module._scrub_secret_model(raw)
    assert secret_model.lower() not in scrubbed_app.lower()
    assert secret_key not in scrubbed_app

    scrubbed_smoke = smoke_scrub(raw)
    assert secret_model.lower() not in scrubbed_smoke.lower()
    assert secret_key not in scrubbed_smoke
    assert "|" not in scrubbed_smoke


def test_v4_flash_error_scrubs_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    secret_key = "dummy_api_key_v4_9999999999"
    monkeypatch.setenv("SARVAM_API_KEY", secret_key)
    fake_client = _FakeSarvamClient(fail_message=f"Rejected key {secret_key}")
    adapter = SarvamAdapter(api_key=secret_key, budget=DailyCallBudget(cap=5), client=fake_client)

    with pytest.raises(RuntimeError) as exc_info:
        asyncio.run(
            adapter.synthesize_speech(
                text="Namaste",
                language_code="hi-IN",
                speaker="roopa_hi_market",
                engine="v4-flash",
            )
        )
    assert secret_key not in str(exc_info.value)
    assert "[redacted]" in str(exc_info.value)


def test_session_memory_and_price_extraction() -> None:
    from engine import TurnRecord, build_session_memory, extract_mentioned_prices

    assert extract_mentioned_prices("2 pieces for ₹280, Uber says 250!") == [280, 250]
    assert extract_mentioned_prices("In 2026 my max is 34k or 35,000.") == [34000, 35000]

    session = SessionStore().create("auto_anna")
    session.turns.append(
        TurnRecord(
            turn_id="t1",
            turn_number=1,
            input_mode="text",
            user_text="Anna ₹280 GPay right now!",
            boss_reply="₹390!",
            english_subtitle="₹390!",
            pace=1.0,
            pitch=0.0,
            previous_price=480,
            new_price=390,
            price_delta=-90,
            patience_delta=-8,
            prism={"tactic": "walk_away_bluff", "persuasion": 3.2, "boss_offended": 0.2},
        )
    )
    session.current_price = 390
    session.turn_number = 1
    session.turns.append(
        TurnRecord(
            turn_id="t2",
            turn_number=2,
            input_mode="text",
            user_text="I'll take Metro at ₹250",
            boss_reply="₹350!",
            english_subtitle="₹350!",
            pace=1.0,
            pitch=0.0,
            previous_price=390,
            new_price=350,
            price_delta=-40,
            patience_delta=-8,
            prism={"tactic": "walk_away_bluff", "persuasion": 3.0, "boss_offended": 0.25},
        )
    )
    session.current_price = 350
    session.turn_number = 2

    mem = build_session_memory(session)
    assert mem["price_journey"] == [480, 390, 350]
    assert mem["buyer_offers"] == [280, 250]
    assert mem["repeated_tactics"] == ["walk_away_bluff"]
    assert "floor_price" not in mem

    pub = public_session_dict(session)
    assert pub["memory_summary"]["price_journey"] == [480, 390, 350]
    assert "floor_price" not in pub


def test_feedback_tag_toggles_on_and_off() -> None:
    client = TestClient(app_module.app)
    start = client.post("/api/session/start", json={"boss_id": "auto_anna", "synthesize_intro": False})
    assert start.status_code == 200
    sid = start.json()["session"]["session_id"]
    tid = start.json()["opening_turn"]["turn_id"]

    add_res = client.post("/api/tts-ab", json={"session_id": sid, "turn_id": tid, "feedback_tag": "Natural prosody"})
    assert add_res.status_code == 200
    assert add_res.json()["active"] is True
    assert "Natural prosody" in add_res.json()["tags"]

    rm_res = client.post("/api/tts-ab", json={"session_id": sid, "turn_id": tid, "feedback_tag": "Natural prosody"})
    assert rm_res.status_code == 200
    assert rm_res.json()["active"] is False
    assert "Natural prosody" not in rm_res.json()["tags"]
