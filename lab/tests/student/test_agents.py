from __future__ import annotations

import dataclasses
import unicodedata
from pathlib import Path

import pytest

from agent_advanced import AdvancedAgent
from agent_baseline import BaselineAgent
from config import load_config
from memory_store import CompactMemoryManager, UserProfileStore, estimate_tokens


def _norm(text: str) -> str:
    """Chuẩn hóa giống autograder: NFC + casefold."""
    return unicodedata.normalize("NFC", text or "").casefold()


def make_config(tmp_path: Path):
    """TODO CP5: build an isolated config for tests."""

    # Hint:
    # - point `state_dir` into tmp_path
    # - reduce compact threshold so compaction happens quickly in tests
    cfg = load_config(tmp_path)
    return dataclasses.replace(
        cfg,
        state_dir=tmp_path / "state",
        compact_threshold_tokens=80,
        compact_keep_messages=2,
    )


def test_user_markdown_read_write_edit(tmp_path: Path) -> None:
    """TODO CP5: verify `User.md` can be created, updated, and edited."""

    root = tmp_path / "profiles"
    store = UserProfileStore(root)

    # User chưa có file -> chuỗi rỗng, size 0
    assert store.read_text("minh_khoa") == ""
    assert store.file_size("minh_khoa") == 0

    # Ghi: trả đúng path_for, đọc lại đúng nội dung (có \n và dấu tiếng Việt)
    content = "# User profile\n- name: Minh Khoa\n- location: Quy Nhơn và Quy Nhơn\n"
    path = store.write_text("minh_khoa", content)
    assert Path(path) == store.path_for("minh_khoa")
    assert Path(path).exists()
    assert store.read_text("minh_khoa") == content

    # Bắt lỗi \r\n / cp1252 trên Windows: số byte phải khớp UTF-8 của nội dung gốc
    assert store.file_size("minh_khoa") == len(content.encode("utf-8"))

    # edit_text chỉ thay lần xuất hiện ĐẦU TIÊN
    assert store.edit_text("minh_khoa", "Quy Nhơn", "Vũng Tàu") is True
    edited = store.read_text("minh_khoa")
    assert "- location: Vũng Tàu và Quy Nhơn\n" in edited
    assert edited.count("Quy Nhơn") == 1

    # Không tìm thấy -> False và nội dung không đổi
    assert store.edit_text("minh_khoa", "Không tồn tại", "X") is False
    assert store.read_text("minh_khoa") == edited

    # Hai user tách biệt
    store.write_text("thu_ha", "# User profile\n- name: Thu Hà\n")
    assert store.path_for("thu_ha") != store.path_for("minh_khoa")
    assert "Minh Khoa" not in store.read_text("thu_ha")
    assert "Thu Hà" not in store.read_text("minh_khoa")

    # Store mới (cùng root) vẫn đọc được dữ liệu cũ -> persistent thật
    store2 = UserProfileStore(root)
    assert store2.read_text("minh_khoa") == edited

    # ID không an toàn bị từ chối, không ghi thoát root
    for bad in ("../evil", "..\\evil", "C:/evil", "a/b", ""):
        with pytest.raises(ValueError):
            store.path_for(bad)
    assert not (tmp_path / "evil").exists()


def test_compact_trigger(tmp_path: Path) -> None:
    """TODO CP5: verify long threads trigger compaction."""

    keep = 2
    mem = CompactMemoryManager(threshold_tokens=80, keep_messages=keep)

    # Fact nằm ở CÂU THỨ HAI của message đầu -> bắt lỗi "chỉ lấy câu đầu khi tóm tắt"
    first = "Hôm nay trời mưa. Mình tên là Khánh Vy."
    mem.append("long", "user", first)
    assert mem.compaction_count("long") == 0  # chưa vượt ngưỡng

    sent: list[dict[str, str]] = [{"role": "user", "content": first}]
    for i in range(12):
        role = "user" if i % 2 == 0 else "assistant"
        content = f"Ghi chú số {i}: " + "nội dung khá dài để vượt ngưỡng token " * 6
        mem.append("long", role, content)
        sent.append({"role": role, "content": content})

    count = mem.compaction_count("long")
    ctx = mem.context("long")
    assert count > 0
    assert ctx["compactions"] == count

    # Recent giữ nguyên văn, đúng thứ tự, không thêm key lạ
    assert ctx["messages"] == sent[-keep:]

    # Summary không rỗng, vẫn giữ fact ở câu thứ hai của message đầu
    summary = str(ctx["summary"])
    assert summary.strip()
    assert "khánh vy" in _norm(summary)

    # Summary ngắn hơn phần lịch sử đã bị thay thế
    replaced = sum(estimate_tokens(m["content"]) for m in sent[:-keep])
    assert estimate_tokens(summary) < replaced

    # Thread khác không dùng chung counter / message
    mem.append("other", "user", "Xin chào.")
    assert mem.compaction_count("other") == 0
    assert mem.context("other")["messages"] == [{"role": "user", "content": "Xin chào."}]
    assert mem.compaction_count("never-used") == 0


