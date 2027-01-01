"""消息链槽位解析器。

这个模块是“单个消息段该怎么变成文本”的分发中心。上游 chain_in_place_parser 会按索引
逐个调用 parse_component_at，本模块再根据归一化后的 seg_type 把槽位交给具体解析器：
    text -> 普通文本
    identity slot -> 身份块
    media -> 图片/语音/视频/文件摘要
    at/reply/poke/forward -> 结构化事件文本
    misc/unknown -> 杂项或未知组件兜底

这里保持“命中一个类型就替换并 return”的顺序，是为了让组件只被一个语义处理。
例如 forward 里可能也带 content 字段，但它必须进入转发解析，而不是被当普通文本。
"""

from __future__ import annotations

from typing import Any

from .at_parser import parse_at_segment
from .component_normalizer import normalize_segment
from .forward_context import forward_bool
from .media_parser import parse_media_segment
from .identity_slot_parser import (
    replace_at_target_identity_slot,
    replace_current_sender_identity_slot,
    replace_forward_sender_identity_slot,
    replace_person_identity_slot,
    replace_reply_sender_identity_slot,
    replace_self_environment_identity_slot,
)
from .misc_segment_parser import (
    parse_face_segment,
    parse_json_segment,
    parse_named_structured_segment,
    parse_unknown_segment,
)
from .parser_runtime import ParserRuntime, SCOPE_CURRENT, SCOPE_REPLY
from .poke_parser import parse_poke_segment
from .replacement_text import bounded_inline_text, block_text, inline_text, media_text
from .text_segment import make_text_segment


async def parse_component_at(
    chain: list[Any],
    index: int,
    runtime: ParserRuntime,
) -> None:
    """解析并替换消息链中的单个组件槽位。

    参数:
        chain: 当前工作消息链；只会修改 index 指向的一个槽位。
        index: 要解析的组件位置，越界时直接返回。
        runtime: 当前解析运行时，决定 @ 自身识别、引用/转发嵌套作用域和 API 调用能力。

    副作用:
        把目标槽位替换为文本消息段。文本、@、媒体、引用、转发、戳一戳和身份槽位
        都在原位置被转换，不会把组件摘要移动到消息头或消息尾。

    返回:
        不返回文本；结果写回 chain[index]。
    """

    if index < 0 or index >= len(chain):
        # 越界保护：负数 index 或超过链长都不能解析。
        # 这里直接返回，是因为调用者可能在遍历过程中传入不可信 index。
        return

    segment = chain[index]
    # segment 是当前要解析的原始槽位。它可能是 AstrBot 组件、dict、字符串或未知对象。
    seg_type, data = normalize_segment(segment)
    # seg_type 是归一化后的组件类型，例如 text/image/reply/forward。
    # data 是该组件的字段字典，后续 handler 用它读取 url、sender_id、content 等值。

    # 分发顺序很重要：先处理最明确、最简单的文本和身份槽位，再处理更复杂的嵌套组件。
    # 每个 handler 返回 True 表示已经完成替换，后续 handler 不再参与。
    if _handle_plain_text_slot(chain, index, seg_type, data):
        return

    if await _handle_identity_slot(chain, index, seg_type, data, runtime):
        return

    if _handle_media_slot(chain, index, seg_type, data):
        return

    if await _handle_at_slot(chain, index, seg_type, segment, runtime):
        return

    if await _handle_reply_slot(chain, index, seg_type, segment, runtime):
        return

    if _handle_poke_slot(chain, index, seg_type, segment, runtime):
        return

    if await _handle_forward_slot(chain, index, seg_type, segment, runtime):
        return

    if _handle_misc_slot(chain, index, seg_type, data):
        return

    # 所有已知类型都未命中时，保留类型和压缩后的原始数据，方便维护者以后补解析器。
    _replace(chain, index, inline_text(parse_unknown_segment(seg_type, data)))


