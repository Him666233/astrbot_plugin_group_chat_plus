"""当前完整消息公共编排使用的只读选项与结果模型。

这里的数据模型不依赖 AstrBot，也不区分群聊或私聊入口。入口层只需把自己的配置转换成
``CurrentMessageParsingOptions``，公共解析器就会按同一阶段顺序消费 API 预算并返回同一
结构的结果，避免不同入口各自维护一套消息解析编排。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .config import ForwardMessageParsingConfig


@dataclass(frozen=True, slots=True)
class CurrentMessageParsingOptions:
    """当前完整消息解析的公共只读开关集合。"""

    # 当前消息冒号左侧是否显示发送者；环境和发送者群身份都依赖此开关。
    include_sender: bool = True

    # 是否显示当前消息自身时间；不会用系统当前时间冒充消息时间。
    include_timestamp: bool = True

    # 是否在当前发送者旁显示聊天环境名称和环境 ID。
    include_environment: bool = False

    # 是否在正文组件阶段全部完成后，自动读取 event 身份或调用 API 查询当前发送者群身份。
    # 旧公共入口显式传入的 group_role 属于调用方已确认事实，为保持兼容仍可直接展示。
    include_group_role: bool = False

    # 是否识别受支持平台的可信成员加入通知。
    enable_member_join_parsing: bool = False
    include_member_join_operator: bool = True
    include_member_join_self_id: bool = True
    include_member_join_group_role: bool = False

    # 当前主消息 At/Poke 的可选群身份扩展开关；组件本身始终被动解析。
    include_at_role: bool = False
    include_poke_group_role: bool = False

    # 当前顶层 Reply 的必需元数据和可选身份/环境扩展开关。
    force_reply_metadata: bool = True
    include_reply_role: bool = False
    include_reply_environment_name: bool = False
    include_reply_environment_id: bool = False

    # Reply 等通用递归的深度上限和当前深度；Forward 另用其独立配置的嵌套上限。
    max_depth: int = 3
    depth: int = 0

    # 合并转发内部专属配置，与外层当前消息元数据开关相互隔离。
    forward_message_config: ForwardMessageParsingConfig = field(
        default_factory=ForwardMessageParsingConfig
    )


@dataclass(frozen=True, slots=True)
class CurrentMessageParsingResult:
    """公共当前消息编排的结构化只读结果。"""

    # 已完成系统前缀、正文和唯一冒号边界拼接的最终文本。
    text: str

    # 冒号右侧正文；便于后续上下文阶段在不重新解析前缀的情况下读取。
    body_text: str

    # 最终冒号左侧前缀（有内容时以冒号结尾），不包含用户正文。
    metadata_prefix: str

    # 按 At、Poke、成员加入阶段顺序收集的结构化系统说明。
    metadata_notices: tuple[str, ...] = ()

    # 成员加入 notice 的单独只读出口，供入口写调试 extra；非目标消息为空字符串。
    member_join_notice: str = ""

    # 所有专用与通用组件阶段完成后的顶层工作链快照；顶层 tuple 防止槽位被替换。
    parsed_chain: tuple[Any, ...] = ()

    @property
    def has_text(self) -> bool:
        """判断最终结果是否包含非空白文本。"""

        return bool(self.text.strip())

    @property
    def has_content(self) -> bool:
        """历史需要实际正文或可信加入通知，只有时间、身份等前缀时跳过。"""

        return bool(self.body_text.strip() or self.member_join_notice)