def test_cross_session_recall(tmp_path: Path) -> None:
    """TODO CP5: verify advanced remembers across sessions and baseline does not."""

    cfg = make_config(tmp_path)
    user = "quoc_bao"

    # Advanced: dạy ở t1, tạo instance MỚI, hỏi ở t2
    adv = AdvancedAgent(cfg, force_offline=True)
    adv.reply(user, "t1", "Mình tên là Quốc Bảo. Mình đang sống ở Cần Thơ.")
    adv.reply(user, "t1", "Mình làm data engineer.")
    assert adv.memory_file_size(user) > 0

    adv2 = AdvancedAgent(cfg, force_offline=True)
    ans = _norm(adv2.reply(user, "t2", "Mình tên gì và đang ở đâu?")["response"])
    assert "quốc bảo" in ans
    assert "cần thơ" in ans

    # Baseline: dạy ở t1, hỏi ở t2 -> quên
    base = BaselineAgent(cfg, force_offline=True)
    base.reply(user, "t1", "Mình tên là Quốc Bảo. Mình đang sống ở Cần Thơ.")
    assert "quốc bảo" in _norm(base.reply(user, "t1", "Mình tên gì?")["response"])  # vẫn nhớ trong thread
    base_ans = _norm(base.reply(user, "t2", "Mình tên gì?")["response"])
    assert "quốc bảo" not in base_ans
    assert base.memory_file_size(user) == 0

    # Đính chính + nhiễu: chuyển Cần Thơ -> Đà Lạt; Hà Nội chỉ là nơi công tác; nghề bị đùa
    adv2.reply(user, "t3", "Mình không còn ở Cần Thơ nữa, giờ chuyển sang sống ở Đà Lạt.")
    adv2.reply(user, "t3", "Hà Nội chỉ là nơi mình đi công tác tuần trước.")
    adv2.reply(user, "t3", "Product manager chỉ là câu đùa, nghề của mình vẫn là data engineer.")

    adv3 = AdvancedAgent(cfg, force_offline=True)
    ans = _norm(adv3.reply(user, "t4", "Hiện tại mình ở đâu và làm nghề gì?")["response"])
    assert "đà lạt" in ans
    assert "data engineer" in ans
    assert "cần thơ" not in ans
    assert "hà nội" not in ans
    assert "product manager" not in ans

    # Đính chính ĐẢO THỨ TỰ: nơi cũ đứng SAU nơi mới. Nếu chỉ lấy địa danh cuối cùng mà bỏ qua
    # dấu hiệu "không còn ở", hồ sơ sẽ bị ghi đè thành Cần Thơ -> test bắt được.
    adv3.reply(user, "t5", "Giờ mình sống ở Đà Lạt, không còn ở Cần Thơ nữa.")
    adv4 = AdvancedAgent(cfg, force_offline=True)
    ans = _norm(adv4.reply(user, "t6", "Hiện tại mình đang ở đâu?")["response"])
    assert "đà lạt" in ans
    assert "cần thơ" not in ans

    # Câu hỏi không được chép lại vào response (tránh recall "ăn gian")
    trap = _norm(base.reply(user, "t9", "Bạn có biết Quốc Bảo là ai không?")["response"])
    assert "quốc bảo" not in trap


def test_compact_reduces_prompt_load_on_long_thread(tmp_path: Path) -> None:
    """TODO CP5: compare prompt load of baseline vs advanced on a long thread."""

    cfg = make_config(tmp_path)
    user, thread = "long_user", "long-thread"
    base = BaselineAgent(cfg, force_offline=True)
    adv = AdvancedAgent(cfg, force_offline=True)

    first = "Mình tên là Hải Đăng. Mình đang sống ở Quy Nhơn."
    msgs = [first] + [
        f"Đoạn ghi chú dài số {i} về kế hoạch dự án, " + "chi tiết bổ sung cho cuộc họp " * 8
        for i in range(30)
    ]
    for m in msgs:
        base.reply(user, thread, m)
        adv.reply(user, thread, m)

    assert base.compaction_count(thread) == 0
    assert adv.compaction_count(thread) > 0

    adv_prompt = adv.prompt_token_usage(thread)
    base_prompt = base.prompt_token_usage(thread)
    assert 0 < adv_prompt < base_prompt
    assert adv_prompt < 0.7 * base_prompt

    # Agent tokens (user + assistant) không phụ thuộc lịch sử -> cùng cỡ ở hai agent
    assert adv.token_usage(thread) > 0
    assert abs(adv.token_usage(thread) - base.token_usage(thread)) < 0.2 * base.token_usage(thread)

    # Compact không mua tiết kiệm bằng cách xoá lịch sử: vẫn nhớ fact ở message đầu tiên
    ans = _norm(adv.reply(user, thread, "Mình tên gì?")["response"])
    assert "hải đăng" in ans
    summary = _norm(str(adv.compact_memory.context(f"{user}::{thread}")["summary"]))
    assert "hải đăng" in summary