def _handle_plain_text_slot(
    chain: list[Any],
    index: int,
    seg_type: str,
    data: dict[str, Any],
) -> bool:
    """处理普通文本槽位。

    参数:
        chain/index: 要写回的工作链和槽位位置。
        seg_type/data: normalize_segment 得到的类型和数据。

    返回:
        当前槽位是 text/plain 并已替换时返回 True，否则返回 False。
    """

    if seg_type not in {"text", "plain"}:
        # 负向判断：不是普通文本就交给后面的身份/媒体/@ 等 handler。
        return False
    # 普通文本也会写回统一 text 段。这样后续 renderer 只面对一种文本结构。
    _replace(chain, index, inline_text(_parse_plain_text(data)))
    return True


async def _handle_identity_slot(
    chain: list[Any],
    index: int,
    seg_type: str,
    data: dict[str, Any],
    runtime: ParserRuntime,
) -> bool:
    """处理身份槽位组件。

    参数:
        chain/index: 要写回的工作链和槽位位置。
        seg_type/data: 身份槽位类型和数据。
        runtime: 当前解析运行时，提供自身身份、event 和 API 入口。

    返回:
        命中身份槽位并完成替换时返回 True，否则返回 False。
    """

    if seg_type == "current_sender_identity":
        # 当前发送者身份允许读取 event，并且允许附加当前聊天环境。
        await replace_current_sender_identity_slot(
            chain,
            index,
            runtime,
            sender_name=data.get("sender_name", ""),
            sender_id=data.get("sender_id", ""),
            group_role=data.get("group_role", ""),
            group_name=data.get("group_name", ""),
            group_id=data.get("group_id", ""),
        )
        return True

    if seg_type == "self_environment_identity":
        # AI 自身环境身份用于提示词里明确“你是谁、在哪个群环境里”。
        await replace_self_environment_identity_slot(
            chain,
            index,
            runtime,
            group_role=data.get("group_role", ""),
            group_name=data.get("group_name", ""),
            group_id=data.get("group_id", ""),
        )
        return True

    if seg_type == "person_identity":
        # 普通人物身份不附加环境 ID，避免把用户 ID 和群 ID 混在一起。
        await replace_person_identity_slot(
            chain,
            index,
            runtime,
            name=data.get("name", ""),
            user_id=data.get("user_id", ""),
            group_role=data.get("group_role", ""),
        )
        return True

    if seg_type == "at_identity":
        # @ 目标身份是内联语义，仍留在原消息位置。
        await replace_at_target_identity_slot(
            chain,
            index,
            runtime,
            target_name=data.get("target_name", data.get("name", "")),
            # target_name 优先读 target_name，兼容旧/简化数据时再退到 name。
            target_id=data.get("target_id", data.get("user_id", "")),
            # target_id 优先读 target_id，退到 user_id，统一表达“被 @ 的目标用户”。
            group_role=data.get("group_role", ""),
        )
        return True

    if seg_type == "reply_sender_identity":
        # 引用发送者身份描述的是被引用消息的原发送者，不套当前环境。
        await replace_reply_sender_identity_slot(
            chain,
            index,
            runtime,
            sender_name=data.get("sender_name", data.get("name", "")),
            sender_id=data.get("sender_id", data.get("user_id", "")),
            group_role=data.get("group_role", ""),
        )
        return True

    if seg_type == "forward_sender_identity":
        # 转发发送者身份描述的是转发节点里的原发送者，不套当前环境。
        await replace_forward_sender_identity_slot(
            chain,
            index,
            runtime,
            # 显式槽位字段优先；字段缺失时使用 for_forward_frame 已逐节点隔离并按需富化的
            # 当前历史发送者。这样身份槽位在节点前缀关闭时仍然可独立工作。
            sender_name=(
                data.get("sender_name", data.get("name", ""))
                or runtime.forward_sender_name
            ),
            sender_id=(
                data.get("sender_id", data.get("user_id", ""))
                or runtime.forward_sender_id
            ),
            group_role=data.get("group_role", "") or runtime.forward_sender_role,
        )
        return True

    return False


