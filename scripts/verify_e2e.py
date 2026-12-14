"""端到端验收：确认新增能力从快照一路贯通到 API 输出。"""
import io
import json
import sys
import urllib.request

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

BASE = "http://127.0.0.1:8000/api/v2"


def get(path, timeout=180):
    with urllib.request.urlopen(f"{BASE}{path}", timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


checks = []


def check(name, ok, detail=""):
    checks.append((name, ok, detail))
    print(f"{'✅' if ok else '❌'} {name}" + (f"  — {detail}" if detail else ""))


# 1) bootstrap 必须带 sentiment / streak_max
bs = get("/bootstrap")
m = bs["market"]
check("bootstrap.market.sentiment 存在", "sentiment" in m)
check("bootstrap.market.streak_max 存在", "streak_max" in m)
sent = m.get("sentiment") or {}
check("sentiment.available 为布尔", isinstance(sent.get("available"), bool),
      f"phase={sent.get('phase')}")
if sent.get("available"):
    check("sentiment 有 phase", sent.get("phase") is not None)
    check("sentiment.metrics 完整", bool(sent.get("metrics")))
    check("fail_rate 已换算成百分数",
          (sent.get("metrics") or {}).get("fail_rate", 0) > 1,
          f"fail_rate={sent.get('metrics', {}).get('fail_rate')}")

# 2) breadth 新增维度必须都在
b = m["breadth"]
for k in ("fail_rate", "fail_limit", "touched_limit", "promotion_rate", "loss_effect"):
    check(f"breadth.{k} 存在", k in b, str(b.get(k)))

# 3) decided_by 必须如实
check("structure.decided_by 如实", m["structure"].get("decided_by") == "classify_structure",
      str(m["structure"].get("decided_by")))

# 4) rotation.tracking 必须存在
rot = m.get("rotation") or {}
check("rotation.tracking 存在", "tracking" in rot)
if rot.get("tracking"):
    check("tracking 有 rotation_direction",
          bool(rot["tracking"].get("rotation_direction")),
          str(rot["tracking"].get("rotation_direction")))

# 5) pulse 必须带 stages
p = get("/pulse")
check("/pulse 带 stages", isinstance(p.get("stages"), list), f"{len(p.get('stages') or [])} 个阶段")
check("/pulse faults 健康", p.get("faults", {}).get("status") == "ok",
      str(p.get("faults", {}).get("total")))

# 6) 契约一致：前端 types.ts 声明的字段后端都要有
check("breadth 无 undefined 关键值",
      b.get("limit_up") is not None and b.get("up_ratio") is not None)

print("\n" + "=" * 50)
fails = [c for c in checks if not c[1]]
print(f"共 {len(checks)} 项，通过 {len(checks) - len(fails)}，失败 {len(fails)}")
if fails:
    sys.exit(1)