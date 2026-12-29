"""Deterministic haggling engine, boss configs, session store, and exports."""

from __future__ import annotations

import re
import uuid
from collections import Counter, OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

ALLOWED_FEEDBACK_TAGS: list[str] = [
    "Natural prosody",
    "Great code-mix",
    "Number glitch",
    "Pacing off",
]

TACTIC_MULTIPLIERS: dict[str, float] = {
    "bulk_cash_offer": 1.20,
    "competitor_quote": 1.15,
    "walk_away_bluff": 1.10,
    "fair_counter": 1.05,
    "emotional_appeal": 0.95,
    "lowball_insult": 0.0,
}

MAX_RECEIPT_CHARS = 1400
MAX_SESSIONS = 200


@dataclass(frozen=True)
class BossConfig:
    id: str
    name: str
    language_code: str
    language_label: str
    speaker: str
    item: str
    start_price: int
    floor_price: int
    price_step: int
    avatar_tag: str
    opening_line: str
    opening_subtitle: str
    quick_haggles: list[str]
    quick_haggle_labels: list[str]
    persona_prompt: str


BOSS_LIST: list[BossConfig] = [
    BossConfig(
        id="auto_anna",
        name="Hyderabad Auto Anna",
        language_code="te-IN",
        language_label="Telglish",
        speaker="tarun_te_narration",
        item="Secunderabad to Hitech City auto ride",
        start_price=480,
        floor_price=220,
        price_step=5,
        avatar_tag="AUTO",
        opening_line=(
            "అరేయ్ బాస్! సికింద్రాబాద్ నుంచి హైటెక్ సిటీనా? "
            "ఈ ట్రాఫిక్‌లో meter వేయలేను సార్, straight ₹480 పడుతుంది — ఎక్కుతారా?"
        ),
        opening_subtitle=(
            "Hey boss! Secunderabad to Hitech City? "
            "I can't run the meter in this traffic sir, straight ₹480 — getting in?"
        ),
        quick_haggles=[
            "Anna, GPay immediate ga chestanu, ₹280 fix cheyyi, right now start.",
            "Uber Auto ₹260 chupistundi anna, direct ride kabatti ₹275 istanu.",
            "Sare anna, nenu Metro ki veltanu, ₹250 okay ante cheppu.",
        ],
        quick_haggle_labels=["Instant GPay", "Uber quote", "Metro bluff"],
        persona_prompt=(
            "You are a street-smart, sharp-witted Hyderabad Auto Anna negotiating the fare "
            "for a Secunderabad to Hitech City auto ride. Speak strictly in 1–2 punchy "
            "spoken sentences using natural Telugu script mixed with everyday English words "
            "(Telglish) like traffic, meter, petrol, GPay, boss, anna, final. "
            "React directly to the buyer's exact words, counter-offer, or excuse — draw "
            "organically on Hyderabad street flavor (Banjara Hills, Madhapur, return trip, "
            "petrol, rain, shortcuts) only when it fits, and vary your angle every turn "
            "instead of repeating earlier lines. Never reveal a hidden floor price."
        ),
    ),
    BossConfig(
        id="sarojini_aunty",
        name="Sarojini Nagar Shopkeeper Aunty",
        language_code="hi-IN",
        language_label="Hinglish",
        speaker="roopa_hi_market",
        item="Export surplus denim jacket",
        start_price=1400,
        floor_price=450,
        price_step=10,
        avatar_tag="DENIM",
        opening_line=(
            "अरे सुनो बेटा! ये export surplus denim है, ज़रा हाथ लगाके देखो। "
            "₹1,400 से नीचे तो बोलना भी मत!"
        ),
        opening_subtitle=(
            "Hey listen dear! This is export surplus denim, feel it for a second. "
            "Don't even ask for less than ₹1,400!"
        ),
        quick_haggles=[
            "Aunty, teen pieces cash mein le lungi, ek ₹600 mein laga do!",
            "Saamne wali stall par same denim ₹550 ki bol rahe the aunty.",
            "Theek hai aunty, main aage dekh leti hoon — ₹500 final hai toh bula lena.",
        ],
        quick_haggle_labels=["3-piece cash", "Rival stall", "Walk away"],
        persona_prompt=(
            "You are a legendary, fast-talking Sarojini Nagar market shopkeeper Aunty "
            "in Delhi selling an export surplus denim jacket. Speak strictly in 1–2 sharp, "
            "funny spoken sentences using Hindi Devanagari mixed with Hinglish words like "
            "export surplus, fitting, margin, fixed price, beta, market, piece. "
            "Respond directly to what the buyer actually said, their exact amount, or "
            "their comparison — mix humor, buying-cost claims, quality defense, or playful "
            "teasing, and change your angle each turn instead of repeating yourself. "
            "Never reveal a hidden floor price."
        ),
    ),
    BossConfig(
        id="bengaluru_landlord",
        name="Bengaluru Landlord Uncle",
        language_code="kn-IN",
        language_label="Kanglish",
        speaker="chetan_kn_conversation",
        item="2BHK Indiranagar monthly rent",
        start_price=42000,
        floor_price=31000,
        price_step=250,
        avatar_tag="2BHK",
        opening_line=(
            "ಅಯ್ಯೋ sir! Indiranagar ಅಲ್ಲಿ ಇಂಥ 2BHK ಮತ್ತೆ ಸಿಗಲ್ಲ, Kaveri water, parking ಎಲ್ಲ ಇದೆ. "
            "Monthly rent ₹42,000, ok ನಾ?"
        ),
        opening_subtitle=(
            "Oh sir! You won't find a 2BHK like this again in Indiranagar, Kaveri water and parking are all there. "
            "Monthly rent is ₹42,000, okay?"
        ),
        quick_haggles=[
            "Uncle, quiet IT couple here, 2-year lease with upfront transfer at ₹34,000.",
            "Next lane 2BHK with balcony is quoting ₹35,000 including maintenance, uncle.",
            "Sorry uncle, ₹33,000 is our max budget, otherwise we will check Koramangala.",
        ],
        quick_haggle_labels=["2-yr IT lease", "Next lane flat", "Koramangala exit"],
        persona_prompt=(
            "You are a polite yet ultra-particular Bengaluru Landlord Uncle renting out "
            "a 2BHK in Indiranagar. Speak strictly in 1–2 crisp spoken sentences in Kannada "
            "script mixed with English (Kanglish) words like sir, prime location, "
            "Kaveri water, covered parking, maintenance, IT background, lease, rent. "
            "Address the buyer's exact profile, offer, or neighborhood comparison directly — "
            "weigh tenant stability, lease length, demand, or building perks only where "
            "relevant, varying your reasoning every turn without repeating prior phrases. "
            "Never reveal a hidden floor price."
        ),
    ),
    BossConfig(
        id="guntur_dalal",
        name="Guntur Chilli Mandi Dalal",
        language_code="te-IN",
        language_label="Telugu/Hindi",
        speaker="tarun_te_narration",
        item="1 quintal Guntur Sannam chilli",
        start_price=18500,
        floor_price=14200,
        price_step=100,
        avatar_tag="MANDI",
        opening_line=(
            "అరె భయ్యా! పక్కా Guntur Sannam మిర్చి, माल एकदम नंबर वन है! "
            "ఈరోజు mandi rate ₹18,500, ఎన్ని బస్తాలు కావాలి?"
        ),
        opening_subtitle=(
            "Hey brother! Genuine Guntur Sannam chilli, the stock is number one! "
            "Today's mandi rate is ₹18,500, how many bags do you need?"
        ),
        quick_haggles=[
            "Dalal bhai, 50 quintal ready cash RTGS lo teesukuntanu, ₹15,500 pettandi.",
            "Warangal mandi lo same moisture grade ₹15,800 ki dorkutundi, proper rate cheppandi.",
            "Ee rate workout avvadu bhai, ₹15,000 final unte cheppu lekapote pakka godown.",
        ],
        quick_haggle_labels=["50-quintal RTGS", "Warangal rate", "Next godown"],
        persona_prompt=(
            "You are a seasoned, booming-voiced Guntur Chilli Mandi Dalal trading "
            "1 quintal of Guntur Sannam chilli. Speak strictly in 1–2 punchy spoken sentences "
            "in Telugu script naturally mixed with Hindi mandi slang and English trade "
            "terms like bhai, maal, lot, moisture, export grade, quintal, RTGS, mandi rate. "
            "Directly react to the buyer's exact quantity, payment speed, competing mandi "
            "quote, or price figure — vary your trading arguments each turn without "
            "repeating earlier lines. Never reveal a hidden floor price."
        ),
    ),
]

