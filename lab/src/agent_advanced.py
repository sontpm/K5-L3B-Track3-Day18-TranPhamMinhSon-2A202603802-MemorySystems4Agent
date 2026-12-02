from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from config import LabConfig, load_config
from memory_store import (
    CompactMemoryManager,
    UserProfileStore,
    answer_from_facts,
    estimate_tokens,
    extract_profile_updates,
)
from model_provider import build_chat_model


@dataclass
class AgentContext:
    user_id: str
    memory_path: str


class AdvancedAgent:
    """Agent B (Advanced): within-session memory + persistent `User.md` + compact memory."""

    def __init__(self, config: LabConfig | None = None, force_offline: bool = False) -> None:
        self.config = config or load_config()
        self.force_offline = force_offline
        self.profile_store = UserProfileStore(self.config.state_dir / "profiles")
        self.compact_memory = CompactMemoryManager(
            threshold_tokens=self.config.compact_threshold_tokens,
            keep_messages=self.config.compact_keep_messages,
        )
        self.thread_tokens: dict[str, int] = {}
        self.thread_prompt_tokens: dict[str, int] = {}
        self._thread_scopes: dict[str, set[str]] = {}
        self.langchain_agent = None

    @staticmethod
    def _scope_thread(user_id: str, thread_id: str) -> str:
        """Scope compact memory keys by user_id so different users never share a thread context."""

        return f"{user_id}::{thread_id}"

    def reply(self, user_id: str, thread_id: str, message: str) -> dict[str, Any]:
        """Route to deterministic offline advanced memory pipeline."""

        return self._reply_offline(user_id, thread_id, message)

    def token_usage(self, thread_id: str) -> int:
        """Return cumulative user + assistant token estimate for `thread_id`."""

        return self.thread_tokens.get(thread_id, 0)

    def prompt_token_usage(self, thread_id: str) -> int:
        """Return cumulative prompt context tokens processed across turns of `thread_id`."""

        return self.thread_prompt_tokens.get(thread_id, 0)

    def memory_file_size(self, user_id: str) -> int:
        """Return persistent `User.md` size in bytes for `user_id`."""

        return self.profile_store.file_size(user_id)

    def compaction_count(self, thread_id: str) -> int:
        """Return total compactions for `thread_id` across user-scoped threads."""

        scopes = self._thread_scopes.get(thread_id)
        if not scopes:
            return 0
        return sum(self.compact_memory.compaction_count(scoped) for scoped in scopes)

    def _reply_offline(self, user_id: str, thread_id: str, message: str) -> dict[str, Any]:
        """Extract facts -> persist User.md -> append compact memory -> measure prompt -> answer -> account tokens."""

        updates = extract_profile_updates(message)
        if updates:
            self.profile_store.upsert_facts(user_id, updates)

        scoped = self._scope_thread(user_id, thread_id)
        self._thread_scopes.setdefault(thread_id, set()).add(scoped)
        self.compact_memory.append(scoped, "user", message)

        turn_prompt = self._estimate_prompt_context_tokens(user_id, thread_id)
        reply_text = self._offline_response(user_id, thread_id, message)

        self.compact_memory.append(scoped, "assistant", reply_text)
        self.thread_prompt_tokens[thread_id] = self.thread_prompt_tokens.get(thread_id, 0) + turn_prompt
        self.thread_tokens[thread_id] = (
            self.thread_tokens.get(thread_id, 0)
            + estimate_tokens(message)
            + estimate_tokens(reply_text)
        )

        return {
            "response": reply_text,
            "prompt_tokens": turn_prompt,
            "mode": "offline",
        }

    def _estimate_prompt_context_tokens(self, user_id: str, thread_id: str) -> int:
        """Estimate prompt tokens for one turn: `User.md` + compact summary + kept recent messages."""

        profile_text = self.profile_store.read_text(user_id)
        ctx = self.compact_memory.context(self._scope_thread(user_id, thread_id))
        summary = str(ctx.get("summary", ""))
        messages: list[dict[str, str]] = ctx.get("messages", [])  # type: ignore[assignment]
        return (
            estimate_tokens(profile_text)
            + estimate_tokens(summary)
            + sum(estimate_tokens(m["content"]) for m in messages)
        )

    def _offline_response(self, user_id: str, thread_id: str, message: str) -> str:
        """Generate a deterministic response using persisted `User.md` facts (and thread fallback)."""

        facts = self.profile_store.read_facts(user_id)
        ctx = self.compact_memory.context(self._scope_thread(user_id, thread_id))
        # Fall back to facts inside compact recent messages if User.md didn't capture a transient detail.
        merged_facts: dict[str, str] = {}
        for msg in ctx.get("messages", []):  # type: ignore[union-attr]
            if msg.get("role") == "user":
                merged_facts.update(extract_profile_updates(msg.get("content", "")))
        merged_facts.update(facts)

        has_profile = bool(facts)
        ack = "Mình đã cập nhật hồ sơ của bạn." if has_profile else "Mình đã ghi nhận trong phiên hiện tại."
        return answer_from_facts(
            message=message,
            facts=merged_facts,
            empty_reply="Mình chưa có thông tin này trong hồ sơ của bạn.",
            ack_reply=ack,
        )

    def _maybe_build_langchain_agent(self):
        """TUỲ CHỌN (bonus live mode) — không sử dụng trong bài làm offline."""

        raise NotImplementedError
