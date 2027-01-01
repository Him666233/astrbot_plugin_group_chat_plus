"""与消息解析完成边界有关的公共只读数据模型。

本模块只表达“解析产物”和“处理管线是否可以继续”的结构化状态。它不读取 AstrBot
event、不解析消息组件，也不调用平台 API，因此群聊、未来私聊以及其他公共入口都可以
直接复用同一份返回契约。

模型统一使用 ``frozen=True`` 和 ``slots=True``：
1. 返回给下游后不能被某个阶段原地篡改，避免调试标记与真实结果不一致。
2. 字段拼写错误会尽早暴露，也不会为每个结果对象额外创建 ``__dict__``。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ParsedMessageResult:
    """一次消息解析阶段的最终只读产物。

    ``text`` 是已经按组件原位顺序、系统前缀和正文边界完成渲染的最终文本；本模型不会
    再次解释其中的冒号或组件标记。``parsing_completed`` 单独表达解析阶段是否完整走到
    出口，不能仅凭文本非空推断，因为降级占位或未来合法的空产物都可能改变文本形态。
    """

    # 最终解析文本。保留字符串原值，避免模型层擅自 strip 后改变正文位置或空格语义。
    text: str

    # True 表示解析子管线已经正常走到明确出口；False 表示产物尚不应交给回复阶段。
    parsing_completed: bool

    @property
    def final_text(self) -> str:
        """返回最终解析文本的语义化只读别名。"""

        return self.text

    @property
    def has_text(self) -> bool:
        """判断最终产物是否包含可供后续回复阶段使用的非空白文本。"""

        return bool(self.text.strip())


@dataclass(frozen=True, slots=True)
class MessagePipelineResult:
    """通用消息处理管线的结构化出口。

    ``accepted`` 只表示消息通过了当前入口的准入/守卫阶段；它不等同于“已经回复”。
    ``ready_for_reply`` 会进一步同时检查停止原因、解析完成状态和有效文本，因此未来群聊
    与私聊消费者无需依赖 event.extra，也无需重新拼装这几个判断条件。
    """

    # True 表示消息通过当前管线守卫；False 表示已在进入解析前明确停止。
    accepted: bool

    # 完成解析时保存公共解析结果；守卫提前停止或尚未解析时为 None。
    parsed_message: ParsedMessageResult | None = None

    # 提前停止的稳定原因；正常通过时为 None。具体原因由调用入口定义。
    stop_reason: str | None = None

    @property
    def parsed_text(self) -> str:
        """统一返回最终解析文本；没有解析产物时返回空字符串。"""

        if self.parsed_message is None:
            return ""
        return self.parsed_message.text

    @property
    def parsing_completed(self) -> bool:
        """统一返回解析是否完成，避免下游必须解引用可选的 parsed_message。"""

        return bool(
            self.parsed_message is not None
            and self.parsed_message.parsing_completed
        )

    @property
    def ready_for_reply(self) -> bool:
        """判断该结果是否已经满足后续回复阶段的最小输入条件。"""

        return bool(
            self.accepted
            and self.stop_reason is None
            and self.parsing_completed
            and self.parsed_message is not None
            and self.parsed_message.has_text
        )