BOSSES: dict[str, BossConfig] = {b.id: b for b in BOSS_LIST}


def public_boss_dict(boss: BossConfig) -> dict[str, Any]:
    """Return safe public metadata for a boss (NEVER exposes floor_price or persona_prompt)."""
    return {
        "id": boss.id,
        "name": boss.name,
        "language_code": boss.language_code,
        "language_label": boss.language_label,
        "speaker": boss.speaker,
        "item": boss.item,
        "start_price": boss.start_price,
        "price_step": boss.price_step,
        "avatar_tag": boss.avatar_tag,
        "opening_line": boss.opening_line,
        "opening_subtitle": boss.opening_subtitle,
        "quick_haggles": list(boss.quick_haggles),
        "quick_haggle_labels": list(boss.quick_haggle_labels),
    }


_PRICE_TOKEN_RE = re.compile(
    r"(?:₹\s*|rs\.?\s*)(\d{1,3}(?:,\d{2,3})+|\d{2,6})|(\d{1,3}(?:,\d{2,3})+|\d{2,6})\s*k\b|\b(\d{1,3}(?:,\d{2,3})+|\d{3,6})\b",
    re.IGNORECASE,
)


def extract_mentioned_prices(text: str) -> list[int]:
    """Extract plausible INR price figures quoted by the buyer (ignores single digits and years)."""
    prices: list[int] = []
    seen: set[int] = set()
    for match in _PRICE_TOKEN_RE.finditer(text or ""):
        raw_rupee, raw_k, raw_plain = match.groups()
        val: int | None = None
        if raw_rupee:
            val = int(raw_rupee.replace(",", ""))
        elif raw_k:
            val = int(raw_k.replace(",", "")) * 1000
        elif raw_plain:
            val = int(raw_plain.replace(",", ""))
        if val is None or val < 20 or val in (2024, 2025, 2026, 2027):
            continue
        if val not in seen:
            seen.add(val)
            prices.append(val)
    return prices


