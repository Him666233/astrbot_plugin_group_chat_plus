"""通过逐层故障注入验证消息链冗余，而不仅验证主解析器的正常输出。

覆盖映射恢复、类型占位、固定未知段、阶段备用与最终文本渲染；每一层都检查后续槽位
继续处理、原始链不被修改，并防止原始媒体地址或任意对象表示意外进入降级正文。
"""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from . import PLUGIN_PACKAGE
from ..common.models.current_message import CurrentMessageParsingOptions
from ..common.parsers.chain_renderer import render_chain_text
from ..common.parsers.current_message_orchestrator import parse_current_message
from ..common.parsers.forward_chain_parser import parse_forward_node_chain_result
from ..common.parsers.identity_parser import resolve_group_info
from ..common.parsers.message_parser import parse_message_text
from ..common.parsers.parser_runtime import build_parser_runtime
from ..common.parsers.placeholders import IMAGE_UNKNOWN, UNKNOWN_SEGMENT, VIDEO_UNKNOWN


class _BrokenGetDict(dict):
    """保留真实 dict 底层数据，但模拟适配器覆写 ``get`` 后读取失败。"""

    def get(self, key: Any, default: Any = None) -> Any:
        raise RuntimeError(f"unreadable mapping field: {key}")


class _UnreadableText:
    """字符串转换故意失败，repr 留下显眼标记以检测异常对象是否被泄漏到正文。"""

    def __str__(self) -> str:
        raise RuntimeError("text conversion failed")

    def __repr__(self) -> str:
        return "PRIVATE-RAW-OBJECT"


class _PartialMessageGroup:
    """群 ID 可读、群名 property 不可读的第一来源。"""

    group_id = "777"

    @property
    def group_name(self) -> str:
        raise RuntimeError("message group name proxy failed")


class _PartialFallbackGroup:
    """群名可读、群 ID property 不可读的异步冗余来源。"""

    group_name = "Fallback Group"

    @property
    def group_id(self) -> str:
        raise RuntimeError("fallback group id proxy failed")


class _SplitGroupEvent:
    """把两个可用环境字段故意拆到两个不同来源。"""

    def __init__(self) -> None:
        self.message_obj = SimpleNamespace(group=_PartialMessageGroup())

    def get_group_name(self) -> str:
        # 空值表示同步 getter 没有补充信息，应继续尝试异步 get_group。
        return ""

    def get_group_id(self) -> str:
        return ""

    async def get_group(self) -> _PartialFallbackGroup:
        return _PartialFallbackGroup()


class _UnreadableGroupContainer:
    """连 ``message_obj.group`` 属性本身都不可读的动态代理。"""

    @property
    def group(self) -> Any:
        raise RuntimeError("group proxy failed")


class _GroupContainerFallbackEvent:
    """group property 失败后仍可由同步 ID + 异步群对象补齐。"""

    def __init__(self) -> None:
        self.message_obj = _UnreadableGroupContainer()

    def get_group_id(self) -> str:
        return "888"

    async def get_group(self) -> Any:
        return SimpleNamespace(group_name="Recovered Group", group_id="999")


