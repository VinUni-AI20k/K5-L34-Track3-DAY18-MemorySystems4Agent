from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from config import LabConfig, load_config
from memory_store import (
    answer_from_facts,
    estimate_tokens,
    extract_profile_updates,
    is_question,
    merge_fact,
)
from model_provider import build_chat_model

BASELINE_SYSTEM_PROMPT = (
    "Bạn là trợ lý hữu ích. Chỉ dùng thông tin trong cuộc trò chuyện hiện tại."
)


@dataclass
class SessionState:
    messages: list[dict[str, str]] = field(default_factory=list)
    token_usage: int = 0
    prompt_tokens_processed: int = 0


class BaselineAgent:
    """TODO CP2: implement Agent A.

    Requirements:
    - Within-session memory only
    - No persistent `User.md`
    - Should forget long-term facts across new threads
    """

    def __init__(self, config: LabConfig | None = None, force_offline: bool = False) -> None:
        self.config = config or load_config()
        self.force_offline = force_offline
        self.sessions: dict[str, SessionState] = {}

        # (Tuỳ chọn, bonus) bật live mode khi config cho phép, ví dụ:
        # if not force_offline and self.config.live_mode:
        #     self.langchain_agent = self._maybe_build_langchain_agent()
        self.langchain_agent = None

    def reply(self, user_id: str, thread_id: str, message: str) -> dict[str, Any]:
        """TODO CP2: return the agent response and token accounting.

        Pseudocode:
        - If a live agent exists, call the live path.
        - Otherwise use a deterministic offline path.

        Return contract (dùng chung cho benchmark và chấm tự động):
        - trả về `dict` có ít nhất key `"response"` (str): câu trả lời của agent
        - có thể thêm key khác, ví dụ `"prompt_tokens"`, `"mode"`
        """

        if self.langchain_agent is not None and not self.force_offline:
            return self._reply_live(thread_id, message)
        # Baseline không gắn gì với user_id: session chỉ key theo thread_id.
        return self._reply_offline(thread_id, message)

    def token_usage(self, thread_id: str) -> int:
        # TODO CP2: return cumulative agent token count for one thread.
        session = self.sessions.get(thread_id)
        return session.token_usage if session else 0

    def prompt_token_usage(self, thread_id: str) -> int:
        # TODO CP2: estimate how much prompt context this baseline kept processing.
        session = self.sessions.get(thread_id)
        return session.prompt_tokens_processed if session else 0

    def compaction_count(self, thread_id: str) -> int:
        # Baseline has no compact memory.
        return 0

    def memory_file_size(self, user_id: str) -> int:
        # Baseline has no persistent memory file, so memory growth is always 0.
        return 0

    def _reply_offline(self, thread_id: str, message: str) -> dict[str, Any]:
        """TODO CP2: implement a simple offline behavior.

        Suggested behavior:
        - Store the new user message in the session
        - Generate a short deterministic reply
        - Update token counts
        - Never remember facts across different thread ids
        """

        session = self.sessions.setdefault(thread_id, SessionState())

        # 1. message hiện tại vào lịch sử
        session.messages.append({"role": "user", "content": message})

        # 2. prompt = system + toàn bộ lịch sử (cả user lẫn assistant), message hiện tại đếm 1 lần
        prompt_this_turn = estimate_tokens(BASELINE_SYSTEM_PROMPT) + sum(
            estimate_tokens(m["content"]) for m in session.messages
        )

        # 3. sinh câu trả lời xác định
        response = self._generate_offline_response(session.messages)

        # 4. lưu câu trả lời
        session.messages.append({"role": "assistant", "content": response})

        # 5. cập nhật counter
        session.prompt_tokens_processed += prompt_this_turn
        session.token_usage += estimate_tokens(message) + estimate_tokens(response)

        return {"response": response, "prompt_tokens": prompt_this_turn, "mode": "offline"}

    @staticmethod
    def _generate_offline_response(messages: list[dict[str, str]]) -> str:
        current = messages[-1]["content"]
        facts: dict[str, str] = {}
        for m in messages[:-1]:  # chỉ các message TRƯỚC message hiện tại
            if m["role"] != "user":
                continue
            for k, v in extract_profile_updates(m["content"]).items():
                facts[k] = merge_fact(k, facts.get(k), v)

        if is_question(current):
            return answer_from_facts(current, facts)
        return "Đã ghi nhận."  # không bao giờ chép lại message

    def _reply_live(self, thread_id: str, message: str) -> dict[str, Any]:
        session = self.sessions.setdefault(thread_id, SessionState())
        session.messages.append({"role": "user", "content": message})
        prompt_this_turn = estimate_tokens(BASELINE_SYSTEM_PROMPT) + sum(
            estimate_tokens(m["content"]) for m in session.messages
        )
        result = self.langchain_agent.invoke(
            {"messages": [{"role": "user", "content": message}]},
            config={"configurable": {"thread_id": thread_id}},
        )
        last = result["messages"][-1]
        response = getattr(last, "content", None) or str(last)
        if not isinstance(response, str):
            response = str(response)
        session.messages.append({"role": "assistant", "content": response})
        session.prompt_tokens_processed += prompt_this_turn
        session.token_usage += estimate_tokens(message) + estimate_tokens(response)
        return {"response": response, "prompt_tokens": prompt_this_turn, "mode": "live"}

    def _maybe_build_langchain_agent(self):
        """TUỲ CHỌN (bonus live mode) — bỏ qua được nếu chỉ làm offline.

        Optionally wire `create_agent` + `InMemorySaver` here.

        Use `build_chat_model(self.config.model)` so the baseline can run with any supported provider.
        """

        try:
            from langchain.agents import create_agent
            from langgraph.checkpoint.memory import InMemorySaver
        except ImportError:
            return None
        model = build_chat_model(self.config.model)
        return create_agent(
            model=model,
            tools=[],
            system_prompt=BASELINE_SYSTEM_PROMPT,
            checkpointer=InMemorySaver(),  # nhớ theo thread_id, không persistent
        )