"""AstrBot 事件到 Chat Plus 内部消息的适配器。

预留模块：当回复管线需要稳定的内部消息对象时，应由这里负责把 AstrBot event 转换为
common.models.message 中的模型。

边界说明：
1. 只做字段提取和形态转换，不做 LLM 决策。
2. 可以调用 parsers 解析消息正文，但不要在这里发送回复。
3. 入口层 GroupChatReceiver 仍负责准入保护；适配器只处理已经放行的事件。
"""
