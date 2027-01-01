"""验证小块分配只依赖会话内的序号与末块头，不需要缓存半组正文。"""

from __future__ import annotations

import unittest

from ..common.utils.cache_message_collector import BlockSlot, next_block_slot


class CacheMessageCollectorTests(unittest.TestCase):
    """记录入库时立刻获得稳定地址，配置变化或前缀淘汰不能改写既有地址。"""

    def test_first_message_opens_a_block(self) -> None:
        slot = next_block_slot(1, 3, 42.0, None)
        self.assertTrue(slot.block_id.startswith("blk-42000-"))
        self.assertEqual((slot.start, slot.position), (1, 1))

    def test_assigns_stable_slots_through_last_position(self) -> None:
        # 即使块首消息被裁掉，也按原始 start_seq 继续编号，不能复用已发出的地址。
        previous = ("blk-a", 8, 4)
        for sequence in (9, 10, 11):
            with self.subTest(sequence=sequence):
                slot = next_block_slot(sequence, 4, 42.0, previous)
                self.assertEqual(slot, BlockSlot("blk-a", 8, sequence - 7))

    def test_next_block_restarts_numbering(self) -> None:
        slot = next_block_slot(12, 4, 42.0, ("blk-a", 8, 4))
        self.assertNotEqual(slot.block_id, "blk-a")
        self.assertEqual((slot.start, slot.position), (12, 1))

    def test_changed_capacity_opens_new_block_in_either_direction(self) -> None:
        for capacity in (2, 5):
            with self.subTest(capacity=capacity):
                slot = next_block_slot(9, capacity, 42.0, ("blk-a", 8, 4))
                self.assertNotEqual(slot.block_id, "blk-a")
                self.assertEqual((slot.start, slot.position), (9, 1))

    def test_single_message_blocks_and_empty_after_full_trim(self) -> None:
        # 上限为 1 时可能清空所有旧块，下一条仍使用会话内单调递增的新序号。
        first = next_block_slot(72, 1, 42.0, None)
        second = next_block_slot(73, 1, 42.0, (first.block_id, first.start, 1))
        self.assertNotEqual(first.block_id, second.block_id)
        self.assertEqual((first.start, first.position), (72, 1))
        self.assertEqual((second.start, second.position), (73, 1))

    def test_interleaved_sessions_have_independent_positions(self) -> None:
        first = next_block_slot(1, 3, 42.0, None)
        second = next_block_slot(1, 3, 42.0, None)
        self.assertNotEqual(first.block_id, second.block_id)
        for slot, sequence in ((second, 2), (second, 3), (first, 2)):
            with self.subTest(block=slot.block_id, sequence=sequence):
                current = next_block_slot(sequence, 3, 42.0, (slot.block_id, 1, 3))
                self.assertEqual(current, BlockSlot(slot.block_id, 1, sequence))


if __name__ == "__main__":
    unittest.main()
