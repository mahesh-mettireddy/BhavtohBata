"""100% Sarvam AI 5-product async adapter for BhavTohBata.

Integrates:
- Speech-to-Text: saaras:v4 (codemix + domain keyterms)
- Decisions: sarvam-prism (tactic choice, 6-level persuasion score, boss_offended noul)
- Chat: sarvam-105b-conversations (culturally authentic code-mixed comeback)
- Text-to-Speech: configurable primary model (defaults to bulbul:v4-flash) and compare engine
- Translation: mayura:v1 (modern-colloquial English subtitle) and sarvam-translate:v1 (formal receipt)

Confidentiality guarantee:
- No API keys, internal preview model IDs, or preview URLs are hardcoded anywhere here.
- Any non-default SARVAM_TTS_MODEL value is labeled strictly as "Sarvam's latest TTS model"
  and scrubbed from all return payloads, logs, and error messages.
"""

from __future__ import annotations

import asyncio
import io
import os
import re
import time
import wave
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Optional

DEFAULT_TTS_MODEL = "bulbul:v4-flash"
LATEST_TTS_PUBLIC_LABEL = "Sarvam's latest TTS model"
V4_FLASH_PUBLIC_LABEL = "Bulbul v4 Flash"

STT_KEYTERMS: list[str] = [
    "rupees",
    "bhaiya",
    "anna",
    "meter",
    "deposit",
    "quintal",
    "final",
    "Indiranagar",
    "Hitech City",
    "Sarojini",
    "Guntur",
    "Secunderabad",
]

SUPPORTED_RECEIPT_LANGUAGES: dict[str, str] = {
    "en-IN": "English",
    "hi-IN": "हिन्दी",
    "te-IN": "తెలుగు",
    "ta-IN": "தமிழ்",
    "kn-IN": "ಕನ್ನಡ",
    "ml-IN": "മലയാളം",
    "mr-IN": "मराठी",
    "gu-IN": "ગુજરાતી",
    "bn-IN": "বাংলা",
    "pa-IN": "ਪੰਜਾਬੀ",
    "od-IN": "ଓଡ଼ିଆ",
}

MAX_AUDIO_BYTES = 6 * 1024 * 1024
MAX_WAV_DURATION_SECONDS = 30.0
RETRYABLE_STATUS_CODES = {429, 502, 503}
RETRY_BACKOFF_SECONDS = (0.4, 1.0)

VALID_TACTICS: tuple[str, ...] = (
    "walk_away_bluff",
    "competitor_quote",
    "emotional_appeal",
    "bulk_cash_offer",
    "lowball_insult",
    "fair_counter",
)

_SPEAKER_ERROR_RE = re.compile(
    r"(speaker|voice)\b.*(invalid|unknown|unsupported|unrecognized|not\s+found|not\s+supported|not\s+compatible|not\s+valid|not\s+available|not\s+allowed|incompatible|mismatch|allowed|available|valid|must\s+be|choose)"
    r"|(invalid|unknown|unsupported|unrecognized|incompatible|not\s+compatible)\s+(speaker|voice)",
    re.IGNORECASE,
)
_AVAILABLE_SPEAKERS_RE = re.compile(
    r"(?:available|valid|allowed|supported)\s+speakers?[^:\n]*:\s*([^\n.;]+)",
    re.IGNORECASE,
)
_SPEAKER_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9_-]{1,63}")
_CODE_FENCE_RE = re.compile(r"^```[A-Za-z0-9_-]*\s*|\s*```$")


class SarvamConfigError(RuntimeError):
    """Raised when required Sarvam AI configuration (such as SARVAM_API_KEY) is missing."""


class DailyCapExceededError(RuntimeError):
    """Raised when the configured daily live Sarvam API call budget would be exceeded."""


class AudioValidationError(ValueError):
    """Raised when uploaded audio fails size, emptiness, format, or duration checks."""


def get_primary_tts_model() -> str:
    """Return the configured primary TTS model ID from env, defaulting to bulbul:v4-flash."""
    return os.getenv("SARVAM_TTS_MODEL", "").strip() or DEFAULT_TTS_MODEL


def get_tts_public_label(model_id: str) -> str:
    """Return the public-safe label for a TTS model ID without exposing custom model IDs."""
    return V4_FLASH_PUBLIC_LABEL if model_id == DEFAULT_TTS_MODEL else LATEST_TTS_PUBLIC_LABEL


def compute_prosody(persuasion: float, boss_offended: float) -> tuple[float, float]:
    """Compute TTS (pace, pitch) from Prism persuasion and offense scores."""
    if boss_offended >= 0.65:
        return (1.16, 0.12)
    if persuasion >= 3.5:
        return (0.96, -0.04)
    return (1.0, 0.0)


