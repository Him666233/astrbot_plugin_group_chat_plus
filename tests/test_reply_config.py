"""所有新增表单字段必须和唯一读取器、不可变模型与两侧策略一致。"""

import json
import unittest
from copy import deepcopy
from dataclasses import fields
from pathlib import Path

from ..common.models.config import PluginConfig
from ..common.utils.config_reader import load_plugin_config
from ..common.utils.reply_config_reader import SECTIONS


class ReplyConfigTests(unittest.TestCase):
    def test_schema_matches_every_declared_field_and_round_trips(self):
        schema = json.loads((Path(__file__).parents[1] / "_conf_schema.json").read_text(encoding="utf-8"))
        sample = {}
        defaults = PluginConfig()
        for side in ("group_chat", "private_chat"):
            raw = sample[side] = {}
            for section, title in SECTIONS.items():
                item = schema[side]["items"][section]
                self.assertIn(title, item["description"])
                specs = fields(getattr(getattr(defaults, side), section))
                self.assertEqual({f.name for f in specs}, set(item["items"]))
                values = raw[section] = {}
                for spec in specs:
                    with self.subTest(path=(side, section, spec.name)):
                        form = item["items"][spec.name]
                        values[spec.name] = form["default"]
                        self.assertEqual(form["description"], spec.metadata["label"])
                        self.assertEqual(form.get("hint", ""), spec.metadata["hint"])
                        self.assertEqual(tuple(form.get("options", ())), spec.metadata["choices"])
                        if spec.metadata["widget"] == "select_provider":
                            self.assertEqual(form["_special"], "select_provider")
                            self.assertEqual(form["type"], "string")
                        if spec.metadata["widget"] == "text":
                            self.assertEqual(form["type"], "text")
                        expected = list(spec.default) if type(spec.default) is tuple else spec.default
                        self.assertEqual(form["default"], expected)
                        self.assertIs(type(form["default"]), type(expected))
        self.assertEqual(load_plugin_config(sample), defaults)

    def test_scope_separation_zero_values_and_input_immutability(self):
        raw = {
            "private_chat": {
                "ai1": {"provider_id": "私聊", "persona_mode": "named", "persona_name": "指定"},
                "compression": {"keep_recent": 0, "provider_id": "私聊摘要"},
                "ai_history": {"default_rounds": 0, "trim_count": 0, "max_rounds": 5},
            },
            "group_chat": {
                "ai2": {"provider_id": "群聊", "persona_mode": "none"},
                "takeover": {"enabled": True, "groups": [123]},
                "reply": {"enabled": "true"},
                "compression": {"keep_recent": 4},
                "ai_history": {"default_rounds": 5},
                "default_history_blocks": 0,
            },
        }
        before = deepcopy(raw)
        result = load_plugin_config(raw)
        self.assertEqual(raw, before)
        group, private = result.group_chat, result.private_chat
        self.assertTrue(group.reply.enabled)
        self.assertEqual(group.takeover.groups, ("123",))
        self.assertEqual((group.ai_history.default_rounds, group.default_history_blocks), (5, 0))
        self.assertEqual((private.ai_history.default_rounds, private.default_history_blocks), (0, 2))
        self.assertEqual((group.compression.keep_recent, private.compression.keep_recent), (4, 0))
        self.assertEqual((group.ai1.provider_id, private.ai1.provider_id), ("", "私聊"))
        self.assertEqual((group.ai2.provider_id, private.ai2.provider_id), ("群聊", ""))
        self.assertEqual((group.ai2.persona_mode, private.ai1.persona_mode), ("none", "named"))

    def test_invalid_permission_or_persona_never_increases_access(self):
        before = load_plugin_config(
            {"group_chat": {"reply": {"enabled": True}, "takeover": {"enabled": True, "groups": ["123"]}}}
        )
        group = load_plugin_config(
            {
                "group_chat": {
                    "reply": {"enabled": True},
                    "takeover": {"enabled": True, "groups": [False]},
                    "tools": {"enable_plugin_tools": True, "allowed_tools": ["x", None]},
                    "ai2": {"persona_mode": "named", "persona_name": " "},
                    "compatibility": {"sync_conversation": "bad"},
                    "compression": {"keep_recent": -1},
                }
            },
            previous=before,
        ).group_chat
        self.assertFalse(group.reply.enabled or group.takeover.enabled or group.tools.enable_plugin_tools)
        self.assertFalse(group.compression.enabled or group.compatibility.notify_llm_response)
        self.assertFalse(group.compatibility.sync_conversation or group.compatibility.create_if_missing)
        self.assertFalse(group.compatibility.sync_group_history)
        for part, options in (
            ("queue", {"wait_timeout_seconds": False}),
            ("ai1", {"provider_id": 2}),
            ("ai2", {"persona_mode": "unknown"}),
            ("scoring", {"threshold": -1}),
        ):
            with self.subTest(part=part):
                self.assertFalse(
                    load_plugin_config(
                        {"group_chat": {"reply": {"enabled": True}, part: options}}
                    ).group_chat.reply.enabled
                )

    def test_retention_recovery_cannot_borrow_from_the_other_side(self):
        old = load_plugin_config(
            {
                "group_chat": {"ai_history": {"max_rounds": 11}},
                "private_chat": {"ai_history": {"max_rounds": 22}},
            }
        )
        new = load_plugin_config(
            {
                "group_chat": {"ai_history": {"max_rounds": -1, "default_rounds": 21}},
                "private_chat": {"ai_history": {"max_rounds": True, "trim_count": None}},
            },
            previous=old,
        )
        self.assertEqual(new.group_chat.ai_history.max_rounds, 11)
        self.assertEqual(new.private_chat.ai_history.max_rounds, 22)
        self.assertEqual(new.group_chat.ai_history.trim_count, 0)
        self.assertEqual(new.private_chat.ai_history.trim_count, 0)
        self.assertEqual(new.group_chat.ai_history.default_rounds, 0)
        self.assertEqual(new.private_chat.ai_history.default_rounds, 2)
