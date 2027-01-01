"""用户黑名单通用检查器。

供群聊和私信共用的纯函数，不依赖配置读取，只负责 ID 匹配。
它被设计成纯函数，是为了让 message_guard 只关心“是否命中”，不用知道平台 ID
到底是字符串、整数还是其他可转字符串的值。
"""

from __future__ import annotations

from typing import Any


def is_user_blacklisted(
    *,
    blacklist_user_ids: tuple[str, ...] | list[str] = (),
    sender_id: Any = "",
) -> bool:
    """检查发送者是否在黑名单中。

    参数:
        blacklist_user_ids: 黑名单用户 ID 集合，元素为字符串。
        sender_id: 当前消息发送者的用户 ID，可以是字符串或整数。

    返回:
        True 表示发送者在黑名单中（应忽略该消息），
        False 表示不在黑名单中（正常处理）。

    ID 匹配规则（兼容平台可能返回的不同类型）：
        1. sender_id 原始值直接匹配。
        2. sender_id 转字符串后匹配。
        3. 若 sender_id 字符串为纯数字，转整数后再匹配。

    注意：
        只检查传入的 sender_id，不会从消息内容或事件对象中提取其他用户 ID。
    """

    if not blacklist_user_ids:
        # 负向判断：名单为空时，任何 sender_id 都不应被拦截。
        # 这里返回 False 表示“没有命中黑名单”，让 message_guard 继续后续规则/管线。
        return False

    # sender_str 是当前发送者 ID 的字符串形态。配置文件里的 ID 通常是字符串，
    # 所以这是最主要的匹配形态；sender_id 为 None 时压成 ""，避免 str(None) 误匹配。
    sender_str = str(sender_id) if sender_id is not None else ""

    # 第一层保留原始值比较，兼容调用方传入 int 且名单里也误配置了 int 的情况。
    if sender_id in blacklist_user_ids:
        return True

    # 第二层统一转字符串，这是配置文件里最常见、也最推荐的写法。
    if sender_str in blacklist_user_ids:
        return True

    if sender_str.isdigit():
        # 第三层数字字符串转 int，是为了兼容旧配置或测试里把黑名单写成整数的情况。
        sender_int = int(sender_str)
        # sender_int 只在 sender_str 纯数字时生成，避免 "abc" 这类平台 ID 转 int 抛错。
        if sender_int in blacklist_user_ids:
            return True

    # 走到这里说明三种兼容匹配都没有命中。False 会被 message_guard 理解为“允许继续”。
    return False