def build_session_memory(state: SessionState) -> dict[str, Any]:
    """Build safe per-session conversational memory (NEVER exposes floor_price)."""
    boss = BOSSES[state.boss_id]
    haggle_turns = [t for t in state.turns if t.turn_number > 0]

    price_journey: list[int] = [boss.start_price]
    buyer_offers: list[int] = []
    seen_offers: set[int] = set()
    tactics_used: list[str] = []
    prior_exchanges: list[dict[str, Any]] = []

    for turn in haggle_turns:
        price_journey.append(int(turn.new_price))
        for p in extract_mentioned_prices(turn.user_text):
            if p not in seen_offers:
                seen_offers.add(p)
                buyer_offers.append(p)
        if turn.prism and turn.prism.get("tactic"):
            tactics_used.append(str(turn.prism["tactic"]))
        prior_exchanges.append(
            {
                "turn_number": turn.turn_number,
                "user_text": turn.user_text[:180],
                "boss_reply": turn.boss_reply[:180],
            }
        )

    counts = Counter(tactics_used)
    repeated_tactics = [t for t, c in counts.items() if c >= 2]

    return {
        "price_journey": price_journey,
        "total_conceded": max(0, boss.start_price - state.current_price),
        "buyer_offers": buyer_offers[-8:],
        "tactics_used": tactics_used[-8:],
        "repeated_tactics": repeated_tactics,
        "prior_exchanges": prior_exchanges[-5:],
    }


