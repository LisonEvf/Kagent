"""机器码：按 Windows 硬件指纹生成的安装级身份（``KAG-XXXX-XXXX-XXXX-XXXX``）。

桌面壳启动时调用 :func:`ensure_machine_code`，把机器码拼进远程地址的
``kagent_machine`` 参数；云端网关据此找到这台机器的 Token 余额。

## 指纹口径

只取**重装系统前后都基本不变**的硬件标识，并做一次 SHA-256：

- ``HKLM\\SOFTWARE\\Microsoft\\Cryptography\\MachineGuid``（Windows 安装 GUID）
- 系统盘卷序列号（``GetVolumeInformationW(C:\\ ...)``）
- CPU 型号（``HKLM\\HARDWARE\\DESCRIPTION\\System\\CentralProcessor\\0``）
- 主板 / 整机型号（``HKLM\\HARDWARE\\DESCRIPTION\\System\\BIOS``，有则取）

输出只暴露哈希后的 16 位十六进制（64 bit），不回传原始硬件标识。
拿不到任何硬件标识时（极少数被锁死的系统）退回本地随机 UUID 并落盘，
保证仍能生成一个稳定机器码 —— ``source`` 会记为 ``random``。

**不要**把主机名 / 用户名 / MAC 当主指纹：这些会变（虚拟机、网卡、办公室登录），
换了名称不该丢余额。这里只看机器。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

_CODE_RE = re.compile(r"^KAG(?:-[0-9A-F]{4}){4}$")
_FINGERPRINT_DOMAIN = "kagent-machine-v1\x00"


def format_machine_code(digest_hex: str) -> str:
    """把至少 16 位十六进制摘要格式化成 ``KAG-XXXX-XXXX-XXXX-XXXX``。"""
    raw = digest_hex.strip().upper().replace("-", "")
    if len(raw) < 16 or any(c not in "0123456789ABCDEF" for c in raw[:16]):
        raise ValueError("machine code digest must be >=16 hex chars")
    return "-".join(("KAG", raw[0:4], raw[4:8], raw[8:12], raw[12:16]))


def derive_machine_code(parts: Iterable[str]) -> str:
    """从硬件标识列表稳定地推导机器码（纯函数，方便测试）。"""
    clean = [str(p).strip() for p in parts if p is not None and str(p).strip()]
    if not clean:
        raise ValueError("no hardware parts")
    blob = (_FINGERPRINT_DOMAIN + "\x1f".join(clean)).encode("utf-8")
    return format_machine_code(hashlib.sha256(blob).hexdigest())


def normalize_machine_code(code: str) -> str:
    return str(code or "").strip().upper()


def is_valid_machine_code(code: str) -> bool:
    return bool(_CODE_RE.fullmatch(normalize_machine_code(code)))


# ---------------------------------------------------------------- Windows 硬件


def _winreg_str(root, path: str, name: str) -> str:
    try:
        import winreg

        with winreg.OpenKey(root, path) as key:
            value, _ = winreg.QueryValueEx(key, name)
        return str(value or "").strip()
    except Exception:  # noqa: BLE001 - 缺一项标识不影响其余项
        return ""


def _windows_hardware_parts() -> list[str]:
    parts: list[str] = []
    try:
        import winreg

        guid = _winreg_str(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Cryptography",
            "MachineGuid",
        )
        if guid:
            parts.append(f"machine-guid:{guid}")

        cpu = _winreg_str(
            winreg.HKEY_LOCAL_MACHINE,
            r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
            "ProcessorNameString",
        )
        if cpu:
            parts.append(f"cpu:{cpu}")

        # BIOS 的两个字段在组装机 / 虚拟机上常为空 —— 有则加固，没有不勉强。
        bios = [
            ("bios-vendor", "SystemManufacturer"),
            ("bios-product", "SystemProductName"),
            ("bios-version", "BIOSVersion"),
            ("board", "BaseBoardProduct"),
        ]
        for label, value_name in bios:
            value = _winreg_str(
                winreg.HKEY_LOCAL_MACHINE,
                r"HARDWARE\DESCRIPTION\System\BIOS",
                value_name,
            )
            if value:
                parts.append(f"{label}:{value}")
    except Exception as exc:    # noqa: BLE001
        from kagent.runtime import faults as _faults
        _faults.record('silent.machine_code:114', exc, kind="degraded")
        pass

    # 卷序列号：只读，不需要管理员权限；借 GetVolumeInformationW 的 out 参数拿。
    try:
        import ctypes
        import ctypes.wintypes as wt

        drive = (os.environ.get("SystemDrive") or "C:").rstrip("\\") + "\\"
        serial = wt.DWORD(0)
        ok = ctypes.windll.kernel32.GetVolumeInformationW(
            ctypes.c_wchar_p(drive), None, 0, ctypes.byref(serial), None, None, None, 0
        )
        if ok and serial.value:
            parts.append(f"volume:{int(serial.value):08X}")
    except Exception as exc:    # noqa: BLE001
        from kagent.runtime import faults as _faults
        _faults.record('silent.machine_code:131', exc, kind="degraded")
        pass

    return parts


def collect_hardware_parts() -> list[str]:
    """收集当前机器的硬件指纹因子（顺序稳定）。"""
    if sys.platform == "win32":
        return _windows_hardware_parts()
    # 非 Windows 只是给开发/测试一个稳定结果；正式桌面只发 Windows。
    return [f"platform:{sys.platform}", f"machine:{os.uname().machine}"]


# ---------------------------------------------------------------- 落盘 / 入口


def _write_atomic(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def ensure_machine_code(base_dir: str | Path | None = None) -> str:
    """返回本机机器码，并在 ``<base_dir>/machine.json`` 记下首次生成信息。

    默认 ``base_dir`` 是 :func:`kagent.paths.app_root`（冻结态
    ``%LOCALAPPDATA%/Kagent``，源码态仓库根）。
    """
    if base_dir is None:
        from kagent.paths import app_root

        base_dir = app_root()
    base = Path(base_dir)
    state_file = base / "machine.json"

    old: dict = {}
    try:
        old = json.loads(state_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        old = {}

    parts = collect_hardware_parts()
    if parts:
        code = derive_machine_code(parts)
        source = "hardware"
    else:
        # 拿不到硬件标识：用首次落盘的随机 UUID（之后一直沿用）。
        old_code = normalize_machine_code(str(old.get("machine_code") or ""))
        if is_valid_machine_code(old_code) and old.get("source") == "random":
            code = old_code
        else:
            code = format_machine_code(uuid.uuid4().hex)
        source = "random"

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    first_seen = old.get("first_seen") if old.get("machine_code") == code else None
    doc = {
        "machine_code": code,
        "source": source,
        "first_seen": first_seen or old.get("first_seen") or now,
        "seen_at": now,
    }
    if doc != old:
        try:
            _write_atomic(state_file, doc)
        except OSError:
            # 写不了也不要让应用起不来：机器码本身仍可用（硬件派生）。
            pass
    return code


__all__ = [
    "collect_hardware_parts",
    "derive_machine_code",
    "ensure_machine_code",
    "format_machine_code",
    "is_valid_machine_code",
    "normalize_machine_code",
]
