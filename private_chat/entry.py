"""私聊事件入口预留。

私聊的事件挂载、标签和消息拼装顺序尚待独立设计。本模块不注册回调、不读取事件。
已经组装好的消息可以显式交给 cache_capture.PrivateChatMessageCache.capture_message。
reply_history.PrivateReplyHistory 提供本次私聊普通小块和已确认 AI 大块读取。
"""
