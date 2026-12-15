"""测试门禁：把 docs/TESTING.md 的纪律变成可执行检查。

## 它检查什么

1. **默认回归必须全绿**（不含 live/slow/integration）
2. **耗时不能劣化**——超过基线阈值就失败，逼你去看 `--durations`
3. **测试不得污染生产数据目录**（跑前跑后对比 MD5）
4. **不能静默新增 skip/xfail**（skip 会让「全绿」失真）

## 用法

    python scripts/test_gate.py            # 完整门禁
    python scripts/test_gate.py --quick    # 只跑 + 校验污染（跳过耗时检查）

退出码：0 通过；1 有门禁失败。
"""

from __future__ import annotations

import argparse
import hashlib
import io
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

# ⚠️ 不能在模块级替换 sys.stdout：那样**一 import 就污染整个进程**，
# pytest 收集这个模块时会踩到「I/O operation on closed file」（实测）。
# 改成只在 __main__ 入口里包裹。
def _utf8_stdout() -> None:
    try:
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                                      errors="replace")
    except (AttributeError, ValueError):
        pass

ROOT = Path(__file__).resolve().parents[1]

#: npm 可执行文件（Windows 上是 npm.cmd，需要 shell=False 时能找到）
NPM = shutil.which('npm') or shutil.which('npm.cmd') or 'npm'

#: 需要防测试污染的生产目录。早先只看 ``data/settings/pool``——而本轮新接的
#: ``data/calibration.json``、``data/memory/*.jsonl``、``data/history/theme_lines``
#: 全在视野之外。只守一个目录，等于把「已守住」误当成「都守住了」。
#: 注意 ``data/settings`` 已包含 ``pool/`` 子目录，不必重复列举。
PROTECTED_DIRS = (
    ROOT / "data" / "settings",
    ROOT / "data" / "memory",
    ROOT / "data" / "history" / "theme_lines",
    # ⚠️ 以前漏了它，于是「测试隔离失效 → 写生产缓存」这件事**在门禁里完全隐形**
    # （实测：跑一次全量会写 7 个 data/cache/live/*.json）。
    # 注意：后端在跑时这些文件本来就会变，所以下面 `_BACKEND_WRITE_HINTS`
    # 仍把它归入「无法归因」而非「通过」。
    ROOT / "data" / "cache",
)
#: 单文件形式的写盘目标（不在目录 glob 里，单独点名）
PROTECTED_FILES = (
    ROOT / "data" / "calibration.json",
)

#: 基线：1921 例约 53s（2026-12-14，已关闭重试退避）。
#: 留 60% 余量：慢到这个程度说明有新用例在真实等待，值得排查。
BASELINE_SECONDS = 90.0


def _md5_tree(d: Path) -> dict[str, str]:
    """目录下（含一级子目录）所有 json/jsonl 的 MD5，键为相对路径。"""
    if not d.exists():
        return {}
    out: dict[str, str] = {}
    for p in d.rglob("*"):
        if p.is_file() and p.suffix in (".json", ".jsonl"):
            out[str(p.relative_to(d))] = hashlib.md5(p.read_bytes()).hexdigest()
    return out


def _snapshot() -> dict[str, str]:
    """受保护区的整体快照（目录 + 单文件）。"""
    snap: dict[str, str] = {}
    for d in PROTECTED_DIRS:
        for k, v in _md5_tree(d).items():
            # 用相对仓库的路径做键，避免不同层同名文件互相覆盖
            snap[str((d / k).relative_to(ROOT))] = v
    for f in PROTECTED_FILES:
        if f.exists():
            snap[str(f.relative_to(ROOT))] = hashlib.md5(f.read_bytes()).hexdigest()
    return snap


#: 后端常驻进程会持续改写的路径特征（快照 / 脉冲流水 / 实时缓存）。
#: 这些文件的变化**不能**当作「测试污染」的定论，但也不能当作通过。
_BACKEND_WRITE_HINTS = (
    "cache\\live", "cache/live",
    # 后端取数时也会写历史 K 线缓存（实测踩到：门禁跑起来后
    # data/cache/history/k_*.json 被后端刷新，被误报成"测试改写"）
    "cache\\history", "cache/history",
    "memory\\judgement_history", "memory/judgement_history",
    "memory\\signal_ledger", "memory/signal_ledger",
    "memory\\stock_analysis", "memory/stock_analysis",
    "memory\\analysis_trace", "memory/analysis_trace",
    "memory\\daily", "memory/daily",
    # 验证引擎的状态（P1-1 起落盘）：后端每轮 pulse 都会写它
    "memory\\verify_state", "memory/verify_state",
    # 阶段执行痕迹（P2-3）
    "memory\\phase_marks", "memory/phase_marks",
    "hermes_index", "watchlist.json", "settings\\pool", "settings/pool",
    "history\\theme_lines", "history/theme_lines",
)


