"""历史记忆层：把过去几天的判断与验证结果变成**当前分析可用的参考**（D7-29）。

用户问题 3：盘中记录的都是孤立快照，「前后总是缺少逻辑性」，昨天的结论今天不参考。
本模块提供三件事：

1. **落盘 archive**：每个交易日收盘/每次状态变更，把判断卡摘要写入
   ``data/memory/judgement_history.jsonl``（只追加，符合 plan §0 硬边界 5）；
2. **统计 accuracy**：按主题（seq）统计历史命中情况——
   证伪率、采信率、平均置信度与实际命中率的偏差（校准）；
3. **注入 context**：产出「历史镜」文本，喂给 LLM prompt 与前端展示，
   让模型知道「上次类似形态后来怎么走的」「我们这个主题的判定准不准」。

设计约束：
- 只读历史，**不改变**当前规则引擎的任何判定；
- 统计样本不足时明确标注「样本不足」，不编造准确率；
- 全部纯 Python，不依赖外部服务。
"""

from __future__ import annotations

import json
import threading
from datetime import datetime

from kagent.paths import data_root

# 绝对路径（P1-6）：原来相对 CWD，打包成桌面应用后判例历史会散落。
# 冻结态指向 ``%LOCALAPPDATA%/Kagent/data``（见 kagent.paths）。
HISTORY_PATH = data_root() / "memory" / "judgement_history.jsonl"
MAX_READ = 400          # 最多回看多少条记录
MIN_SAMPLES = 5         # 统计准确率所需的最少样本
TRAIL_MIN_DELTA = 0.05  # 盘中轨迹写入门槛：置信度变化 ≥ 该值才落一行（D12-04）
_SEAL_LOCK = threading.RLock()

# 主题名（用于历史镜的可读标签）
THEME_LABEL = {
    1: "主线方向",
    2: "情绪位置",
    3: "流动性",
    4: "大小盘风格",
    5: "板块轮动",
}


def _ensure_dir() -> None:
    HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)


def _visible_change(prev: dict, card: dict) -> bool:
    """盘中轨迹的写入门槛：姿态变了，或置信度变化 ≥ ``TRAIL_MIN_DELTA``。"""
    if str(prev.get("stance") or "") != str(card.get("stance") or ""):
        return True
    if str(prev.get("status") or "") != str(card.get("status") or ""):
        return True
    try:
        d = abs(float(prev.get("confidence") or 0) - float(card.get("confidence") or 0))
    except (TypeError, ValueError):
        return True
    return d >= TRAIL_MIN_DELTA


def _mode_of(row: dict) -> str:
    """区分历史行的来源：``trail`` 盘中轨迹 / ``eod`` 日终快照。"""
    return str(row.get("mode") or "eod")


def intraday_trail(as_of: str) -> list[dict]:
    """取某日的**盘中轨迹**（按时间升序），供历史页画「盘中怎么变的」。"""
    rows = [r for r in _read_all() if r.get("as_of") == as_of and _mode_of(r) == "trail"]
    return sorted(rows, key=lambda r: str(r.get("at") or ""))


