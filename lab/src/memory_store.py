from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path

from vi_text import find_known_locations, normalize_text, split_sentences


# Schema gợi ý (CHO SẴN): các field mà câu hỏi recall trong `lab/raw-data/` cần tới.
# Không bắt buộc lưu đúng dạng key-value này (lưu câu khẳng định nguyên văn rồi truy xuất
# theo từ khoá cũng được); tách fact thành field có cấu trúc là hướng bonus "Entity extraction".
PROFILE_FIELDS = {
    "name": "Tên",
    "location": "Nơi ở hiện tại",
    "profession": "Nghề nghiệp hiện tại",
    "response_style": "Style trả lời mong muốn",
    "interests": "Mối quan tâm kỹ thuật",
    "favorite_drink": "Đồ uống yêu thích",
    "favorite_food": "Món ăn yêu thích",
    "pet": "Thú cưng",
}

# Field cộng dồn: giá trị mới được gộp với giá trị cũ (giữ tối đa N phần gần nhất) thay vì
# ghi đè, vì preference thường được nói rải rác qua nhiều câu.
_CUMULATIVE = {"response_style": (" | ", 3), "interests": (", ", 6)}


def merge_fact(key: str, old: str | None, new: str) -> str:
    """Gộp giá trị fact: field đơn (name, location...) thì giá trị mới thắng;
    field cộng dồn thì nối phần mới vào cuối, bỏ trùng, giữ N phần gần nhất."""

    if key not in _CUMULATIVE or not old:
        return new
    sep, limit = _CUMULATIVE[key]
    parts = [p.strip() for p in (old + sep + new).split(sep) if p.strip()]
    seen: set[str] = set()
    latest_first: list[str] = []
    for part in reversed(parts):
        k = normalize_text(part).casefold()
        if k not in seen:
            seen.add(k)
            latest_first.append(part)
    return sep.join(reversed(latest_first[:limit]))


# --------------------------------------------------------------------------- C1
def estimate_tokens(text: str) -> int:
    """TODO CP1: implement a simple token estimator.

    Example idea:
    - Strip whitespace
    - Return 0 for empty text
    - Approximate tokens from character count, e.g. len(text) / 4
    """

    text = (text or "").strip()
    if not text:
        return 0
    return max(1, math.ceil(len(text) / 4))


# --------------------------------------------------------------------------- C2
_SAFE_ID = re.compile(r"^[A-Za-z0-9_-]+$")
_FACT_LINE = re.compile(r"^\s*-\s*([A-Za-z_]+)\s*:\s*(.*?)\s*$")


@dataclass
class UserProfileStore:
    """Persistent storage for `User.md`.

    TODO CP1:
    - Map each user id to one markdown file
    - Support read / write / edit operations
    - Optionally expose helpers like `facts()` or `upsert_fact()`
    """

    root_dir: Path

    def __post_init__(self) -> None:
        self.root_dir = Path(self.root_dir)

    def path_for(self, user_id: str) -> Path:
        # TODO CP1: slugify or sanitize the user id before building the file path.
        if not isinstance(user_id, str) or not _SAFE_ID.match(user_id):
            raise ValueError(f"Invalid user_id: {user_id!r}")
        root = self.root_dir.resolve()
        path = (self.root_dir / user_id / "User.md")
        if not path.resolve().is_relative_to(root):
            raise ValueError(f"user_id escapes root: {user_id!r}")
        return path

    def read_text(self, user_id: str) -> str:
        # TODO CP1: return file content or an empty default markdown profile.
        path = self.path_for(user_id)
        if not path.exists():
            return ""
        return path.read_bytes().decode("utf-8")

    def write_text(self, user_id: str, content: str) -> Path:
        # TODO CP1: write markdown to disk and return the file path.
        path = self.path_for(user_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode("utf-8"))  # tránh \r\n và cp1252 trên Windows
        return path

    def edit_text(self, user_id: str, search_text: str, replacement: str) -> bool:
        # TODO CP1: replace one occurrence inside User.md and return whether it changed.
        content = self.read_text(user_id)
        if not search_text or search_text not in content:
            return False
        self.write_text(user_id, content.replace(search_text, replacement, 1))
        return True

    def file_size(self, user_id: str) -> int:
        # TODO CP1: return the current file size in bytes.
        path = self.path_for(user_id)
        return path.stat().st_size if path.exists() else 0

    # ---- helpers
    def facts(self, user_id: str) -> dict[str, str]:
        out: dict[str, str] = {}
        for line in self.read_text(user_id).splitlines():
            m = _FACT_LINE.match(line)
            if m:
                out[m.group(1)] = m.group(2)
        return out

    def upsert_fact(self, user_id: str, key: str, value: str) -> None:
        value = " ".join(str(value).split())
        lines = self.read_text(user_id).splitlines()
        if not lines:
            lines = ["# User profile"]
        for i, line in enumerate(lines):
            m = _FACT_LINE.match(line)
            if m and m.group(1) == key:
                lines[i] = f"- {key}: {merge_fact(key, m.group(2), value)}"
                break
        else:
            lines.append(f"- {key}: {value}")
        self.write_text(user_id, "\n".join(lines) + "\n")