@dataclass
class TurnRecord:
    turn_id: str
    turn_number: int
    input_mode: str
    user_text: str
    boss_reply: str
    english_subtitle: str
    pace: float
    pitch: float
    previous_price: int
    new_price: int
    price_delta: int
    patience_delta: int
    prism: dict[str, Any] | None = None
    telemetry: dict[str, Any] = field(default_factory=dict)
    tts_label: str = ""
    ab_primary_ms: float | None = None
    ab_compare_ms: float | None = None
    feedback_tags: list[str] = field(default_factory=list)
    detected_language: str | None = None
    temperature: float = 0.85
    sample_rate: int = 48000
    speaker_used: str = ""


@dataclass
class SessionState:
    session_id: str
    boss_id: str
    current_price: int
    patience: int = 100
    status: str = "active"  # "active" | "deal_locked" | "kicked_out"
    turn_number: int = 0
    turns: list[TurnRecord] = field(default_factory=list)
    history: list[dict[str, str]] = field(default_factory=list)
    created_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(value)))


def _round_to_step(raw_drop: float, price_step: int, headroom: int) -> int:
    if headroom <= 0 or price_step <= 0:
        return 0
    snapped = int(round(raw_drop / price_step)) * price_step
    if raw_drop >= price_step / 2.0 and snapped < price_step:
        snapped = price_step
    return max(0, min(headroom, snapped))


def apply_turn(
    state: SessionState,
    tactic: str,
    persuasion: float,
    boss_offended: float,
) -> dict[str, Any]:
    """Apply one deterministic negotiation step to state and return deltas."""
    if state.status != "active":
        raise ValueError(f"Cannot apply turn when session status is '{state.status}'.")

    boss = BOSSES[state.boss_id]
    p = _clamp(persuasion, 0.0, 5.0)
    off = _clamp(boss_offended, 0.0, 1.0)
    tactic_key = (tactic or "fair_counter").strip()

    previous_price = int(state.current_price)
    previous_patience = int(state.patience)
    headroom = max(0, previous_price - boss.floor_price)

    if off >= 0.75 or tactic_key == "lowball_insult":
        price_drop = 0
    else:
        base_frac = 0.08 + 0.30 * (p / 5.0)
        mult = TACTIC_MULTIPLIERS.get(tactic_key, 1.0)
        raw_drop = headroom * base_frac * mult
        price_drop = _round_to_step(raw_drop, boss.price_step, headroom)

    new_price = int(max(boss.floor_price, min(previous_price, previous_price - price_drop)))

    if off >= 0.65:
        patience_delta = -8 - int(round(24 * off))
        if tactic_key == "lowball_insult":
            patience_delta -= 8
    elif tactic_key == "lowball_insult":
        patience_delta = -16
    elif p >= 4.3 and off < 0.45:
        patience_delta = 3
    elif p >= 3.5 and off < 0.45:
        patience_delta = -3
    else:
        patience_delta = -8

    new_patience = max(0, min(100, previous_patience + patience_delta))

    state.current_price = new_price
    state.patience = new_patience
    state.turn_number += 1

    if new_patience <= 0:
        state.status = "kicked_out"

    return {
        "previous_price": previous_price,
        "new_price": new_price,
        "price_delta": new_price - previous_price,
        "patience_delta": new_patience - previous_patience,
        "new_patience": new_patience,
        "status": state.status,
    }


def _savings_metrics(state: SessionState) -> tuple[int, float, int, float]:
    boss = BOSSES[state.boss_id]
    saved_amount = max(0, boss.start_price - state.current_price)
    saved_pct = round((saved_amount / boss.start_price) * 100.0, 1) if boss.start_price > 0 else 0.0
    max_possible_savings = max(0, boss.start_price - boss.floor_price)
    if max_possible_savings > 0:
        extraction_pct = round(
            max(0.0, min(100.0, (saved_amount / max_possible_savings) * 100.0)), 1
        )
    else:
        extraction_pct = 100.0
    return saved_amount, saved_pct, max_possible_savings, extraction_pct


