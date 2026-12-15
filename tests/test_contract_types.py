"""契约 → 前端类型 的同源校验（P1-3）。

## 为什么单独一个文件

「契约零漂移 / 前后端类型同源」这句话曾经是**假的**：

- ``docs/contracts/json/*`` 停在 12-04，而之后的代码一直在改契约；
- 生成器只手写列了 12 个模块，``iv``（12-12）、``stock_analysis``（12-10）
  等后加的契约**从来没有快照**，于是根本没人比对过；
- ``frontend/src/types.ts`` 是**手抄**的 1697 行。

手抄 + 无快照 = 漂移不可能被发现。这里把「能发现」这件事本身钉死。
"""

from __future__ import annotations

import importlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_DIR = ROOT / "docs" / "contracts" / "json"
GEN_TS = ROOT / "frontend" / "src" / "types.gen.ts"


def test_contract_generator_covers_every_contract_module():
    """生成器必须覆盖**每一个**契约模块（自动发现，不是手写清单）。"""
    import kagent.contracts as contracts

    sys.path.insert(0, str(ROOT / "docs"))
    try:
        gen = importlib.import_module("generate_contract_schemas")
    finally:
        sys.path.pop(0)

    on_disk = {p.stem for p in Path(contracts.__path__[0]).glob("*.py")
               if not p.stem.startswith("__")}
    assert set(gen.MODULES) == on_disk, (
        f"生成器漏了契约模块：{on_disk - set(gen.MODULES)}；"
        f"多出来的：{set(gen.MODULES) - on_disk}")


def test_contract_json_files_exist_for_every_module():
    import kagent.contracts as contracts

    modules = {p.stem for p in Path(contracts.__path__[0]).glob("*.py")
               if not p.stem.startswith("__")}
    missing = sorted(m for m in modules if not (SCHEMA_DIR / f"{m}.json").exists())
    assert missing == [], f"缺少契约 JSON 快照：{missing}（跑 docs/generate_contract_schemas.py）"


def test_types_gen_is_up_to_date():
    """``types.gen.ts`` 必须与契约当前状态一致（不一致就是漂移）。"""
    proc = subprocess.run(
        [sys.executable, "-m", "scripts.gen_types", "--check"],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=300)
    assert proc.returncode == 0, (
        "types.gen.ts 已过期，跑 python -m scripts.gen_types\n"
        + (proc.stdout or "") + (proc.stderr or ""))


def test_generated_types_use_namespace():
    """生成的类型必须放在 ``Contract`` 命名空间里。

    契约里有 8 个名字与 ``types.ts`` 的手写类型**同名不同义**
    （最典型的 ``IntradayPoint``：契约版是分时点，手写版是验证点）。
    若直接同名导出，后者会静默覆盖前者，而 TS **不报错**——
    只会在运行时把字段读成 undefined。
    """
    text = GEN_TS.read_text("utf-8")
    assert "export namespace Contract {" in text
    # 不允许有裸的顶层 export interface（会被 types.ts 的同名类型撞上）
    for line in text.splitlines():
        if line.startswith("export interface "):
            pytest.fail(f"发现顶层导出（会与 UI 类型撞名）：{line}")


def test_known_name_collisions_are_real():
    """把「同名不同义」这件事固化成断言，防止有人为了"对齐"而硬合并。"""
    text = GEN_TS.read_text("utf-8")
    # IntradayPoint 在契约里是分时点
    idx = text.find("export interface IntradayPoint")
    assert idx > 0
    body = text[idx:idx + 400]
    assert "time:" in body and "price:" in body, "契约版 IntradayPoint 应是分时点"

    manual = (ROOT / "frontend" / "src" / "types.ts").read_text("utf-8")
    midx = manual.find("export interface IntradayPoint")
    assert midx > 0
    mbody = manual[midx:midx + 400]
    assert "criterion" in mbody or "refs" in mbody, "手写版 IntradayPoint 应是验证点"
    assert "time:" not in mbody, "两个 IntradayPoint 语义不同，不能合并"


def test_schema_files_are_valid_json():
    for f in SCHEMA_DIR.glob("*.json"):
        try:
            doc = json.loads(f.read_text("utf-8"))
        except json.JSONDecodeError as exc:
            pytest.fail(f"{f.name} 不是合法 JSON：{exc}")
        assert isinstance(doc, dict) and doc, f"{f.name} 是空文件"


# ---------------------------------------------------------------- D15-14：同名冲突与真正被消费

def test_rulehit_collision_is_disambiguated_not_dropped():
    """``RuleHit`` 在 base 与 iv 同名不同义：后者不能被静默丢掉。

    此前 ``_collect`` 遇到同名就 ``continue`` → 生成出的 ``Contract.RuleHit``
    只有 base 版（rule_id/result/detail/evidence），``IntervalFeature.hits``
    被推断成错误形状、iv 字段（entered_kagent/evidence_level/…）全部丢失。
    """
    text = GEN_TS.read_text("utf-8")
    assert "export interface IvRuleHit {" in text, "iv 的 RuleHit 被静默丢了"
    assert "export interface RuleHit {" in text, "base 的 RuleHit 必须保留"
    # IntervalFeature.hits 必须指向 IvRuleHit
    idx = text.find("export interface IntervalFeature {")
    assert idx > 0
    body = text[idx:idx + 1500]
    assert "Array<IvRuleHit>" in body, "IntervalFeature.hits 仍指向 base 版 RuleHit"
    # iv 版特有字段要在 IvRuleHit 里
    vidx = text.find("export interface IvRuleHit {")
    vbody = text[vidx:vidx + 1200]
    for field in ("entered_kagent", "evidence_level", "confirm", "falsify"):
        assert field in vbody, f"IvRuleHit 缺 {field}"


def test_types_ts_consumer_path_is_wired():
    """``types.ts`` 必须真正 re-export 生成的 ``Contract`` 命名空间。"""
    manual = (ROOT / "frontend" / "src" / "types.ts").read_text("utf-8")
    assert "from './types.gen'" in manual, "types.ts 没有引用 types.gen.ts"
    assert "Contract" in manual


def test_gen_types_script_is_wired_in_package_json():
    import json

    pkg = json.loads((ROOT / "frontend" / "package.json").read_text("utf-8"))
    assert "gen:types" in pkg.get("scripts", {}), "package.json 缺 gen:types 脚本"
