from __future__ import annotations

import json
import unittest
from dataclasses import FrozenInstanceError, fields
from pathlib import Path

from ..common.models.config import (
    ForwardMessageParsingConfig,
    MessageParsingConfig,
)
from ..common.parsers.parser_runtime import (
    SCOPE_FORWARD,
    SCOPE_REPLY,
    build_parser_runtime,
)
from ..common.utils.config_reader import load_plugin_config


# 字段顺序同时是配置面板展示顺序。测试使用一份显式清单，新增或重排字段时必须同步
# 审查 dataclass、reader 和 schema，避免出现“模型支持但面板无法配置”的半接入状态。
FORWARD_FIELD_NAMES = [
    "enabled",
    "fetch_missing_content",
    "max_nesting_depth",
    "max_nodes",
    "max_components_per_node",
    "max_rendered_chars",
    "include_structure_markers",
    "include_node_sender",
    "include_node_timestamp",
    "include_node_environment_name",
    "include_node_environment_id",
    "include_node_group_role",
    "include_node_system_notices",
    "include_at_group_role",
    "include_poke_group_role",
    "include_reply_sender",
    "include_reply_timestamp",
    "include_reply_group_role",
    "include_reply_environment_name",
    "include_reply_environment_id",
    "parse_structured_member_join_notices",
]