def _looks_like_backend_write(path: str) -> bool:
    """该路径是否属于后端脉冲会实时改写的范围。"""
    return any(h in path for h in _BACKEND_WRITE_HINTS)


def _backend_running() -> int | None:
    """探测 8000 端口是否有后端在跑（返回 PID 或 None）。

    优先读 ``/health``；连不上返回 ``None``（视为没起后端）。
    **探测到在跑但不能确定 PID 时返回 -1**——不能返回 None，
    否则 `if running:` 会把「后端在跑」误判成「没起后端」，
    污染就会被当成测试改写的铁证。
    """
    try:
        import json as _json
        import urllib.request

        with urllib.request.urlopen("http://127.0.0.1:8000/health", timeout=1.5) as r:
            body = _json.loads(r.read().decode("utf-8") or "{}")
        if isinstance(body, dict) and body.get("pid"):
            return int(body["pid"])
        # 老版本后端没返回 pid：能连上就说明**确实有后端在跑**，
        # 只是不知道是谁。必须返回 -1（"在跑但不知 PID"），不能返回 None。
        return -1
    except Exception:  # noqa: BLE001
        pass

    # /health 连不上，但端口可能仍被占用（老后端、或后台任务）。
    # 直接探测 8000 是否有监听：有 → -1（在跑，但不知道 PID）。
    try:
        import socket

        with socket.create_connection(("127.0.0.1", 8000), timeout=1.0):
            return -1
    except OSError:
        return None


def _run(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "pytest", *args],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )


def _git_porcelain() -> str:
    """``git status --porcelain`` 的输出（用于判断生成器有没有改动工作区）。"""
    try:
        return subprocess.run(["git", "status", "--porcelain"], cwd=ROOT,
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=60).stdout or ""
    except (OSError, subprocess.SubprocessError):
        return ""


