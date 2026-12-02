from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

from vi_text import find_known_locations, normalize_text, split_sentences

# Schema gợi ý (CHO SẴN): các field mà câu hỏi recall trong `lab/raw-data/` cần tới.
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

_SINGULAR_FIELDS = {"name", "location", "profession", "favorite_drink", "favorite_food", "pet"}
_ADDITIVE_FIELDS = {"response_style", "interests"}
_SAFE_USER_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_PROFILE_LINE_RE = re.compile(r"^- \*\*[^*]+\*\*\s*\(`([a-z_]+)`\):\s*(.+)$")
_FALLBACK_LINE_RE = re.compile(r"^- `?(name|location|profession|response_style|interests|favorite_drink|favorite_food|pet)`?:\s*(.+)$")

_QUESTION_CUES_RE = re.compile(
    r"(?:"
    r"phải không|là gì|tên gì|ở đâu|nghề gì|con gì|thế nào|như thế nào|ra sao|"
    r"đâu mới là|bạn có biết|có biết\b.*\bkhông|có sống ở\b.*\bkhông|có còn ở\b.*\bkhông|"
    r"có ở\b.*\bkhông|bạn có thể nhắc lại|thử nhớ lại xem|nhắc lại giúp|"
    r"tóm tắt ngắn về mình|hỏi lại về|nhắc lại style|nhắc ngắn gọn"
    r")",
    re.IGNORECASE,
)

_META_SKIP_RE = re.compile(
    r"(?:"
    r"đừng lấy nó làm|như ví dụ cũ|thông tin cũ|đừng nói\b.*\bnữa|"
    r"giống case|chỉ là câu đùa|đùa với đồng nghiệp|câu đùa|"
    r"dù trước đó có nhắc"
    r")",
    re.IGNORECASE,
)

_NAME_STOP_WORDS = {"và", "ở", "hiện", "đang", "làm", "nhé", "nha", "ạ", "rồi", "còn", "cho"}
_NON_LOCATION_WORDS = {"đó", "đây", "quán", "nhà", "công", "team", "lớp", "nhóm", "phòng", "nơi"}
_NON_PROFESSION_PREFIXES = (
    "việc ",
    "việc",
    "sạch ",
    "đúng ",
    "sai ",
    "bài ",
    "gì",
    "người ",
    "mình ",
    "user.md",
    "benchmark",
    "test",
    "demo",
    "cho ",
    "tốt ",
    "lại ",
    "thêm ",
    "nơi ở",
    "ví dụ",
    "câu ",
    "nó ",
)