def _handle_media_slot(
    chain: list[Any],
    index: int,
    seg_type: str,
    data: dict[str, Any],
) -> bool:
    """处理图片、语音、视频和文件槽位。

    参数:
        chain/index: 要写回的工作链和槽位位置。
        seg_type/data: 媒体类型和媒体数据。

    返回:
        命中媒体类型并完成替换时返回 True，否则返回 False。
    """

    if seg_type not in {"image", "record", "audio", "voice", "video", "file"}:
        # 不是这些媒体类型就返回 False，让后面的 @/reply/forward/misc 继续尝试。
        return False
    # 媒体当前只输出原始可读信息，不做 OCR/ASR/视频理解；后续如接入感知能力，
    # 可以在 parse_media_segment 内扩展，而不是改这里的分发顺序。
    _replace(chain, index, media_text(parse_media_segment(data, segment_type=seg_type)))
    return True


async def _handle_at_slot(
    chain: list[Any],
    index: int,
    seg_type: str,
    segment: Any,
    runtime: ParserRuntime,
) -> bool:
    """处理普通 @ 组件槽位。

    参数:
        chain/index: 要写回的工作链和槽位位置。
        seg_type: 当前组件类型。
        segment: 原始 @ 组件，用于读取完整 @ 数据。
        runtime: 当前解析运行时，提供 AI 自身账号信息。

    返回:
        命中 @ 组件并完成替换时返回 True，否则返回 False。
    """

    if seg_type != "at":
        # 只有普通 at 组件走这里；at_identity 是上面的虚拟身份槽位。
        return False
    if runtime.scope == SCOPE_REPLY:
        # 引用消息内部 @ 使用专用解析器：它可以复用引用消息的群环境 ID 补齐名称，
        # 并按引用群身份开关附加角色，
        # 不影响当前主消息或后续普通 @ 解析。
        from .reply_at_parser import parse_reply_at_segment

        parsed_at = await parse_reply_at_segment(
            # parsed_at 是当前这个 @ 槽位的替换文本。这里 await 的原因是引用内部 @
            # 可能需要通过 get_group_member_info 查询目标群身份。
            segment,
            self_id=runtime.self_id,
            self_name=runtime.self_name,
            call_action=runtime.call_action,
            parse_context=runtime.parse_context,
            group_id=runtime.reply_at_group_id,
            include_group_role=runtime.include_reply_at_group_role,
        )
        # 只替换 chain[index]，不会扫描或汇总其他 @。多个 @ 会在 parse_chain_in_place 的循环里逐个命中。
        _replace(chain, index, bounded_inline_text(parsed_at))
        return True
    if runtime.scope == SCOPE_CURRENT:
        # 当前主消息使用结构化 [At:ID|名称|可选身份] 格式。该解析器属于公共层；
        # 没有多人环境 ID 时只会使用组件字段和 AI 自身名称回退，不会发起成员查询。
        from .current_at_parser import parse_current_at_segment

        parsed_at = await parse_current_at_segment(
            segment,
            self_id=runtime.self_id,
            self_name=runtime.self_name,
            call_action=runtime.call_action,
            parse_context=runtime.parse_context,
            environment_id=runtime.current_at_environment_id,
            include_role=runtime.include_current_at_role,
        )
        _replace(chain, index, bounded_inline_text(parsed_at))
        return True
    _replace(
        chain,
        index,
        bounded_inline_text(
            # 非引用作用域继续使用通用 @ 解析器，避免引用内部身份扩展影响当前主消息 @ 的未来接入。
            parse_at_segment(
                segment,
                self_id=runtime.self_id,
                self_name=runtime.self_name,
            )
        ),
    )
    return True


