"""指挥本地模型（llama.cpp / OpenAI 兼容）干活的通用驱动。

用法::

    python scripts/ornith_ask.py prompt.txt out.txt [--model ornith] [--base http://127.0.0.1:11232/v1]

- 读 prompt 文件 → POST /chat/completions → 把回复写到 out 文件（去掉 ``` 围栏）
- 只用于「生成一个自包含模块」这类小任务；生成结果必须由人 review + 测试
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.request

FENCE = re.compile(r"^\s*```(?:python)?\s*|\s*```\s*$", re.IGNORECASE)


def ask(base: str, model: str, prompt: str, timeout: float,
        max_tokens: int = 8000, thinking: bool = False) -> tuple[str, float]:
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": "你是一名严谨的 Python 后端工程师。只输出代码，不要解释。"},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.2,
        "max_tokens": max_tokens,
        "chat_template_kwargs": {"enable_thinking": thinking},
    }
    req = urllib.request.Request(
        f"{base.rstrip('/')}/chat/completions",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read())
    text = data["choices"][0]["message"]["content"]
    return text, time.time() - t0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("prompt_file")
    ap.add_argument("out_file")
    ap.add_argument("--model", default="ornith")
    ap.add_argument("--base", default="http://127.0.0.1:11232/v1")
    ap.add_argument("--timeout", type=float, default=900)
    ap.add_argument("--max-tokens", type=int, default=8000)
    ap.add_argument("--thinking", action="store_true")
    args = ap.parse_args()

    prompt = open(args.prompt_file, encoding="utf-8").read()
    text, secs = ask(args.base, args.model, prompt, args.timeout,
                     max_tokens=args.max_tokens, thinking=args.thinking)
    text = FENCE.sub("", text.strip())
    open(args.out_file, "w", encoding="utf-8").write(text + "\n")
    print(json.dumps({"model": args.model, "seconds": round(secs, 1),
                      "chars": len(text), "out": args.out_file}, ensure_ascii=False))
    if len(text) < 200:
        print(text, file=sys.stderr)


if __name__ == "__main__":
    main()
