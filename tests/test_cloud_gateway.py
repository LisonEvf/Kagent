"""云端网关：机器码 / 充值码 / 管理员加额 / LLM Token 计费。

这一组是「前后端拆分」的核心契约，跑在 TestClient 上（不需要真的网络）：
- 未激活的 /api/* 一律 401；机器码 activate 换 HttpOnly cookie；
- 管理员按机器码加额；充值码一次性兑换；
- 按 provider 回传的 usage 从机器余额里扣 token；
- 余额为 0 时 LLM 调用被拒，且不再调底层 provider。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from kagent.cloud import metering
from kagent.cloud.gateway import install_cloud
from kagent.cloud.store import CloudError, CloudStore

MC = "KAG-AAAA-BBBB-CCCC-DDDD"
MC2 = "KAG-1111-2222-3333-4444"


def _make_app(tmp_path):
    store = CloudStore(tmp_path / "cloud.db")
    app = FastAPI()

    @app.get("/api/ping")
    def ping(request: Request) -> dict:
        return {"machine": request.state.cloud_machine}

    install_cloud(app, store=store)
    return app, store


# ---------------------------------------------------------------- 机器码


def test_machine_code_stable_format_and_distinct():
    from kagent import machine_code as m

    a = m.derive_machine_code(["guid:abc", "volume:1234"])
    b = m.derive_machine_code(["guid:abc", "volume:1234"])
    c = m.derive_machine_code(["guid:abc", "volume:9999"])
    assert a == b
    assert a != c
    assert m.is_valid_machine_code(a)
    assert a.startswith("KAG-") and len(a) == 23
    assert not m.is_valid_machine_code("KAG-nope")


def test_ensure_machine_code_persists_and_uses_hardware(monkeypatch, tmp_path):
    from kagent import machine_code as m

    monkeypatch.setattr(m, "collect_hardware_parts", lambda: ["guid:fixed", "volume:ABC"])
    code = m.ensure_machine_code(tmp_path)
    assert m.is_valid_machine_code(code)
    doc = (tmp_path / "machine.json").read_text("utf-8")
    assert code in doc and '"source": "hardware"' in doc
    assert m.ensure_machine_code(tmp_path) == code


def test_ensure_machine_code_random_fallback_is_stable(monkeypatch, tmp_path):
    from kagent import machine_code as m

    monkeypatch.setattr(m, "collect_hardware_parts", lambda: [])
    first = m.ensure_machine_code(tmp_path)
    again = m.ensure_machine_code(tmp_path)
    assert first == again and m.is_valid_machine_code(first)
    assert '"source": "random"' in (tmp_path / "machine.json").read_text("utf-8")


# ---------------------------------------------------------------- 存储层


def test_cloud_store_redeem_and_charge_tokens(tmp_path):
    store = CloudStore(tmp_path / "cloud.db")
    row = store.ensure_machine(MC, hostname="pc", app_version="0.1")
    assert row["balance_tokens"] == 0

    codes = store.create_redeem_codes(1500, 2)
    assert len(codes) == 2 and len({c["code"] for c in codes}) == 2
    r = store.redeem(MC, codes[0]["code"])
    assert r["added_tokens"] == 1500 and r["balance_tokens"] == 1500

    with pytest.raises(CloudError) as exc:
        store.redeem(MC2, codes[0]["code"])
    assert exc.value.code == "used_code"
    with pytest.raises(CloudError) as exc:
        store.redeem(MC, "RCH-NOT-A-CODE")
    assert exc.value.code == "invalid_code"

    charged = store.charge_llm(MC, 120, 80, model="deepseek-chat", provider="openai")
    assert charged["balance_tokens"] == 1300
    assert charged["used_tokens"] == 200
    usage = store.usage(MC)
    assert usage[0]["prompt_tokens"] == 120 and usage[0]["completion_tokens"] == 80
    assert usage[0]["total_tokens"] == 200 and usage[0]["model"] == "deepseek-chat"

    kinds = [(x["kind"], x["delta"]) for x in store.ledger(MC)]
    assert ("redeem", 1500) in kinds and ("llm", -200) in kinds


# ---------------------------------------------------------------- HTTP 鉴权 / 激活


def test_api_requires_machine_session_until_activated(tmp_path):
    app, _store = _make_app(tmp_path)
    with TestClient(app) as c:
        assert c.get("/api/ping").status_code == 401

        bad = c.post("/cloud/v1/activate", json={"machine_code": "not-a-code"})
        assert bad.status_code == 400

        r = c.post("/cloud/v1/activate", json={"machine_code": MC, "hostname": "test-pc"})
        assert r.status_code == 200
        data = r.json()
        assert data["machine_code"] == MC and data["balance_tokens"] == 0
        assert data["token"]

        ok = c.get("/api/ping")
        assert ok.status_code == 200 and ok.json() == {"machine": MC}
        me = c.get("/cloud/v1/me").json()
        assert me["machine_code"] == MC and me["balance_tokens"] == 0


def test_admin_recharge_and_redeem_codes_api(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGENT_CLOUD_ADMIN_KEY", "test-admin-key")
    app, _store = _make_app(tmp_path)
    with TestClient(app) as c:
        c.post("/cloud/v1/activate", json={"machine_code": MC})

        denied = c.post("/cloud/v1/admin/recharge", json={"machine_code": MC, "tokens": 10})
        assert denied.status_code == 403

        headers = {"X-Kagent-Admin-Key": "test-admin-key"}
        r = c.post(
            "/cloud/v1/admin/recharge",
            headers=headers,
            json={"machine_code": MC, "tokens": 5000, "note": "微信收款"},
        )
        assert r.status_code == 200
        assert r.json()["machine"]["balance_tokens"] == 5000
        assert c.get("/cloud/v1/me").json()["balance_tokens"] == 5000

        codes = c.post(
            "/cloud/v1/admin/codes",
            headers=headers,
            json={"tokens": 1500, "count": 2},
        ).json()["codes"]
        assert len(codes) == 2
        assert c.post("/cloud/v1/redeem", json={"code": codes[0]["code"]}).json()["balance_tokens"] == 6500
        again = c.post("/cloud/v1/redeem", json={"code": codes[0]["code"]})
        assert again.status_code == 400 and "已被使用" in again.json()["detail"]

        machines = c.get("/cloud/v1/admin/machines", headers=headers).json()["machines"]
        assert any(m["machine_code"] == MC for m in machines)


def test_admin_disabled_without_env(tmp_path, monkeypatch):
    monkeypatch.delenv("KAGENT_CLOUD_ADMIN_KEY", raising=False)
    app, _ = _make_app(tmp_path)
    with TestClient(app) as c:
        r = c.post("/cloud/v1/admin/recharge", json={"machine_code": MC, "tokens": 1})
        assert r.status_code == 503


# ---------------------------------------------------------------- LLM Token 计费


class _FakeProvider:
    name = "stub"
    model = "stub-model"

    def __init__(self, prompt_tokens=30, completion_tokens=20):
        self.calls = 0
        self.prompt_tokens = prompt_tokens
        self.completion_tokens = completion_tokens

    def complete(self, *args, **kwargs):
        from kagent.llm.providers import ProviderResult

        self.calls += 1
        return ProviderResult(
            text="{}", model=self.model, provider=self.name, latency_ms=1,
            prompt_tokens=self.prompt_tokens, completion_tokens=self.completion_tokens,
        )


def test_wrap_provider_charges_usage_and_blocks_empty_balance(tmp_path):
    store = CloudStore(tmp_path / "cloud.db")
    store.ensure_machine(MC)
    store.add_credits(MC, 100, kind="admin_topup")

    inner = _FakeProvider()
    metering.configure(store)
    token = metering.set_current_machine(MC)
    try:
        wrapped = metering.wrap_provider(inner)
        assert wrapped is not inner
        wrapped.complete([{"role": "user", "content": "hi"}])
        row = store.get_machine(MC)
        assert row["balance_tokens"] == 50 and row["used_tokens"] == 50
        assert store.usage(MC)[0]["total_tokens"] == 50

        # 把余额耗尽 → 下一次调用必须直接拒绝，且不触达底层 provider
        store.charge_llm(MC, 50, 0, model="x")
        before = inner.calls
        with pytest.raises(Exception) as exc:
            wrapped.complete([{"role": "user", "content": "hi again"}])
        assert "余额不足" in str(exc.value)
        assert inner.calls == before
    finally:
        metering.reset_current_machine(token)
        metering.configure(None)


def test_no_machine_context_means_no_charge(tmp_path):
    store = CloudStore(tmp_path / "cloud.db")
    metering.configure(store)
    try:
        inner = _FakeProvider()
        assert metering.wrap_provider(inner) is inner  # 上下文外不包
        inner.complete([])
        assert inner.calls == 1
    finally:
        metering.configure(None)


def test_build_provider_wraps_only_inside_machine_context(tmp_path):
    from kagent.cloud.metering import MeteredProvider
    from kagent.llm.providers import OpenAICompatibleProvider, build_provider

    store = CloudStore(tmp_path / "cloud.db")
    store.ensure_machine(MC)
    store.add_credits(MC, 10)
    cfg = SimpleNamespace(
        llm_provider="openai", llm_base_url="https://example.invalid/v1",
        llm_api_key="sk-test", llm_model="stub-model",
        llm_request_timeout_s=5.0, llm_strict=False,
    )

    assert isinstance(build_provider(cfg), OpenAICompatibleProvider)

    metering.configure(store)
    token = metering.set_current_machine(MC)
    try:
        wrapped = build_provider(cfg)
        assert isinstance(wrapped, MeteredProvider)
        assert wrapped.name == "openai"
    finally:
        metering.reset_current_machine(token)
        metering.configure(None)


def test_desktop_shell_url_helpers():
    from kagent import desktop

    assert desktop.normalize_remote_url("example.com") == "https://example.com/"
    assert desktop.normalize_remote_url("ftp://x") is None
    assert desktop.normalize_remote_url("") is None
    url = desktop.build_shell_url("https://cloud.example/app?x=1", MC)
    assert "kagent_machine=" + MC in url
    assert "x=1" in url
    again = desktop.build_shell_url(url, MC2)
    assert again.count("kagent_machine=") == 1 and MC2 in again
