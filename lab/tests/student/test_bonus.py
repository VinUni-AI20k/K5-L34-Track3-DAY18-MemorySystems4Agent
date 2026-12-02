"""B1: confidence threshold — so sánh trước/sau trên CÙNG câu với ngưỡng khác nhau."""

from __future__ import annotations

import dataclasses
import unicodedata
from pathlib import Path

from agent_advanced import AdvancedAgent
from memory_store import extract_profile_updates, extract_profile_updates_scored
from test_agents import make_config

HEDGED_MOVE = "Hình như tháng sau mình sẽ chuyển ra Hà Nội."
FIRM_CORRECTION = "Mình không còn ở Huế, giờ chuyển sang sống ở Đà Lạt."


def _norm(text: str) -> str:
    return unicodedata.normalize("NFC", text or "").casefold()


def _agent(tmp_path: Path, threshold: float) -> AdvancedAgent:
    cfg = dataclasses.replace(make_config(tmp_path / f"thr_{threshold}"), confidence_threshold=threshold)
    return AdvancedAgent(cfg, force_offline=True)


def test_scores_rank_firm_above_hedged() -> None:
    firm = extract_profile_updates_scored("Mình đang sống ở Huế.")["location"]
    correction = extract_profile_updates_scored(FIRM_CORRECTION)["location"]
    hedged = extract_profile_updates_scored(HEDGED_MOVE)["location"]

    assert firm[0] == "Huế" and firm[1] >= 0.7
    assert correction[0] == "Đà Lạt" and correction[1] >= firm[1]
    assert hedged[0] == "Hà Nội" and hedged[1] < 0.7
    # Hàm của autograder vẫn trả dict[str, str], không đổi hành vi
    assert extract_profile_updates("Mình đang sống ở Huế.") == {"location": "Huế"}


def test_low_confidence_fact_depends_on_threshold(tmp_path: Path) -> None:
    """Cùng câu do dự: ngưỡng 0.7 bỏ qua (vẫn Huế), ngưỡng 0.0 ghi đè (thành Hà Nội)."""

    strict = _agent(tmp_path, 0.7)
    strict.reply("u", "t1", "Mình đang sống ở Huế.")
    out = strict.reply("u", "t1", HEDGED_MOVE)
    assert strict.profile_store.facts("u")["location"] == "Huế"
    assert "location" in out.get("skipped_facts", {})
    ans = _norm(strict.reply("u", "t2", "Mình đang ở đâu?")["response"])
    assert "huế" in ans and "hà nội" not in ans

    loose = _agent(tmp_path, 0.0)
    loose.reply("u", "t1", "Mình đang sống ở Huế.")
    loose.reply("u", "t1", HEDGED_MOVE)
    assert loose.profile_store.facts("u")["location"] == "Hà Nội"
    assert "hà nội" in _norm(loose.reply("u", "t2", "Mình đang ở đâu?")["response"])


def test_high_confidence_correction_accepted(tmp_path: Path) -> None:
    for thr in (0.7, 0.9):
        agent = _agent(tmp_path, thr)
        agent.reply("u", "t1", "Mình đang sống ở Huế.")
        agent.reply("u", "t1", FIRM_CORRECTION)
        assert agent.profile_store.facts("u")["location"] == "Đà Lạt"


def test_hedged_sentence_does_not_hide_firm_fact_in_same_message(tmp_path: Path) -> None:
    agent = _agent(tmp_path, 0.7)
    agent.reply("u", "t1", "Mình đang sống ở Huế. " + HEDGED_MOVE)
    assert agent.profile_store.facts("u")["location"] == "Huế"


def test_compact_summary_respects_threshold(tmp_path: Path) -> None:
    """Phần Facts của summary không được giữ fact do dự mà User.md đã bỏ qua (prompt không mâu thuẫn)."""

    agent = _agent(tmp_path, 0.7)  # make_config: compact ngưỡng 80, giữ 2 message -> compact sớm
    agent.reply("u", "t", "Mình đang sống ở Huế.")
    agent.reply("u", "t", HEDGED_MOVE)
    for i in range(6):
        agent.reply("u", "t", "Ghi chú dài về dự án " * 12 + str(i))
    assert agent.compaction_count("t") > 0
    assert agent.profile_store.facts("u")["location"] == "Huế"
    facts_line = _norm(str(agent.compact_memory.context("u::t")["summary"]).splitlines()[0])
    assert "location: huế" in facts_line and "hà nội" not in facts_line


def test_impossible_threshold_stores_nothing(tmp_path: Path) -> None:
    agent = _agent(tmp_path, 1.01)
    agent.reply("u", "t1", "Mình tên là Bảo Ngọc. Mình đang sống ở Huế.")
    assert agent.profile_store.facts("u") == {}
    assert agent.memory_file_size("u") == 0
    ans = _norm(agent.reply("u", "t2", "Mình tên gì?")["response"])
    assert "bảo ngọc" not in ans