# --------------------------------------------------------------------------- extraction
# "mấy"/"sao" đứng riêng cũng xuất hiện trong câu khẳng định ("mấy hôm nay", "dù sao"),
# nên chỉ coi là từ hỏi khi đi trong cụm hỏi rõ ràng.
_QUESTION_WORDS = re.compile(
    r"\b(gì|nào|là ai|bao nhiêu|tại sao|vì sao|ra sao|thế nào|mấy giờ|mấy tuổi|mấy người)\b",
    re.IGNORECASE,
)
_DAU_Q = re.compile(r"\bđâu\b(?!\s*cả)", re.IGNORECASE)
# Động từ yêu cầu ở ĐẦU MỘT MỆNH ĐỀ (đầu câu hoặc sau , : ;), ví dụ
# "Sang thread mới rồi, nhắc lại giúp mình..." hay "Tóm tắt ngắn về mình: ...".
# Không bắt ở giữa mệnh đề để câu fact "...hơn là tóm tắt chung chung" không bị coi là câu hỏi.
_REQUEST_START = re.compile(
    r"(^|[,:;]\s*)(bạn\s+)?(thử\s+)?(hãy\s+)?(nhắc lại|nhớ lại|tóm tắt|kể lại|cho mình biết)\b",
    re.IGNORECASE,
)


def _is_question(sentence: str) -> bool:
    s = sentence.strip()
    if s.endswith("?"):
        return True
    if _REQUEST_START.search(s):
        return True
    return bool(_QUESTION_WORDS.search(s) or _DAU_Q.search(s))


def _is_conditional(sentence: str) -> bool:
    return bool(re.match(r"^\s*(nếu|giả sử|lỡ)\b", sentence, re.IGNORECASE))


# Dấu hiệu "không phải nơi ở hiện tại": phủ định, mốc cũ, và nhiễu (họp, công tác, du lịch, tin tức).
_LOC_NEG = ["không còn ở", "chứ không", "không sống ở", "không ở", "không phải", "lúc đầu", "trước đó",
            "có nhắc", "đi họp", "bay ra", "từng ở", "trước kia", "trước đây",
            "công tác", "du lịch", "ghé", "thăm", "tin về", "tin tức"]
# Không dùng "về" đứng riêng: "đọc tin về Hà Nội" không phải nơi ở.
_LOC_POS = ["đang ở", "sống ở", "hiện ở", "chuyển sang", "chuyển về", "chuyển ra", "chuyển vào",
            "đang làm việc ở", "làm việc ở", "vẫn ở", "sang", "ở"]
_LOC_NEG_WINDOW = 30  # chỉ xét dấu hiệu phủ định gần địa danh, tránh bắt nhầm từ ở đầu câu dài


