from __future__ import annotations

import copy
import unittest
from datetime import datetime
from typing import Any

from ..common.models.config import ForwardMessageParsingConfig
from ..common.parsers.forward_fetcher import fetch_forward_nodes
from ..common.parsers.forward_parser import (
    create_forward_parse_context,
    parse_forward_nodes,
    parse_forward_segment,
)
from ..common.parsers.forward_source_reader import (
    looks_like_node_data,
    read_forward_source,
    read_forward_source_sample,
)
from ..common.parsers.platform_api import fetch_message_node_by_id
from ..common.parsers.timestamp_parser import format_timestamp_or_unknown


NODE_TIMESTAMP = int(datetime(2026, 8, 16, 1, 2, 3).timestamp())
REPLY_TIMESTAMP = int(datetime(2026, 8, 15, 4, 5, 6).timestamp())


def _text(value: str) -> dict[str, Any]:
    """构造不依赖 AstrBot 安装环境的普通文本段。"""

    return {"type": "text", "data": {"text": value}}


def _reply(content: list[Any], **overrides: Any) -> dict[str, Any]:
    """构造带内联引用链的 Reply；调用方可逐字段覆盖元数据。"""

    data: dict[str, Any] = {"chain": content}
    data.update(overrides)
    return {"type": "reply", "data": data}


def _node(
    content: list[Any],
    *,
    sender_name: str = "NodeSender",
    sender_id: str = "111",
    group_name: str = "HistoryGroup",
    group_id: str = "777",
) -> dict[str, Any]:
    """构造一个字段完整的内联转发节点，避免无关身份查询干扰测试。"""

    return {
        "type": "node",
        "data": {
            "nickname": sender_name,
            "user_id": sender_id,
            "time": NODE_TIMESTAMP,
            "group_name": group_name,
            "group_id": group_id,
            "content": content,
        },
    }


def _forward(nodes: list[Any]) -> dict[str, Any]:
    """构造一个以内联节点为事实来源的 Forward 段。"""

    return {"type": "forward", "data": {"nodes": nodes}}


def _quiet_config(**overrides: Any) -> ForwardMessageParsingConfig:
    """关闭展示噪音，让测试只观察目标槽位或目标边界。"""

    values: dict[str, Any] = {
        "fetch_missing_content": False,
        "include_structure_markers": False,
        "include_node_sender": False,
        "include_node_timestamp": False,
        "include_node_environment_name": False,
        "include_node_environment_id": False,
        "include_node_group_role": False,
        "include_node_system_notices": False,
        "include_at_group_role": False,
        "include_poke_group_role": False,
        "include_reply_sender": False,
        "include_reply_timestamp": False,
        "include_reply_group_role": False,
        "include_reply_environment_name": False,
        "include_reply_environment_id": False,
    }
    values.update(overrides)
    return ForwardMessageParsingConfig(**values)


class _BrokenContainsDict(dict[str, Any]):
    """模拟平台字典覆写成员判断，但底层键值仍可由内建 dict API 读取。"""

    def __contains__(self, _key: object) -> bool:
        raise RuntimeError("dynamic mapping membership unavailable")


