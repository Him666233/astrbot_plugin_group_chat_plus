"""公用整数校验和外部候选策略的严格校验边界。"""

from __future__ import annotations

import unittest
from types import MappingProxyType

from ..common.models.config import MAX_HISTORY_MESSAGES, MessageHistoryConfig
from ..common.utils.config_integer import parse_config_integer
from ..common.utils.history_config_validation import validate_history_candidate


class ConfigIntegerTests(unittest.TestCase):
    """类型转换不能把小数、布尔值等误读成停止清理的整数 0。"""

    def test_accepts_signed_decimal_input_without_range_policy(self) -> None:
        for raw, expected in ((0, 0), ("  +07 ", 7), ("-1", -1), (" 0 ", 0)):
            with self.subTest(value=raw):
                self.assertEqual(parse_config_integer(raw, field="example"), expected)

    def test_rejects_non_integer_input(self) -> None:
        for raw in (True, False, None, 0.5, 0.0, "1.0", "1e2", "0xff", "1_2", "+", "", {}, []):
            with self.subTest(value=raw), self.assertRaisesRegex(ValueError, "example"):
                parse_config_integer(raw, field="example")


class HistoryCandidateTests(unittest.TestCase):
    """外部 UI 接入时应在覆盖前检查完整候选项，出错不自动纠正。"""

    def test_strict_validation_returns_new_immutable_policy(self) -> None:
        for trim in (0, 1, 8):
            raw = MappingProxyType({"max_messages": "8", "trim_count": str(trim)})
            self.assertEqual(validate_history_candidate(raw), MessageHistoryConfig(8, trim))
            self.assertEqual(raw["trim_count"], str(trim))

    def test_rejects_missing_unknown_and_invalid_fields(self) -> None:
        for raw, field in (
            (None, "history"),
            ({"max_messages": 8}, "history"),
            ({"max_messages": 8, "trim_count": 0, "other": 1}, "history"),
            ({"max_messages": 0, "trim_count": 0}, "max_messages"),
            ({"max_messages": MAX_HISTORY_MESSAGES + 1, "trim_count": 0}, "max_messages"),
            ({"max_messages": False, "trim_count": 2}, "max_messages"),
            ({"max_messages": 8, "trim_count": 9}, "trim_count"),
            ({"max_messages": 8, "trim_count": -1}, "trim_count"),
            ({"max_messages": 8, "trim_count": 0.2}, "trim_count"),
        ):
            with self.subTest(candidate=raw), self.assertRaisesRegex(ValueError, field):
                validate_history_candidate(raw)
