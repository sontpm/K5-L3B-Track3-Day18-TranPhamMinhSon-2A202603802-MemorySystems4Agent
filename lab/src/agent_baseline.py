from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from config import LabConfig, load_config
from memory_store import (
    answer_from_facts,
    estimate_tokens,
    extract_profile_updates,
)
from model_provider import build_chat_model


@dataclass
class SessionState:
    messages: list[dict[str, str]] = field(default_factory=list)
    token_usage: int = 0
    prompt_tokens_processed: int = 0


class BaselineAgent:
    """Agent A (Baseline): within-thread memory only, no persistent `User.md`."""

    def __init__(self, config: LabConfig | None = None, force_offline: bool = False) -> None:
        self.config = config or load_config()
        self.force_offline = force_offline
        self.sessions: dict[str, SessionState] = {}
        self.langchain_agent = None

    def reply(self, user_id: str, thread_id: str, message: str) -> dict[str, Any]:
        """Return baseline reply and token accounting for `thread_id` (ignores cross-thread history)."""

        del user_id  # Baseline does not carry user memory across threads.
        return self._reply_offline(thread_id, message)

    def token_usage(self, thread_id: str) -> int:
        """Return cumulative user + assistant token estimate for `thread_id`."""

        session = self.sessions.get(thread_id)
        return session.token_usage if session else 0

    def prompt_token_usage(self, thread_id: str) -> int:
        """Return cumulative prompt context tokens processed across turns of `thread_id`."""

        session = self.sessions.get(thread_id)
        return session.prompt_tokens_processed if session else 0

    def compaction_count(self, thread_id: str) -> int:
        # Baseline has no compact memory.
        return 0

    def memory_file_size(self, user_id: str) -> int:
        # Baseline has no persistent memory file, so memory growth is always 0.
        return 0

    def _reply_offline(self, thread_id: str, message: str) -> dict[str, Any]:
        """Run deterministic offline baseline using only messages inside `thread_id`."""

        session = self.sessions.setdefault(thread_id, SessionState())
        session.messages.append({"role": "user", "content": message})

        # Full thread history + current user message (once) represents the context passed to the model.
        turn_prompt = sum(estimate_tokens(m["content"]) for m in session.messages)

        # Build facts strictly from messages within this single thread.
        thread_facts: dict[str, str] = {}
        for msg in session.messages:
            if msg["role"] == "user":
                thread_facts.update(extract_profile_updates(msg["content"]))

        reply_text = answer_from_facts(
            message=message,
            facts=thread_facts,
            empty_reply="Mình chưa có thông tin về câu hỏi này trong phiên hiện tại.",
            ack_reply="Mình đã ghi nhận trong phiên hiện tại.",
        )

        session.messages.append({"role": "assistant", "content": reply_text})
        session.prompt_tokens_processed += turn_prompt
        session.token_usage += estimate_tokens(message) + estimate_tokens(reply_text)

        return {
            "response": reply_text,
            "prompt_tokens": turn_prompt,
            "mode": "offline",
        }

    def _maybe_build_langchain_agent(self):
        """TUỲ CHỌN (bonus live mode) — không sử dụng trong bài làm offline."""

        raise NotImplementedError