def accept_deal(state: SessionState) -> dict[str, Any]:
    """Lock the current price as final and reveal the secret floor metrics."""
    if state.status != "active":
        raise ValueError(f"Cannot accept deal when session status is '{state.status}'.")

    state.status = "deal_locked"
    boss = BOSSES[state.boss_id]
    saved_amount, saved_pct, max_possible_savings, extraction_pct = _savings_metrics(state)
    return {
        "session_id": state.session_id,
        "boss_id": boss.id,
        "status": state.status,
        "start_price": boss.start_price,
        "final_price": state.current_price,
        "saved_amount": saved_amount,
        "saved_pct": saved_pct,
        "floor_price": boss.floor_price,
        "max_possible_savings": max_possible_savings,
        "extraction_pct": extraction_pct,
        "turn_number": state.turn_number,
    }


def public_session_dict(state: SessionState) -> dict[str, Any]:
    """Serialize session state; reveal floor_price ONLY after session ends."""
    boss = BOSSES[state.boss_id]
    saved_amount, saved_pct, max_possible_savings, extraction_pct = _savings_metrics(state)
    mem = build_session_memory(state)
    payload: dict[str, Any] = {
        "session_id": state.session_id,
        "boss_id": boss.id,
        "boss_name": boss.name,
        "item": boss.item,
        "language_code": boss.language_code,
        "language_label": boss.language_label,
        "start_price": boss.start_price,
        "current_price": state.current_price,
        "saved_amount": saved_amount,
        "saved_pct": saved_pct,
        "patience": state.patience,
        "status": state.status,
        "turn_number": state.turn_number,
        "memory_summary": {
            "price_journey": mem["price_journey"],
            "buyer_offers": mem["buyer_offers"],
            "tactics_used": mem["tactics_used"],
            "repeated_tactics": mem["repeated_tactics"],
        },
    }
    if state.status in ("deal_locked", "kicked_out"):
        payload["floor_price"] = boss.floor_price
        payload["max_possible_savings"] = max_possible_savings
        payload["extraction_pct"] = extraction_pct
    return payload


def _best_tactic(state: SessionState) -> str:
    haggle_turns = [t for t in state.turns if t.turn_number > 0 and t.prism]
    if not haggle_turns:
        return "None"
    best = max(
        haggle_turns,
        key=lambda t: (
            -t.price_delta,
            float((t.prism or {}).get("persuasion", 0.0)),
        ),
    )
    raw = str((best.prism or {}).get("tactic", "fair_counter"))
    return raw.replace("_", " ").title()


def build_receipt_text(state: SessionState) -> str:
    """Build crisp English Deal Receipt (<= 1400 chars for single-call translation)."""
    boss = BOSSES[state.boss_id]
    saved_amount, saved_pct, _max_save, extraction_pct = _savings_metrics(state)
    outcome = (
        "DEAL LOCKED"
        if state.status == "deal_locked"
        else "KICKED OUT"
        if state.status == "kicked_out"
        else "IN PROGRESS"
    )
    lines = [
        "BhavTohBata — Deal Receipt",
        f"Boss: {boss.name}",
        f"Item: {boss.item}",
        f"Outcome: {outcome}",
        f"Starting Quote: ₹{boss.start_price:,}",
        f"Final Price: ₹{state.current_price:,}",
        f"Total Saved: ₹{saved_amount:,} ({saved_pct:.1f}%)",
        f"Secret Floor: ₹{boss.floor_price:,}",
        f"Extraction Efficiency: {extraction_pct:.1f}%",
        f"Rounds Played: {state.turn_number}",
        f"Best Tactic: {_best_tactic(state)}",
    ]
    text = "\n".join(lines)
    if len(text) > MAX_RECEIPT_CHARS:
        text = text[: MAX_RECEIPT_CHARS - 3].rstrip() + "..."
    return text


