"""
深度模式的"思考过程"展示。

和 Agent 是两次独立的 LLM 调用:这里让模型先"想"并流式输出 reasoning_content(只展示给用户看,
不产出答案),之后 agent.py 才真正检索作答。分开是因为 LangChain 流式会丢 reasoning_content,
而且思考模式和工具调用混用容易出错,所以这里直接用 openai SDK。
"""
import logging
from collections.abc import AsyncGenerator

from openai import AsyncOpenAI

from llm import thinking_extra_body
from settings import settings

log = logging.getLogger(__name__)

SYSTEM = """你是知识库助手的「思考过程」展示模块,输出会原样展示给用户,说明你将如何回答。
要求:
1. 只写思考与分析,不要写最终答案,不要假装已经检索过文档。
2. 中文,分 4~8 步,每步 1~3 句,总计 200~600 字。
3. 覆盖:用户意图、当前范围含义、是否需要统计/列文档/向量问答/关键词搜索、信息是否可能不足、回答结构计划。
可用工具(由后续 Agent 执行,你只做规划):count_scope_documents 统计文档数;list_scope_documents 列文档;
lookup_scope_document 按名确认文档;query_knowledge_base 向量检索(总结、解释、对比);search_documents 关键词检索。"""


async def stream_thinking(question: str, history: str, scope_label: str, doc_count: int) -> AsyncGenerator[str, None]:
    if not settings.LLM_API_KEY:
        yield "未配置 LLM API Key。\n"
        return
    parts = []
    if history:
        parts.append(f"近期对话:\n{history}")
    parts += [f"当前范围:{scope_label}(约 {doc_count} 篇文档)", f"用户问题:{question.strip()}",
              "请输出详细的思考过程(不要输出最终答案)。"]

    client = AsyncOpenAI(api_key=settings.LLM_API_KEY, base_url=settings.LLM_BASE_URL, max_retries=3)
    emitted = 0
    try:
        stream = await client.chat.completions.create(
            model=settings.LLM_MODEL, stream=True, temperature=0.3, max_tokens=2048, timeout=90,
            messages=[{"role": "system", "content": SYSTEM}, {"role": "user", "content": "\n\n".join(parts)}],
            extra_body=thinking_extra_body(),
        )
        async for chunk in stream:
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta
            text = getattr(delta, "reasoning_content", None) or ""
            if not text and emitted == 0:  # 有的网关不返回 reasoning_content,思考写在 content 里
                text = getattr(delta, "content", None) or ""
            if text:
                emitted += len(text)
                yield text
    except Exception as e:
        log.warning("思考流失败: %s", e)
        yield "1. 理解问题:结合当前知识库范围作答。\n2. 计划:先向量检索相关片段,再组织回答。\n3. 注意:检索不足时如实说明。\n"