def _extract_location(sentence: str) -> str | None:
    locs = find_known_locations(sentence)
    best = None
    prev_end = 0
    for name, pos in locs:
        before = sentence[prev_end:pos].lower()
        after = sentence[pos + len(name): pos + len(name) + 25].lower()
        prev_end = pos + len(name)
        if any(n in before[-_LOC_NEG_WINDOW:] for n in _LOC_NEG):
            continue
        if re.match(r"\s*(chỉ là nơi|sang\b|ra\s+họp|để\s+(họp|công tác|du lịch))", after):
            continue
        if any(before.rstrip().endswith(p) or f"{p} " in before[-30:] for p in _LOC_POS):
            best = name
    return best


_PROF_SUFFIX = r"(?:engineer|developer|manager|scientist|designer|analyst|architect|researcher|lead|consultant)"
# Từ bổ nghĩa trước hậu tố nghề không được là đại từ/động từ trigger,
# nếu không "là mình làm MLOps engineer" sẽ bắt thành "mình làm MLOps engineer".
_PROF_STOP = r"(?:mình|tôi|em|tớ|anh|chị|làm|là|nghề|của|vẫn|đang|hiện|giờ|một)"
_PROF_WORD = r"(?:(?!" + _PROF_STOP + r"\b)[\w/+.-]+\s+)"
_PROF_EN = _PROF_WORD + r"{0,3}?" + _PROF_SUFFIX
_PROF_VI = (
    r"(?:kỹ sư|lập trình viên|giáo viên|giảng viên|bác sĩ|y tá|kế toán|luật sư|nhà thiết kế|"
    r"nhà nghiên cứu|nghiên cứu sinh|sinh viên)(?:\s+(?!(?:ở|tại|cho|và|nhưng|với|từ)\b)\w+){0,2}"
)
_PROF_BODY = r"(" + _PROF_EN + r"|" + _PROF_VI + r")\b"
_PROF_RE = re.compile(r"(?:làm|chuyển sang|là)\s+(?:một\s+|nghề\s+)?" + _PROF_BODY, re.IGNORECASE)


def _extract_profession(sentence: str) -> str | None:
    low = sentence.lower()
    if "đùa" in low:
        m = re.search(r"vẫn là\s+(?:một\s+)?" + _PROF_BODY, sentence, re.I)
        return m.group(1).strip() if m else None
    result = None
    for m in _PROF_RE.finditer(sentence):
        if re.search(r"không còn\s*(làm)?\s*$", low[max(0, m.start() - 15): m.start() + 3]):
            continue
        if re.search(r"không còn\s+(là|làm)\s*$", low[max(0, m.start() - 15): m.start(1)]):
            continue
        result = m.group(1).strip()
    return result


_STYLE_CUES = ("ngắn", "gọn", "bullet", "lan man", "chi tiết", "cấu trúc")


def _cut(value: str) -> str:
    value = re.split(r"[.,!?;:\n]| và | nhưng ", value)[0]
    return value.strip(" \"'“”")


# --------------------------------------------------------------------------- B1: confidence
# Điểm nền theo độ rõ của mẫu trích xuất (mẫu "tên là", "sống ở", "yêu thích là" rất rõ).
_BASE_CONFIDENCE = {
    "name": 0.95,
    "location": 0.9,
    "profession": 0.9,
    "favorite_drink": 0.9,
    "favorite_food": 0.9,
    "response_style": 0.85,
    "pet": 0.85,
    "interests": 0.8,
}
# Đính chính rõ ràng: user chủ động sửa thông tin -> tin hơn.
_CORRECTION_CUES = ("không còn", "đính chính", "thực ra", "giờ mình", "giờ chuyển", "bây giờ")
# Do dự: chưa chắc chắn -> giảm mạnh.
_HEDGE_RE = re.compile(r"\b(hình như|chắc là|có lẽ|không chắc|nghĩ là|đoán là|chắc mình)\b")
# Dự định / tương lai: chưa phải fact hiện tại -> giảm mạnh hơn.
_FUTURE_RE = re.compile(
    r"\b(dự định|định chuyển|định làm|sắp chuyển|sắp làm|sẽ chuyển|sẽ làm|sắp tới|"
    r"tháng sau|tuần sau|năm sau|sang năm)\b"
)
_CORRECTION_BONUS = 0.05
_HEDGE_PENALTY = 0.5
_FUTURE_PENALTY = 0.6


