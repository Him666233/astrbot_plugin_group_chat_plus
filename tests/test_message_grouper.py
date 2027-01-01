"""上下文分组工具的行为回归。

覆盖 `MessageGrouper` 的核心契约：够数才交出一组、组内保持到达顺序、交出后重新计数、
半组可丢弃、非法条数退化、直传对象不被改写，以及群聊/私聊各自持有实例时的进度隔离。
配置读取与夹紧由 ``test_message_group_config`` 覆盖，本文件不重复测试配置。
"""

from __future__ import annotations

import unittest

from ..common.utils.message_grouper import MessageGrouper


class MessageGrouperTests(unittest.TestCase):
    def test_group_is_returned_only_when_the_count_is_reached(self) -> None:
        grouper = MessageGrouper(3)
        # 前两条只是累积：没有凑满一组时不能提前交出半组。
        self.assertIsNone(grouper.add_message("第一条"))
        self.assertIsNone(grouper.add_message("第二条"))
        self.assertEqual(
            grouper.add_message("第三条"), ("第一条", "第二条", "第三条")
        )

    def test_pending_count_reports_current_progress(self) -> None:
        grouper = MessageGrouper(2)
        self.assertEqual(grouper.pending_count, 0)
        grouper.add_message("a")
        self.assertEqual(grouper.pending_count, 1)
        grouper.add_message("b")
        # 交出整组后缓冲归零，下一组从下一条消息重新计数。
        self.assertEqual(grouper.pending_count, 0)

    def test_group_keeps_arrival_order(self) -> None:
        grouper = MessageGrouper(4)
        grouper.add_message(1)
        grouper.add_message(2)
        grouper.add_message(3)
        self.assertEqual(grouper.add_message(4), (1, 2, 3, 4))

    def test_each_group_restarts_counting_after_handoff(self) -> None:
        grouper = MessageGrouper(2)
        self.assertIsNone(grouper.add_message(1))
        self.assertEqual(grouper.add_message(2), (1, 2))
        self.assertIsNone(grouper.add_message(3))
        self.assertEqual(grouper.add_message(4), (3, 4))
        self.assertIsNone(grouper.add_message(5))
        self.assertEqual(grouper.pending_count, 1)

    def test_returned_group_is_immutable_and_not_affected_by_later_messages(self) -> None:
        grouper = MessageGrouper(2)
        grouper.add_message("x")
        first_group = grouper.add_message("y")
        self.assertIsInstance(first_group, tuple)
        # 后续消息属于下一组，不能反过来改变已经交出去的这一组。
        grouper.add_message("z")
        grouper.add_message("w")
        self.assertEqual(first_group, ("x", "y"))

    def test_clear_drops_only_the_unfinished_group(self) -> None:
        grouper = MessageGrouper(3)
        grouper.add_message("a")
        grouper.add_message("b")
        grouper.clear()
        self.assertEqual(grouper.pending_count, 0)
        # 重新计数：clear 之前的半组不会并入下一组。
        self.assertIsNone(grouper.add_message("c"))
        self.assertIsNone(grouper.add_message("d"))
        self.assertEqual(grouper.add_message("e"), ("c", "d", "e"))

    def test_invalid_group_size_degrades_to_one_message_per_group(self) -> None:
        # 非法或小于 1 的条数不能让分组永远凑不满，统一退化成每条消息自成一组的模式。
        for value in (0, -5, None, "abc", []):
            grouper = MessageGrouper(value)  # type: ignore[arg-type]
            self.assertEqual(grouper.messages_per_group, 1)
            self.assertEqual(grouper.add_message("单条"), ("单条",))

    def test_numeric_string_group_size_is_accepted(self) -> None:
        # 配置面板可能把数字写成字符串，分组工具自身也要能直接接受。
        grouper = MessageGrouper("2")  # type: ignore[arg-type]
        self.assertEqual(grouper.messages_per_group, 2)
        self.assertIsNone(grouper.add_message("a"))
        self.assertEqual(grouper.add_message("b"), ("a", "b"))

    def test_instances_keep_group_and_private_progress_separated(self) -> None:
        # 群聊与私聊各自持有实例并传入各自的配置值，两侧进度必须互不干扰。
        group_grouper = MessageGrouper(3)
        private_grouper = MessageGrouper(5)

        group_grouper.add_message("群聊第一条")
        group_grouper.add_message("群聊第二条")

        self.assertEqual(private_grouper.pending_count, 0)
        self.assertEqual(group_grouper.pending_count, 2)
        self.assertEqual(
            group_grouper.add_message("群聊第三条"),
            ("群聊第一条", "群聊第二条", "群聊第三条"),
        )

        for index in range(4):
            self.assertIsNone(private_grouper.add_message(index))
        self.assertEqual(private_grouper.add_message(4), (0, 1, 2, 3, 4))

    def test_message_objects_are_returned_unchanged(self) -> None:
        payload = {"type": "text", "data": {"text": "原样保留"}}
        grouper = MessageGrouper(1)
        group = grouper.add_message(payload)
        self.assertEqual(group, (payload,))
        # 分组只搬运对象引用，不做深拷贝、不解析、不改写消息内容。
        self.assertIs(group[0], payload)


if __name__ == "__main__":
    unittest.main()