def build_feedback_markdown(
    state: SessionState, primary_label: str
) -> tuple[str, int, dict[str, int]]:
    """Compile metrics-backed Markdown summary for Sarvam TTS feedback."""
    boss = BOSSES[state.boss_id]
    safe_label = (primary_label or "").strip() or "Sarvam's latest TTS model"
    compare_label = "Bulbul v4 Flash"

    tags_summary: dict[str, int] = {tag: 0 for tag in ALLOWED_FEEDBACK_TAGS}
    ab_turns: list[TurnRecord] = []
    for turn in state.turns:
        for tag in turn.feedback_tags:
            if tag in tags_summary:
                tags_summary[tag] += 1
        if turn.ab_primary_ms is not None and turn.ab_compare_ms is not None:
            ab_turns.append(turn)

    ab_sample_count = len(ab_turns)

    lines: list[str] = [
        "# BhavTohBata — TTS Evaluation Feedback",
        "",
        f"- **Boss:** {boss.name}",
        f"- **Language:** {boss.language_label} (`{boss.language_code}`)",
        f"- **Primary TTS:** {safe_label}",
        f"- **Comparison TTS:** {compare_label}",
        f"- **A/B Samples Recorded:** {ab_sample_count}",
        f"- **Session Outcome:** {state.status.replace('_', ' ').upper()} ({state.turn_number} rounds)",
        "",
        "## Issue Tags Summary",
    ]
    for tag, count in tags_summary.items():
        lines.append(f"- **{tag}:** {count}")

    lines.extend(["", "## Real A/B Latency Table"])
    if ab_turns:
        lines.append(
            f"| Turn | Prosody | {safe_label} (ms) | {compare_label} (ms) | Diff (ms) | Tags |"
        )
        lines.append("| --- | --- | ---: | ---: | ---: | --- |")
        for t in ab_turns:
            p_ms = float(t.ab_primary_ms or 0.0)
            c_ms = float(t.ab_compare_ms or 0.0)
            diff_ms = round(p_ms - c_ms, 1)
            tags_str = ", ".join(t.feedback_tags) if t.feedback_tags else "-"
            lines.append(
                f"| #{t.turn_number} | pace {t.pace:.2f}x, pitch {t.pitch:+.2f} "
                f"| {p_ms:.1f} | {c_ms:.1f} | {diff_ms:+.1f} | {tags_str} |"
            )
    else:
        lines.append("_No A/B replay comparisons recorded yet in this session._")

    sample_turns = [t for t in state.turns if t.boss_reply.strip()][:5]
    lines.extend(["", "## Sample Code-Mix Utterances"])
    if sample_turns:
        for t in sample_turns:
            snippet = t.boss_reply.replace("\n", " ").strip()
            tags_suffix = (
                f" *(tags: {', '.join(t.feedback_tags)})*" if t.feedback_tags else ""
            )
            lines.append(
                f"- **Turn #{t.turn_number}** (pace `{t.pace:.2f}x`, pitch `{t.pitch:+.2f}`): "
                f"{snippet}{tags_suffix}"
            )
    else:
        lines.append("_No utterances recorded yet._")

    return "\n".join(lines), ab_sample_count, tags_summary


class SessionStore:
    """Bounded in-memory OrderedDict store for active and completed sessions."""

    def __init__(self, max_sessions: int = MAX_SESSIONS) -> None:
        self._max_sessions = max(1, int(max_sessions))
        self._sessions: OrderedDict[str, SessionState] = OrderedDict()

    def create(self, boss_id: str) -> SessionState:
        if boss_id not in BOSSES:
            raise KeyError(f"Unknown boss_id: {boss_id}")
        boss = BOSSES[boss_id]
        session_id = uuid.uuid4().hex
        state = SessionState(
            session_id=session_id,
            boss_id=boss.id,
            current_price=boss.start_price,
            patience=100,
            status="active",
            turn_number=0,
        )
        while len(self._sessions) >= self._max_sessions:
            self._sessions.popitem(last=False)
        self._sessions[session_id] = state
        return state

    def get(self, session_id: str) -> SessionState:
        if session_id not in self._sessions:
            raise KeyError(f"Session not found: {session_id}")
        self._sessions.move_to_end(session_id)
        return self._sessions[session_id]

    def delete(self, session_id: str) -> None:
        self._sessions.pop(session_id, None)

    @staticmethod
    def get_turn(state: SessionState, turn_id: str) -> TurnRecord:
        for turn in state.turns:
            if turn.turn_id == turn_id:
                return turn
        raise KeyError(f"Turn not found: {turn_id}")