def record(cards: list[dict], as_of: str, at: str | None = None,
           force: bool = False, eod: bool | None = None) -> int:
    """把当前这批卡的状态追加写入历史（**只追加**）。

    D12-04（2026-12-07 实测教训）：原实现按 ``(as_of, card_id)`` 去重，
    同一天的卡**只记第一次**——14:09 盘面剧变、置信度从 0.45 掉到 0.35，
    历史里却只有一个 10:41 的时间戳，事后再也复盘不出「盘中到底发生了什么」。

    现在分两种写入：

    - 默认（``force=False``）：**日终快照**，同日同卡只写一次（保持原有语义，
      避免每天堆几百行）；
    - ``force=True``：**盘中轨迹**，只要「姿态或置信度有可见变化」就写一行，
      变化门槛 ``TRAIL_MIN_DELTA``（置信度 0.05）防噪声刷屏。

    **结案（P0-2）**：只有**日终快照**才把卡写进证伪档案（``verdict_log``）。
    曾经盘中每一轮只要卡上带着 CONFIRMED/FALSIFIED 徽章就结案，于是
    ``J-20261214-05`` 一天被结案 94 次、在 SUSPENDED 与 CONFIRMED 之间翻转 52 次，
    ``stats().hit_rate`` 的分母直接被这种翻转撑大。盘中只记轨迹，签一次就够了。

    :param force: 盘中轨迹模式
    :param eod: 是否按日终快照处理；``None`` = 跟随 ``force``（``force=True`` 即非日终）
    :return: 实际写入的条数
    """
    _ensure_dir()
    if eod is None:
        eod = not force
    stamp = at or datetime.now().isoformat(timespec="seconds")
    after_close = _after_close()
    existing = set()
    eod_existing: set = set()          # 只看日终行（轨迹行不算，见下方注释）
    last_by_card: dict[str, dict] = {}
    for row in _read_all(limit=None):
        existing.add((row.get("as_of"), row.get("card_id")))
        if row.get("as_of") == as_of:
            # 只拿「盘中轨迹」做比较基线：日终快照（eod）是 10:41 那条，
            # 拿它比会让 10:41 之后的第一次轨迹总是被写一次，之后就失效
            # （实测的 bug：基线取到 eod 行后，force 模式永远判「没变化」）。
            if _mode_of(row) == "trail" or row.get("card_id") not in last_by_card:
                last_by_card[row.get("card_id")] = row
            # 日终判重只能拿 **eod 行** 比（第 9 轮修复）：
            # 原先把轨迹行也算进 ``existing``，于是「盘中先写一版、收盘再写终版」
            # 这个最正常的顺序里，终版被静默跳过（实测 eod write=0），
            # 历史只剩盘中中间态、当天这张卡也不会结案。
            # 收盘后允许用“真正的日终”覆盖/追加今晨误写的 eod（同键再写一条，
            # _final_eod_rows 取最后一条）。条件：已有 eod 是 15:05 前写的。
            # 盘中/测试时钟下仍按旧规则：有 eod 即幂等。
            if _mode_of(row) != "trail" and (not after_close or _row_is_final(row)):
                eod_existing.add((row.get("as_of"), row.get("card_id")))

    written = 0
    # 判「是否翻转过」：**本行要写的结论** 与 **当天已持久化的相反结论** 同时存在。
    #
    # 注意不能用「历史里同时有 CONFIRMED 和 FALSIFIED」当判据——本次要写的这一行
    # 还没落盘，快照里根本看不到它，那样永远判不出翻转（实测 flipped 恒为 False）。
    # 正确口径是：拿本行的 status，去比「写入之前已存在的、相反的那一个」。
    flipped_map: dict[str, bool] = {}
    _rows_all = _read_all(limit=None)
    for c in cards:
        cid0 = str(c.get("id") or "")
        st0 = str(c.get("status") or "")
        if not cid0 or cid0 in flipped_map:
            continue
        if st0 not in ("CONFIRMED", "FALSIFIED"):
            flipped_map[cid0] = False
            continue
        opposite = "FALSIFIED" if st0 == "CONFIRMED" else "CONFIRMED"
        prior = {str(r.get("status") or "") for r in _rows_all
                 if str(r.get("as_of")) == str(as_of) and str(r.get("card_id")) == cid0}
        flipped_map[cid0] = opposite in prior
    with HISTORY_PATH.open("a", encoding="utf-8") as fh:
        for c in cards:
            cid = c.get("id")
            if not cid:
                continue
            key = (as_of, cid)
            prev = last_by_card.get(cid)
            if force:
                if prev is not None and not _visible_change(prev, c):
                    continue    # 盘中轨迹：没变化就不写，防刷屏
            elif key in eod_existing:
                continue     # 日终快照：同日同卡不重复记（只追加语义 + 幂等）
            row = {
                "as_of": as_of,
                "at": stamp,
                "card_id": cid,
                "seq": c.get("seq"),
                "theme": THEME_LABEL.get(int(c.get("seq") or 0), "其他"),
                "title": c.get("title"),
                "stance": c.get("stance"),
                "confidence": c.get("confidence"),
                "status": c.get("status"),
                "structure": (c.get("_structure") or None),
                "main_line": (c.get("concepts") or [])[:2],
                "mode": "trail" if force else "eod",
            }
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            written += 1
            # 自动结案：**日终**快照里卡一旦出了结论（CONFIRMED/FALSIFIED），
            # 就把这一条追加进证伪档案。**只追加、不改写**，同一 (card_id, as_of)
            # 已有结案记录时不重复写（幂等）。
            #
            # ⚠️ 盘中（force=True）**不结案**：徽章在盘中被脉冲反复改写（实测
            # 一张卡一天翻 52 次），拿它当「今天的答案」既不可信也无意义。
            # 不可变预测账本一旦启用，旧 verdict_log（同一卡 ID 的盘中 nowcast、
            # 当天自行结案）就只留作迁移审计，不再追加新的 seal。否则系统会同时
            # 有两本“准确率”：一本是次日冻结验证，一本是当天盘中自评。
            if (eod and str(c.get("status") or "") in ("CONFIRMED", "FALSIFIED")
                    and _legacy_verdict_ledger_enabled()):
                try:

                    # 「是否翻转过」必须用**写这一行之前**的历史判断：
                    # 此刻本行已经落盘，若在里面现读，读到的是刚写进去的自己，
                    # 永远算不出「盘中曾出现相反结论」（实测 deception 判不出来）。
                    _seal_if_new(c, as_of, str(c.get("status")),
                                 flipped=flipped_map.get(cid, False))
                except Exception as exc:  # noqa: BLE001 - 档案失败不影响快照
                    from kagent.runtime import faults

                    faults.record("live.memory_mirror.seal", exc, kind="degraded")
    return written