class ForwardConfigTests(unittest.TestCase):
    def test_model_has_complete_ordered_fields_defaults_and_immutable_slots(self) -> None:
        config = ForwardMessageParsingConfig()
        self.assertEqual([item.name for item in fields(config)], FORWARD_FIELD_NAMES)
        self.assertEqual(
            {name: getattr(config, name) for name in FORWARD_FIELD_NAMES},
            {
                "enabled": True,
                "fetch_missing_content": True,
                "max_nesting_depth": 3,
                "max_nodes": 100,
                "max_components_per_node": 200,
                "max_rendered_chars": 40000,
                "include_structure_markers": True,
                "include_node_sender": True,
                "include_node_timestamp": True,
                "include_node_environment_name": False,
                "include_node_environment_id": False,
                "include_node_group_role": False,
                "include_node_system_notices": True,
                "include_at_group_role": False,
                "include_poke_group_role": False,
                "include_reply_sender": True,
                "include_reply_timestamp": True,
                "include_reply_group_role": False,
                "include_reply_environment_name": False,
                "include_reply_environment_id": False,
                "parse_structured_member_join_notices": True,
            },
        )
        self.assertIsInstance(MessageParsingConfig().forward_message, ForwardMessageParsingConfig)
        self.assertFalse(hasattr(config, "__dict__"))
        with self.assertRaises(FrozenInstanceError):
            config.enabled = False  # type: ignore[misc]

    def test_reader_reads_every_new_field_and_supported_boolean_strings(self) -> None:
        raw = {
            "enabled": "off",
            "fetch_missing_content": "no",
            "max_nesting_depth": "8",
            "max_nodes": "150",
            "max_components_per_node": "450",
            "max_rendered_chars": "90000",
            "include_structure_markers": "false",
            "include_node_sender": "0",
            "include_node_timestamp": "no",
            "include_node_environment_name": "true",
            "include_node_environment_id": "1",
            "include_node_group_role": "yes",
            "include_node_system_notices": "off",
            "include_at_group_role": "on",
            "include_poke_group_role": "true",
            "include_reply_sender": "false",
            "include_reply_timestamp": "0",
            "include_reply_group_role": "yes",
            "include_reply_environment_name": "on",
            "include_reply_environment_id": "1",
            "parse_structured_member_join_notices": "no",
        }
        loaded = load_plugin_config(
            {"group_chat": {"message_parsing": {"forward_message": raw}}}
        ).group_chat.message_parsing.forward_message

        self.assertEqual(
            {name: getattr(loaded, name) for name in FORWARD_FIELD_NAMES},
            {
                "enabled": False,
                "fetch_missing_content": False,
                "max_nesting_depth": 8,
                "max_nodes": 150,
                "max_components_per_node": 450,
                "max_rendered_chars": 90000,
                "include_structure_markers": False,
                "include_node_sender": False,
                "include_node_timestamp": False,
                "include_node_environment_name": True,
                "include_node_environment_id": True,
                "include_node_group_role": True,
                "include_node_system_notices": False,
                "include_at_group_role": True,
                "include_poke_group_role": True,
                "include_reply_sender": False,
                "include_reply_timestamp": False,
                "include_reply_group_role": True,
                "include_reply_environment_name": True,
                "include_reply_environment_id": True,
                "parse_structured_member_join_notices": False,
            },
        )

    def test_reader_clamps_all_limited_integers_and_defaults_invalid_values(self) -> None:
        low = load_plugin_config(
            {
                "group_chat": {
                    "message_parsing": {
                        "forward_message": {
                            "max_nesting_depth": -50,
                            "max_nodes": 0,
                            "max_components_per_node": -1,
                            "max_rendered_chars": 999,
                        }
                    }
                }
            }
        ).group_chat.message_parsing.forward_message
        self.assertEqual(
            (
                low.max_nesting_depth,
                low.max_nodes,
                low.max_components_per_node,
                low.max_rendered_chars,
            ),
            (0, 1, 1, 1000),
        )

        high = load_plugin_config(
            {
                "group_chat": {
                    "message_parsing": {
                        "forward_message": {
                            "max_nesting_depth": 11,
                            "max_nodes": 201,
                            "max_components_per_node": 501,
                            "max_rendered_chars": 100001,
                        }
                    }
                }
            }
        ).group_chat.message_parsing.forward_message
        self.assertEqual(
            (
                high.max_nesting_depth,
                high.max_nodes,
                high.max_components_per_node,
                high.max_rendered_chars,
            ),
            (10, 200, 500, 100000),
        )

        invalid = load_plugin_config(
            {
                "group_chat": {
                    "message_parsing": {
                        "forward_message": {
                            "max_nesting_depth": "bad",
                            "max_nodes": None,
                            "max_components_per_node": [],
                            "max_rendered_chars": {},
                        }
                    }
                }
            }
        ).group_chat.message_parsing.forward_message
        self.assertEqual(invalid, ForwardMessageParsingConfig())

    def test_non_mapping_new_section_uses_defaults_and_blocks_legacy_override(self) -> None:
        loaded = load_plugin_config(
            {
                "enable_forward_message_parsing": False,
                "forward_max_nesting_depth": 10,
                "group_chat": {
                    "enable_forward_message_parsing": False,
                    "forward_max_nesting_depth": 9,
                    "message_parsing": {
                        "forward_message": ["invalid"],
                        "enable_forward_message_parsing": False,
                        "forward_max_nesting_depth": 8,
                    },
                },
            }
        ).group_chat.message_parsing.forward_message
        # 新键已经存在但类型错误，按“非 Mapping 全默认”处理；不能复活任何历史扁平键。
        self.assertEqual(loaded, ForwardMessageParsingConfig())

    def test_new_section_and_each_legacy_level_obey_key_presence_priority(self) -> None:
        new_style = load_plugin_config(
            {
                "enable_forward_message_parsing": True,
                "forward_max_nesting_depth": 10,
                "group_chat": {
                    "enable_forward_message_parsing": True,
                    "forward_max_nesting_depth": 9,
                    "message_parsing": {
                        "enable_forward_message_parsing": True,
                        "forward_max_nesting_depth": 8,
                        "forward_message": {
                            "enabled": False,
                            "max_nesting_depth": 0,
                        },
                    },
                },
            }
        ).group_chat.message_parsing.forward_message
        self.assertFalse(new_style.enabled)
        self.assertEqual(new_style.max_nesting_depth, 0)

        message_legacy = load_plugin_config(
            {
                "enable_forward_message_parsing": True,
                "forward_max_nesting_depth": 10,
                "group_chat": {
                    "enable_forward_message_parsing": True,
                    "forward_max_nesting_depth": 9,
                    "message_parsing": {
                        "enable_forward_message_parsing": False,
                        "forward_max_nesting_depth": 0,
                    },
                },
            }
        ).group_chat.message_parsing.forward_message
        self.assertFalse(message_legacy.enabled)
        self.assertEqual(message_legacy.max_nesting_depth, 0)

        group_legacy = load_plugin_config(
            {
                "enable_forward_message_parsing": True,
                "forward_max_nesting_depth": 10,
                "group_chat": {
                    "enable_forward_message_parsing": False,
                    "forward_max_nesting_depth": 7,
                },
            }
        ).group_chat.message_parsing.forward_message
        self.assertFalse(group_legacy.enabled)
        self.assertEqual(group_legacy.max_nesting_depth, 7)

        root_legacy = load_plugin_config(
            {
                "enable_forward_message_parsing": "off",
                "forward_max_nesting_depth": "6",
            }
        ).group_chat.message_parsing.forward_message
        self.assertFalse(root_legacy.enabled)
        self.assertEqual(root_legacy.max_nesting_depth, 6)

    def test_schema_matches_model_field_order_types_and_defaults(self) -> None:
        schema_path = Path(__file__).resolve().parents[1] / "_conf_schema.json"
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        section = schema["group_chat"]["items"]["message_parsing"]["items"][
            "forward_message"
        ]
        items = section["items"]
        defaults = ForwardMessageParsingConfig()

        self.assertEqual(section["type"], "object")
        self.assertEqual(list(items), FORWARD_FIELD_NAMES)
        for name in FORWARD_FIELD_NAMES:
            with self.subTest(name=name):
                expected_type = "int" if name.startswith("max_") else "bool"
                self.assertEqual(items[name]["type"], expected_type)
                self.assertEqual(items[name]["default"], getattr(defaults, name))
                self.assertTrue(items[name]["hint"].strip())

    def test_runtime_builder_and_forward_frames_keep_config_and_scope_sticky(self) -> None:
        config = ForwardMessageParsingConfig(
            max_nesting_depth=5,
            include_node_environment_id=True,
        )
        runtime = build_parser_runtime(
            call_action=lambda *_args, **_kwargs: None,
            forward_message_config=config,
        )
        node_frame = runtime.for_forward_frame(
            depth=1,
            forward_depth=1,
            sender_name="Alice",
            sender_id="10001",
            sender_role="admin",
            environment_name="Test Group",
            environment_id="20002",
        )
        self.assertIs(node_frame.forward_message_config, config)
        self.assertTrue(node_frame.inside_forward)
        self.assertEqual(node_frame.scope, SCOPE_FORWARD)
        self.assertEqual((node_frame.depth, node_frame.forward_depth), (1, 1))

        # 引用帧只覆盖 scope/depth，其余转发配置、层数和节点环境必须保持粘性。
        reply_frame = node_frame.for_forward_frame(scope=SCOPE_REPLY, depth=2)
        self.assertIs(reply_frame.forward_message_config, config)
        self.assertTrue(reply_frame.inside_forward)
        self.assertEqual(reply_frame.forward_depth, 1)
        self.assertEqual(reply_frame.forward_sender_name, "Alice")
        self.assertEqual(reply_frame.forward_environment_id, "20002")

        # 新节点可以用空字符串明确清空未知资料，不能把上一节点的值泄漏过去。
        next_node = node_frame.for_forward_frame(
            sender_name="",
            sender_id="",
            sender_role="",
            environment_name="",
            environment_id="",
        )
        self.assertEqual(next_node.forward_sender_name, "")
        self.assertEqual(next_node.forward_environment_id, "")
        self.assertFalse(runtime.inside_forward)


if __name__ == "__main__":
    unittest.main()