def _clamp(x: float) -> float:
    return round(min(1.0, max(0.0, x)), 3)


def _confidence_delta(low_sentence: str) -> float:
    """Điều chỉnh điểm tin cậy theo dấu hiệu trong câu (heuristic từ khoá, không phải xác suất)."""
    delta = 0.0
    if any(c in low_sentence for c in _CORRECTION_CUES):
        delta += _CORRECTION_BONUS
    if _HEDGE_RE.search(low_sentence):
        delta -= _HEDGE_PENALTY
    if _FUTURE_RE.search(low_sentence):
        delta -= _FUTURE_PENALTY
    return delta


def _profile_candidates(message: str) -> list[tuple[str, str, float]]:
    """B1: mọi fact ứng viên theo thứ tự xuất hiện, kèm điểm tin cậy.

    Nguồn logic DUY NHẤT cho extraction: `extract_profile_updates` và
    `extract_profile_updates_scored` đều đi qua hàm này.
    """


    candidates: list[tuple[str, str, float]] = []
    for sentence in split_sentences(normalize_text(message or "")):
        if _is_question(sentence) or _is_conditional(sentence):
            continue
        low = sentence.lower()
        delta = _confidence_delta(low)

        def add(key: str, value: str, delta: float = delta) -> None:
            candidates.append((key, value, _clamp(_BASE_CONFIDENCE.get(key, 0.8) + delta)))

        m = re.search(r"tên\s+(?:của\s+)?(?:mình|tôi|em|tớ)?\s*là\s+(.+)", sentence, re.I)
        if m and _cut(m.group(1)):
            add("name", _cut(m.group(1)))

        loc = _extract_location(sentence)
        if loc:
            add("location", loc)

        prof = _extract_profession(sentence)
        if prof:
            add("profession", prof)

        # Style là field cộng dồn (xem merge_fact): câu yếu như "giữ câu trả lời gọn" không còn
        # xoá mất câu style trước đó.
        if ("trả lời" in low or "style" in low) and any(k in low for k in _STYLE_CUES):
            add("response_style", sentence.strip()[:160])

        m = re.search(r"đồ uống yêu thích\s+(?:của\s+\w+\s+)?là\s+(.+)", sentence, re.I)
        if m and _cut(m.group(1)):
            add("favorite_drink", _cut(m.group(1)))

        m = re.search(r"món ăn yêu thích\s+(?:của\s+\w+\s+)?là\s+(.+)", sentence, re.I)
        if m and _cut(m.group(1)):
            add("favorite_food", _cut(m.group(1)))

        m = re.search(r"nuôi\s+(?:một\s+|1\s+)?(?:bé|con|chú|em)?\s*(.+)", sentence, re.I)
        if m and _cut(m.group(1)):
            add("pet", _cut(m.group(1)))

        # Interests: tách danh sách thành từng mục, chỉ giữ mục có thuật ngữ kỹ thuật
        # (từ Latin viết hoa như Python, AI, RAG, MLOps) để không lẫn đồ uống/sở thích khác.
        m = re.search(r"(?:thích|quan tâm)\s+(?:nhiều\s+)?(?:đến\s+|tới\s+|về\s+)?(.+)", sentence, re.I)
        if m and "trả lời" not in low and "yêu thích" not in low:
            items = [i.strip(" .!") for i in re.split(r",|\bvà\b", m.group(1))]
            tech = [i for i in items if i and re.search(r"\b[A-Z][A-Za-z0-9+#.-]*", i)]
            if tech:
                add("interests", ", ".join(tech)[:120])
    return candidates