async def _handle_reply_slot(
    chain: list[Any],
    index: int,
    seg_type: str,
    segment: Any,
    runtime: ParserRuntime,
) -> bool:
    """处理引用消息槽位。

    参数:
        chain/index: 要写回的工作链和槽位位置。
        seg_type: 当前组件类型。
        segment: 原始 Reply 组件或平台字典。
        runtime: 当前解析运行时，提供 API 入口和嵌套解析上下文。

    返回:
        命中引用组件并完成替换时返回 True，否则返回 False。
    """

    if seg_type != "reply":
        # reply 以外的组件不能进入引用解析，避免普通 dict 误触发平台 get_msg。
        return False

    # 延迟导入 reply_parser，避免 component_slot_parser <-> reply_parser 的循环导入。
    from .reply_parser import parse_reply_segment

    forward_config = getattr(runtime, "forward_message_config", None)
    inside_forward = bool(getattr(runtime, "inside_forward", False))
    # Forward 内 Reply 只读取转发专属配置；当前主消息 Reply 继续读取 current_reply 配置，
    # 两套开关不会互相污染。节点历史环境由 runtime 保留，不借用外层 event 群。
    reply_text = await parse_reply_segment(
        segment,
        event=None if inside_forward else runtime.event,
        self_id=runtime.self_id,
        self_name=runtime.self_name,
        call_action=runtime.call_action,
        parse_context=runtime.parse_context,
        max_depth=runtime.max_depth,
        depth=runtime.depth,
        runtime=runtime,
        force_required_metadata=(
            # Forward 内始终走结构化 Reply formatter；五个展示开关全关时 formatter
            # 会直接返回引用正文，不能退回旧格式泄出发送者和时间。
            True
            if inside_forward
            else (
                runtime.force_current_reply_metadata
                if runtime.scope == SCOPE_CURRENT
                else False
            )
        ),
        include_group_role=(
            forward_bool(forward_config, "include_reply_group_role")
            if inside_forward
            else (
                runtime.include_current_reply_role
                if runtime.scope == SCOPE_CURRENT
                else False
            )
        ),
        include_group_name=(
            forward_bool(forward_config, "include_reply_environment_name")
            if inside_forward
            else (
                runtime.include_current_reply_environment_name
                if runtime.scope == SCOPE_CURRENT
                else False
            )
        ),
        include_group_id=(
            forward_bool(forward_config, "include_reply_environment_id")
            if inside_forward
            else (
                runtime.include_current_reply_environment_id
                if runtime.scope == SCOPE_CURRENT
                else False
            )
        ),
        include_reply_sender=(
            forward_bool(forward_config, "include_reply_sender")
            if inside_forward
            else True
        ),
        include_reply_timestamp=(
            forward_bool(forward_config, "include_reply_timestamp")
            if inside_forward
            else True
        ),
    )
    # reply_text 是引用块完整文本，可能包含引用发送者、时间和被引用内容。
    # block_text 会让它独立成块，避免和当前正文粘连。
    _replace(chain, index, block_text(reply_text))
    return True


def _handle_poke_slot(
    chain: list[Any],
    index: int,
    seg_type: str,
    segment: Any,
    runtime: ParserRuntime,
) -> bool:
    """处理缺少当前 raw notice 事实的通用/嵌套 Poke 组件槽位。

    参数:
        chain/index: 要写回的工作链和槽位位置。
        seg_type: 当前组件类型。
        segment: 原始 Poke 组件或平台字典。
        runtime: 当前解析运行时，提供 AI 自身账号信息。

    返回:
        命中戳一戳组件并完成替换时返回 True，否则返回 False。
    """

    if seg_type != "poke":
        # poke 是动作事件，普通文本/媒体不能走这个分支。
        return False
    # 这里服务于公共正文、Reply 或 Forward 内部作用域，没有资格读取并套用当前主消息的
    # raw notice。parse_poke_segment 因此只会输出“未验证戳一戳组件”；当前主消息顶层
    # Poke 的真假判定由 current_poke_chain_expander 在进入完整槽位解析前单独完成。
    _replace(
        chain,
        index,
        block_text(
            parse_poke_segment(
                segment,
                self_id=runtime.self_id,
                self_name=runtime.self_name,
            )
        ),
    )
    return True


