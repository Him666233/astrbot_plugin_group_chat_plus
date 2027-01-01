"""群聊总名单策略。特定功能自己的白名单只能继续收窄范围。"""

from dataclasses import dataclass


def group_ids(values) -> frozenset[str]:
    """兼容旧配置中的整数群号，忽略空项，保留含前导零的字符串 ID。"""
    if not isinstance(values, (tuple, list, set, frozenset)):
        raise ValueError("群聊名单必须为列表")
    if any(type(item) not in (str, int) for item in values):
        raise ValueError("群聊名单只能包含群号或会话标识")
    return frozenset(str(value).strip() for value in values if str(value).strip())


@dataclass(frozen=True)
class GroupPolicy:
    enabled: bool
    mode: str
    entries: frozenset[str]

    @classmethod
    def from_config(cls, config):
        mode = config.get("enabled_groups_mode", "whitelist")
        if mode not in ("whitelist", "blacklist"):
            raise ValueError("群聊名单模式只能为 whitelist 或 blacklist")
        return cls(
            config.get("enable_group_chat", True) is True,
            mode,
            group_ids(config.get("enabled_groups", [])),
        )

    def allows(self, group_id, origin="") -> bool:
        group = str(group_id or "").strip()
        if not self.enabled or not group:
            return False
        if not self.entries:
            return True
        hit = group in self.entries or str(origin) in self.entries
        return hit if self.mode == "whitelist" else not hit