def extract_profile_updates(message: str) -> dict[str, str]:
    """TODO CP1: convert raw user text into stable profile facts.

    Field cần nhớ: xem `PROFILE_FIELDS` ở đầu file.

    Không cần viết regex cho mọi cách nói. Hai hướng đều hợp lệ:
    - đơn giản: giữ các câu khẳng định ổn định (bỏ câu hỏi) làm "ghi chú", recall bằng từ khoá
    - có cấu trúc (bonus): tách thành field theo `PROFILE_FIELDS`

    Có thể dùng helper cho sẵn trong `vi_text.py`: `normalize_text()`, `split_sentences()`,
    `find_known_locations()`.

    Pseudocode:
    1. Tách câu, bỏ câu hỏi.
    2. Lấy fact từ câu khẳng định; cẩn thận với đính chính ("không còn...", "giờ chuyển sang...")
       và nhiễu ("chỉ là câu đùa", "chỉ là nơi đi họp").
    3. Return only the facts that are confidently present in the message.
    """

    return {k: v for k, (v, _) in extract_profile_updates_scored(message).items()}


def extract_profile_updates_scored(message: str, min_score: float = 0.0) -> dict[str, tuple[str, float]]:
    """B1: như `extract_profile_updates` nhưng kèm điểm tin cậy.

    Với mỗi field, lấy ứng viên CUỐI CÙNG trong message có điểm >= `min_score`
    (câu sau thường là ý mới nhất). Ứng viên dưới ngưỡng không che mất ứng viên
    hợp lệ đứng trước trong cùng message.
    """

    out: dict[str, tuple[str, float]] = {}
    for key, value, score in _profile_candidates(message):
        if score >= min_score:
            out[key] = (value, score)
    return out


# --------------------------------------------------------------------------- summary
def _first_sentence(text: str, limit: int = 80) -> str:
    parts = split_sentences(normalize_text(text or ""))
    s = parts[0] if parts else normalize_text(text or "")
    return s if len(s) <= limit else s[: limit - 1].rstrip() + "…"


def summarize_messages(messages: list[dict[str, str]], max_items: int = 6) -> str:
    """TODO CP1: create a compact summary of older messages.

    This can be heuristic text concatenation first.
    Later, you can replace it with an LLM-based summary if desired.
    """

    if not messages:
        return ""
    lines = []
    for msg in messages[-max_items:] if max_items > 0 else []:
        content = msg.get("content", "")
        fact_sentences = [s for s in split_sentences(normalize_text(content))
                          if extract_profile_updates(s)]
        text = " ".join(fact_sentences)[:160] if fact_sentences else _first_sentence(content)
        lines.append(f"{msg.get('role', 'user')}: {text}")
    if not lines:
        lines.append(f"{messages[-1].get('role', 'user')}: {_first_sentence(messages[-1].get('content', ''))}")
    return "\n".join(lines)