class ForwardCoreRegressionTests(unittest.IsolatedAsyncioTestCase):
    """Forward 公共核心的嵌套、容错、预算和原位顺序回归测试。"""

    def assert_tokens_in_order(self, rendered: str, *tokens: str) -> None:
        """逐次向后查找，既支持重复标记，也不绑定具体空格数量。"""

        cursor = 0
        for token in tokens:
            found = rendered.find(token, cursor)
            self.assertNotEqual(
                found,
                -1,
                msg=f"未在既定顺序中找到 {token!r}；当前位置之后内容为 {rendered[cursor:]!r}",
            )
            cursor = found + len(token)

    def test_node_detection_ignores_broken_mapping_membership_override(self) -> None:
        """完整读取与有界采样都不能调用动态字典覆写的 ``__contains__``。"""

        source = _BrokenContainsDict(
            {
                "sender": {"nickname": "SafeAlice", "user_id": "42002"},
                "time": NODE_TIMESTAMP,
                "message": [_text("SAFE-CONTAINS-BODY")],
            }
        )

        self.assertTrue(looks_like_node_data(source))
        full_nodes, full_id = read_forward_source(source)
        sampled_nodes, sampled_id = read_forward_source_sample(source, max_nodes=8)
        self.assertEqual(full_id, "")
        self.assertEqual(sampled_id, "")
        self.assertIsNotNone(full_nodes)
        self.assertIsNotNone(sampled_nodes)
        self.assertEqual(len(full_nodes or []), 1)
        self.assertEqual(len(sampled_nodes or []), 1)

    async def test_untyped_single_node_dict_preserves_parent_metadata(self) -> None:
        """无 type 的 node-like 字典不能在包装 message 列表时丢发送者、时间和环境。"""

        source = {
            "sender": {"nickname": "UntypedAlice", "user_id": "42001"},
            "time": NODE_TIMESTAMP,
            "group_name": "UntypedHistoryGroup",
            "group_id": "73001",
            "message": [_text("UNTYPED-NODE-BODY")],
        }
        original = copy.deepcopy(source)

        rendered = await parse_forward_segment(
            source,
            forward_message_config=ForwardMessageParsingConfig(
                fetch_missing_content=False,
                include_node_environment_name=True,
                include_node_environment_id=True,
            ),
        )

        self.assertIn("UntypedAlice(ID:42001)", rendered)
        self.assertIn(format_timestamp_or_unknown(NODE_TIMESTAMP), rendered)
        self.assertIn("[环境:UntypedHistoryGroup]", rendered)
        self.assertIn("[环境ID:73001]", rendered)
        self.assertIn("UNTYPED-NODE-BODY", rendered)
        self.assertEqual(source, original)

    async def test_node_message_id_does_not_create_false_forward_cycle(self) -> None:
        """节点消息 ID 与内层 Forward ID 同值时，二者仍必须按不同 ID 语义处理。"""

        calls: list[tuple[str, dict[str, Any]]] = []

        async def call_action(action: str, **params: Any) -> Any:
            calls.append((action, params))
            if action == "get_forward_msg":
                return {
                    "status": "ok",
                    "retcode": 0,
                    "data": {
                        "messages": [
                            _node(
                                [_text("SAME-ID-NESTED-FORWARD")],
                                sender_name="NestedSender",
                                sender_id="88002",
                            )
                        ]
                    },
                }
            return None

        source = {
            "type": "node",
            "data": {
                "nickname": "OuterNodeSender",
                "user_id": "88001",
                "time": NODE_TIMESTAMP,
                # 这是节点自己的历史消息 ID，不能注册成外层 Forward 活动 ID。
                "message_id": "same-resource-id",
                "content": [
                    {"type": "forward", "data": {"id": "same-resource-id"}}
                ],
            },
        }

        rendered = await parse_forward_segment(
            source,
            self_id="999",
            call_action=call_action,
            forward_message_config=ForwardMessageParsingConfig(max_nesting_depth=2),
        )

        self.assertIn("SAME-ID-NESTED-FORWARD", rendered)
        self.assertNotIn("检测到循环引用", rendered)
        self.assertTrue(calls)
        self.assertEqual(calls[0][0], "get_forward_msg")
        self.assertEqual(calls[0][1].get("self_id"), "999")

    async def test_hidden_node_identity_does_not_starve_visible_reply_fetch(self) -> None:
        """完全隐藏的节点资料不得耗尽 API 额度，后续可见 Reply 仍应取得正文。"""

        calls: list[tuple[str, dict[str, Any]]] = []

        async def call_action(action: str, **params: Any) -> Any:
            calls.append((action, params))
            if action == "get_msg":
                return {
                    "status": "ok",
                    "retcode": 0,
                    "data": {
                        "sender": {"nickname": "VisibleReply", "user_id": "99001"},
                        "time": REPLY_TIMESTAMP,
                        "message": [_text("VISIBLE-REPLY-AFTER-HIDDEN-NODES")],
                    },
                }
            # 若隐藏的 sender/Poke/notice 仍错误发起资料查询，这里让它失败并真实消耗预算。
            return None

        hidden_nodes: list[Any] = []
        for index in range(15):
            content: list[Any] = [_text(f"HIDDEN-NODE-{index}")]
            if index == 0:
                content.extend(
                    [
                        {"type": "poke", "data": {"target_id": "70001"}},
                        {
                            "type": "group_increase",
                            "data": {
                                "user_id": "70002",
                                "operator_id": "70003",
                                "group_id": "777",
                            },
                        },
                    ]
                )
            hidden_nodes.append(
                {
                    "type": "node",
                    "data": {
                        "user_id": str(71000 + index),
                        "group_id": "777",
                        "time": NODE_TIMESTAMP,
                        "content": content,
                    },
                }
            )
        hidden_nodes.append(
            _node(
                [{"type": "reply", "data": {"id": "visible-reply-id"}}],
                sender_name="FinalNode",
                sender_id="71999",
            )
        )

        rendered = await parse_forward_segment(
            _forward(hidden_nodes),
            self_id="999",
            call_action=call_action,
            forward_message_config=_quiet_config(fetch_missing_content=True),
        )

        self.assertIn("VISIBLE-REPLY-AFTER-HIDDEN-NODES", rendered)
        self.assertEqual([action for action, _ in calls], ["get_msg"])

    async def test_visible_at_poke_and_forward_identity_still_enrich_on_demand(self) -> None:
        """真正可见的 At/Poke notice 与身份槽位仍按节点环境富化并共享成员缓存。"""

        calls: list[tuple[str, dict[str, Any]]] = []
        profiles = {
            "111": ("ResolvedNodeSender", "admin"),
            "222": ("ResolvedAtTarget", "owner"),
            "333": ("ResolvedPokeTarget", "member"),
        }

        async def call_action(action: str, **params: Any) -> Any:
            calls.append((action, params))
            if action != "get_group_member_info":
                return None
            user_id = str(params.get("user_id", ""))
            name, role = profiles[user_id]
            return {
                "status": "ok",
                "retcode": 0,
                "data": {
                    "user_id": user_id,
                    "group_id": "777",
                    "card": name,
                    "role": role,
                },
            }

        source = _forward(
            [
                {
                    "type": "node",
                    "data": {
                        "user_id": "111",
                        "group_id": "777",
                        "time": NODE_TIMESTAMP,
                        "content": [
                            {"type": "at", "data": {"qq": "222"}},
                            {"type": "poke", "data": {"target_id": "333"}},
                            {"type": "forward_sender_identity", "data": {}},
                        ],
                    },
                }
            ]
        )
        rendered = await parse_forward_segment(
            source,
            self_id="999",
            call_action=call_action,
            forward_message_config=_quiet_config(
                include_node_system_notices=True,
                include_at_group_role=True,
                include_poke_group_role=True,
            ),
        )

        self.assertIn("[At:222|ResolvedAtTarget|群主]", rendered)
        self.assertIn("ResolvedNodeSender(ID:111)[身份:管理员]", rendered)
        self.assertIn("ResolvedPokeTarget(ID:333)[身份:普通群成员]", rendered)
        self.assertIn("ResolvedNodeSender(ID:111)[管理员]", rendered)
        member_users = [
            str(params.get("user_id", ""))
            for action, params in calls
            if action == "get_group_member_info"
        ]
        self.assertCountEqual(member_users, ["111", "222", "333"])

    async def test_repeated_at_poke_media_and_reply_keep_each_original_slot(self) -> None:
        """同类组件重复出现时，每个槽位都必须独立解析并留在原顺序。"""

        node_chain = [
            _text("BEGIN|"),
            {"type": "at", "data": {"qq": "999", "name": "Bot"}},
            {"type": "poke", "data": {"target_id": "301", "target_name": "PokeOne"}},
            {"type": "image", "data": {"url": "https://img.test/one:a"}},
            _reply([_text("REPLY-ONE:a:b")]),
            {"type": "at", "data": {"qq": "202", "name": "AtTwo"}},
            {"type": "poke", "data": {"target_id": "302", "target_name": "PokeTwo"}},
            {"type": "record", "data": {"url": "https://audio.test/two:b"}},
            {"type": "file", "data": {"name": "file-two.txt"}},
            _reply([_text("REPLY-TWO:x:y")]),
            _text("|END"),
        ]
        source = _forward([_node(node_chain)])
        original = copy.deepcopy(source)

        rendered = await parse_forward_segment(
            source,
            self_id="999",
            self_name="Bot",
            forward_message_config=_quiet_config(),
        )

        self.assert_tokens_in_order(
            rendered,
            "BEGIN|",
            "[At:999|Bot(你)]",
            "[ComponentType.Poke]",
            "https://img.test/one:a",
            "REPLY-ONE:a:b",
            "[At:202|AtTwo]",
            "[ComponentType.Poke]",
            "https://audio.test/two:b",
            "file-two.txt",
            "REPLY-TWO:x:y",
            "|END",
        )
        self.assertEqual(source, original)

    async def test_forward_reply_metadata_switches_are_independent(self) -> None:
        """Forward 内 Reply 的发送者、时间、身份和环境开关不能互相带出字段。"""

        reply = _reply(
            [_text("REPLY-BODY")],
            sender_nickname="Quoted",
            sender_id="222",
            time=REPLY_TIMESTAMP,
            group_role="admin",
            group_name="QuotedGroup",
            group_id="888",
        )
        source = _forward([_node([reply])])
        timestamp_text = format_timestamp_or_unknown(REPLY_TIMESTAMP)
        cases = {
            "all_off": ({}, (), ("Quoted", timestamp_text, "管理员", "QuotedGroup", "环境ID:888")),
            "sender_only": (
                {"include_reply_sender": True},
                ("Quoted(ID:222)",),
                (timestamp_text, "管理员", "QuotedGroup", "环境ID:888"),
            ),
            "timestamp_only": (
                {"include_reply_timestamp": True},
                (timestamp_text,),
                ("Quoted", "管理员", "QuotedGroup", "环境ID:888"),
            ),
            "role_only": (
                {"include_reply_group_role": True},
                ("引用发送者身份:管理员",),
                ("Quoted", timestamp_text, "QuotedGroup", "环境ID:888"),
            ),
            "environment_name_only": (
                {"include_reply_environment_name": True},
                ("环境: QuotedGroup",),
                ("Quoted(ID:222)", timestamp_text, "管理员", "环境ID:888"),
            ),
            "environment_id_only": (
                {"include_reply_environment_id": True},
                ("环境ID:888",),
                ("Quoted(ID:222)", timestamp_text, "管理员", "QuotedGroup"),
            ),
        }

        for case_name, (enabled, expected, forbidden) in cases.items():
            with self.subTest(case=case_name):
                rendered = await parse_forward_segment(
                    source,
                    forward_message_config=_quiet_config(**enabled),
                )
                self.assertIn("REPLY-BODY", rendered)
                for token in expected:
                    self.assertIn(token, rendered)
                for token in forbidden:
                    self.assertNotIn(token, rendered)

    async def test_root_is_depth_zero_and_forward_reply_forward_is_depth_one(self) -> None:
        """根 Forward 在限制 0 仍可解析；Reply 内的新 Forward 才是第 1 层。"""

        nested = _forward([_node([_text("NESTED-AT-DEPTH-ONE")], sender_id="222")])
        source = _forward(
            [
                _node(
                    [
                        _text("ROOT-AT-DEPTH-ZERO|"),
                        _reply([_text("QUOTED|"), nested]),
                    ]
                )
            ]
        )

        allowed = await parse_forward_segment(
            source,
            forward_message_config=_quiet_config(max_nesting_depth=1),
        )
        blocked = await parse_forward_segment(
            source,
            forward_message_config=_quiet_config(max_nesting_depth=0),
        )

        self.assertIn("ROOT-AT-DEPTH-ZERO", allowed)
        self.assertIn("NESTED-AT-DEPTH-ONE", allowed)
        self.assertIn("ROOT-AT-DEPTH-ZERO", blocked)
        self.assertNotIn("NESTED-AT-DEPTH-ONE", blocked)
        self.assertIn("第 1 层超过配置限制", blocked)

    async def test_reply_layers_do_not_consume_forward_depth(self) -> None:
        """多个 Reply 层只推进 Reply 深度，不应把第一个嵌套 Forward 错算成更深层。"""

        nested_forward = _forward(
            [_node([_text("FORWARD-AFTER-TWO-REPLIES")], sender_id="333")]
        )
        source = _forward(
            [
                _node(
                    [
                        _reply(
                            [
                                _reply(
                                    [_text("INNER-REPLY|"), nested_forward],
                                )
                            ]
                        )
                    ]
                )
            ]
        )

        rendered = await parse_forward_segment(
            source,
            forward_message_config=_quiet_config(max_nesting_depth=1),
        )

        self.assertIn("INNER-REPLY", rendered)
        self.assertIn("FORWARD-AFTER-TWO-REPLIES", rendered)
        self.assertNotIn("超过配置限制", rendered)

    async def test_inline_forward_self_reference_stops_only_the_recursive_slot(self) -> None:
        """Python 对象自引用必须命中活动路径保护，前后普通槽位仍继续渲染。"""

        source: dict[str, Any] = {"type": "forward", "data": {"nodes": []}}
        node = _node([])
        source["data"]["nodes"] = [node]
        node["data"]["content"] = [_text("SELF-BEFORE|"), source, _text("|SELF-AFTER")]

        rendered = await parse_forward_segment(
            source,
            forward_message_config=_quiet_config(max_nesting_depth=10),
        )

        self.assert_tokens_in_order(
            rendered,
            "SELF-BEFORE|",
            "检测到循环引用",
            "|SELF-AFTER",
        )

    async def test_forward_id_self_cycle_uses_active_path_not_cache(self) -> None:
        """ID A -> A 在第一次拉取后停止递归，不能靠缓存无限重放。"""

        calls: list[tuple[str, dict[str, Any]]] = []

        async def call_action(action: str, **params: Any) -> Any:
            calls.append((action, params))
            return {
                "status": "ok",
                "data": {
                    "messages": [
                        _node([_text("A-BEFORE|"), {"type": "forward", "data": {"id": "A"}}])
                    ]
                },
            }

        rendered = await parse_forward_segment(
            {"type": "forward", "data": {"id": "A"}},
            self_id="999",
            call_action=call_action,
            forward_message_config=_quiet_config(
                fetch_missing_content=True,
                max_nesting_depth=10,
            ),
        )

        self.assertIn("A-BEFORE", rendered)
        self.assertIn("检测到循环引用", rendered)
        self.assertEqual([action for action, _ in calls].count("get_forward_msg"), 1)
        self.assertTrue(all(params.get("self_id") == "999" for _, params in calls))

    async def test_reply_id_a_b_cycle_stops_at_the_active_message(self) -> None:
        """Forward 内 Reply A -> B -> A 必须由 Reply 活动集合截断。"""

        calls: list[tuple[str, dict[str, Any]]] = []

        async def call_action(action: str, **params: Any) -> Any:
            calls.append((action, params))
            raw_id = params.get("message_id", params.get("id", ""))
            message_id = str(raw_id)
            next_id = "B" if message_id == "A" else "A"
            return {
                "status": "ok",
                "data": {
                    "sender": {"nickname": f"Sender-{message_id}", "user_id": message_id},
                    "time": REPLY_TIMESTAMP,
                    "message": [{"type": "reply", "data": {"id": next_id}}],
                },
            }

        source = _forward([_node([{"type": "reply", "data": {"id": "A"}}])])
        rendered = await parse_forward_segment(
            source,
            self_id="999",
            call_action=call_action,
            forward_message_config=_quiet_config(
                fetch_missing_content=True,
                max_nesting_depth=5,
            ),
        )

        self.assertIn("检测到循环引用", rendered)
        get_msg_calls = [(action, params) for action, params in calls if action == "get_msg"]
        self.assertEqual(len(get_msg_calls), 2)
        self.assertTrue(all(params.get("self_id") == "999" for _, params in get_msg_calls))

    async def test_sibling_forward_ids_share_cache_but_render_twice(self) -> None:
        """同 ID 兄弟槽位可复用拉取缓存，但不能被活动路径误判并吞掉第二份。"""

        calls: list[tuple[str, dict[str, Any]]] = []

        async def call_action(action: str, **params: Any) -> Any:
            calls.append((action, params))
            return {
                "status": "ok",
                "data": {"messages": [_node([_text("SHARED-FORWARD-BODY")], sender_id="555")]},
            }

        repeated = {"type": "forward", "data": {"id": "SHARED"}}
        source = _forward(
            [_node([copy.deepcopy(repeated), _text("|BETWEEN|"), copy.deepcopy(repeated)])]
        )
        rendered = await parse_forward_segment(
            source,
            self_id="999",
            call_action=call_action,
            forward_message_config=_quiet_config(
                fetch_missing_content=True,
                max_nesting_depth=2,
            ),
        )

        self.assertEqual(rendered.count("SHARED-FORWARD-BODY"), 2)
        self.assertIn("|BETWEEN|", rendered)
        self.assertEqual([action for action, _ in calls].count("get_forward_msg"), 1)

    async def test_forward_and_message_fetch_reject_failed_envelopes_and_route_self_id(self) -> None:
        """两个拉取入口都拒绝失败包络中的伪正文，并给每个参数变体携带 self_id。"""

        forward_calls: list[tuple[str, dict[str, Any]]] = []

        async def forward_action(action: str, **params: Any) -> Any:
            forward_calls.append((action, params))
            if len(forward_calls) == 1:
                return {
                    "status": "failed",
                    "retcode": 100,
                    "data": {"messages": [_node([_text("FAILED-FORWARD-DATA")])]},
                }
            return {
                "status": "ok",
                "retcode": 0,
                "data": {"messages": [_node([_text("REAL-FORWARD-DATA")])]},
            }

        forward_context = create_forward_parse_context()
        nodes = await fetch_forward_nodes(
            forward_action,
            "FORWARD-ID",
            self_id="BOT-9",
            parse_context=forward_context,
        )
        self.assertIsNotNone(nodes)
        self.assertIn("REAL-FORWARD-DATA", repr(nodes))
        self.assertNotIn("FAILED-FORWARD-DATA", repr(nodes))
        self.assertTrue(
            all(params.get("self_id") == "BOT-9" for _, params in forward_calls)
        )

        message_calls: list[tuple[str, dict[str, Any]]] = []

        async def message_action(action: str, **params: Any) -> Any:
            message_calls.append((action, params))
            if len(message_calls) == 1:
                return {
                    "status": "failed",
                    "retcode": 101,
                    "data": {"message": [_text("FAILED-MESSAGE-DATA")]},
                }
            return {
                "status": "ok",
                "retcode": 0,
                "data": {
                    "sender": {"nickname": "Fetched", "user_id": "1"},
                    "message": [_text("REAL-MESSAGE-DATA")],
                },
            }

        message_context = create_forward_parse_context()
        message_node = await fetch_message_node_by_id(
            message_action,
            "MESSAGE-ID",
            parse_context=message_context,
            self_id="BOT-9",
        )
        self.assertIsNotNone(message_node)
        self.assertIn("REAL-MESSAGE-DATA", repr(message_node))
        self.assertNotIn("FAILED-MESSAGE-DATA", repr(message_node))
        self.assertTrue(
            all(params.get("self_id") == "BOT-9" for _, params in message_calls)
        )

    async def test_forward_and_reply_fetch_share_one_thirty_call_budget(self) -> None:
        """Forward 用掉第 30 次额度后，Reply get_msg 不能再发第 31 次调用。"""

        calls: list[tuple[str, dict[str, Any]]] = []

        async def unavailable(action: str, **params: Any) -> Any:
            calls.append((action, params))
            return None

        context = create_forward_parse_context()
        context["api_call_count"] = 29

        forward_nodes = await fetch_forward_nodes(
            unavailable,
            "LAST-FORWARD-CALL",
            self_id="BOT-30",
            parse_context=context,
        )
        reply_node = await fetch_message_node_by_id(
            unavailable,
            "NO-THIRTY-FIRST-CALL",
            parse_context=context,
            self_id="BOT-30",
        )

        self.assertIsNone(forward_nodes)
        self.assertIsNone(reply_node)
        self.assertEqual(context["api_call_count"], 30)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], "get_forward_msg")
        self.assertEqual(calls[0][1].get("self_id"), "BOT-30")

    async def test_mapping_and_dynamic_field_errors_preserve_other_readable_fields(self) -> None:
        """单字段读取报错应局部回退，不能丢掉同槽位仍可读的 URL 或名称。"""

        class DataGetRaises(dict):
            def get(self, key: Any, default: Any = None) -> Any:
                if key == "data":
                    raise RuntimeError("data proxy failed")
                return super().get(key, default)

        class DynamicAt:
            type = "at"

            @property
            def qq(self) -> str:
                raise RuntimeError("qq property failed")

            @property
            def name(self) -> str:
                return "ReadableProxyName"

        broken_get_image = DataGetRaises(
            {"type": "image", "data": {"url": "https://still-readable.test/a:b"}}
        )
        source = _forward(
            [
                _node(
                    [
                        broken_get_image,
                        _text("|AFTER-MAPPING|"),
                        DynamicAt(),
                        _text("|AFTER-DYNAMIC|"),
                    ]
                )
            ]
        )

        rendered = await parse_forward_segment(
            source,
            forward_message_config=_quiet_config(),
        )

        self.assert_tokens_in_order(
            rendered,
            "https://still-readable.test/a:b",
            "|AFTER-MAPPING|",
            "ReadableProxyName",
            "|AFTER-DYNAMIC|",
        )

    async def test_broken_node_and_slot_do_not_block_later_content(self) -> None:
        """节点级和槽位级异常各自失败关闭，但后续节点/槽位仍必须运行。"""

        class At:
            def __getattribute__(self, _: str) -> Any:
                raise RuntimeError("unreadable dynamic component")

        source_nodes = [
            object(),
            _node(
                [
                    At(),
                    _text("SLOT-AFTER-FAILURE|"),
                    {"type": "image", "data": {"url": "https://after.test/image"}},
                ],
                sender_id="222",
            ),
        ]

        rendered = await parse_forward_nodes(
            source_nodes,
            forward_message_config=_quiet_config(),
        )

        self.assert_tokens_in_order(
            rendered,
            "节点结构不可读",
            "[At:未知ID|未知用户]",
            "SLOT-AFTER-FAILURE|",
            "https://after.test/image",
        )

    async def test_colon_heavy_bodies_keep_notices_on_their_own_left_boundary(self) -> None:
        """URL/正文/Reply 中的冒号不能被误认成节点或引用的结构冒号。"""

        reply = _reply(
            [
                {"type": "at", "data": {"qq": "202", "name": "ReplyTarget"}},
                _text("REPLY-BODY:a:b:https://reply.test/x:y"),
            ]
        )
        source = _forward(
            [
                _node(
                    [
                        {"type": "at", "data": {"qq": "201", "name": "NodeTarget"}},
                        _text("NODE-BODY:a:b:https://node.test/p:q|"),
                        reply,
                        _text("|TAIL:a:b"),
                    ]
                )
            ]
        )
        config = _quiet_config(include_node_system_notices=True)

        rendered = await parse_forward_segment(
            source,
            forward_message_config=config,
        )

        node_notice_end = rendered.index("NodeTarget(ID:201)]") + len("NodeTarget(ID:201)]")
        node_at_body = rendered.index("[At:201|NodeTarget]")
        reply_notice_end = rendered.index("ReplyTarget(ID:202)]") + len(
            "ReplyTarget(ID:202)]"
        )
        reply_at_body = rendered.index("[At:202|ReplyTarget]")
        self.assertLess(node_notice_end, node_at_body)
        self.assertIn(":", rendered[node_notice_end:node_at_body])
        self.assertLess(reply_notice_end, reply_at_body)
        self.assertIn(":", rendered[reply_notice_end:reply_at_body])
        self.assertIn("NODE-BODY:a:b:https://node.test/p:q|", rendered)
        self.assertIn("REPLY-BODY:a:b:https://reply.test/x:y", rendered)
        self.assertTrue(rendered.rstrip().endswith("|TAIL:a:b"))

    async def test_direct_invalid_config_is_clamped_to_all_three_hard_limits(self) -> None:
        """绕过 reader 直接构造异常配置时，节点/组件/输出仍受核心硬上限保护。"""

        abnormal = _quiet_config(
            max_nodes=10_000,
            max_components_per_node=10_000,
            max_rendered_chars=1_000_000,
        )

        with self.subTest(limit="nodes-200"):
            nodes = [_node([_text(f"NODE-{index:03d}|")], sender_id=str(index + 1)) for index in range(201)]
            rendered = await parse_forward_nodes(
                nodes,
                forward_message_config=abnormal,
            )
            self.assertIn("NODE-199|", rendered)
            self.assertNotIn("NODE-200|", rendered)
            self.assertIn("已省略 1 个节点", rendered)

        with self.subTest(limit="components-500"):
            components = [_text(f"COMP-{index:03d}|") for index in range(501)]
            rendered = await parse_forward_segment(
                _forward([_node(components)]),
                forward_message_config=abnormal,
            )
            self.assertIn("COMP-499|", rendered)
            self.assertNotIn("COMP-500|", rendered)
            self.assertIn("已省略 1 项", rendered)

        with self.subTest(limit="rendered-chars-100000"):
            rendered = await parse_forward_segment(
                _forward([_node([_text("X" * 120_000)])]),
                forward_message_config=abnormal,
            )
            self.assertEqual(len(rendered), 100_000)
            self.assertTrue(rendered.endswith("[转发输出超过配置限制，后续内容已省略]"))

    async def test_all_node_metadata_notices_and_markers_off_has_no_orphan_header(self) -> None:
        """完全静默展示配置应直接返回正文，不能制造孤立的“转发节点:”前缀。"""

        source = _forward(
            [
                _node([_text("QUIET-NODE-A")], sender_id="501"),
                _node([_text("QUIET-NODE-B")], sender_id="502"),
            ]
        )
        rendered = await parse_forward_segment(
            source,
            forward_message_config=_quiet_config(),
        )

        self.assertEqual(rendered.strip(), "QUIET-NODE-A\nQUIET-NODE-B")
        self.assertNotIn("转发节点", rendered)

        marked = await parse_forward_segment(
            source,
            forward_message_config=_quiet_config(include_structure_markers=True),
        )
        # 相同两节点只切换结构开关：开启时每个节点都必须拥有自己的稳定边界，
        # 关闭时则保持上面的纯正文结果，两个方向一起锁定配置契约。
        self.assertEqual(marked.count("[转发节点]:"), 2)
        self.assert_tokens_in_order(
            marked,
            "[转发节点]: QUIET-NODE-A",
            "[转发节点]: QUIET-NODE-B",
        )

    async def test_nested_parse_keeps_the_entire_input_chain_unchanged(self) -> None:
        """解析只替换内部工作链槽位，不能改原节点、Reply 或嵌套 Forward 数据。"""

        source = _forward(
            [
                _node(
                    [
                        _text("IMMUTABLE-BEFORE|"),
                        _reply(
                            [
                                {"type": "at", "data": {"qq": "9", "name": "Nine"}},
                                {"type": "file", "data": {"name": "immutable.txt"}},
                                _forward(
                                    [_node([_text("IMMUTABLE-NESTED")], sender_id="333")]
                                ),
                            ],
                            sender_nickname="Quoted",
                            sender_id="222",
                            time=REPLY_TIMESTAMP,
                        ),
                        _text("|IMMUTABLE-AFTER"),
                    ]
                )
            ]
        )
        original = copy.deepcopy(source)

        rendered = await parse_forward_segment(
            source,
            forward_message_config=_quiet_config(max_nesting_depth=2),
        )

        self.assertIn("IMMUTABLE-NESTED", rendered)
        self.assertEqual(source, original)


if __name__ == "__main__":
    unittest.main()
