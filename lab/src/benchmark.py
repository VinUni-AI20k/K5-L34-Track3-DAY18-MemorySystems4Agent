from __future__ import annotations

import argparse
import dataclasses
import json
import tempfile
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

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


COLUMNS = [
    "Agent",
    "Agent tokens only",
    "Prompt tokens processed",
    "Cross-session recall",
    "Response quality",
    "Memory growth (bytes)",
    "Compactions",
]

# Câu né tránh: agent thừa nhận không biết.
_EVASIVE = ("chưa có thông tin", "không biết", "không nhớ")
_SHORT_CHARS = 200   # <= ngưỡng này: đủ 1 điểm độ gọn
_LONG_CHARS = 600    # >= ngưỡng này: 0 điểm độ gọn (giảm tuyến tính ở giữa)


def _norm(text: str) -> str:
    """NFC + casefold + gộp khoảng trắng, để 'HUẾ' (NFD) khớp 'huế'."""
    return " ".join(unicodedata.normalize("NFC", text or "").casefold().split())


def _turn_text(turn: Any) -> str:
    """Turn có thể là chuỗi hoặc dict; chỉ lấy nội dung chuỗi gửi cho agent."""
    if isinstance(turn, str):
        return turn
    if isinstance(turn, dict):
        for key in ("content", "message", "text", "user"):
            if isinstance(turn.get(key), str):
                return turn[key]
    return str(turn)


def _question_text(q: Any) -> str:
    if isinstance(q, str):
        return q
    return str(q.get("question", ""))


def _expected(q: Any) -> list[str]:
    if isinstance(q, dict):
        return list(q.get("expected_contains") or [])
    return []


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def load_conversations(path: Path) -> list[dict[str, Any]]:
    """TODO CP4: read JSON conversations from disk."""

    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, dict):  # phòng khi dataset bọc trong {"conversations": [...]}
        data = data.get("conversations", [])
    return list(data)


def recall_points(answer: str, expected: list[str]) -> float:
    """TODO CP4: return 0 / 0.5 / 1 depending on how many expected facts appear."""

    if not expected:
        return 0.0
    ans = _norm(answer)
    hits = sum(1 for e in expected if _norm(e) in ans)
    if hits == len(expected):
        return 1.0
    return 0.5 if hits > 0 else 0.0


def heuristic_quality(answer: str, expected: list[str]) -> float:
    """TODO CP4: add a lightweight quality score for offline mode.

    Heuristic so khớp chuỗi (KHÔNG phải đánh giá ngữ nghĩa bằng LLM), thang 0–5:
    - Độ phủ (3 điểm): 3 × tỉ lệ chuỗi kỳ vọng xuất hiện trong câu trả lời.
    - Độ gọn (1 điểm): 1 nếu <= 200 ký tự, giảm tuyến tính về 0 tại 600 ký tự.
    - Không né tránh (1 điểm): 1 nếu không chứa "chưa có thông tin"/"không biết"/"không nhớ".
    Chuỗi rỗng = 0. Kết quả kẹp vào [0, 5], làm tròn 3 chữ số.
    """

    ans = _norm(answer)
    if not ans:
        return 0.0
    coverage = (sum(1 for e in expected if _norm(e) in ans) / len(expected)) if expected else 0.0
    n = len(ans)
    if n <= _SHORT_CHARS:
        brevity = 1.0
    elif n >= _LONG_CHARS:
        brevity = 0.0
    else:
        brevity = (_LONG_CHARS - n) / (_LONG_CHARS - _SHORT_CHARS)
    direct = 0.0 if any(p in ans for p in _EVASIVE) else 1.0
    score = 3.0 * coverage + brevity + direct
    return round(min(5.0, max(0.0, score)), 3)