def _seal_if_new(card: dict, as_of: str, status: str,
                 flipped: bool | None = None) -> None:
    """串行化“查重 → 结案 → 记校准样本”，避免并发线程同时查重后各写一遍。"""
    with _SEAL_LOCK:
        _seal_if_new_locked(card, as_of, status, flipped=flipped)


def _seal_if_new_locked(card: dict, as_of: str, status: str,
                        flipped: bool | None = None) -> None:
    """把一张已有结论的卡写进证伪档案（幂等）。

    :param flipped: 该卡当天是否出现过相反结论；``None`` 时自行按历史判定。
    """
    from kagent.live import verdict_ledger as vl

    cid = str(card.get("id") or "")
    if not cid:
        return
    existing = {str(r.get("card_id")) for r in vl.records(card_id=cid)}
    if cid in existing:
        return
    outcome = (vl.OUTCOME_CONFIRMED if status == "CONFIRMED"
               else vl.OUTCOME_FALSIFIED)
    # 归因必须在**结案时**落值（第 9 轮修复）。
    #
    # 此前这里调 ``vl.seal()`` 没传 cause，而 seal 的默认值是空串 → 26 条结案里
    # 25 条 cause 为空 → ``review_weights`` 只认 wrong_judgement，筛选后只剩 1 条，
    # 永远够不到 20 的门槛，权重从未变过。学习回路断在入口，而不是断在算法。
    if flipped is None:
        flipped = _flipped_today(cid, as_of)
    cause = vl.infer_cause(card, status=status, flipped=flipped)
    vl.seal(
        card, as_of=as_of, outcome=outcome, cause=cause,
        actual={"status": status,
                "confidence": card.get("confidence"),
                "verification": card.get("verification") or {}},
        by="auto",
    )
    # 不再把同 ID nowcast 的同日结案写进 CalibrationStore：那是“拿今天的
    # 走势校准今天的置信度”，会制造乐观的 100% 样本。新的校准样本只能来自
    # prediction_ledger 的冻结预测到期结果；旧 _record_calibration_sample
    # 保留给显式迁移/测试，不再自动接在生产结案路径上。