# --------------------------------------------------------------------------- C3
@dataclass
class CompactMemoryManager:
    """TODO CP1: implement compact memory for long threads.

    Goal:
    - Keep recent messages in full
    - When the thread grows too large, move older content into a summary
    - Track how many compactions happened for benchmarking
    """

    threshold_tokens: int
    keep_messages: int
    state: dict[str, dict[str, object]] = field(default_factory=dict)
    gist_lines: int = 6
    # B1: phần Facts của summary dùng cùng ngưỡng tin cậy với User.md, để prompt không chứa
    # fact do dự mâu thuẫn với hồ sơ. Mặc định 0.0 = hành vi CP1 cũ (giữ mọi fact).
    min_confidence: float = 0.0

    def _thread(self, thread_id: str) -> dict[str, object]:
        if thread_id not in self.state:
            self.state[thread_id] = {"messages": [], "summary": "", "compactions": 0,
                                     "_facts": {}, "_gist": []}
        return self.state[thread_id]

    def _render(self, facts: dict[str, str], gist: list[str]) -> str:
        parts = []
        if facts:
            parts.append("Facts: " + "; ".join(f"{k}: {v}" for k, v in facts.items()))
        if gist:
            parts.append("Gist:\n" + "\n".join(gist))
        return "\n".join(parts)

    def append(self, thread_id: str, role: str, content: str) -> None:
        # TODO CP1:
        # 1. create thread state if missing
        # 2. append the new message
        # 3. trigger compaction if needed
        st = self._thread(thread_id)
        messages: list = st["messages"]  # type: ignore[assignment]
        messages.append({"role": role, "content": content})

        total = estimate_tokens(st["summary"]) + sum(estimate_tokens(m["content"]) for m in messages)  # type: ignore[arg-type]
        keep = max(0, self.keep_messages)
        if total > self.threshold_tokens and len(messages) > keep:
            if keep == 0:
                old, recent = list(messages), []
            else:
                old, recent = messages[:-keep], messages[-keep:]

            facts: dict[str, str] = st["_facts"]  # type: ignore[assignment]
            for m in old:
                if m["role"] == "user":
                    scored = extract_profile_updates_scored(m["content"], min_score=self.min_confidence)
                    for k, (v, _score) in scored.items():
                        facts[k] = merge_fact(k, facts.get(k), v)

            gist: list[str] = st["_gist"]  # type: ignore[assignment]
            new_gist = summarize_messages(old)
            gist.extend(line for line in new_gist.splitlines() if line)
            st["_gist"] = gist[-self.gist_lines:]

            st["summary"] = self._render(facts, st["_gist"])  # type: ignore[arg-type]
            st["messages"] = list(recent)
            st["compactions"] = int(st["compactions"]) + 1  # type: ignore[arg-type]

    def context(self, thread_id: str) -> dict[str, object]:
        # TODO CP1: return per-thread state with keys like messages, summary, compactions.
        st = self.state.get(thread_id)
        if st is None:
            return {"messages": [], "summary": "", "compactions": 0}
        return {"messages": [dict(m) for m in st["messages"]],  # type: ignore[union-attr]
                "summary": st["summary"], "compactions": st["compactions"]}

    def compaction_count(self, thread_id: str) -> int:
        # TODO CP1: return number of compactions for this thread.
        st = self.state.get(thread_id)
        return int(st["compactions"]) if st else 0  # type: ignore[arg-type]


# --------------------------------------------------------------------------- recall helpers (dùng chung CP2/CP3)
# Bảng dò field từ câu hỏi. Hai agent dùng chung `answer_from_facts`, chỉ khác nguồn fact
# (Baseline: lịch sử thread; Advanced: User.md + summary).
FIELD_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    ("name", ("tên", "là ai")),
    # "còn ở X không?" / "đang ở X không?" cũng là hỏi nơi ở; không dùng "ở" đứng riêng vì quá chung.
    ("location", ("ở đâu", "nơi ở", "sống", "ở chỗ nào", "thành phố", "còn ở", "đang ở")),
    ("profession", ("nghề", "làm gì", "công việc")),
    ("response_style", ("style", "kiểu trả lời", "cách trả lời")),
    ("favorite_drink", ("đồ uống", "uống gì")),
    ("favorite_food", ("món ăn", "ăn gì")),
    ("pet", ("nuôi", "thú cưng")),
    ("interests", ("quan tâm", "sở thích")),
]


def is_question(message: str) -> bool:
    """Tin nhắn có ít nhất một câu hỏi / yêu cầu nhắc lại."""
    sentences = split_sentences(normalize_text(message or "")) or [message or ""]
    return any(_is_question(s) for s in sentences)


def detect_fields(question: str) -> list[str]:
    low = (question or "").lower()
    return [f for f, kws in FIELD_KEYWORDS if any(k in low for k in kws)]


def answer_from_facts(question: str, facts: dict[str, str]) -> str:
    """Trả lời xác định từ dict fact. Không bao giờ chép lại câu hỏi."""
    fields = detect_fields(question) or [f for f in PROFILE_FIELDS if f in facts]
    if not fields:
        return "Mình chưa có thông tin nào về bạn trong cuộc trò chuyện này."
    known = [f for f in fields if facts.get(f)]
    unknown = [f for f in fields if not facts.get(f)]
    # Bỏ dấu câu cuối của giá trị (style lưu cả câu) để không thành "..". khi nối bằng ". "
    parts = [f"{PROFILE_FIELDS[f]}: {facts[f].rstrip(' .!;')}" for f in known]
    if unknown:
        parts.append("Mình chưa có thông tin về "
                     + ", ".join(PROFILE_FIELDS[f].lower() for f in unknown)
                     + " trong cuộc trò chuyện này")
    return ". ".join(parts) + "."