def compute_tts_temperature(persuasion: float, boss_offended: float) -> float:
    """Compute TTS expressiveness temperature from Prism persuasion and offense scores."""
    if boss_offended >= 0.65:
        return 0.90
    if persuasion >= 3.5:
        return 0.82
    return 0.85


def validate_audio_bytes(audio_bytes: bytes, filename: str) -> None:
    """Validate uploaded audio bytes before consuming live API budget."""
    if not audio_bytes:
        raise AudioValidationError("Audio file is empty.")
    if len(audio_bytes) > MAX_AUDIO_BYTES:
        raise AudioValidationError(
            f"Audio file exceeds the {MAX_AUDIO_BYTES // (1024 * 1024)} MB limit."
        )

    lower_name = (filename or "").strip().lower()
    is_wav = lower_name.endswith(".wav") or audio_bytes.startswith(b"RIFF")
    if is_wav:
        try:
            with wave.open(io.BytesIO(audio_bytes), "rb") as wav_file:
                frame_rate = wav_file.getframerate()
                num_frames = wav_file.getnframes()
        except (wave.Error, EOFError, OSError) as exc:
            raise AudioValidationError("Invalid or corrupted WAV audio file.") from exc

        if frame_rate <= 0:
            raise AudioValidationError("Invalid WAV audio sample rate.")

        duration_s = num_frames / float(frame_rate)
        if duration_s > MAX_WAV_DURATION_SECONDS:
            raise AudioValidationError(
                f"WAV audio duration ({duration_s:.1f}s) exceeds the {int(MAX_WAV_DURATION_SECONDS)}s limit."
            )


class DailyCallBudget:
    """Thread/async-safe UTC daily counter protecting live Sarvam API credits."""

    def __init__(self, cap: int | None = None) -> None:
        if cap is None:
            raw_cap = os.getenv("DAILY_LIVE_CALL_CAP", "200").strip()
            try:
                parsed_cap = int(raw_cap)
            except ValueError:
                parsed_cap = 200
            cap = parsed_cap
        self.cap: int = max(1, int(cap))
        self._utc_date: str = self._today_utc()
        self._used: int = 0
        self._lock: Optional[asyncio.Lock] = None
        self._lock_loop: Optional[asyncio.AbstractEventLoop] = None

    @staticmethod
    def _today_utc() -> str:
        return datetime.now(timezone.utc).date().isoformat()

    def _rollover_if_needed(self) -> None:
        today = self._today_utc()
        if today != self._utc_date:
            self._utc_date = today
            self._used = 0

    def _get_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._lock is None or self._lock_loop is not loop:
            self._lock = asyncio.Lock()
            self._lock_loop = loop
        return self._lock

    async def consume(self, count: int = 1) -> int:
        """Reserve `count` live API calls, raising DailyCapExceededError before incrementing."""
        if count < 0:
            raise ValueError("Budget consume count must be non-negative.")
        async with self._get_lock():
            self._rollover_if_needed()
            if self._used + count > self.cap:
                raise DailyCapExceededError(
                    f"Daily live call cap ({self.cap}) reached for UTC date {self._utc_date}."
                )
            self._used += count
            return self._used

    def snapshot(self) -> dict[str, Any]:
        """Return a point-in-time snapshot of daily call usage."""
        self._rollover_if_needed()
        return {
            "used": self._used,
            "cap": self.cap,
            "remaining": max(0, self.cap - self._used),
            "utc_date": self._utc_date,
        }