async def _handle_forward_slot(
    chain: list[Any],
    index: int,
    seg_type: str,
    segment: Any,
    runtime: ParserRuntime,
) -> bool:
    """处理转发消息槽位。

    参数:
        chain/index: 要写回的工作链和槽位位置。
        seg_type: 当前组件类型。
        segment: 原始 Forward/Nodes/Node 组件或平台字典。
        runtime: 当前解析运行时，提供 API 入口和嵌套解析上下文。

    返回:
        命中转发组件并完成替换时返回 True，否则返回 False。
    """

    if seg_type not in {"forward", "forward_msg", "nodes", "node"}:
        # forward_msg 是部分平台的转发类型名，nodes/node 是内联转发节点形态。
        return False

    # 延迟导入 forward_parser，避免转发解析器再导入链路解析器时形成导入环。
    from .forward_parser import parse_forward_segment

    forward_text = await parse_forward_segment(
        segment,
        runtime=runtime,
        forward_message_config=getattr(runtime, "forward_message_config", None),
    )
    # forward_text 是整个转发块文本，内部已经按节点解析并带缩进/边界。
    _replace(chain, index, block_text(forward_text))
    return True


def _handle_misc_slot(
    chain: list[Any],
    index: int,
    seg_type: str,
    data: dict[str, Any],
) -> bool:
    """处理表情、JSON、分享、音乐、联系人和位置槽位。

    参数:
        chain/index: 要写回的工作链和槽位位置。
        seg_type/data: 杂项组件类型和数据。

    返回:
        命中杂项组件并完成替换时返回 True，否则返回 False。
    """

    if seg_type == "face":
        # face 是轻量表情，保留为内联文本。
        _replace(chain, index, inline_text(parse_face_segment(data)))
        return True

    if seg_type == "json":
        # JSON 可能包含合并转发摘要或小程序结构，通常比普通文本更适合独立成块。
        _replace(chain, index, block_text(parse_json_segment(data)))
        return True

    if seg_type in {"share", "music", "contact", "location"}:
        # 分享/音乐/联系人/位置都属于结构化媒体信息，使用 media_text 保持前后边界。
        _replace(chain, index, media_text(parse_named_structured_segment(seg_type, data)))
        return True

    # 没有命中任何杂项类型，返回 False 让 parse_component_at 走未知组件兜底。
    return False


def _parse_plain_text(data: dict[str, Any]) -> str:
    """从归一化文本数据中读取正文。

    参数:
        data: normalize_segment 返回的文本数据字典。

    返回:
        text/content/message/data 中第一个非空字段；没有可读字段时返回空字符串。
    """

    # 文本字段名在不同平台不统一：text 最常见，content/message/data 是兼容兜底。
    # 这里不能复用 first_non_empty，因为它会 strip 字符串；已展开的 At/Poke 等文本槽位
    # 会故意携带前后边界空格，普通用户正文自身的首尾空白也必须原样保留。逐字段只过滤
    # None/真正空字符串，并保留空格字符串、数字 0 等合法正文值。
    for key in ("text", "content", "message", "data"):
        if key not in data:
            continue
        value = data.get(key)
        if value is None or value == "":
            continue
        return str(value)
    return ""


def _replace(chain: list[Any], index: int, text: str) -> None:
    """把指定槽位替换成统一文本消息段。

    参数:
        chain: 要修改的工作链。
        index: 被替换的槽位位置。
        text: 已解析好的文本内容。

    副作用:
        直接写入 chain[index]，不会改动其他槽位。
    """

    # 所有组件最终都收敛成统一 text 段，renderer 不需要再关心原组件类型。
    chain[index] = make_text_segment(text)