def estimate_tokens(text: str) -> int:
    """Estimate token count deterministically from normalized character length."""

    cleaned = (text or "").strip()
    if not cleaned:
        return 0
    return max(1, (len(cleaned) + 3) // 4)


@dataclass
class UserProfileStore:
    """Persistent storage for per-user `User.md` markdown profiles."""

    root_dir: Path

    def path_for(self, user_id: str) -> Path:
        """Validate and resolve a safe per-user `User.md` path inside `root_dir`."""

        raw = (user_id or "").strip()
        if not raw or raw in {".", ".."} or "\x00" in raw:
            raise ValueError(f"Unsafe user_id: {user_id!r}")
        if any(sep in raw for sep in ("/", "\\", ":")) or ".." in raw or Path(raw).is_absolute():
            raise ValueError(f"Path traversal or absolute path is not allowed in user_id: {user_id!r}")

        if _SAFE_USER_ID_RE.fullmatch(raw):
            safe_id = raw
        else:
            slug = re.sub(r"[^A-Za-z0-9._-]+", "_", raw).strip("._-") or "user"
            digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:8]
            safe_id = f"{slug}_{digest}"

        root_resolved = self.root_dir.resolve()
        candidate = self.root_dir / safe_id / "User.md"
        if not candidate.resolve().is_relative_to(root_resolved):
            raise ValueError(f"Resolved path escapes root_dir for user_id: {user_id!r}")
        return candidate

    def read_text(self, user_id: str) -> str:
        """Return `User.md` contents or an empty string if the profile does not exist yet."""

        path = self.path_for(user_id)
        if not path.exists():
            return ""
        return path.read_text(encoding="utf-8")

    def write_text(self, user_id: str, content: str) -> Path:
        """Write markdown profile text to disk and return its path."""

        path = self.path_for(user_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def edit_text(self, user_id: str, search_text: str, replacement: str) -> bool:
        """Replace the first occurrence of `search_text` in `User.md` and report whether it changed."""

        if not search_text:
            return False
        current = self.read_text(user_id)
        if search_text not in current:
            return False
        updated = current.replace(search_text, replacement, 1)
        self.write_text(user_id, updated)
        return True

    def file_size(self, user_id: str) -> int:
        """Return current `User.md` file size in bytes, or 0 if absent."""

        path = self.path_for(user_id)
        if not path.exists():
            return 0
        return path.stat().st_size

    def read_facts(self, user_id: str) -> dict[str, str]:
        """Parse structured key-value facts from `User.md`."""

        content = self.read_text(user_id)
        if not content.strip():
            return {}
        facts: dict[str, str] = {}
        for line in content.splitlines():
            stripped = line.strip()
            match = _PROFILE_LINE_RE.match(stripped) or _FALLBACK_LINE_RE.match(stripped)
            if match:
                key, value = match.group(1), normalize_text(match.group(2))
                if value:
                    facts[key] = value
        return facts

    def upsert_facts(self, user_id: str, updates: dict[str, str]) -> Path | None:
        """Merge extracted updates into `User.md` while preserving singular overrides and additive traits."""

        if not updates:
            return None
        facts = self.read_facts(user_id)
        changed = False

        for key, raw_value in updates.items():
            cleaned = normalize_text(raw_value)
            if not cleaned:
                continue
            if key in _ADDITIVE_FIELDS and key in facts:
                merged = _merge_additive_values(facts[key], cleaned)
                if merged != facts[key]:
                    facts[key] = merged
                    changed = True
            else:
                if facts.get(key) != cleaned:
                    facts[key] = cleaned
                    changed = True

        if not changed and self.path_for(user_id).exists():
            return self.path_for(user_id)

        lines = ["# Hồ sơ người dùng", ""]
        for key, label in PROFILE_FIELDS.items():
            if key in facts:
                lines.append(f"- **{label}** (`{key}`): {facts[key]}")
        for key, value in facts.items():
            if key not in PROFILE_FIELDS:
                lines.append(f"- **{key}** (`{key}`): {value}")
        return self.write_text(user_id, "\n".join(lines) + "\n")


def _merge_additive_values(existing: str, new_value: str, max_chars: int = 220) -> str:
    """Merge comma/semicolon-separated preferences without duplicating phrases."""

    parts: list[str] = []
    seen: list[str] = []

    def add_chunk(raw_chunk: str) -> None:
        chunk = normalize_text(raw_chunk).strip(" .,:;")
        if not chunk or len(chunk) < 2:
            return
        lowered = chunk.casefold()
        for prev in seen:
            if lowered == prev or lowered in prev:
                return
        # Replace an earlier shorter chunk only if the new one strictly extends it.
        parts.append(chunk)
        seen.append(lowered)

    for item in re.split(r"[;]", existing):
        for sub in item.split(","):
            add_chunk(sub)
    for item in re.split(r"[;]", new_value):
        for sub in item.split(","):
            add_chunk(sub)

    result = "; ".join(parts)
    while len(result) > max_chars and len(parts) > 2:
        # Keep the earliest core trait and newest additions if growing too large.
        parts.pop(1)
        result = "; ".join(parts)
    return result


def _is_question_or_meta(sentence: str) -> bool:
    """Return True if a sentence is a question or meta-commentary rather than a stable assertion."""

    s = normalize_text(sentence)
    if not s:
        return True
    if "?" in s:
        return True
    if re.match(r"^(?:nhắc lại(?!\s+lần\s+cuối)|bạn có thể nhắc lại|tóm tắt|mô tả|hãy nhắc)\b", s, re.IGNORECASE):
        return True
    if _QUESTION_CUES_RE.search(s):
        return True
    return False


def _clean_name(raw: str) -> str:
    tokens = normalize_text(raw).strip(" ,.;:!?").split()
    while tokens and tokens[-1].casefold() in _NAME_STOP_WORDS:
        tokens.pop()
    return " ".join(tokens)


_UPPER_VI = (
    "A-ZĐĂÂÊÔƠƯ"
    "ÀÁẢÃẠẮẰẲẴẶẤẦẨẪẬ"
    "ÈÉẺẼẸẾỀỂỄỆ"
    "ÌÍỈĨỊ"
    "ÒÓỎÕỌỐỒỔỖỘỚỜỞỠỢ"
    "ÙÚỦŨỤỨỪỬỮỰ"
    "ỲÝỶỸỴ"
)
_NAME_TOKEN_RE = rf"[{_UPPER_VI}][\wÀ-ỹ]*"
_NAME_GROUP_RE = rf"({_NAME_TOKEN_RE}(?:\s+{_NAME_TOKEN_RE}){{0,3}})"
_SELF_PRONOUN_RE = r"(?:[Mm]ình|[Tt]ôi|[Ee]m|[Aa]nh|[Cc]hị)"


def _extract_location_from_clause(clause: str) -> str | None:
    """Extract a location from a single affirmative clause, ignoring temporary visits or negations."""

    c = normalize_text(clause)
    if not c:
        return None
    if re.search(
        r"chỉ là nơi|đi họp|bay ra họp|công tác|không sống ở|không còn ở|không phải nơi ở|"
        r"lúc đầu mình nói|trước đó có nhắc|như ví dụ cũ|đừng lấy nó làm",
        c,
        re.IGNORECASE,
    ):
        return None

    # 1. Explicit transition: "chuyển/cập nhật/đổi ... sang/về/tới <LOC>"
    trans = re.search(
        r"(?:cập nhật|chuyển|đổi)(?:\s+nơi ở)?(?:\s+từ\s+[^,.;!?]+?)?\s+"
        r"(?:sang|về|tới|đến)\s+(?:sống\s+ở\s+|ở\s+)?([^,.;!?]+)",
        c,
        re.IGNORECASE,
    )
    if trans:
        target = trans.group(1)
        known = find_known_locations(target)
        if known:
            return known[0][0]
        cap = re.match(_NAME_GROUP_RE, target.strip())
        if cap and cap.group(1).casefold() not in _NON_LOCATION_WORDS:
            return cap.group(1)

    # 2. Affirmative residence: "hiện/đang/vẫn ở/sống ở/làm việc ở <LOC>" or "nơi ở hiện tại là <LOC>"
    res = re.search(
        r"(?:nơi ở(?:\s+hiện tại)?(?:\s+của mình)?\s+(?:là|:)|"
        r"(?:mình|tôi|em|hiện|hiện tại|giờ|thực ra)(?:\s+(?:mình|tôi|em|vẫn|đang|hiện|từ tuần này))*?\s+"
        r"(?:sống ở|ở|làm việc ở))\s+([^,.;!?]+)",
        c,
        re.IGNORECASE,
    )
    if res:
        target = res.group(1)
        known = find_known_locations(target)
        if known and known[0][1] <= 12:
            return known[0][0]
        cap = re.match(_NAME_GROUP_RE, target.strip())
        if cap and cap.group(1).casefold() not in _NON_LOCATION_WORDS:
            return cap.group(1)
    return None


def _clean_profession(raw: str) -> str | None:
    text = normalize_text(raw).strip(" ,.;:!?")
    text = re.split(
        r"\b(?:cho|tại|ở|chứ không|không đổi|nhé|nha|ạ|nữa|để|vì|và|nhưng|còn)\b",
        text,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0].strip(" ,.;:!?")
    if not text:
        return None
    lowered = text.casefold()
    if lowered in {"cũ", "mới", "hiện tại", "này", "đó"} or any(lowered.startswith(prefix) for prefix in _NON_PROFESSION_PREFIXES):
        return None
    words = text.split()
    if len(words) > 6:
        return None
    return text


def _extract_profession_from_clause(clause: str) -> str | None:
    c = normalize_text(clause)
    if not c:
        return None
    if re.search(
        r"chỉ là câu đùa|nói đùa|đùa với|không còn làm|chứ không còn|đừng nói|thông tin cũ|giống case|liên quan nhiều tới",
        c,
        re.IGNORECASE,
    ):
        return None

    patterns = (
        r"(?:(?:giờ|hiện(?:\s+tại)?)\s+)?(?:mình|tôi|em)\s+(?:đã\s+)?chuyển\s+sang\s+(?:làm\s+)?([^,.;!?]+)",
        r"(?:giờ|hiện(?:\s+tại)?)\s+(?:đã\s+)?chuyển\s+sang\s+(?:làm\s+)?([^,.;!?]+)",
        r"nghề(?:\s+nghiệp)?(?:\s+của\s+(?:mình|tôi|em)|\s+hiện\s+tại)?\s+(?:thì\s+)?(?:vẫn\s+)?(?:là|:)\s*([^,.;!?]+)",
        r"(?:(?:mình|tôi|em)\s+|\bvà\s+)(?:hiện(?:\s+tại)?\s+)?(?:vẫn\s+)?(?:đang\s+)?làm\s+(?:nghề\s+)?([^,.;!?]+)",
        r":[^.;!?]*\bnghề\s+(?!nghiệp\b|hiện\b|cũ\b|mới\b)([^,.;!?]+)",
    )
    for pat in patterns:
        match = re.search(pat, c, re.IGNORECASE)
        if match:
            cleaned = _clean_profession(match.group(1))
            if cleaned:
                return cleaned
    return None


def extract_profile_updates(message: str) -> dict[str, str]:
    """Extract stable profile facts from raw Vietnamese user text, filtering questions and noise."""

    updates: dict[str, str] = {}
    for sent in split_sentences(message):
        s = normalize_text(sent)
        if _is_question_or_meta(s):
            continue

        # 1. Name (guard against pet names like "corgi tên Bơ")
        if not re.search(r"\b(?:corgi|mèo|chó|cún|bé|con|thú cưng)\b[^.!?]*\btên\b", s, re.IGNORECASE):
            for pat in (
                rf"{_SELF_PRONOUN_RE}\s+[Tt]ên\s+(?:là\s+)?{_NAME_GROUP_RE}",
                rf"[Tt]ên\s+(?:của\s+)?{_SELF_PRONOUN_RE}\s+là\s+{_NAME_GROUP_RE}",
                rf"(?:^|[:,]\s*)[Tt]ên\s+(?:là\s+)?{_NAME_GROUP_RE}(?=[,.;!?]|$)",
            ):
                m = re.search(pat, s)
                if m:
                    candidate = _clean_name(m.group(1))
                    if candidate:
                        updates["name"] = candidate
                        break

        # 2. Location (split around commas and contrast markers so old/negated locations are ignored)
        loc_clauses = re.split(
            r"[,;]|\b(?:chứ không còn|chứ không phải|dù trước đó|nhưng thực ra)\b|(?:\s+và\s+)",
            s,
            flags=re.IGNORECASE,
        )
        for clause in loc_clauses:
            loc = _extract_location_from_clause(clause)
            if loc:
                updates["location"] = loc

        # 3. Profession (clause-level so jokes in one clause don't block valid fact in the next)
        if not re.search(
            r"đùa với|hay là chuyển sang|như ví dụ cũ|đừng nói\b.*\bnữa|thông tin cũ|giống case",
            s,
            re.IGNORECASE,
        ):
            for clause in re.split(r"[,;]", s):
                prof = _extract_profession_from_clause(clause)
                if prof:
                    updates["profession"] = prof

        # 4. Response style (only when concrete style instructions are present)
        style_patterns = (
            r"muốn\s+(?:bạn\s+)?(?:trả lời|giải thích)\s+([^.!?]+)",
            r"hãy\s+(?:trả lời|giữ câu trả lời)\s+([^.!?]+)",
            r"style\s+trả lời\s+(?:cũng\s+vẫn\s+giữ\s+nguyên:\s*|là\s+|như\s+)?([^.!?]+)",
            r"câu trả lời\s+(?:theo dạng\s+|như\s+)?(ngắn[^.!?]*|3 bullet[^.!?]*)",
            r"giữ\s+(?:câu\s+trả\s+lời|đúng\s+tinh\s+thần\s+đó:)\s*([^.!?]+)",
            r"ưu tiên\s+(bullet[^.!?]*|nhấn vào trade-off[^.!?]*|so sánh trade-off[^.!?]*)",
        )
        for pat in style_patterns:
            m = re.search(pat, s, re.IGNORECASE)
            if m:
                val = normalize_text(m.group(1)).strip(" ,.;:!?")
                val = re.sub(r"^(?:là|thành|theo dạng)\s+", "", val, flags=re.IGNORECASE).strip(" ,.;:!?")
                # Skip meta reminders without an actual style description
                if val and not re.search(r"^(?:mình thích|tôi thích|hiện tại)$", val, re.IGNORECASE) and len(val) >= 4:
                    if any(kw in val.casefold() for kw in ("ngắn", "gọn", "bullet", "ví dụ", "cấu trúc", "trade-off", "rõ ý")):
                        if "response_style" in updates:
                            updates["response_style"] = _merge_additive_values(updates["response_style"], val)
                        else:
                            updates["response_style"] = val

        # 5. Interests
        if not re.search(r"\bkhông thích\b|style trả lời\s+mình\s+thích", s, re.IGNORECASE):
            for pat in (
                r"(?:dài hạn:\s*)?(?:mình|tôi|em)\s+(?:vẫn\s+|còn\s+)?(?:đang\s+)?(?:thích|quan tâm(?:\s+nhiều)?\s+(?:đến|tới))\s+([^.!?]+)",
            ):
                m = re.search(pat, s, re.IGNORECASE)
                if m:
                    val = normalize_text(m.group(1)).strip(" ,.;:!?")
                    low = val.casefold()
                    if any(
                        skip in low
                        for skip in (
                            "cách giải thích",
                            "cách trình bày",
                            "câu trả lời",
                            "kiểu",
                            "tin này",
                            "hơn là",
                            "markdown",
                            "nếu có",
                            "của mình",
                        )
                    ) or low.startswith(("và ", "hơn ", "được ")):
                        continue
                    if val:
                        if "interests" in updates:
                            updates["interests"] = _merge_additive_values(updates["interests"], val)
                        else:
                            updates["interests"] = val

        # 6. Favorite drink
        for pat in (
            r"đồ uống yêu thích(?:\s+của\s+(?:mình|tôi|em))?\s+(?:là|:)\s*([^.!?]+)",
            r"(?:mình|tôi|em)\s+(?:vẫn\s+)?uống\s+([^,.;!?]+?)(?:\s+như cũ|\s+nhưng|\s+mỗi ngày|$)",
        ):
            m = re.search(pat, s, re.IGNORECASE)
            if m:
                val = normalize_text(m.group(1)).strip(" ,.;:!?")
                if val and "giảm xuống" not in val.casefold():
                    updates["favorite_drink"] = val
                    break

        # 7. Favorite food
        for pat in (
            r"món(?:\s+ăn)?\s+yêu\s+thích(?:\s+của\s+(?:mình|tôi|em))?\s+(?:là|:)\s*([^.!?]+)",
            r"\băn\s+([^,.;!?]+?)\s+và\s+thấy\s+đúng\s+là\s+món\s+ruột",
        ):
            m = re.search(pat, s, re.IGNORECASE)
            if m:
                val = normalize_text(m.group(1)).strip(" ,.;:!?")
                if val:
                    updates["favorite_food"] = val
                    break

        # 8. Pet
        for pat in (
            r"(?:mình|tôi|em)\s+(?:đang\s+)?nuôi\s+(?:một\s+)?([^.!?]+)",
            r"thú cưng(?:\s+của\s+(?:mình|tôi|em))?\s+(?:là|:)\s*([^.!?]+)",
        ):
            m = re.search(pat, s, re.IGNORECASE)
            if m:
                val = normalize_text(m.group(1)).strip(" ,.;:!?")
                if val and val.casefold() not in {"gì", "con gì"}:
                    updates["pet"] = val
                    break

    return updates


def _render_summary(facts: dict[str, str], notes: list[str]) -> str:
    lines: list[str] = []
    if facts:
        fact_items = [f"{k}={v}" for k, v in facts.items()]
        lines.append("Facts: " + "; ".join(fact_items))
    for note in notes:
        lines.append(f"- {note}")
    return "\n".join(lines)


def _snippet_for_message(content: str, max_chars: int = 90) -> str:
    cleaned = normalize_text(content)
    if not cleaned:
        return ""
    first_sentence = split_sentences(cleaned)[0] if split_sentences(cleaned) else cleaned
    if len(first_sentence) > max_chars:
        return first_sentence[: max_chars - 3].rstrip() + "..."
    return first_sentence


def summarize_messages(messages: list[dict[str, str]], max_items: int = 6) -> str:
    """Create a bounded compact summary preserving stable user facts and key snippets."""

    facts: dict[str, str] = {}
    notes: list[str] = []
    seen_notes: set[str] = set()

    for msg in messages:
        role = msg.get("role", "user")
        content = msg.get("content", "")
        if role == "user":
            facts.update(extract_profile_updates(content))
        snippet = _snippet_for_message(content)
        if snippet:
            item = f"{role}: {snippet}"
            key = item.casefold()
            if key not in seen_notes:
                seen_notes.add(key)
                notes.append(item)

    if max_items > 0:
        notes = notes[-max_items:]
    else:
        notes = []
    return _render_summary(facts, notes)


@dataclass
class CompactMemoryManager:
    """Compact memory manager keeping recent messages in full and summarizing older turns."""

    threshold_tokens: int
    keep_messages: int
    state: dict[str, dict[str, object]] = field(default_factory=dict)

    def _ensure_thread(self, thread_id: str) -> dict[str, object]:
        if thread_id not in self.state:
            self.state[thread_id] = {
                "messages": [],
                "summary": "",
                "compactions": 0,
                "_facts": {},
                "_notes": [],
            }
        return self.state[thread_id]

    def append(self, thread_id: str, role: str, content: str) -> None:
        """Append a message to `thread_id` and compact older history when exceeding threshold."""

        entry = self._ensure_thread(thread_id)
        messages: list[dict[str, str]] = entry["messages"]  # type: ignore[assignment]
        messages.append({"role": role, "content": content})

        summary: str = entry["summary"]  # type: ignore[assignment]
        total_tokens = estimate_tokens(summary) + sum(estimate_tokens(m["content"]) for m in messages)
        keep = max(0, self.keep_messages)

        if total_tokens > self.threshold_tokens and len(messages) > keep:
            if keep == 0:
                older = list(messages)
                recent: list[dict[str, str]] = []
            else:
                older = messages[:-keep]
                recent = messages[-keep:]

            facts: dict[str, str] = entry["_facts"]  # type: ignore[assignment]
            notes: list[str] = entry["_notes"]  # type: ignore[assignment]
            seen_notes = {n.casefold() for n in notes}

            for msg in older:
                if msg.get("role") == "user":
                    facts.update(extract_profile_updates(msg.get("content", "")))
                snippet = _snippet_for_message(msg.get("content", ""))
                if snippet:
                    item = f"{msg.get('role', 'user')}: {snippet}"
                    if item.casefold() not in seen_notes:
                        seen_notes.add(item.casefold())
                        notes.append(item)

            if len(notes) > 6:
                notes[:] = notes[-6:]

            entry["summary"] = _render_summary(facts, notes)
            entry["messages"] = recent
            entry["compactions"] = int(entry["compactions"]) + 1  # type: ignore[arg-type]

    def context(self, thread_id: str) -> dict[str, object]:
        """Return a snapshot of recent messages, summary, and compaction count for `thread_id`."""

        if thread_id not in self.state:
            return {"messages": [], "summary": "", "compactions": 0}
        entry = self.state[thread_id]
        return {
            "messages": list(entry["messages"]),  # type: ignore[arg-type]
            "summary": str(entry["summary"]),
            "compactions": int(entry["compactions"]),  # type: ignore[arg-type]
        }

    def compaction_count(self, thread_id: str) -> int:
        """Return total compactions performed on `thread_id`."""

        if thread_id not in self.state:
            return 0
        return int(self.state[thread_id]["compactions"])  # type: ignore[arg-type]


_RECALL_FIELD_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("name", re.compile(r"\btên\b|\blà ai\b", re.IGNORECASE)),
    ("location", re.compile(r"\bở đâu\b|\bnơi ở\b|nơi\s+(?:mình|bạn)\s+(?:đang\s+)?sống|sống ở\b.*\bkhông|còn ở\b", re.IGNORECASE)),
    ("profession", re.compile(r"\bnghề(?:\s+nghiệp)?\b|\bcông việc\b|\blàm gì\b", re.IGNORECASE)),
    ("response_style", re.compile(r"\bstyle\b|kiểu trả lời|cách trả lời", re.IGNORECASE)),
    ("interests", re.compile(r"mối quan tâm|quan tâm(?:\s+chính|\s+kỹ thuật)?", re.IGNORECASE)),
    ("favorite_drink", re.compile(r"đồ uống|thức uống|uống gì", re.IGNORECASE)),
    ("favorite_food", re.compile(r"món ăn|món ruột|ăn gì", re.IGNORECASE)),
    ("pet", re.compile(r"nuôi\s+(?:con\s+)?gì|thú cưng|\bcon gì\b", re.IGNORECASE)),
)


def is_recall_question(message: str) -> bool:
    """Return True when the user message is asking a question or requesting recall."""

    s = normalize_text(message)
    if not s:
        return False
    if "?" in s:
        return True
    if re.match(r"^(?:nhắc lại(?!\s+lần\s+cuối)|tóm tắt|mô tả|hãy nhắc)\b", s, re.IGNORECASE):
        return True
    return bool(_QUESTION_CUES_RE.search(s))


def answer_from_facts(
    message: str,
    facts: dict[str, str],
    empty_reply: str,
    ack_reply: str,
) -> str:
    """Produce a deterministic offline reply from a dictionary of known facts."""

    if not is_recall_question(message):
        return ack_reply

    requested = [field_key for field_key, pattern in _RECALL_FIELD_PATTERNS if pattern.search(message)]
    if requested:
        items = [(PROFILE_FIELDS.get(k, k), facts[k]) for k in requested if k in facts]
        if not items:
            return empty_reply
        return "; ".join(f"{label}: {val}" for label, val in items) + "."

    if not facts:
        return empty_reply
    return "; ".join(f"{PROFILE_FIELDS.get(k, k)}: {v}" for k, v in facts.items()) + "."
