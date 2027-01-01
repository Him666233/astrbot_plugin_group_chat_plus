"""只在当前 Chat Plus 回复的投递期间记录发送结果，不改变平台类或其他事件。"""

from astrbot.api.message_components import Image, Node, Plain, Record


class ReplyDelivery:
    """4.30.5 after_message_sent 只保证至少一段成功。完整成功保留过滤前原文。"""

    def __init__(self, event, result, original, displayed):
        self.result = result
        self.original = original
        self.displayed = displayed
        self.rendered = displayed
        self._attempts = []
        self.delivered = False
        self.failed = False
        self._send = getattr(event, "send", None)
        self._had_local = "send" in getattr(event, "__dict__", {})

        async def observed(message, *args, **kwargs):
            # 平台在装饰钩子后可能拆分文字、生成语音、转成长图或 OneBot 合并转发。
            # Record 在发出前已从原链取出，单靠组件对象是否还在 result.chain 内无法确认。
            parts = getattr(message, "chain", None) or ()
            belongs = event.get_result() is result
            body = [part for part in parts if belongs and isinstance(part, (Plain, Record, Image, Node))]
            # 连失败的片段也保留位置，用于区分同一句中有意重复的词。
            text = []
            for part in body:
                fragment = getattr(part, "text", None)
                if isinstance(part, (Plain, Record)) and isinstance(fragment, str):
                    fragment = fragment.strip()
                    if fragment and fragment in self.rendered:
                        text.append((isinstance(part, Record), fragment))
            success = False
            try:
                outcome = await self._send(message, *args, **kwargs)
                success = outcome is not False
            finally:
                if body:
                    self.failed |= not success
                    self.delivered |= success
                    self._attempts.extend((voice, value, success) for voice, value in text)
            return outcome

        self._observer = observed
        try:
            if callable(self._send):
                event.send = observed
        except (AttributeError, TypeError):
            # 只读事件仅在明确为单段文本时采用平台发送后钩子。
            pass

    def close(self, event):
        if getattr(event, "send", None) is self._observer:
            if self._had_local:
                event.send = self._send
            else:
                del event.send

    def _partial_text(self):
        # 分段时平台将 Record 与对应 Plain 交替发出，非分段则先发完语音。
        # 优先按正文顺序对齐。只有单路不能容纳全部片段才分别对齐两个通道，
        # 以原文位置合并双发结果，绝不按文本值去重。
        for dual in (False, True):
            positions = [0, 0]
            delivered = {}
            for voice, value, success in self._attempts:
                index = int(dual and voice)
                start = self.rendered.find(value, positions[index])
                if start < 0:
                    if not dual:
                        break
                    continue
                positions[index] = start + len(value)
                if success:
                    delivered[start] = value
            else:
                return "".join(delivered[pos] for pos in sorted(delivered)).strip()
        return ""

    def confirmed(self, event):
        if event.get_result() is not self.result:
            return "", ""
        if self.failed:
            partial = self._partial_text()
            return partial, partial
        if self.delivered or (len(self.result.chain) == 1 and isinstance(self.result.chain[0], Plain)):
            return self.original, self.displayed
        return "", ""
