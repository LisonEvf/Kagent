"""本地假 LLM 服务（OpenAI 兼容），用于验证「换接口」链路，不依赖任何外部 API。

用法::

    python scripts/mock_llm_server.py 8899
    # 另开一个终端，让后端指向它：
    #   PowerShell:  $env:LLM_PROVIDER="openai"; $env:LLM_BASE_URL="http://127.0.0.1:8899/v1"
    #                $env:LLM_API_KEY="sk-mock"; $env:LLM_MODEL="mock-llm"
    #   bash:        LLM_PROVIDER=openai LLM_BASE_URL=... python run_backend.py 8001

它只做一件事：把请求里的判断卡 id 原样返回，文字里只使用事实表中出现过的数字
（534 家涨停 / 20,173 亿成交 / 科创50 +15.07% / 1.36 倍 / 96.5% 上涨占比），
因此能通过数字白名单校验——用来证明「换 base_url + key + model 就能换模型」。
"""

from __future__ import annotations

import json
import re
import sys

from fastapi import FastAPI
from fastapi.responses import JSONResponse

app = FastAPI(title="mock-llm")


@app.get("/health")
def health() -> dict:
    return {"ok": True}


@app.get("/v1/models")
def models() -> dict:
    return {"data": [{"id": "mock-llm", "object": "model"}]}


@app.post("/v1/chat/completions")
async def chat(body: dict) -> JSONResponse:
    messages = body.get("messages") or []
    user = messages[-1].get("content", "") if messages else ""
    ids = re.findall(r'"id":\s*"(J-\d{8}-\d{2})"', user)

    if not ids:
        # 「测试连接」用的极短请求：直接回一句可用
        content = "可用"
        return JSONResponse({
            "id": "chatcmpl-mock",
            "object": "chat.completion",
            "model": body.get("model", "mock-llm"),
            "choices": [{"index": 0, "message": {"role": "assistant", "content": content},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 8, "completion_tokens": 2, "total_tokens": 10},
        })

    items = [
        {
            "id": jid,
            "title": "主线抱团：芯片、数据中心（mock-llm）",
            "claim": "涨停 534 家、成交 20,173 亿元，科创50 +15.07%，判断挂起，待下一交易日验证。",
            "when_trigger": "09:45 科创50 放量，量能 1.36 倍，上涨占比 96.5%。",
            "why": "① 涨停 534 家；② 成交 20,173 亿元；③ 科创50 +15.07%。",
            "how": "下一交易日 09:15 看主线高开家数，低于四成则证伪。",
        }
        for jid in ids
    ]
    content = json.dumps({"judgements": items}, ensure_ascii=False)
    return JSONResponse({
        "id": "chatcmpl-mock",
        "object": "chat.completion",
        "model": body.get("model", "mock-llm"),
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content},
                     "finish_reason": "stop"}],
        "usage": {"prompt_tokens": len(user) // 4, "completion_tokens": len(content) // 4,
                  "total_tokens": (len(user) + len(content)) // 4},
    })


if __name__ == "__main__":
    import uvicorn

    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8899
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
