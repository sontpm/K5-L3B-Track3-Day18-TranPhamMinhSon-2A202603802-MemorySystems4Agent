from __future__ import annotations

import dataclasses
import json
import tempfile
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tabulate import tabulate

from agent_advanced import AdvancedAgent
from agent_baseline import BaselineAgent
from config import load_config


@dataclass
class BenchmarkRow:
    agent_name: str
    agent_tokens_only: int
    prompt_tokens_processed: int
    recall_score: float
    response_quality: float
    memory_growth_bytes: int
    compactions: int


def _norm(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text or "").casefold().split())


def load_conversations(path: Path) -> list[dict[str, Any]]:
    """Read JSON benchmark conversations from disk."""

    return json.loads(Path(path).read_text(encoding="utf-8"))


def recall_points(answer: str, expected: list[str]) -> float:
    """Return 1.0 if all expected substrings appear, 0.5 if partial, 0.0 if none or empty expected."""

    if not expected:
        return 0.0
    norm_answer = _norm(answer)
    hits = sum(1 for item in expected if _norm(item) in norm_answer)
    if hits == len(expected):
        return 1.0
    if hits > 0:
        return 0.5
    return 0.0


def heuristic_quality(answer: str, expected: list[str]) -> float:
    """Lightweight deterministic heuristic quality score in [0, 5] for offline simulation."""

    cleaned = " ".join((answer or "").split())
    if not cleaned:
        return 0.0

    norm_answer = _norm(cleaned)
    coverage = 0.0
    if expected:
        hits = sum(1 for item in expected if _norm(item) in norm_answer)
        coverage = 3.5 * (hits / len(expected))

    conciseness = 1.0 if 10 <= len(cleaned) <= 400 else 0.5
    refusal_cues = ("chưa có thông tin", "không biết", "không nhớ")
    directness = 0.0 if any(cue in norm_answer for cue in refusal_cues) else 0.5

    total = max(0.0, min(5.0, coverage + conciseness + directness))
    return round(total, 2)


def run_agent_benchmark(agent_name: str, agent, conversations: list[dict[str, Any]], config) -> BenchmarkRow:
    """Evaluate one agent over `conversations` using a fresh thread for every recall question."""

    del config
    all_threads: list[str] = []
    initial_sizes: dict[str, int] = {}
    recall_scores: list[float] = []
    quality_scores: list[float] = []

    for conv_idx, conv in enumerate(conversations):
        user_id = conv["user_id"]
        if user_id not in initial_sizes:
            initial_sizes[user_id] = int(agent.memory_file_size(user_id))

        train_thread = f"{agent_name}-train-{conv['id']}-{conv_idx}"
        all_threads.append(train_thread)
        for turn in conv.get("turns", []):
            agent.reply(user_id, train_thread, turn)

        for q_idx, question_item in enumerate(conv.get("recall_questions", [])):
            recall_thread = f"{agent_name}-recall-{conv['id']}-{conv_idx}-{q_idx}"
            all_threads.append(recall_thread)
            result = agent.reply(user_id, recall_thread, question_item["question"])
            answer = str(result.get("response", ""))
            expected = list(question_item.get("expected_contains", []))
            recall_scores.append(recall_points(answer, expected))
            quality_scores.append(heuristic_quality(answer, expected))

    agent_tokens_only = sum(int(agent.token_usage(t)) for t in all_threads)
    prompt_tokens_processed = sum(int(agent.prompt_token_usage(t)) for t in all_threads)
    compactions = sum(int(agent.compaction_count(t)) for t in all_threads)
    memory_growth_bytes = sum(
        max(0, int(agent.memory_file_size(uid)) - init_size)
        for uid, init_size in initial_sizes.items()
    )

    avg_recall = round(sum(recall_scores) / len(recall_scores), 4) if recall_scores else 0.0
    avg_quality = round(sum(quality_scores) / len(quality_scores), 2) if quality_scores else 0.0

    return BenchmarkRow(
        agent_name=agent_name,
        agent_tokens_only=agent_tokens_only,
        prompt_tokens_processed=prompt_tokens_processed,
        recall_score=avg_recall,
        response_quality=avg_quality,
        memory_growth_bytes=memory_growth_bytes,
        compactions=compactions,
    )


def format_rows(rows: list[BenchmarkRow]) -> str:
    """Format benchmark rows into a Markdown table with all six required metrics."""

    headers = [
        "Agent",
        "Agent tokens only",
        "Prompt tokens processed",
        "Cross-session recall",
        "Response quality",
        "Memory growth (bytes)",
        "Compactions",
    ]
    table_data = [
        [
            r.agent_name,
            r.agent_tokens_only,
            r.prompt_tokens_processed,
            f"{r.recall_score:.2f}",
            f"{r.response_quality:.2f}",
            r.memory_growth_bytes,
            r.compactions,
        ]
        for r in rows
    ]
    return tabulate(table_data, headers=headers, tablefmt="github")


def _run_suite(title: str, conversations: list[dict[str, Any]], base_config) -> str:
    with tempfile.TemporaryDirectory() as tmp_dir:
        suite_config = dataclasses.replace(base_config, state_dir=Path(tmp_dir), live_mode=False)
        baseline = BaselineAgent(suite_config, force_offline=True)
        advanced = AdvancedAgent(suite_config, force_offline=True)
        rows = [
            run_agent_benchmark("Baseline", baseline, conversations, suite_config),
            run_agent_benchmark("Advanced", advanced, conversations, suite_config),
        ]
    return f"## {title}\n\n{format_rows(rows)}"


def main() -> None:
    """Run Standard and Long-Context Stress benchmarks offline with isolated state."""

    config = load_config(Path(__file__).resolve().parents[2])
    standard = load_conversations(config.data_dir / "conversations.json")
    stress = load_conversations(config.data_dir / "advanced_long_context.json")

    print(_run_suite("Standard Benchmark (conversations.json)", standard, config))
    print()
    print(_run_suite("Long-Context Stress Benchmark (advanced_long_context.json)", stress, config))


if __name__ == "__main__":
    main()
