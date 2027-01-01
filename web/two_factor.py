"""只接受 AstrBot 插件配置。Web 不负责生成、绑定或返回密钥。"""

import hashlib
import re
import time
from collections import deque
from datetime import datetime, timezone

from . import WebDependencyError

_PYOTP_PACKAGE = "pyotp>=2.9.0"
_PYOTP_ERRORS = (ImportError, OSError, RuntimeError, AttributeError, TypeError, ValueError)


class TwoFactor:
    def __init__(self, config):
        enabled = config.get("web_panel_2fa_enabled", False)
        if type(enabled) is not bool:
            raise ValueError("二次验证开关必须是布尔值，已停止启动 Web 面板")
        self.enabled = enabled
        self.revision = "off"
        self._failures = deque()
        if not enabled:
            return

        raw = config.get("web_panel_2fa_secret")
        key = "".join(raw.split()).upper() if isinstance(raw, str) and raw.isascii() else ""
        if not re.fullmatch(r"[A-Z2-7]{32}", key):
            raise ValueError("请在 AstrBot 插件配置中填写 32 位 Base32 二次验证密钥，已停止启动 Web 面板")
        try:
            import pyotp

            self._totp = pyotp.TOTP(key, digits=6, interval=30)
        except _PYOTP_ERRORS:
            # 只在已开启二次验证时要求可用的验证器。异常不带配置及密钥。
            raise WebDependencyError(_PYOTP_PACKAGE) from None
        if (
            not callable(getattr(self._totp, "verify", None))
            or getattr(self._totp, "interval", None) != 30
        ):
            raise WebDependencyError(_PYOTP_PACKAGE)
        self.revision = hashlib.sha256(key.encode("ascii")).hexdigest()

    def consume(self, code, state: dict) -> bool:
        """只在密码校验成功后调用，检查与标记在同一事件循环中完成。"""
        if not self.enabled:
            return True
        # 即使受保护 IP 也受此限制。按面板计数，切换来源不能增加尝试次数。
        now = time.monotonic()
        while self._failures and now - self._failures[0] >= 60:
            self._failures.popleft()
        if len(self._failures) >= 5:
            return False
        if isinstance(code, str) and re.fullmatch(r"[0-9]{6}", code):
            step = int(time.time()) // self._totp.interval
            last = state.get("last_otp_step", -1)
            for candidate in (step, step - 1, step + 1):
                if candidate <= last:
                    continue
                at = datetime.fromtimestamp(candidate * self._totp.interval, timezone.utc)
                try:
                    matched = self._totp.verify(code, for_time=at)
                except _PYOTP_ERRORS:
                    raise WebDependencyError(_PYOTP_PACKAGE) from None
                if matched:
                    state["last_otp_step"] = candidate
                    self._failures.clear()
                    return True
        self._failures.append(now)
        return False
