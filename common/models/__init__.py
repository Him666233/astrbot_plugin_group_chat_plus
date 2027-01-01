"""Chat Plus 公共数据模型包。

这里集中放不依赖 AstrBot event 的内部 dataclass/model。当前已启用配置模型、
``CurrentMessageParsingOptions``/``CurrentMessageParsingResult`` 公共完整消息编排契约，以及
``ParsedMessageResult``/``MessagePipelineResult`` 管线完成出口；会话与回复决策模型仍保留为
后续阶段边界。
"""
