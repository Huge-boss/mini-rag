"""对话用的 LLM 客户端。DeepSeek 的"思考"开关通过 extra_body 传(其它兼容接口通常会忽略它)。"""
import os

from langchain_openai import ChatOpenAI

from settings import settings

# 不是 DeepSeek 且接口会拒绝未知参数时,设 LLM_THINKING_PARAM=false 即可
_USE_THINKING_PARAM = os.getenv("LLM_THINKING_PARAM", "true").lower() in ("1", "true", "yes")

THINKING_ON = {"thinking": {"type": "enabled"}, "reasoning_effort": "high"}
THINKING_OFF = {"thinking": {"type": "disabled"}}


def make_llm(temperature: float = 0.1) -> ChatOpenAI:
    """
    Agent 主链路用:固定关闭 thinking(思考模式和工具调用同用容易冲突)。
    "深度模式"的思考过程由 thinking.py 单独流式展示。
    """
    return ChatOpenAI(
        model=settings.LLM_MODEL,
        api_key=settings.LLM_API_KEY,
        base_url=settings.LLM_BASE_URL,
        temperature=temperature,
        timeout=60,
        max_retries=3,
        extra_body=THINKING_OFF if _USE_THINKING_PARAM else None,
    )


def thinking_extra_body() -> dict | None:
    return THINKING_ON if _USE_THINKING_PARAM else None
