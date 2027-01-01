"""群聊成员加入事件解析的兼容薄适配器。

本文件只把 ``MessageParsingConfig``、event、共享缓存和入口已确认的可信事件转换成
公共解析器参数。平台字段判定、资料回退、提示词格式化和注入清洗全部留在
``common.parsers.member_join_parser``，未来其他消息入口可以直接复用公共函数。
实时群聊消息解析已由公共完整编排器直接调用同一解析器；本文件保留给旧调用方和测试。
"""

from __future__ import annotations

from typing import Any

from ...common.models.config import MessageParsingConfig
from ...common.parsers.member_join_parser import (
    MemberJoinParseResult,
    TrustedMemberJoinEvent,
    build_fallback_member_join_result,
    is_verified_member_join_fact,
    parse_member_join_notice,
)
from ...common.parsers.platform_api import resolve_call_action
from ...common.utils.logging import log_always, log_detail


async def parse_current_member_join_notice(
    event: Any,
    *,
    config: MessageParsingConfig,
    trusted_event: TrustedMemberJoinEvent | None = None,
    parse_context: dict[str, Any] | None = None,
    logger: Any = None,
) -> MemberJoinParseResult | None:
    """按当前消息解析配置生成成员加入 notice；非目标事件返回 None。"""

    if not config.enable_member_join_parsing or not is_verified_member_join_fact(
        trusted_event,
        event=event,
    ):
        # 总开关关闭时既不解析也不调用平台 API。即使调用方传入正确 dataclass 类型，
        # 只要没有模块私有 token 或不属于当前 event，也必须按非目标事件继续原管线。
        return None

    try:
        result = await parse_member_join_notice(
            event,
            trusted_event=trusted_event,
            call_action=resolve_call_action(event=event),
            parse_context=parse_context,
            # 复用普通消息现有字段开关，避免同一种名称/时间/环境/身份维护重复配置。
            include_member=config.include_sender,
            include_operator=config.include_member_join_operator,
            include_timestamp=config.include_timestamp,
            include_self_id=config.include_member_join_self_id,
            include_environment=config.include_environment,
            include_group_role=config.include_group_role,
        )
    except Exception as exc:
        # 公共层已做逐字段回退；这里仍守住群聊适配边界。已验证事件至少保留可信 ID、
        # 加入方式和各字段占位，不会因为一个未预期 API/代理异常重新变成空消息。
        log_always(
            logger,
            "warning",
            "[ChatPlus] 成员加入事件解析异常，已转稳定占位兜底: %s",
            exc,
        )
        try:
            result = build_fallback_member_join_result(
                trusted_event,
                event=event,
                include_member=config.include_sender,
                include_operator=config.include_member_join_operator,
                include_timestamp=config.include_timestamp,
                include_self_id=config.include_member_join_self_id,
                include_environment=config.include_environment,
            )
        except Exception:
            # 兜底构造自身失败时放弃 notice，但绝不能把异常带回入口主链。
            log_always(
                logger,
                "error",
                "[ChatPlus] 成员加入兜底构造失败，放弃本次 notice",
            )
            return None

    if result is not None:
        log_detail(logger, "[ChatPlus] 成员加入事件解析完成")
    return result