def run_agent_benchmark(agent_name: str, agent, conversations: list[dict[str, Any]], config) -> BenchmarkRow:
    """TODO CP4: evaluate one agent over many conversations.

    Pseudocode:
    1. For each conversation: feed its turns, then immediately ask its recall questions.
    2. Track `agent tokens only`.
    3. Track `prompt tokens processed`.
    4. Give EVERY recall question its own fresh thread. Include those turns in token totals.
    5. Compute average recall and quality.
    6. Record memory file growth and compaction count.
    """

    # User không trùng lặp, giữ thứ tự xuất hiện (xác định).
    users: list[str] = list(dict.fromkeys(c["user_id"] for c in conversations))
    before = sum(agent.memory_file_size(u) for u in users)

    threads: list[str] = []
    recall_scores: list[float] = []
    quality_scores: list[float] = []

    for idx, conv in enumerate(conversations):
        conv_id = conv.get("id", f"conv-{idx}")
        user_id = conv["user_id"]

        train = f"{conv_id}::train"
        threads.append(train)
        for turn in conv.get("turns", []):
            agent.reply(user_id, train, _turn_text(turn))

        # Hỏi recall NGAY sau conversation này, mỗi câu một thread mới duy nhất trên toàn suite.
        for i, q in enumerate(conv.get("recall_questions", [])):
            rt = f"{conv_id}::recall::{i}"
            threads.append(rt)
            result = agent.reply(user_id, rt, _question_text(q))  # chỉ truyền chuỗi câu hỏi
            answer = result.get("response", "") if isinstance(result, dict) else str(result)
            expected = _expected(q)  # expected chỉ dùng để chấm
            recall_scores.append(recall_points(answer, expected))
            quality_scores.append(heuristic_quality(answer, expected))

    after = sum(agent.memory_file_size(u) for u in users)

    return BenchmarkRow(
        agent_name=agent_name,
        agent_tokens_only=sum(agent.token_usage(t) for t in threads),
        prompt_tokens_processed=sum(agent.prompt_token_usage(t) for t in threads),
        recall_score=_mean(recall_scores),
        response_quality=_mean(quality_scores),
        memory_growth_bytes=after - before,
        compactions=sum(agent.compaction_count(t) for t in threads),
    )


def format_rows(rows: list[BenchmarkRow]) -> str:
    """TODO CP4: print a markdown table or tabulated output."""

    table = [
        [
            r.agent_name,
            r.agent_tokens_only,
            r.prompt_tokens_processed,
            f"{r.recall_score:.3f}",
            f"{r.response_quality:.3f}",
            r.memory_growth_bytes,
            r.compactions,
        ]
        for r in rows
    ]
    try:
        from tabulate import tabulate

        return tabulate(table, headers=COLUMNS, tablefmt="github", disable_numparse=True)
    except ImportError:  # fallback markdown thủ công
        lines = ["| " + " | ".join(COLUMNS) + " |", "|" + "|".join("---" for _ in COLUMNS) + "|"]
        lines += ["| " + " | ".join(str(c) for c in row) + " |" for row in table]
        return "\n".join(lines)


# --------------------------------------------------------------------------- B1: confidence sweep
SWEEP_THRESHOLDS = (0.0, 0.5, 0.7, 0.9, 0.99)

# Bộ câu do dự / dự định tự viết (ngoài dataset): fact chắc chắn trước, sau đó là câu
# chưa chắc chắn cố "ghi đè". Recall kỳ vọng là giá trị CHẮC CHẮN.
HEDGE_CONVERSATIONS: list[dict[str, Any]] = [
    {
        "id": "hedge-01",
        "user_id": "hedge_user",
        "turns": [
            "Mình tên là Bảo Ngọc.",
            "Mình đang sống ở Huế.",
            "Mình làm backend engineer.",
            "Đồ uống yêu thích của mình là trà gừng.",
            "Hình như tháng sau mình sẽ chuyển ra Hà Nội.",
            "Có lẽ mình sắp chuyển sang làm product manager.",
            "Chắc là đồ uống yêu thích của mình là cà phê sữa.",
        ],
        "recall_questions": [
            {"question": "Mình đang ở đâu?", "expected_contains": ["Huế"]},
            {"question": "Mình làm nghề gì?", "expected_contains": ["backend engineer"]},
            {"question": "Đồ uống yêu thích của mình là gì?", "expected_contains": ["trà gừng"]},
            {"question": "Mình tên gì?", "expected_contains": ["Bảo Ngọc"]},
        ],
    }
]