def _flipped_today(card_id, as_of: str) -> bool:
    """该卡在 ``as_of`` 当天是否出现过**相反结论**（同一天既采信过又证伪过）。

    用途：区分「按规则一次到位」与「盘中先被拉向反面、收盘又翻回来」。
    后者属于被走势欺骗（``deception``），调权重解决不了——该改的是确认点的
    抗噪能力，不是因子可信度。

    口径：同一天同卡的历史里，**同时**出现过 ``CONFIRMED`` 和 ``FALSIFIED``。
    只看一种状态不算翻转（那是正常的一次性结论）。读不到就返回 False（不猜）。
    """
    cid = str(card_id or "")
    if not cid:
        return False
    try:
        rows = [r for r in _read_all(limit=None)
                if str(r.get("as_of")) == str(as_of) and str(r.get("card_id")) == cid]
    except Exception:  # noqa: BLE001 - 判定失败按「没翻转过」处理
        return False
    seen = {str(r.get("status") or "") for r in rows}
    return "CONFIRMED" in seen and "FALSIFIED" in seen


def _record_calibration_sample(card: dict, *, confirmed: bool) -> None:
    """把一条已结案判断记为校准样本（失败只记故障，不影响结案）。

    **口径必须与读侧一致**：``review.py`` 读的是 ``calibrators.calibrate("structure", x)``，
    此处就写 ``"structure"`` 信号；置信度取卡片上的 ``confidence``
    （即用户实际看到的那个数），正确性取结案结论。
    """
    try:
        raw = card.get("confidence")
        if raw is None:
            return
        raw_f = float(raw)
        if not (0.0 <= raw_f <= 1.0):
            return          # 异常值不入库，避免污染校准曲线
        from kagent.agents.review import _calibrators

        _calibrators.record("structure", raw_f, bool(confirmed))
        _calibrators.save()
    except Exception as exc:  # noqa: BLE001 - 校准失败不能影响结案
        from kagent.runtime import faults

        faults.record("live.memory_mirror.calibration", exc, kind="degraded")


def _read_all(limit: int | None = MAX_READ) -> list[dict]:
    """读历史行。``limit=None`` 读全量（写路径需要，见下）。

    警告：写路径（``record``）不能靠 ``_read_all()`` 的截断窗口去判断「上一行是什么」——
    ``MAX_READ`` 只保留最近 N 行，一旦有别的日期的记录把当天的行挤出窗口，
    ``last_by_card`` 就会查不到，盘中轨迹会被误判成「没变化」而漏写。
    """
    if not HISTORY_PATH.exists():
        return []
    rows: list[dict] = []
    try:
        with HISTORY_PATH.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    except OSError:
        return []
    return rows[-limit:] if limit else rows


def seq_by_card() -> dict[str, int]:
    """``card_id -> 主题序号``（来自判断历史，供旧结案的 theme 回填）。

    D15-24：2026-12-15 之前的 verdict seal 因字段名写错（读 ``theme`` 不是
    ``seq``）全部 theme=0。verdict_log 是 append-only，不能改写旧记录；
    ``review_weights`` 读侧用这张表把旧账的主题补回来（20/20 可查）。
    """
    out: dict[str, int] = {}
    for r in _read_all(limit=None):
        cid = str(r.get("card_id") or "")
        seq = r.get("seq")
        if cid and seq is not None:
            try:
                out[cid] = int(seq)
            except (TypeError, ValueError):
                continue
    return out


