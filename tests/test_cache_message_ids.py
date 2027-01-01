"""缓存块 ID 与块内消息 ID 的规则回归。

锁定两级 ID 的语义差异：块 ID 全局唯一（同一时刻多次生成也不重复），块内消息 ID 只在
所属块内唯一（不同块之间允许相同）。ID 生成不读时钟、不保存状态，因此测试可以固定时间。
"""

from __future__ import annotations

import unittest

from ..common.utils.cache_message_ids import (
    format_block_message_id,
    generate_block_id,
)


class BlockIdTests(unittest.TestCase):
    """验证全局唯一块 ID 的形态与唯一性。"""

    def test_block_id_carries_sortable_timestamp_prefix(self) -> None:
        block_id = generate_block_id(1761876000.123)
        # 时间戳前缀只用于排序和阅读，必须精确到毫秒并保持固定形状。
        self.assertTrue(block_id.startswith("blk-1761876000123-"))
        self.assertRegex(block_id, r"^blk-\d+-[0-9a-f]{16}$")

    def test_block_ids_are_unique_for_the_same_timestamp(self) -> None:
        # 同一毫秒内连续生成 200 个块 ID 也不能碰撞：唯一性由随机后缀保证。
        ids = {generate_block_id(1761876000.0) for _ in range(200)}
        self.assertEqual(len(ids), 200)

    def test_invalid_timestamp_still_produces_a_unique_id(self) -> None:
        first = generate_block_id(None)  # type: ignore[arg-type]
        second = generate_block_id("不可解析的时间")  # type: ignore[arg-type]
        self.assertTrue(first.startswith("blk-0-"))
        self.assertTrue(second.startswith("blk-0-"))
        self.assertNotEqual(first, second)


class BlockMessageIdTests(unittest.TestCase):
    """验证块内消息 ID 是从 1 开始的十进制序号。"""

    def test_positions_are_formatted_as_decimal_strings(self) -> None:
        self.assertEqual(format_block_message_id(1), "1")
        self.assertEqual(format_block_message_id(10), "10")

    def test_invalid_positions_fall_back_to_the_first_position(self) -> None:
        # 位置非法时宁可产出可用 ID，也不因为格式问题打断消息接收。
        for value in (0, -3, None, "x"):
            with self.subTest(value=value):
                self.assertEqual(format_block_message_id(value), "1")

    def test_infinite_clock_degrades_instead_of_raising(self) -> None:
        # inf 时间戳换算成毫秒会抛 OverflowError；ID 生成必须降级为 0 而不是打断消息处理。
        block_id = generate_block_id(float("inf"))
        self.assertTrue(block_id.startswith("blk-0-"))
        self.assertRegex(block_id, r"^blk-0-[0-9a-f]{16}$")


if __name__ == "__main__":
    unittest.main()
