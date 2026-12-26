"""LLM 设置的运行时覆盖层（UI 里换模型 → 落盘 → 热切换，无需重启）。

优先级：**运行时覆盖文件 > 环境变量/.env > 代码默认值**。

- 覆盖文件：``data/settings/llm.json``（默认路径，可用 ``KAGENT_LLM_SETTINGS`` 改）
- 只存 LLM 相关字段；不存行情/数据库配置
- 读接口永远返回掩码后的 key（``sk-****abcd``），写接口空字符串表示「保持原值」
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from types import SimpleNamespace

from kagent.config import settings

from kagent.paths import data_root
DEFAULT_PATH = data_root() / "settings" / "llm.json"
_LOCK = threading.RLock()

FIELDS = (
    "llm_provider", "llm_base_url", "llm_api_key", "llm_model",
    "llm_request_timeout_s", "llm_max_output_tokens", "llm_temperature",
    "llm_gateway_url", "llm_gateway_auth_token",
    # D11-28「硬核开关」：严格模式（禁止静默降级）与推理模型口径。
    # 不把它们放进 FIELDS，effective() 就读不到 —— 用户配了 strict=True
    # 也毫无效果，这比不提供该选项更糟。
    "llm_strict", "llm_reasoning_mode", "llm_narrative_timeout_s",
)


def _path() -> Path:
    return Path(os.getenv("KAGENT_LLM_SETTINGS") or DEFAULT_PATH)


def load_override() -> dict:
    p = _path()
    if not p.exists():
        return {}
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return {k: v for k, v in raw.items() if k in FIELDS}


def save_override(data: dict) -> dict:
    payload = {k: v for k, v in data.items() if k in FIELDS}
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK:
        p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload


def clear_override() -> None:
    p = _path()
    with _LOCK:
        if p.exists():
            p.unlink()


def effective() -> SimpleNamespace:
    """环境变量默认值 + 运行时覆盖。"""
    base = {f: getattr(settings, f, None) for f in FIELDS}
    base.update(load_override())
    return SimpleNamespace(**base)


def mask_key(key: str) -> str:
    if not key:
        return ""
    if len(key) <= 8:
        return "****"
    return f"{key[:3]}****{key[-4:]}"


def public_config() -> dict:
    """给前端的配置（不含明文 key）。"""
    eff = effective()
    override = load_override()
    return {
        "provider": eff.llm_provider,
        "base_url": eff.llm_base_url or "",
        "model": eff.llm_model or "",
        "temperature": eff.llm_temperature,
        "timeout_s": eff.llm_request_timeout_s,
        "max_tokens": eff.llm_max_output_tokens,
        "gateway_url": eff.llm_gateway_url or "",
        "gateway_token_set": bool(eff.llm_gateway_auth_token),
        "api_key_masked": mask_key(eff.llm_api_key or ""),
        "has_api_key": bool(eff.llm_api_key),
        "source": "runtime" if override else ("env" if _env_has_llm() else "default"),
        "runtime_override": bool(override),
        "settings_path": str(_path()),
    }


def _env_has_llm() -> bool:
    return any(os.getenv(k.upper()) for k in ("llm_provider", "llm_base_url", "llm_api_key"))


def merge_payload(payload: dict, require_model: bool = True) -> dict:
    """校验并合并 UI 提交的配置（不落盘，供「测试连接 / 拉模型列表」用）。

    - ``api_key`` 为空字符串 → 保持原有 key（避免前端拿不到明文就覆盖成空）
    - ``clear_api_key=True`` → 显式清空
    - ``require_model=False``：调用 ``/models`` 时还没选模型，允许 model 为空
    """
    eff = effective()
    provider = (payload.get("provider") or eff.llm_provider or "offline").lower()
    if provider not in ("openai", "gateway", "offline", "auto"):
        raise ValueError("provider 必须是 openai / gateway / offline / auto")

    base_url = (payload.get("base_url") or "").strip()
    model = (payload.get("model") or "").strip()
    gateway_url = (payload.get("gateway_url") or "").strip()

    if provider in ("openai", "auto") and base_url and not base_url.startswith(("http://", "https://")):
        raise ValueError("base_url 必须以 http:// 或 https:// 开头")
    if provider == "openai" and not base_url:
        raise ValueError("provider=openai 需要 base_url")
    if provider == "openai" and not model and require_model:
        raise ValueError("provider=openai 需要 model")
    if provider == "gateway" and not gateway_url:
        raise ValueError("provider=gateway 需要 gateway_url")

    def num(key: str, field: str, lo: float, hi: float, cast=float):
        v = payload.get(key)
        if v is None or v == "":
            return getattr(eff, field)
        try:
            x = cast(v)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{key} 不是数字") from exc
        if not (lo <= x <= hi):
            raise ValueError(f"{key} 需在 {lo}~{hi} 之间")
        return x

    api_key = payload.get("api_key")
    if payload.get("clear_api_key"):
        key = ""
    elif api_key:
        key = str(api_key).strip()
    else:
        key = eff.llm_api_key or ""

    merged = {
        "llm_provider": provider,
        "llm_base_url": base_url or (eff.llm_base_url or "") if provider != "offline" else "",
        "llm_api_key": key if provider != "offline" else "",
        "llm_model": model or (eff.llm_model or ""),
        # 默认 llm_request_timeout_s 已是 300（慢推理模型要 1~3 分钟）；旧的
        # 120 上限会让「打开设置直接保存」都报 timeout_s 需在 3~120 之间。
        "llm_request_timeout_s": num("timeout_s", "llm_request_timeout_s", 3, 600),
        # 与 config.py 的默认值 16000、前端输入上限保持一致：推理模型需要
        # 8000+ 的预算（见 narrator 的提示），旧的 4096 上限让 UI 根本存不进去。
        "llm_max_output_tokens": num("max_tokens", "llm_max_output_tokens", 128, 65536, int),
        "llm_temperature": num("temperature", "llm_temperature", 0.0, 1.0),
        "llm_gateway_url": gateway_url or (eff.llm_gateway_url or ""),
        "llm_gateway_auth_token": (
            payload.get("gateway_token") or eff.llm_gateway_auth_token or ""
        ),
    }
    return merged


def apply_payload(payload: dict) -> dict:
    """校验 + 落盘（UI 保存时调用）。"""
    merged = merge_payload(payload)
    save_override(merged)
    return merged


def reset_to_env() -> None:
    clear_override()


# 前端「模型接入」弹窗的预设（base_url / 默认模型 / 是否需要 key）
PRESETS = [
    {"id": "deepseek", "name": "DeepSeek", "provider": "openai",
     "base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat",
     "models": ["deepseek-chat", "deepseek-reasoner"], "need_key": True},
    {"id": "openai", "name": "OpenAI", "provider": "openai",
     "base_url": "https://api.openai.com/v1", "model": "gpt-4o-mini",
     "models": ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini"], "need_key": True},
    {"id": "qwen", "name": "通义千问", "provider": "openai",
     "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "model": "qwen-plus",
     "models": ["qwen-plus", "qwen-max", "qwen-turbo"], "need_key": True},
    {"id": "kimi", "name": "Kimi", "provider": "openai",
     "base_url": "https://api.moonshot.cn/v1", "model": "moonshot-v1-8k",
     "models": ["moonshot-v1-8k", "moonshot-v1-32k"], "need_key": True},
    {"id": "glm", "name": "智谱 GLM", "provider": "openai",
     "base_url": "https://open.bigmodel.cn/api/paas/v4", "model": "glm-4-flash",
     "models": ["glm-4-flash", "glm-4-plus"], "need_key": True},
    {"id": "siliconflow", "name": "SiliconFlow", "provider": "openai",
     "base_url": "https://api.siliconflow.cn/v1", "model": "Qwen/Qwen2.5-7B-Instruct",
     "models": ["Qwen/Qwen2.5-7B-Instruct"], "need_key": True},
    {"id": "ollama", "name": "Ollama 本地", "provider": "openai",
     "base_url": "http://127.0.0.1:11434/v1", "model": "qwen2.5:7b",
     "models": ["qwen2.5:7b", "deepseek-r1:7b"], "need_key": False},
    {"id": "vllm", "name": "vLLM 本地", "provider": "openai",
     "base_url": "http://127.0.0.1:8081/v1", "model": "local-model",
     "models": ["local-model"], "need_key": False},
    {"id": "gateway", "name": "pi-ai 网关", "provider": "gateway",
     "base_url": "", "model": "deepseek-chat",
     "models": ["deepseek-chat"], "need_key": False},
    {"id": "custom", "name": "自定义", "provider": "openai",
     "base_url": "", "model": "", "models": [], "need_key": True},
    {"id": "offline", "name": "关闭 LLM", "provider": "offline",
     "base_url": "", "model": "", "models": [], "need_key": False},
]