def _get_attr_or_key(obj: Any, key: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _to_plain_dict(obj: Any) -> dict[str, Any]:
    if obj is None:
        return {}
    if isinstance(obj, dict):
        return dict(obj)
    if hasattr(obj, "model_dump"):
        dumped = obj.model_dump()
        if isinstance(dumped, dict):
            return dumped
    if hasattr(obj, "dict"):
        dumped = obj.dict()
        if isinstance(dumped, dict):
            return dumped
    if hasattr(obj, "__dict__"):
        return dict(vars(obj))
    return {}


def _extract_status_code(exc: BaseException) -> Optional[int]:
    for candidate in (
        getattr(exc, "status_code", None),
        getattr(getattr(exc, "response", None), "status_code", None),
    ):
        if isinstance(candidate, int):
            return candidate
        if isinstance(candidate, str) and candidate.isdigit():
            return int(candidate)
    return None


def _extract_error_text(exc: BaseException) -> str:
    parts = [str(exc)]
    body = getattr(exc, "body", None)
    if body is not None:
        parts.append(str(body))
    response = getattr(exc, "response", None)
    if response is not None:
        resp_text = getattr(response, "text", None)
        if resp_text:
            parts.append(str(resp_text))
    return " | ".join(p for p in parts if p)


def _scrub_sensitive_values(message: str, model_id: str, api_key: str = "") -> str:
    """Ensure custom TTS model IDs and API keys never appear in error strings."""
    cleaned = message
    if model_id and model_id != DEFAULT_TTS_MODEL:
        cleaned = re.sub(
            re.escape(model_id), LATEST_TTS_PUBLIC_LABEL, cleaned, flags=re.IGNORECASE
        )
    env_model = os.getenv("SARVAM_TTS_MODEL", "").strip()
    if env_model and env_model != DEFAULT_TTS_MODEL:
        cleaned = re.sub(
            re.escape(env_model), LATEST_TTS_PUBLIC_LABEL, cleaned, flags=re.IGNORECASE
        )
    if api_key:
        cleaned = cleaned.replace(api_key, "[redacted]")
    env_key = os.getenv("SARVAM_API_KEY", "").strip()
    if env_key:
        cleaned = cleaned.replace(env_key, "[redacted]")
    return cleaned


_PREFERRED_SPEAKER_STYLES: tuple[str, ...] = (
    "_conversational",
    "_conversation",
    "_market",
    "_character",
    "_expressive",
    "_narration",
)


def _parse_all_valid_speakers(error_text: str) -> list[str]:
    match = _AVAILABLE_SPEAKERS_RE.search(error_text)
    if not match:
        return []
    raw_list = match.group(1).strip().strip("[](){}")
    tokens: list[str] = []
    seen: set[str] = set()
    for segment in raw_list.split(","):
        token_text = segment.strip().strip("\"'`")
        token_match = _SPEAKER_TOKEN_RE.search(token_text)
        if token_match:
            token = token_match.group(0)
            lower = token.lower()
            if lower not in {"and", "or", "none", "null", "default"} and token not in seen:
                tokens.append(token)
                seen.add(token)
    return tokens


def _pick_preferred_speaker(
    error_text: str,
    language_code: str,
    exclude: Optional[set[str]] = None,
) -> Optional[str]:
    excluded = exclude or set()
    candidates = [s for s in _parse_all_valid_speakers(error_text) if s not in excluded]
    if not candidates:
        return None

    lang_prefix = (language_code or "").split("-")[0].strip().lower()
    if lang_prefix:
        lang_tag = f"_{lang_prefix}_"
        same_lang = [s for s in candidates if lang_tag in s.lower()]
        pool = same_lang or candidates
    else:
        pool = candidates

    def _style_rank(name: str) -> int:
        lower = name.lower()
        for idx, style in enumerate(_PREFERRED_SPEAKER_STYLES):
            if style in lower:
                return idx
        return len(_PREFERRED_SPEAKER_STYLES)

    return min(pool, key=_style_rank)


def _parse_first_valid_speaker(error_text: str) -> Optional[str]:
    tokens = _parse_all_valid_speakers(error_text)
    return tokens[0] if tokens else None


def _is_speaker_error(error_text: str) -> bool:
    return bool(_SPEAKER_ERROR_RE.search(error_text) or _AVAILABLE_SPEAKERS_RE.search(error_text))


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, float(value)))


def _elapsed_ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000.0, 1)


def _clean_reply_text(text: str) -> str:
    cleaned = (text or "").strip()
    cleaned = _CODE_FENCE_RE.sub("", cleaned).strip()
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ('"', "'"):
        cleaned = cleaned[1:-1].strip()
    return cleaned