class MessageChainRedundancyTests(unittest.IsolatedAsyncioTestCase):
    """逐槽失败必须局部降级，阶段失败必须保留已完成内容，群字段也要独立补全。"""

    async def test_broken_mapping_get_is_recovered_and_later_slot_still_runs(self) -> None:
        """覆写 get 的字典读取失败后，内建字典恢复仍保留图片 URL 和前后文顺序。"""
        broken_image = _BrokenGetDict(
            type="image",
            data={"url": "https://example.invalid/image.png"},
        )
        original_chain: list[Any] = [
            {"type": "text", "data": {"text": "before-"}},
            broken_image,
            {"type": "text", "data": {"text": "-after"}},
        ]

        output = await parse_message_text(original_chain)

        # 字典实例自己的 get 已经完全不可用，但公共恢复层仍能从内建 dict 存储读取
        # type/data，所以应保留真实 URL，而不是直接退到未知图片占位。
        self.assertIn("[图片: url=https://example.invalid/image.png]", output)
        self.assertLess(output.index("before-"), output.index("[图片:"))
        self.assertLess(output.index("[图片:"), output.index("-after"))
        # parse_message_text 只能替换内部工作链槽位，原始平台链及异常组件对象保持原样。
        self.assertIs(original_chain[1], broken_image)
        self.assertIsInstance(original_chain[1], _BrokenGetDict)

    async def test_handler_exception_uses_image_placeholder_and_continues(self) -> None:
        """具体媒体解析器抛错时只生成类型占位，既不重试可能带 API 的处理器，也不丢尾部。"""
        original_chain: list[Any] = [
            {"type": "text", "data": {"text": "before-"}},
            {"type": "image", "data": {"url": "https://example.invalid/a.png"}},
            {"type": "text", "data": {"text": "-after"}},
        ]

        # 模拟媒体具体解析器发生未预期异常。逐槽边界应只降级 image 槽位，下一条普通
        # 文本仍必须被循环处理；不能把 handler 异常冒泡成整条消息失败。
        with patch(
            f"{PLUGIN_PACKAGE}.common.parsers.component_slot_parser.parse_media_segment",
            side_effect=RuntimeError("forced media parser failure"),
        ) as media_parser:
            output = await parse_message_text(original_chain)

        # 正常 dict 的归一化仍然成功，因此异常属于具体 handler；公共边界只能降级，
        # 不能为了尝试恢复而再次调用 handler（真实环境里那可能重复消耗平台 API）。
        self.assertEqual(media_parser.call_count, 1)
        self.assertIn(IMAGE_UNKNOWN, output)
        self.assertLess(output.index("before-"), output.index(IMAGE_UNKNOWN))
        self.assertLess(output.index(IMAGE_UNKNOWN), output.index("-after"))
        self.assertEqual(
            original_chain[1]["data"]["url"],
            "https://example.invalid/a.png",
        )

    async def test_handler_and_type_fallback_failure_keep_later_slots(self) -> None:
        """媒体处理器和类型备用同时失败后，最后固定未知段仍保留坏槽位置和后续正文。"""
        original_chain = [
            {"type": "text", "data": {"text": "before-"}},
            {"type": "image", "data": {"url": "private-image-url"}},
            {"type": "text", "data": {"text": "-after"}},
        ]
        with patch(
            f"{PLUGIN_PACKAGE}.common.parsers.component_slot_parser.parse_media_segment",
            side_effect=RuntimeError("handler failed"),
        ) as handler, patch(
            f"{PLUGIN_PACKAGE}.common.parsers.chain_in_place_parser.replace_failed_component_slot",
            side_effect=RuntimeError("typed fallback failed"),
        ):
            output = await parse_message_text(original_chain)

        self.assertEqual(handler.call_count, 1)
        self.assertEqual(output, f"before-{UNKNOWN_SEGMENT}-after")
        self.assertEqual(original_chain[1]["data"]["url"], "private-image-url")
        self.assertNotIn("private-image-url", output)

    async def test_mapping_recovery_and_type_fallback_failure_keep_later_slots(self) -> None:
        """映射恢复失败且类型占位也失败时，最终未知段不能依赖前两层继续工作。"""
        broken_image = _BrokenGetDict(type="image", data={"url": "private-image-url"})
        original_chain = [broken_image, {"type": "text", "data": {"text": "tail"}}]
        with patch(
            f"{PLUGIN_PACKAGE}.common.parsers.chain_in_place_parser.recover_mapping_segment",
            side_effect=RuntimeError("mapping recovery failed"),
        ), patch(
            f"{PLUGIN_PACKAGE}.common.parsers.chain_in_place_parser.replace_failed_component_slot",
            side_effect=RuntimeError("typed fallback failed"),
        ):
            output = await parse_message_text(original_chain)

        self.assertEqual(output, f"{UNKNOWN_SEGMENT}tail")
        self.assertIs(original_chain[0], broken_image)

    async def test_recovered_mapping_handler_failure_uses_type_placeholder(self) -> None:
        """映射成功恢复但媒体处理仍失败时，使用图片占位并保留尾文，处理器只调用一次。"""
        broken_image = _BrokenGetDict(type="image", data={"url": "private-image-url"})
        with patch(
            f"{PLUGIN_PACKAGE}.common.parsers.component_slot_parser.parse_media_segment",
            side_effect=RuntimeError("recovered handler failed"),
        ) as handler:
            output = await parse_message_text([
                broken_image,
                {"type": "text", "data": {"text": "tail"}},
            ])

        self.assertEqual(handler.call_count, 1)
        self.assertIn(IMAGE_UNKNOWN, output)
        self.assertTrue(output.endswith("tail"))

    async def test_forward_handler_and_shared_fallback_formatter_failure_keep_tail(self) -> None:
        """Forward 节点也复用多层备用：处理器与占位格式器同时损坏仍输出未知段和尾文。"""
        original_chain = [
            {"type": "text", "data": {"text": "before-"}},
            {"type": "image", "data": {"url": "private-image-url"}},
            {"type": "text", "data": {"text": "-after"}},
        ]
        with patch(
            f"{PLUGIN_PACKAGE}.common.parsers.component_slot_parser.parse_media_segment",
            side_effect=RuntimeError("handler failed"),
        ) as handler, patch(
            f"{PLUGIN_PACKAGE}.common.parsers.component_fallback._fallback_text_for_type",
            side_effect=RuntimeError("fallback formatter failed"),
        ):
            result = await parse_forward_node_chain_result(original_chain, build_parser_runtime())

        self.assertEqual(handler.call_count, 1)
        self.assertEqual(result.body, f"before-{UNKNOWN_SEGMENT}-after")
        self.assertEqual(original_chain[1]["data"]["url"], "private-image-url")

    async def test_stage_and_stage_fallback_failure_reach_generic_parser(self) -> None:
        """At 专用阶段及其阶段备用均失败时，后续通用解析仍须接手未完成的 At 槽位。"""
        original_chain = [
            {"type": "at", "data": {"qq": "111"}},
            {"type": "text", "data": {"text": "tail"}},
        ]
        with patch(
            f"{PLUGIN_PACKAGE}.common.parsers.current_message_orchestrator.expand_current_at_chain",
            side_effect=RuntimeError("At stage failed"),
        ), patch(
            f"{PLUGIN_PACKAGE}.common.parsers.current_message_orchestrator.build_fallback_current_at_expansion",
            side_effect=RuntimeError("At stage fallback failed"),
        ):
            result = await parse_current_message(
                original_chain,
                options=CurrentMessageParsingOptions(include_sender=False, include_timestamp=False),
            )

        self.assertIn("[At:111|", result.text)
        self.assertTrue(result.text.endswith("tail"))
        self.assertIsNot(result.parsed_chain[0], original_chain[0])

    async def test_remaining_stage_failure_textualizes_media_and_hides_raw_objects(self) -> None:
        """通用运行时构建失败后，最终链也必须转为文本槽位，媒体和坏对象只留安全占位。"""
        raw_object = _UnreadableText()
        original_chain = [
            {"type": "text", "data": {"text": "before-"}},
            {"type": "image", "data": {"url": "private-image-url"}},
            {"type": "video", "data": {"file": "private-video-path"}},
            {"type": "text", "data": {"text": raw_object}},
            {"type": "text", "data": {"message": "-after"}},
        ]
        with patch(
            f"{PLUGIN_PACKAGE}.common.parsers.current_message_orchestrator.build_parser_runtime",
            side_effect=RuntimeError("runtime unavailable"),
        ):
            result = await parse_current_message(
                original_chain,
                options=CurrentMessageParsingOptions(include_sender=False, include_timestamp=False),
            )

        for token in ("before-", IMAGE_UNKNOWN, VIDEO_UNKNOWN, UNKNOWN_SEGMENT, "-after"):
            self.assertIn(token, result.text)
        self.assertLess(result.text.index(IMAGE_UNKNOWN), result.text.index(VIDEO_UNKNOWN))
        self.assertTrue(result.text.endswith("-after"))
        self.assertNotIn("private-", result.text)
        self.assertNotIn("PRIVATE-RAW-OBJECT", result.text)
        for parsed, original in zip(result.parsed_chain, original_chain):
            self.assertIsNot(parsed, original)
            self.assertEqual(parsed["type"], "text")
            self.assertIsInstance(parsed["data"]["text"], str)
        self.assertIs(original_chain[3]["data"]["text"], raw_object)

    def test_renderer_failure_layers_keep_unknown_slot_and_text_order(self) -> None:
        """渲染时类型备用再次抛错，固定未知段仍保留两个失败槽位，并防止 repr 泄漏。"""
        chain = [
            {"type": "text", "data": {"text": "before-"}},
            {"type": "text", "data": {"text": _UnreadableText()}},
            {"type": "image", "data": {"url": "private-image-url"}},
            {"type": "text", "data": {"text": "-after"}},
        ]
        with patch(
            f"{PLUGIN_PACKAGE}.common.parsers.chain_renderer.replace_failed_component_slot",
            side_effect=RuntimeError("typed fallback failed"),
        ):
            output = render_chain_text(chain)

        self.assertEqual(output, f"before-{UNKNOWN_SEGMENT}{UNKNOWN_SEGMENT}-after")
        self.assertNotIn("PRIVATE-RAW-OBJECT", output)

    def test_renderer_preserves_compatibility_text_fields_and_zero(self) -> None:
        """旧 message/data 文本字段仍可读取，数字零不是空值，真正空字符串不增加占位。"""
        self.assertEqual(
            render_chain_text([
                {"type": "text", "data": {"message": "message-"}},
                {"type": "text", "data": {"text": 0}},
                {"type": "text", "data": {"data": "-data"}},
                {"type": "text", "data": {"text": ""}},
            ]),
            "message-0-data",
        )

    async def test_group_fields_fail_independently_across_two_sources(self) -> None:
        """一个来源只提供群 ID、另一个只提供群名时，字段级异常不能使另一字段丢失。"""
        info = await resolve_group_info(event=_SplitGroupEvent())

        # 第一来源的群名失败不能抹掉它可读的 ID；第二来源的 ID 失败也不能抹掉群名。
        self.assertEqual(info.group_name, "Fallback Group")
        self.assertEqual(info.group_id, "777")

    async def test_unreadable_group_property_falls_back_to_getters(self) -> None:
        """群容器属性损坏后继续读 getter，较低优先级群对象只能补名，不能覆盖已有 ID。"""
        info = await resolve_group_info(event=_GroupContainerFallbackEvent())

        # 同步 getter 的 ID 优先于异步群对象的 ID；异步对象只补前面仍缺失的群名。
        self.assertEqual(info.group_name, "Recovered Group")
        self.assertEqual(info.group_id, "888")


if __name__ == "__main__":
    unittest.main()