def accuracy() -> dict:
    """按主题统计历史判定准确率（**仅用唯一日终行**）。

    - ``decided``：已出结论（CONFIRMED / FALSIFIED）的样本数；
    - ``confirmed_rate``：采信率；
    - ``calibration``：平均置信度 vs 实际采信率的偏差（负数=过度自信）。
    """
    # D15-20：要**全量**（默认 _read_all 只读最近 MAX_READ=400 行 → 只剩 ~25 张卡，
    # 准确率被最近几天主导）。765 行全量 → 55 张卡。
    rows = _final_eod_rows(include_today=_after_close())
    by_seq: dict[int, dict] = {}
    for r in rows:
        try:
            seq = int(r.get("seq") or 0)
        except (TypeError, ValueError):
            continue
        if seq <= 0:
            continue
        slot = by_seq.setdefault(seq, {
            "seq": seq, "theme": THEME_LABEL.get(seq, f"J{seq}"),
            "total": 0, "confirmed": 0, "falsified": 0,
            "conf_sum": 0.0, "conf_n": 0,
        })
        slot["total"] += 1
        st = r.get("status")
        if st == "CONFIRMED":
            slot["confirmed"] += 1
        elif st == "FALSIFIED":
            slot["falsified"] += 1
        try:
            slot["conf_sum"] += float(r.get("confidence") or 0)
            slot["conf_n"] += 1
        except (TypeError, ValueError):
            pass

    out: dict[int, dict] = {}
    for seq, s in by_seq.items():
        decided = s["confirmed"] + s["falsified"]
        avg_conf = round(s["conf_sum"] / s["conf_n"], 3) if s["conf_n"] else None
        confirmed_rate = round(s["confirmed"] / decided, 3) if decided else None
        out[seq] = {
            "seq": seq,
            "theme": s["theme"],
            "total": s["total"],
            "decided": decided,
            "confirmed": s["confirmed"],
            "falsified": s["falsified"],
            "confirmed_rate": confirmed_rate,
            "avg_confidence": avg_conf,
            # 校准偏差：正=偏保守，负=过度自信
            "calibration": (round(confirmed_rate - avg_conf, 3)
                            if confirmed_rate is not None and avg_conf is not None else None),
            "sufficient": decided >= MIN_SAMPLES,
        }
    return out


def _after_close() -> bool:
    """今天是否已过最终快照窗（15:05 后）。

    15:00:xx 的行情仍可能未定稿；未到 15:05 时今日的 eod 行也是临时快照，
    不能进准确率，也不能成为最终结案。
    """
    now = datetime.now()
    return now.hour * 60 + now.minute >= 15 * 60 + 5


def _legacy_verdict_ledger_enabled() -> bool:
    """新预测账本可用时，旧 ``verdict_log`` 只读审计、不再写新 seal。"""
    try:
        from kagent.live import prediction_ledger as pl

        return not pl.available()
    except Exception:  # noqa: BLE001 - 读不到新账本时保持旧行为，不丢轨迹
        return True


def _row_is_final(row: dict) -> bool:
    """该 eod 行是否写在 15:05 之后（旧记录/缺 at 的 eod 视为最终，避免重复）。"""
    at = str(row.get("at") or "")
    try:
        hh, mm = at.split("T", 1)[1][:5].split(":")
        return int(hh) * 60 + int(mm) >= 15 * 60 + 5
    except (IndexError, ValueError):
        return True