class SarvamAdapter:
    """Async wrapper covering all 5 Sarvam AI products with lazy SDK init and budget guards."""

    def __init__(
        self,
        api_key: str | None = None,
        budget: DailyCallBudget | None = None,
        client: Any = None,
    ) -> None:
        self._api_key = api_key
        self.budget = budget or DailyCallBudget()
        self._client = client

    def _resolve_api_key(self) -> str:
        if self._api_key is not None and self._api_key.strip():
            return self._api_key.strip()
        return os.getenv("SARVAM_API_KEY", "").strip()

    def is_live_ready(self) -> bool:
        """Return True when an injected client or non-empty SARVAM_API_KEY is available."""
        return self._client is not None or bool(self._resolve_api_key())

    def budget_snapshot(self) -> dict[str, Any]:
        """Return current daily API call budget snapshot."""
        return self.budget.snapshot()

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        key = self._resolve_api_key()
        if not key:
            raise SarvamConfigError(
                "SARVAM_API_KEY is not configured. Add SARVAM_API_KEY to .env and restart."
            )
        from sarvamai import AsyncSarvamAI

        self._client = AsyncSarvamAI(api_subscription_key=key)
        return self._client

    async def _retry_async(self, coro_factory: Callable[[], Awaitable[Any]]) -> Any:
        """Execute an async SDK call with bounded retries on 429/502/503 only."""
        max_attempts = len(RETRY_BACKOFF_SECONDS) + 1
        last_exc: Optional[BaseException] = None
        for attempt in range(max_attempts):
            try:
                return await coro_factory()
            except Exception as exc:
                last_exc = exc
                status = _extract_status_code(exc)
                if status in RETRYABLE_STATUS_CODES and attempt < len(RETRY_BACKOFF_SECONDS):
                    await asyncio.sleep(RETRY_BACKOFF_SECONDS[attempt])
                    continue
                raise
        assert last_exc is not None
        raise last_exc

    async def transcribe_audio(
        self,
        audio_bytes: bytes,
        filename: str,
        language_code: Optional[str] = None,
    ) -> dict[str, Any]:
        """Transcribe user voice haggle via saaras:v4 (codemix + domain keyterms)."""
        validate_audio_bytes(audio_bytes, filename)
        client = self._get_client()
        await self.budget.consume(1)

        safe_filename = os.path.basename(filename or "haggle.webm") or "haggle.webm"
        kwargs: dict[str, Any] = {
            "model": "saaras:v4",
            "mode": "codemix",
            "keyterms": list(STT_KEYTERMS),
        }
        if language_code:
            kwargs["language_code"] = language_code

        t0 = time.perf_counter()

        async def _call() -> Any:
            return await client.speech_to_text.transcribe(
                file=(safe_filename, io.BytesIO(audio_bytes)),
                **kwargs,
            )

        response = await self._retry_async(_call)
        latency_ms = _elapsed_ms(t0)

        transcript = str(_get_attr_or_key(response, "transcript", "") or "").strip()
        detected_lang = _get_attr_or_key(response, "language_code", language_code)
        return {
            "transcript": transcript,
            "language_code": str(detected_lang) if detected_lang else None,
            "latency_ms": latency_ms,
            "model": "saaras:v4",
        }

    async def evaluate_haggle(self, state: dict[str, Any]) -> dict[str, Any]:
        """Score a haggle turn in a single forward pass using sarvam-prism."""
        client = self._get_client()
        await self.budget.consume(1)

        questions: dict[str, dict[str, Any]] = {
            "tactic": {
                "type": "choice",
                "instructions": (
                    "Classify the buyer's primary haggling tactic in this latest message "
                    "against the Indian street/market seller."
                ),
                "criteria": {
                    "walk_away_bluff": "Buyer threatens to leave, cancel, or take another seller/ride immediately unless the price drops.",
                    "competitor_quote": "Buyer cites a lower concrete rate from a rival app, neighboring shop, nearby listing, or mandi rate.",
                    "emotional_appeal": "Buyer uses warmth, respect, personal hardship, student/local plea, or relationship framing to ask for a discount.",
                    "bulk_cash_offer": "Buyer offers instant cash, zero delay, long-term commitment, multi-unit purchase, or immediate payment to close.",
                    "lowball_insult": "Buyer makes an absurdly low, disrespectful, mocking, or bad-faith offer meant to undercut or provoke the seller.",
                    "fair_counter": "Buyer proposes a reasonable, polite counter-offer with modest step-down and normal negotiation tone.",
                },
            },
            "persuasion": {
                "type": "score",
                "instructions": (
                    "Rate how persuasive, credible, and effective the buyer's latest haggling turn is "
                    "at getting this seller to lower the price."
                ),
                "criteria": [
                    "Counterproductive or insulting; actively pushes the seller away with zero leverage.",
                    "Very weak; bare complaint or unrealistic lowball with no reasoning or incentive.",
                    "Weak; polite request for a discount but vague, repetitive, or easy to refuse.",
                    "Moderate; plausible counter-offer with some context, market awareness, or warmth.",
                    "Strong; crisp leverage such as credible rival quote, walk-away timing, or fast cash commitment.",
                    "Masterful; culturally resonant, realistic, high-leverage pitch that compels an immediate price drop.",
                ],
            },
            "boss_offended": {
                "type": "noul",
                "instructions": (
                    "Estimate whether the seller is offended, irritated, or disrespected by the buyer's latest message."
                ),
                "criteria": {
                    "true": "Rude, dismissive, mocking, aggressive, or absurdly lowball offer that would anger an Indian seller.",
                    "false": "Respectful, friendly, witty, or firm business-like negotiation that keeps goodwill intact.",
                },
            },
        }

        t0 = time.perf_counter()

        async def _call() -> Any:
            return await client.decisions.create(
                model="sarvam-prism",
                state=state,
                questions=questions,
            )

        response = await self._retry_async(_call)
        latency_ms = _elapsed_ms(t0)

        tactic, tactic_confidence, tactic_probs = self._parse_choice_answer(response, "tactic")
        persuasion = self._parse_score_answer(response, "persuasion")
        boss_offended = self._parse_noul_answer(response, "boss_offended")

        return {
            "tactic": tactic,
            "tactic_confidence": round(_clamp(tactic_confidence, 0.0, 1.0), 4),
            "tactic_probabilities": tactic_probs,
            "persuasion": round(_clamp(persuasion, 0.0, 5.0), 2),
            "boss_offended": round(_clamp(boss_offended, 0.0, 1.0), 4),
            "latency_ms": latency_ms,
            "model": "sarvam-prism",
        }

    @staticmethod
    def _extract_answer_obj(response: Any, question_id: str) -> Any:
        for container_name in ("answers", "results", "decisions", "outputs"):
            container = _get_attr_or_key(response, container_name)
            if container is None:
                continue
            if isinstance(container, dict):
                if question_id in container:
                    return container[question_id]
            elif isinstance(container, (list, tuple)):
                for item in container:
                    item_id = _get_attr_or_key(item, "id") or _get_attr_or_key(item, "question_id")
                    if item_id == question_id:
                        return item
        if isinstance(response, dict) and question_id in response:
            return response[question_id]
        return getattr(response, question_id, None)

    def _parse_choice_answer(
        self, response: Any, question_id: str
    ) -> tuple[str, float, dict[str, float]]:
        ans = self._extract_answer_obj(response, question_id)
        if ans is None:
            return ("fair_counter", 0.0, {})

        probs_raw = (
            _get_attr_or_key(ans, "probabilities")
            or _get_attr_or_key(ans, "probs")
            or _get_attr_or_key(ans, "distribution")
            or {}
        )
        probs_dict: dict[str, float] = {}
        for k, v in _to_plain_dict(probs_raw).items():
            try:
                probs_dict[str(k)] = round(float(v), 4)
            except (TypeError, ValueError):
                continue

        raw_choice = (
            _get_attr_or_key(ans, "choice")
            or _get_attr_or_key(ans, "value")
            or _get_attr_or_key(ans, "label")
            or _get_attr_or_key(ans, "selected")
        )
        choice = str(raw_choice).strip() if raw_choice else ""
        if not choice and probs_dict:
            choice = max(probs_dict, key=probs_dict.get)
        if choice not in VALID_TACTICS:
            choice = "fair_counter"

        raw_conf = _get_attr_or_key(ans, "confidence")
        if raw_conf is None:
            raw_conf = probs_dict.get(choice, _get_attr_or_key(ans, "probability", 0.0))
        try:
            confidence = float(raw_conf or 0.0)
        except (TypeError, ValueError):
            confidence = 0.0

        return (choice, confidence, probs_dict)

    def _parse_score_answer(self, response: Any, question_id: str) -> float:
        ans = self._extract_answer_obj(response, question_id)
        if ans is None:
            return 2.5
        if isinstance(ans, (int, float)):
            return float(ans)

        for field in ("score", "expected_score", "value", "expected_value", "mean"):
            val = _get_attr_or_key(ans, field)
            if val is not None:
                try:
                    return float(val)
                except (TypeError, ValueError):
                    pass

        probs_raw = _get_attr_or_key(ans, "probabilities") or _get_attr_or_key(ans, "probs")
        if isinstance(probs_raw, (list, tuple)) and probs_raw:
            try:
                return sum(idx * float(p) for idx, p in enumerate(probs_raw))
            except (TypeError, ValueError):
                pass
        return 2.5

    def _parse_noul_answer(self, response: Any, question_id: str) -> float:
        ans = self._extract_answer_obj(response, question_id)
        if ans is None:
            return 0.0
        if isinstance(ans, (int, float)):
            return float(ans)

        for field in ("noul", "probability", "yes_probability", "true_probability", "p_true", "value", "score"):
            val = _get_attr_or_key(ans, field)
            if val is not None and not isinstance(val, bool):
                try:
                    return float(val)
                except (TypeError, ValueError):
                    pass

        probs_raw = _to_plain_dict(
            _get_attr_or_key(ans, "probabilities") or _get_attr_or_key(ans, "probs")
        )
        for true_key in ("true", "True", "yes", "YES", "1"):
            if true_key in probs_raw:
                try:
                    return float(probs_raw[true_key])
                except (TypeError, ValueError):
                    pass

        raw_bool = _get_attr_or_key(ans, "value")
        if isinstance(raw_bool, bool):
            return 1.0 if raw_bool else 0.0
        return 0.0

    async def generate_boss_reply(
        self,
        boss_prompt: str,
        history: list[dict[str, Any]],
        user_text: str,
        new_price: int,
        previous_price: int,
        patience: int,
        outcome: str,
        prism: dict[str, Any],
        session_memory: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Generate an authentic, human, unscripted comeback quoting the Python-computed integer price."""
        client = self._get_client()
        await self.budget.consume(1)

        tactic = prism.get("tactic", "fair_counter")
        persuasion = prism.get("persuasion", 0.0)
        boss_offended = prism.get("boss_offended", 0.0)

        memory_block = ""
        if session_memory:
            journey = session_memory.get("price_journey") or []
            journey_str = " → ".join(f"₹{int(p):,}" for p in journey[-6:])
            offers = session_memory.get("buyer_offers") or []
            offers_str = ", ".join(f"₹{int(o):,}" for o in offers[-5:])
            repeated = session_memory.get("repeated_tactics") or []
            prior = session_memory.get("prior_exchanges") or []
            lines_mem = []
            if journey_str:
                lines_mem.append(f"- Price journey so far: {journey_str}")
            if offers_str:
                lines_mem.append(f"- Buyer's earlier quoted amounts: {offers_str}")
            if repeated:
                lines_mem.append(
                    f"- Buyer is REPEATING tactic(s): {', '.join(r.replace('_', ' ') for r in repeated)} (tease them playfully!)"
                )
            if prior:
                last_prev = prior[-1]
                lines_mem.append(
                    f"- Earlier exchange (Turn #{last_prev.get('turn_number')}): buyer said \"{last_prev.get('user_text', '')}\""
                )
            if lines_mem:
                memory_block = (
                    "\nSESSION MEMORY (USE IT NATURALLY):\n"
                    + "\n".join(lines_mem)
                    + "\n- Because this is an ongoing haggle, naturally tease or remind the buyer of ONE earlier detail "
                    "(their previous offer, threat to leave, or how far you already came down) — never sound like you're reading a log.\n"
                )

        if outcome == "kicked_out":
            outcome_guidance = (
                "- outcome is 'kicked_out': end the deal dramatically right now, telling "
                "the buyer to move on — no more bargaining."
            )
        elif new_price < previous_price:
            outcome_guidance = (
                f"- The price DROPPED from ₹{previous_price:,} to ₹{new_price:,}: give a brief "
                "reluctant sigh/hesitation (`…`) and shave it down while defending quality."
            )
        else:
            outcome_guidance = (
                f"- The price HELD FIRM at ₹{new_price:,} (no drop from ₹{previous_price:,}): "
                "push back with sharp humor or disbelief — explain why their pitch didn't move you."
            )

        system_message = (
            f"{boss_prompt}\n\n"
            "VOICE & HUMAN REALISM RULES (READ ALOUD AT 48 kHz):\n"
            "- Speak like a REAL Indian shopkeeper/driver/landlord talking face-to-face — ZERO corporate or AI-assistant tone.\n"
            "- BANNED phrases: 'I understand', 'however', 'I appreciate', 'as a seller', 'reasonable offer', or stiff textbook grammar.\n"
            "- Keep it TIGHT: 1 to 2 punchy spoken beats (~15 to 32 words total). Short spoken sentences sound way more human on TTS.\n"
            "- Open with a natural spoken reaction (e.g. 'అరేయ్!', 'అయ్యో!', 'अरे सुनो!', 'हाय राम!', 'ಅಯ್ಯೋ sir!', 'అరె భయ్యా!') and vary it every turn.\n"
            "- Use punctuation as breathing cues: `,` for quick breath, `…` for reluctant pause, `?` for comic disbelief, `!` for energy, `।` to end Hindi clauses.\n"
            "- Use your persona's native Indic script mixed naturally with everyday English words.\n"
            "- React directly to the buyer's exact words/excuse/joke and never repeat an angle you already used.\n"
            "- NEVER use parentheses, markdown, quotes, stage directions, or emoji.\n"
            f"{memory_block}"
            f"{outcome_guidance}\n"
            f"- Authoritative ledger price: EXACTLY ₹{new_price:,} "
            f"(previous ₹{previous_price:,}, patience {patience}/100, outcome={outcome}).\n"
            f"- When outcome is 'active', mention ₹{new_price:,} cleanly ONCE and NEVER invent or double-repeat a price."
        )

        messages: list[dict[str, str]] = [{"role": "system", "content": system_message}]
        for turn in history[-40:]:
            role = str(turn.get("role", "user"))
            content = str(turn.get("content", "")).strip()
            if role in ("user", "assistant") and content:
                messages.append({"role": role, "content": content})

        turn_context = (
            f"Buyer just said: {user_text}\n"
            f"[Cue: tactic={tactic}, persuasion={persuasion}/5, "
            f"offended={boss_offended:.2f}, new_price=₹{new_price:,}, "
            f"previous_price=₹{previous_price:,}, patience={patience}/100, outcome={outcome}]"
        )
        messages.append({"role": "user", "content": turn_context})

        chat_client = client.chat
        chat_method = getattr(chat_client, "completions_v2", None) or getattr(
            chat_client, "completions"
        )

        t0 = time.perf_counter()

        async def _call() -> Any:
            return await chat_method(
                model="sarvam-105b-conversations",
                messages=messages,
                max_tokens=150,
                temperature=0.80,
            )

        response = await self._retry_async(_call)
        latency_ms = _elapsed_ms(t0)

        choices = _get_attr_or_key(response, "choices", []) or []
        content = ""
        if choices:
            first_choice = choices[0]
            message_obj = _get_attr_or_key(first_choice, "message")
            content = str(_get_attr_or_key(message_obj, "content", "") or "")

        reply = _clean_reply_text(content)
        plain_price = str(new_price)
        formatted_price = f"{new_price:,}"
        if outcome == "active" and plain_price not in reply and formatted_price not in reply:
            reply = f"{reply} ₹{formatted_price} final.".strip()

        return {
            "reply": reply,
            "latency_ms": latency_ms,
            "model": "sarvam-105b-conversations",
        }

    async def synthesize_speech(
        self,
        text: str,
        language_code: str,
        speaker: str,
        pace: float = 1.0,
        pitch: float = 0.0,
        engine: str = "primary",
        temperature: float | None = None,
    ) -> dict[str, Any]:
        """Synthesize speech using either the configured primary engine or bulbul:v4-flash."""
        if engine not in ("primary", "v4-flash"):
            raise ValueError(f"Invalid TTS engine '{engine}'. Expected 'primary' or 'v4-flash'.")

        sample_rate = 48000
        clamped_pace = round(_clamp(pace, 0.5, 2.0), 2)
        clamped_pitch = round(_clamp(pitch, -0.5, 0.5), 2)
        clamped_temp = round(_clamp(0.85 if temperature is None else temperature, 0.01, 1.0), 2)

        if engine == "v4-flash":
            model = DEFAULT_TTS_MODEL
            chosen_speaker: Optional[str] = speaker
        else:
            model = get_primary_tts_model()
            if model != DEFAULT_TTS_MODEL:
                env_speaker = os.getenv("SARVAM_TTS_SPEAKER", "").strip()
                chosen_speaker = env_speaker or speaker
            else:
                chosen_speaker = speaker

        client = self._get_client()
        await self.budget.consume(1)
        api_key = self._resolve_api_key()
        is_custom_model = model != DEFAULT_TTS_MODEL

        def _build_kwargs(speaker_value: Optional[str]) -> dict[str, Any]:
            kw: dict[str, Any] = {
                "text": text,
                "language_code": language_code,
                "model": model,
                "pace": clamped_pace,
                "pitch": clamped_pitch,
                "temperature": clamped_temp,
                "enable_preprocessing": True,
                "output_audio_codec": "wav",
                "speech_sample_rate": sample_rate,
            }
            if speaker_value:
                kw["speaker"] = speaker_value
            return kw

        async def _call_with_speaker(speaker_value: Optional[str]) -> Any:
            kwargs = _build_kwargs(speaker_value)

            async def _invoke() -> Any:
                return await client.text_to_speech.convert(**kwargs)

            return await self._retry_async(_invoke)

        actual_speaker_used: Optional[str] = chosen_speaker
        tried_speakers: set[str] = {chosen_speaker} if chosen_speaker else set()
        t0 = time.perf_counter()
        try:
            response = await _call_with_speaker(chosen_speaker)
        except Exception as exc:
            status = _extract_status_code(exc)
            err_text = _extract_error_text(exc)
            if is_custom_model and status == 400 and _is_speaker_error(err_text):
                response = None
                # Safeguard #3 step 1: if error lists available speakers, pick a same-language
                # conversational speaker first before falling back to speaker=None.
                preferred = _pick_preferred_speaker(
                    err_text, language_code, exclude=tried_speakers
                )
                if preferred:
                    tried_speakers.add(preferred)
                    try:
                        response = await _call_with_speaker(preferred)
                        actual_speaker_used = preferred
                    except Exception as pref_exc:
                        pref_status = _extract_status_code(pref_exc)
                        pref_text = _extract_error_text(pref_exc)
                        if pref_status != 400 or not _is_speaker_error(pref_text):
                            scrubbed = _scrub_sensitive_values(pref_text, model, api_key)
                            raise RuntimeError(
                                f"TTS synthesis failed for {LATEST_TTS_PUBLIC_LABEL}: {scrubbed}"
                            ) from None

                # Safeguard #3 step 2: retry cleanly without speaker kwarg so API uses default.
                if response is None:
                    try:
                        response = await _call_with_speaker(None)
                        actual_speaker_used = None
                    except Exception as retry_exc:
                        retry_status = _extract_status_code(retry_exc)
                        retry_text = _extract_error_text(retry_exc)
                        if retry_status == 400:
                            fallback_speaker = _pick_preferred_speaker(
                                retry_text, language_code, exclude=tried_speakers
                            ) or _pick_preferred_speaker(
                                err_text, language_code, exclude=tried_speakers
                            )
                            if fallback_speaker:
                                # Safeguard #3 step 3: retry once with parsed valid speaker.
                                try:
                                    response = await _call_with_speaker(fallback_speaker)
                                    actual_speaker_used = fallback_speaker
                                except Exception as final_exc:
                                    scrubbed = _scrub_sensitive_values(
                                        _extract_error_text(final_exc), model, api_key
                                    )
                                    raise RuntimeError(
                                        f"TTS synthesis failed for {LATEST_TTS_PUBLIC_LABEL}: {scrubbed}"
                                    ) from None
                            else:
                                scrubbed = _scrub_sensitive_values(retry_text, model, api_key)
                                raise RuntimeError(
                                    f"TTS synthesis failed for {LATEST_TTS_PUBLIC_LABEL}: {scrubbed}"
                                ) from None
                        else:
                            scrubbed = _scrub_sensitive_values(retry_text, model, api_key)
                            raise RuntimeError(
                                f"TTS synthesis failed for {LATEST_TTS_PUBLIC_LABEL}: {scrubbed}"
                            ) from None
            elif is_custom_model:
                scrubbed = _scrub_sensitive_values(err_text, model, api_key)
                raise RuntimeError(
                    f"TTS synthesis failed for {LATEST_TTS_PUBLIC_LABEL}: {scrubbed}"
                ) from None
            else:
                scrubbed = _scrub_sensitive_values(err_text, model, api_key)
                raise RuntimeError(
                    f"TTS synthesis failed for {V4_FLASH_PUBLIC_LABEL}: {scrubbed}"
                ) from None

        latency_ms = _elapsed_ms(t0)
        audios = _get_attr_or_key(response, "audios", []) or []
        audio_base64 = str(audios[0]) if audios else ""

        return {
            "audio_base64": audio_base64,
            "mime_type": "audio/wav",
            "latency_ms": latency_ms,
            "engine": engine,
            "engine_label": get_tts_public_label(model),
            "pace": clamped_pace,
            "pitch": clamped_pitch,
            "sample_rate": sample_rate,
            "temperature": clamped_temp,
            "speaker": actual_speaker_used,
        }

    async def translate_subtitle(
        self, text: str, source_language_code: str = "auto"
    ) -> dict[str, Any]:
        """Translate boss dialogue to natural English subtitles via mayura:v1."""
        client = self._get_client()
        await self.budget.consume(1)

        t0 = time.perf_counter()

        async def _call() -> Any:
            return await client.text.translate(
                input=text[:950],
                source_language_code=source_language_code,
                target_language_code="en-IN",
                model="mayura:v1",
                mode="modern-colloquial",
            )

        response = await self._retry_async(_call)
        latency_ms = _elapsed_ms(t0)

        translated = str(_get_attr_or_key(response, "translated_text", "") or "").strip()
        detected_source = str(
            _get_attr_or_key(response, "source_language_code", source_language_code)
            or source_language_code
        )
        return {
            "translated_text": translated,
            "source_language_code": detected_source,
            "latency_ms": latency_ms,
            "model": "mayura:v1",
        }

    async def translate_receipt(
        self, text: str, target_language_code: str
    ) -> dict[str, Any]:
        """Translate the canonical English Deal Receipt via sarvam-translate:v1 (formal)."""
        if target_language_code == "en-IN":
            return {
                "translated_text": text,
                "target_language_code": "en-IN",
                "latency_ms": 0.0,
                "model": "passthrough",
            }
        if target_language_code not in SUPPORTED_RECEIPT_LANGUAGES:
            raise ValueError(
                f"Unsupported receipt language '{target_language_code}'."
            )

        client = self._get_client()
        await self.budget.consume(1)

        t0 = time.perf_counter()

        async def _call() -> Any:
            return await client.text.translate(
                input=text[:1950],
                source_language_code="en-IN",
                target_language_code=target_language_code,
                model="sarvam-translate:v1",
                mode="formal",
            )

        response = await self._retry_async(_call)
        latency_ms = _elapsed_ms(t0)

        translated = str(_get_attr_or_key(response, "translated_text", "") or "").strip()
        return {
            "translated_text": translated,
            "target_language_code": target_language_code,
            "latency_ms": latency_ms,
            "model": "sarvam-translate:v1",
        }