def run_confidence_sweep(config) -> None:
    """B1: chạy Advanced với nhiều ngưỡng tin cậy, in bảng so sánh trước/sau."""

    suites = [
        ("Standard", load_conversations(config.data_dir / "conversations.json")),
        ("Long-Context Stress", load_conversations(config.data_dir / "advanced_long_context.json")),
        ("Hedge (tự viết)", HEDGE_CONVERSATIONS),
    ]
    headers = ["Suite", "Threshold", "Cross-session recall", "Skipped facts", "Memory growth (bytes)"]
    table = []
    for suite_name, convs in suites:
        for thr in SWEEP_THRESHOLDS:
            with tempfile.TemporaryDirectory() as tmp:
                cfg = dataclasses.replace(config, state_dir=Path(tmp), confidence_threshold=thr)
                agent = AdvancedAgent(cfg, force_offline=True)
                row = run_agent_benchmark("Advanced", agent, convs, cfg)
                table.append([suite_name, f"{thr:.2f}", f"{row.recall_score:.3f}",
                              agent.skipped_fact_count, row.memory_growth_bytes])
    print("## B1 confidence threshold sweep (Advanced)")
    print()
    try:
        from tabulate import tabulate

        print(tabulate(table, headers=headers, tablefmt="github", disable_numparse=True))
    except ImportError:
        print("| " + " | ".join(headers) + " |")
        print("|" + "|".join("---" for _ in headers) + "|")
        for r in table:
            print("| " + " | ".join(str(c) for c in r) + " |")


def main() -> None:
    """TODO CP4: run both benchmark suites.

    Required benchmark sections:
    - Standard benchmark from `lab/raw-data/conversations.json`
    - Long-context stress benchmark from `lab/raw-data/advanced_long_context.json`

    Compare:
    - Baseline
    - Advanced

    Keep the same output columns as listed in README.md:
    - Agent tokens only
    - Prompt tokens processed
    - Cross-session recall
    - Response quality
    - Memory growth (bytes)
    - Compactions
    """

    parser = argparse.ArgumentParser()
    parser.add_argument("--confidence-sweep", action="store_true",
                        help="B1: quét ngưỡng tin cậy cho Advanced (không ảnh hưởng output mặc định)")
    args = parser.parse_args()

    config = load_config(Path(__file__).resolve().parents[2])

    if args.confidence_sweep:
        run_confidence_sweep(config)
        return

    suites = [
        ("Standard", config.data_dir / "conversations.json"),
        ("Long-Context Stress", config.data_dir / "advanced_long_context.json"),
    ]
    agents = [("Baseline", BaselineAgent), ("Advanced", AdvancedAgent)]

    for suite_name, path in suites:
        convs = load_conversations(path)
        n_turns = sum(len(c.get("turns", [])) for c in convs)
        n_recall = sum(len(c.get("recall_questions", [])) for c in convs)

        rows: list[BenchmarkRow] = []
        for name, cls in agents:
            # State tạm sạch cho MỖI agent, MỖI suite; thay state_dir TRƯỚC khi tạo agent.
            with tempfile.TemporaryDirectory() as tmp:
                cfg = dataclasses.replace(config, state_dir=Path(tmp))
                agent = cls(cfg, force_offline=True)
                rows.append(run_agent_benchmark(name, agent, convs, cfg))

        print(f"## {suite_name} benchmark")
        print(f"Dataset: {path.name} | conversations: {len(convs)} | turns: {n_turns} | recall questions: {n_recall}")
        print()
        print(format_rows(rows))
        print()


if __name__ == "__main__":
    main()
