"""群聊接管边界。只管理明确范围内、确实到达本插件的活跃事件。"""

from asyncio import get_running_loop

from ..common.platform.event_control import compatible_profile, suppress_default, uncontested
from ..common.utils.logging import log_detail
from .focus_selector import event_matches
from .history_handoff import read_history_identity
from .trigger_detector import top_level


def _exception(event, state, policy, bot):
    if not state.command:
        return False
    if policy.command_policy == "pass":
        return True
    if policy.command_policy == "allow_list":
        text = top_level(event, bot)[0]
        return bool(text and text.split(maxsplit=1)[0] in policy.allowed_commands)
    return False


def acquire(event, state, cfg, logger):
    """仅在普通处理器开始前取得处理权。无法确认来源、例外或处理状态时保持宿主原行为。"""

    policy = cfg.takeover
    if (
        state.claimed
        or not policy.enabled
        or not policy.groups
        or str(event.get_group_id()) not in policy.groups
    ):
        return False
    identity = read_history_identity(event, None, logger)
    if (
        not identity
        or identity.source.group_id not in policy.groups
        or not identity.bot_id
        or not identity.sender_id
        or not uncontested(event)
    ):
        return False
    if cfg.enable_user_blacklist and identity.sender_id in cfg.blacklist_user_ids:
        return False
    if _exception(event, state, policy, identity.bot_id):
        log_detail(logger, "[ChatPlus] 已放行配置允许的指令")
        return False
    if not callable(getattr(event, "stop_event", None)) or not suppress_default(event, logger):
        return False
    state.claimed = True
    return True


def prepare_candidate(context, event, state, cfg, logger):
    """接管与回复开关完全独立。仅收集时保持默认模型关闭。"""

    collection = state.collection
    if (
        not collection
        or not cfg.reply.enabled
        or state.command
        or collection.status != "written"
        or collection.identity.notice
        or not uncontested(event)
    ):
        log_detail(logger, "[ChatPlus] 当前接管消息只收集，不进入模型")
        return False
    return compatible_profile(context, event, logger)


def valid_center(event, delivery, sessions, logger, *, sent=False):
    return (
        delivery.owner is sessions
        and not sessions.closed
        and not delivery.closed
        and get_running_loop().time() < delivery.deadline
        and event_matches(event, delivery.center, logger, allow_sent=sent)
    )


def release_center(event, state, sessions, logger):
    """非中心事件止于当前回调。只有活跃的中心可进入接下来的平台处理器。"""

    pending = state.pending
    if pending is None:
        return False
    if valid_center(event, pending, sessions, logger) and uncontested(event):
        return True
    if not pending.completed.done():
        pending.completed.set_result(False)
    return False
