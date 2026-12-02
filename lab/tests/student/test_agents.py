from __future__ import annotations

import dataclasses
from pathlib import Path
import unicodedata

from agent_advanced import AdvancedAgent
from agent_baseline import BaselineAgent
from config import load_config
from memory_store import CompactMemoryManager, UserProfileStore


def _norm(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold()


def make_config(tmp_path: Path):
    """Build an isolated offline LabConfig with a low compaction threshold for fast tests."""

    root = Path(__file__).resolve().parents[3]
    base = load_config(root)
    return dataclasses.replace(
        base,
        state_dir=tmp_path / "state",
        compact_threshold_tokens=80,
        compact_keep_messages=2,
        live_mode=False,
    )


def test_user_markdown_read_write_edit(tmp_path: Path) -> None:
    """Verify `User.md` can be created, updated, and edited cleanly with path isolation."""

    store = UserProfileStore(tmp_path / "profiles")
    assert store.read_text("alice") == ""
    assert store.file_size("alice") == 0

    written = store.write_text("alice", "# Profile\n- Nơi ở: Huế\n- Ghi chú: Huế đẹp\n")
    assert written == store.path_for("alice")
    assert store.file_size("alice") > 0

    # edit_text replaces only the first occurrence and returns True.
    assert store.edit_text("alice", "Huế", "Đà Lạt") is True
    content = store.read_text("alice")
    assert content == "# Profile\n- Nơi ở: Đà Lạt\n- Ghi chú: Huế đẹp\n"
    assert store.edit_text("alice", "Không tồn tại", "X") is False

    # Different users stay isolated.
    store.write_text("bob", "# Profile\n- Nơi ở: Cần Thơ\n")
    assert "Đà Lạt" not in store.read_text("bob")
    assert "Cần Thơ" not in store.read_text("alice")


def test_compact_trigger(tmp_path: Path) -> None:
    """Verify long threads trigger compaction while preserving recent messages and earlier facts."""

    del tmp_path
    manager = CompactMemoryManager(threshold_tokens=80, keep_messages=2)
    manager.append("thread-a", "user", "Mình tên là Minh Sơn.")
    for idx in range(10):
        manager.append(
            "thread-a",
            "user",
            f"Đoạn hội thoại kỹ thuật dài để kích hoạt cơ chế nén ngữ cảnh số {idx}. " * 4,
        )
    manager.append("thread-a", "user", "Tin nhắn gần nhất 1")
    manager.append("thread-a", "assistant", "Tin nhắn gần nhất 2")

    ctx = manager.context("thread-a")
    assert manager.compaction_count("thread-a") >= 1
    assert ctx["compactions"] == manager.compaction_count("thread-a")
    assert isinstance(ctx["summary"], str) and ctx["summary"].strip()
    assert "minh sơn" in _norm(ctx["summary"])
    assert ctx["messages"] == [
        {"role": "user", "content": "Tin nhắn gần nhất 1"},
        {"role": "assistant", "content": "Tin nhắn gần nhất 2"},
    ]
    assert manager.compaction_count("thread-b") == 0


def test_cross_session_recall(tmp_path: Path) -> None:
    """Verify AdvancedAgent remembers across restarted instances while BaselineAgent forgets."""

    cfg = make_config(tmp_path)
    base = BaselineAgent(cfg, force_offline=True)
    base.reply("son", "t1", "Mình tên là Minh Sơn. Mình đang sống ở Quy Nhơn.")
    assert "minh sơn" in _norm(base.reply("son", "t1", "Mình tên gì?")["response"])
    assert "minh sơn" not in _norm(base.reply("son", "t2", "Mình tên gì?")["response"])
    assert base.memory_file_size("son") == 0

    adv_first = AdvancedAgent(cfg, force_offline=True)
    adv_first.reply("son", "t1", "Mình tên là Minh Sơn. Mình đang sống ở Quy Nhơn.")
    assert adv_first.memory_file_size("son") > 0

    adv_restarted = AdvancedAgent(cfg, force_offline=True)
    answer = _norm(adv_restarted.reply("son", "t2", "Mình tên gì và đang ở đâu?")["response"])
    assert "minh sơn" in answer and "quy nhơn" in answer


def test_compact_reduces_prompt_load_on_long_thread(tmp_path: Path) -> None:
    """Compare prompt load of BaselineAgent vs AdvancedAgent on a long thread."""

    cfg = make_config(tmp_path)
    base = BaselineAgent(cfg, force_offline=True)
    adv = AdvancedAgent(cfg, force_offline=True)

    for idx in range(24):
        turn = (f"Lượt {idx}: phân tích đánh đổi giữa bộ nhớ dài hạn và chi phí token prompt. " * 6).strip()
        base.reply("reader", "long-thread", turn)
        adv.reply("reader", "long-thread", turn)

    assert adv.compaction_count("long-thread") > 0
    assert base.compaction_count("long-thread") == 0
    assert 0 < adv.prompt_token_usage("long-thread") < base.prompt_token_usage("long-thread")


def test_out_of_dataset_correction_and_noise_filtering(tmp_path: Path) -> None:
    """Out-of-dataset check: corrections overwrite stale facts while jokes/meetings/questions are ignored."""

    cfg = make_config(tmp_path)
    agent = AdvancedAgent(cfg, force_offline=True)

    agent.reply("linh", "s1", "Mình tên là Thảo Linh, đang sống ở Cần Thơ và làm data analyst.")
    agent.reply("linh", "s1", "Mình không còn ở Cần Thơ, giờ mình chuyển về Vinh sống.")
    agent.reply("linh", "s1", "Sài Gòn chỉ là nơi đi công tác, mình không sống ở đó.")
    agent.reply("linh", "s1", "Thiết kế đồ họa chỉ là câu đùa, mình chuyển sang làm kỹ sư dữ liệu.")
    agent.reply("linh", "s2", "Mình có đang ở Cần Thơ không?")

    restarted = AdvancedAgent(cfg, force_offline=True)
    ans = _norm(restarted.reply("linh", "s3", "Hiện tại mình đang ở đâu và làm nghề gì?")["response"])
    assert "vinh" in ans and "kỹ sư dữ liệu" in ans
    assert "cần thơ" not in ans and "sài gòn" not in ans and "thiết kế đồ họa" not in ans


def test_out_of_dataset_user_isolation(tmp_path: Path) -> None:
    """Out-of-dataset check: two users using identical thread IDs stay completely isolated."""

    cfg = make_config(tmp_path)
    agent = AdvancedAgent(cfg, force_offline=True)

    agent.reply("u1", "shared-thread", "Mình tên là Gia Huy. Món ăn yêu thích là bún bò.")
    agent.reply("u2", "shared-thread", "Mình tên là Bảo Ngọc. Món ăn yêu thích là phở.")

    ans_u1 = _norm(agent.reply("u1", "fresh", "Mình tên gì và món ăn yêu thích là gì?")["response"])
    ans_u2 = _norm(agent.reply("u2", "fresh", "Mình tên gì và món ăn yêu thích là gì?")["response"])

    assert "gia huy" in ans_u1 and "bún bò" in ans_u1
    assert "bảo ngọc" not in ans_u1 and "phở" not in ans_u1
    assert "bảo ngọc" in ans_u2 and "phở" in ans_u2
    assert "gia huy" not in ans_u2 and "bún bò" not in ans_u2