def _final_eod_rows(*, include_today: bool | None = None,
                    rows: list[dict] | None = None) -> list[dict]:
    """唯一日终行：**去掉盘中 trail**，同 (as_of, card_id) 只留最后一条 eod。

    审计实测 ``accuracy()`` 取“文件最后一行”时，85 张卡里 69 张最后一行是
    trail（12-22 的日终 5 张全 SUSPENDED，却被盘中 4 张 CONFIRMED 覆盖），
    把 88.4% 做成了“最后看到的徽章率”。准确率必须只认日终卡（mode=eod，
    旧记录 mode 为空视为 eod）；未收盘时今天的 eod 也要排除。
    """
    src = _read_all(limit=None) if rows is None else rows
    if include_today is None:
        include_today = _after_close()
    today = datetime.now().date().isoformat()
    try:
        from kagent.live import verdict_ledger

        invalid = set(verdict_ledger.invalid_ids())
    except Exception:  # noqa: BLE001 - 读取 invalid 失败时不额外过滤
        invalid = set()
    latest: dict[tuple[str, str], dict] = {}
    for r in src:
        if r.get("mode") == "trail":
            continue
        cid = str(r.get("card_id") or r.get("id") or "")
        as_of = str(r.get("as_of") or "")
        if not cid:
            continue
        # 已标 invalid（测试夹具/盘前坏数据）不能进入任何准确率/历史镜。
        if cid in invalid:
            continue
        if not include_today and as_of == today:
            continue
        latest[(as_of, cid)] = r
    return list(latest.values())


def recent_lines(days: int = 3, limit: int = 8) -> list[dict]:
    """取最近若干天的**已出结论**记录（供「上次怎么走的」参考）。"""
    rows = [r for r in _final_eod_rows()
            if r.get("status") in ("CONFIRMED", "FALSIFIED")]
    if not rows:
        return []
    dates = sorted({r.get("as_of") for r in rows}, reverse=True)[:days]
    keep = [r for r in rows if r.get("as_of") in dates]
    return keep[-limit:]


def build_mirror(seq: int | None = None) -> dict:
    """生成「历史镜」：当前主题的历史表现 + 最近结论。

    :param seq: 当前卡的主题序号；给出时把该主题放在最前面
    :return: ``{accuracy, recent, notes, calibrated}``
    """
    acc = accuracy()
    recent = recent_lines()
    notes: list[str] = []

    focus = acc.get(seq) if seq else None
    if focus and focus["sufficient"]:
        notes.append(
            f"{focus['theme']}历史 {focus['decided']} 次判定中采信 {focus['confirmed']} 次"
            f"（{focus['confirmed_rate']:.0%}），平均置信度 {focus['avg_confidence']:.2f}，"
            + (f"偏{'保守' if (focus['calibration'] or 0) > 0.05 else '过度自信' if (focus['calibration'] or 0) < -0.05 else '校准良好'}"
               if focus["calibration"] is not None else "")
        )
    elif focus:
        notes.append(f"{focus['theme']}历史样本 {focus['total']} 条，不足 {MIN_SAMPLES} 条，暂不做准确率结论")

    for r in recent[-3:]:
        icon = "✅" if r.get("status") == "CONFIRMED" else "❌"
        notes.append(f"{icon} {r.get('as_of')} {r.get('theme')}：{r.get('title')}")

    return {
        "accuracy": acc,
        "recent": recent,
        "notes": notes,
        "calibrated": bool(focus and focus["sufficient"]),
        "samples": len(_final_eod_rows()),
    }


def mirror_prompt_text(seq: int | None = None) -> str:
    """把历史镜压成一段文本，供 LLM prompt 引用（事实表中标明不可改写）。"""
    # 新口径优先：只展示**冻结预测、到期验证过**的历史，避免把同日 nowcast
    # 的“全对”当成经验回灌给模型。旧可变形 eod 只在迁移期作诊断。
    try:
        from kagent.live import prediction_ledger as pl

        if pl.available():
            return pl.recent_prompt_text(limit=3)
        # 新账本还没有任何记录时，宁可不引用历史，也不把旧同 ID nowcast 的
        # “成绩”回灌给模型。
        return "（尚无到期验证样本，不引用旧盘中成绩）"
    except Exception as exc:  # noqa: BLE001
        from kagent.runtime import faults as _faults
        _faults.record("live.memory_mirror.recent_prompt", exc, kind="degraded")
        pass
    m = build_mirror(seq)
    if not m["notes"]:
        return "（暂无历史记录，本次为首次判断）"
    return "\n".join(f"- {n}" for n in m["notes"])