def main() -> int:
    # D15-14：让所有子进程继承 UTF-8 输出。此前门禁自身设了 utf-8，子进程没有 ——
    # 默认 GBK 控制台下 pytest 的 test_plan_refs / 因果链检查会因打印 ✅ 抛
    # UnicodeEncodeError，**同一份代码在两种环境下一个失败一个通过**。
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true", help="跳过耗时检查")
    args = ap.parse_args()

    failures: list[str] = []
    warnings: list[str] = []

    # ⚠️ 先探测后端：它在跑的话，本轮门禁的**两项**结论都不可信——
    # ①它持续写 data/，会让「污染」无法归因；
    # ②它和测试抢 CPU/网络，耗时基线也失去意义（实测 40s → 79s）。
    # 与其让人对着噪声排查，不如一开始就说清楚。
    backend = _backend_running()
    if backend:
        who = f"PID {backend}" if backend > 0 else "PID 未知"
        print(f"⚠️  检测到后端正在运行（8000 端口，{who}）。")
        print("   本轮「数据污染」和「耗时」两项结论都会失真，建议先停掉后端再跑。")

    print("[1/8] 生产数据目录保护检查（跑之前建快照）")
    before = _snapshot()
    print(f"      {len(before)} 个文件")

    print("[2/8] 默认回归（不含 live / slow / integration）")
    proc = _run(["-q", "-p", "no:faulthandler"])
    tail = (proc.stdout or "").strip().splitlines()[-3:]
    for line in tail:
        print("      " + line)
    if proc.returncode != 0:
        failures.append(f"测试失败（exit={proc.returncode}）")
        print("\n--- 失败详情（尾部）---")
        print("\n".join((proc.stdout or "").splitlines()[-40:]))

    # 解析 "1921 passed, 2 deselected in 53.35s"
    seconds = None
    for line in (proc.stdout or "").splitlines()[::-1]:
        if " in " in line and ("passed" in line or "failed" in line):
            try:
                # 形如 ``2217 passed, 2 deselected in 67.48s (0:01:07)``：
                # 超过 60s 后 pytest 会追加 ``(M:SS)``，直接 rstrip("s") 解析不了。
                # 用正则只取 ``in`` 之后的第一段数字。
                m = re.search(r"\bin\s+([\d.]+)s", line)
                seconds = float(m.group(1)) if m else None
            except ValueError:
                pass
            break

    if " skipped" in (proc.stdout or "") and "skipped" in tail[-1]:
        failures.append("出现了 skip——skip 会让「全绿」失真，请确认是否为预期")

    print("\n[3/8] 生产数据目录未被污染")
    after = _snapshot()
    changed = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
    if changed:
        # 后端常驻进程也在往同一个 data/ 写（快照、judgement_history、
        # signal_ledger……）。有后端在跑时，这里的差异**无法归因给测试**：
        # 既可能是真污染，也可能只是后端脉冲。如实报「不确定」，不当通过。
        running = _backend_running()
        if running and all(_looks_like_backend_write(k) for k in changed):
            # 有后端在跑且变化都落在它必然改写的范围里 → **不算失败**。
            #
            # 这一条此前是 `failures.append`，结果是：只要后端开着，
            # 门禁就永远过不了 —— 而门禁过不了的原因又不是真的有问题，
            # 是"无法归因"。一个永远红着的检查等于没有检查，人会直接忽略它。
            # 所以改成 WARN，并在结尾单独列出「未覆盖项」。
            print(f"      ⚠️ 有后端在跑（{running}），{len(changed)} 处变化属其正常写入，"
                  f"本轮**未能**验证测试隔离")
            if len(changed) <= 5:
                print(f"         变化：{changed}")
            else:
                print(f"         变化（前 5）：{changed[:5]} …")
            warnings.append(f"测试隔离未验证（后端运行中）：{len(changed)} 处变化")
        else:
            failures.append(f"生产数据被测试改写：{changed}")
            print(f"      ❌ 变化：{changed}")
    else:
        print("      ✅ 无变化")

    if not args.quick:
        print(f"\n[耗时] 基线 {BASELINE_SECONDS:.0f}s")
        if seconds is None:
            failures.append("无法解析耗时")
        elif seconds > BASELINE_SECONDS:
            if backend:
                # 后端在跑会抢 CPU/网络，慢下来是预期内的，不能算失败。
                print(f"      ⚠️ {seconds:.1f}s 超过基线 {BASELINE_SECONDS:.0f}s，"
                      f"但后端在跑（{backend}），本轮不计为失败")
                warnings.append(f"耗时未验证（后端运行中）：{seconds:.1f}s")
            else:
                failures.append(f"耗时 {seconds:.1f}s 超过基线 {BASELINE_SECONDS:.0f}s")
                print(f"      ❌ {seconds:.1f}s —— 用 --durations=20 查根因")
        else:
            print(f"      ✅ {seconds:.1f}s")

    print("\n[4/8] README 数字与实测一致")
    # 手写的数字会随代码失真，而失真的数字比没有数字更糟（复盘 §4.6：曾有 7 个互斥的测试数）。
    # 这里直接调生成器的 --check：不一致就失败，让 README 永远追着代码跑。
    try:
        dm = subprocess.run(
            [sys.executable, "-m", "scripts.docs_metrics", "--check"],
            cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=300)
        msg = ((dm.stdout or "") + (dm.stderr or "")).strip().splitlines()
        for line in msg[-2:]:
            print("      " + line)
        if dm.returncode != 0:
            failures.append("README 数字区块过期（运行 python -m scripts.docs_metrics）")
        else:
            print("      ✅ 一致")
    except (OSError, subprocess.SubprocessError) as exc:
        failures.append(f"无法校验 README 数字：{exc}")

    print("\n[5/8] 契约快照与前端类型与代码一致")
    # 「契约零漂移」这句话曾经是**假的**：生成器只手写列了 12 个模块，
    # iv / stock_analysis 等后加的契约从来没有快照，于是没人比对过。
    # 现在两道检查：①契约 JSON 重生成无 diff ②types.gen.ts 重生成无 diff。
    for label, argv, topup in (
        ("契约 JSON", [str(ROOT / "docs" / "generate_contract_schemas.py")], None),
        ("前端类型", ["-m", "scripts.gen_types", "--check"], None),
    ):
        try:
            before = _git_porcelain()
            proc = subprocess.run([sys.executable, *argv], cwd=ROOT, capture_output=True,
                                  text=True, encoding="utf-8", errors="replace", timeout=300)
            after = _git_porcelain()
            out = ((proc.stdout or "") + (proc.stderr or "")).strip().splitlines()
            for line in out[-1:]:
                print("      " + line)
            if proc.returncode != 0:
                failures.append(f"{label} 校验失败（exit={proc.returncode}）")
            elif before != after and label == "契约 JSON":
                failures.append(f"{label} 重新生成后有变化——快照已过期，请提交 docs/contracts/")
            else:
                print(f"      ✅ {label}")
        except (OSError, subprocess.SubprocessError) as exc:
            failures.append(f"无法校验{label}：{exc}")

    print("\n[6/8] 策略库条目合规 + 文档未过期")
    # 策略库的价值全在"可追溯"：每个结论都要有复现命令与证伪条件。
    # 这里两道检查：①条目合规 ②docs/STRATEGY_LIBRARY.md 与代码一致。
    try:
        before = _git_porcelain()
        proc = subprocess.run([sys.executable, "-m", "scripts.strategy_library", "--check"],
                              cwd=ROOT, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=120)
        last = ((proc.stdout or "") + (proc.stderr or "")).strip().splitlines()
        for line in last[-1:]:
            print("      " + line)
        if proc.returncode != 0:
            failures.append("策略库有条目不合规（缺证伪条件/来源/样本量）")
        else:
            print("      ✅ 条目合规")
        # 文档一致性
        subprocess.run([sys.executable, "-m", "scripts.strategy_library", "--write"],
                       cwd=ROOT, capture_output=True, timeout=120)
        after = _git_porcelain()
        if before != after:
            failures.append("docs/STRATEGY_LIBRARY.md 已过期，请运行 "
                            "python -m scripts.strategy_library --write 并提交")
        else:
            print("      ✅ 文档一致")
    except (OSError, subprocess.SubprocessError) as exc:
        failures.append(f"无法校验策略库：{exc}")

    print("\n[7/8] 因果链断点健在")
    # 教训 → 可执行断言（P3-2）。这里只查「断言还在不在」，
    # 不逐条跑 —— 那要 1 分钟，而全量回归已经把它们跑过了。
    # 这一步拦的是**改名/删除**：文档说✅通过，实际测试早被删了，是最典型的腐烂。
    try:
        proc = subprocess.run([sys.executable, "-m", "scripts.causal_links"],
                              cwd=ROOT, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=600)
        lines = ((proc.stdout or "") + (proc.stderr or "")).strip().splitlines()
        ok_line = next((ln.strip() for ln in lines if "条断言存在" in ln), "")
        if proc.returncode != 0:
            failures.append("因果链有断点（教训对应的断言已不存在）")
            for ln in lines:
                if ln.strip().startswith("x ") or "不存在" in ln:
                    print("      " + ln.strip())
        else:
            print(f"      ✅ {ok_line}")
    except (OSError, subprocess.SubprocessError) as exc:
        failures.append(f"无法校验因果链：{exc}")

    print("\n[8/8] 前端断言")
    # 前端此前**零断言**（计划验收 #11：前端断言 0 条）。
    # 这里跑 `npm test`（node:test，零依赖）。
    try:
        fe = subprocess.run(
            [NPM, "test", "--silent"], cwd=ROOT / "frontend", capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=300, shell=False)
        out = ((fe.stdout or "") + (fe.stderr or ""))
        passed = re.search(r"ℹ pass (\d+)", out)
        failed = re.search(r"ℹ fail (\d+)", out)
        if fe.returncode != 0:
            failures.append(f"前端测试失败（pass={passed.group(1) if passed else '?'}）")
            tail = (out.strip().splitlines() or ["(无输出)"])[-1]
            print("      ❌ " + tail[:120])
        else:
            print(f"      ✅ {passed.group(1) if passed else '?'} 条通过"
                  f"，{failed.group(1) if failed else '0'} 条失败")
    except (OSError, subprocess.SubprocessError) as exc:
        failures.append(f"无法运行前端测试：{exc}")

    print("\n" + "=" * 52)
    if failures:
        print("门禁未通过：")
        for f in failures:
            print("  ✗", f)
        if warnings:
            print("\n另有未验证项：")
            for w in warnings:
                print("  ⚠️", w)
        return 1
    if warnings:
        # 「通过」和「全都验过了」是两件事。有后端在跑时，
        # 隔离与耗时这两项根本没验成 —— 必须说出来，不能混进绿色的 ✅ 里。
        print("门禁通过 ✅（但有未验证项）")
        for w in warnings:
            print("  ⚠️", w)
        print("  → 停掉后端再跑一次可覆盖这些项")
        return 0
    print("门禁通过 ✅")
    return 0


if __name__ == "__main__":
    _utf8_stdout()
    sys.exit(main())
