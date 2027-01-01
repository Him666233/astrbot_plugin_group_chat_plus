"""把 AstrBot 组件和平台字典消息段归一化为统一结构。

Chat Plus 的解析器不直接依赖某一种平台消息对象。原因是 AstrBot 组件、OneBot 风格 dict、
API 返回的 JSON 字符串、测试替身对象都可能进入解析链路。为了让后续解析器简单稳定，
本模块先把“任意消息段”压成统一结构：
    segment -> (seg_type: str, data: dict[str, Any])

后续的 @、媒体、引用、转发、身份槽位解析器只看 seg_type/data，不需要到处写
`isinstance(Plain)`、`segment["data"]`、`getattr(...)` 的兼容分支。
"""

from __future__ import annotations

from typing import Any

from .value_reader import safe_json_loads


class _UnavailableComponent:
    """AstrBot 组件不可导入时使用的空类型。

    解析器单元测试或离线检查时，环境里可能没有 AstrBot 依赖。
    用这个占位类替代真实组件类，可以让 isinstance 检查安全失败，而不是导入期崩溃。
    """


try:
    # 组件从 AstrBot 的插件公开入口读取。已核对 4.30.4 和 4.30.5 的公开导出，
    # 但插件不再把内部模块路径写死在消息归一化层。
    from astrbot.api import message_components as _public_components  # type: ignore
except Exception:
    _public_components = None


def _public_component(name: str) -> Any:
    """按名称独立读取公开组件类型，缺类或坏导出仅让当前类型降级。

    返回值必须可用于 isinstance，因此函数、None 或其他非类型导出也按不可用处理。
    空占位类型只让该类的专用判断不命中；后续通用对象/字典读取仍在，不代表丢弃组件。
    不把所有组件写在同一条强制导入里，避免某个版本缺少一个类就连带关闭所有专用路径。
    """

    if _public_components is None:
        return _UnavailableComponent
    try:
        component = getattr(_public_components, name)
        return component if isinstance(component, type) else _UnavailableComponent
    except Exception:
        return _UnavailableComponent


At = _public_component("At")
AtAll = _public_component("AtAll")
Face = _public_component("Face")
File = _public_component("File")
Forward = _public_component("Forward")
Image = _public_component("Image")
Json = _public_component("Json")
Node = _public_component("Node")
Nodes = _public_component("Nodes")
Plain = _public_component("Plain")
Poke = _public_component("Poke")
Record = _public_component("Record")
Reply = _public_component("Reply")
Video = _public_component("Video")


def normalize_segment(segment: Any) -> tuple[str, dict[str, Any]]:
    """把单个消息段归一化为 (类型, 数据)。

    参数:
        segment: AstrBot 组件对象、平台字典消息段，或未知组件对象。

    返回:
        (seg_type, data)。seg_type 会转成小写字符串；data 是后续解析器使用的浅拷贝字典。
        不认识的对象会尽量读取 type 和常见字段，失败时返回空类型和可提取字段。
    """

    if isinstance(segment, dict):
        # OneBot 和许多平台 API 都使用 {"type": "...", "data": {...}}。
        # 如果 data 不是 dict，也保留下来作为 {"data": raw}，避免直接丢失信息。
        seg_type = str(segment.get("type", "") or "").lower()
        # seg_type 是归一化后的类型名。缺失 type 时为空字符串，后面会走未知组件兜底。
        raw_data = segment.get("data")
        # raw_data 是平台标准消息段里的 data 字段；它可能是 dict，也可能是字符串/列表/数字。
        if isinstance(raw_data, dict):
            # data 是 dict 时复制一份，避免后续解析器意外修改原始消息段。
            data = dict(raw_data)
        elif raw_data is not None:
            # data 存在但不是 dict 时，把它保存在 "data" 键下，保留原始信息。
            data = {"data": raw_data}
        else:
            # 没有 data 字段时，把除 type 外的平铺字段作为 data。
            # 这样 {"type": "node", "content": [...]} 这类结构也能继续解析。
            data = {key: value for key, value in segment.items() if key != "type"}

        if seg_type in {"atall", "at_all"}:
            # 少数平台把 @全体作为独立字典类型，而不是 {type: at, qq: all}。
            # 在归一化层统一收敛成普通 at，后续主消息/引用解析器即可使用同一特殊分支。
            data.setdefault("qq", "all")
            data.setdefault("name", "全体成员")
            return "at", data
        return seg_type, data

    # 以下分支处理 AstrBot 标准组件对象。每种组件只提取后续解析器需要的字段，
    # 避免把复杂对象直接传到提示词里。
    if isinstance(segment, Plain):
        return "text", {"text": getattr(segment, "text", "")}
    if isinstance(segment, AtAll):
        return "at", {"qq": "all", "name": "全体成员"}
    if isinstance(segment, At):
        return "at", _component_data(segment, ("qq", "name"))
    if isinstance(segment, Face):
        return "face", _component_data(segment, ("id",))
    if isinstance(segment, Image):
        return "image", _component_data(
            segment,
            (
                "url",
                "file",
                "path",
                "_type",
                "subType",
                "sub_type",
                "summary",
                "imageType",
                "image_type",
            ),
        )
    if isinstance(segment, Video):
        return "video", _component_data(segment, ("url", "file", "path", "cover"))
    if isinstance(segment, Record):
        return "record", _component_data(segment, ("url", "file", "path", "text"))
    if isinstance(segment, File):
        return "file", _component_data(segment, ("name", "file_", "url"))
    if isinstance(segment, Reply):
        return "reply", _component_data(
            segment,
            (
                "id",
                "chain",
                "sender_id",
                "sender_nickname",
                "time",
                "message_str",
                "text",
                "qq",
                "seq",
            ),
        )
    if isinstance(segment, Poke):
        data = _component_data(segment, ("_type", "id", "qq"))
        # Poke 的目标 ID 在部分版本里不是普通属性，而是 target_id() 方法。
        # 单独读取后写入 data，后续 poke_parser 就不用关心组件版本差异。
        target_id = _read_poke_target_id(segment)
        if target_id:
            data["target_id"] = target_id
        return "poke", data
    if isinstance(segment, Forward):
        return "forward", _component_data(segment, ("id",))
    if isinstance(segment, Node):
        return "node", {
            # AstrBot Node 的 uin/name/time/content 字段转成平台 dict 风格字段，
            # 让 forward_parser 后续只处理一种 node 数据结构。
            "user_id": getattr(segment, "uin", "") or "",
            "nickname": getattr(segment, "name", "") or "",
            "time": getattr(segment, "time", 0) or 0,
            "content": list(getattr(segment, "content", []) or []),
        }
    if isinstance(segment, Nodes):
        return "nodes", {"content": list(getattr(segment, "nodes", []) or [])}
    if isinstance(segment, Json):
        return "json", _component_data(segment, ("data",))

    # 最后兜底处理未知对象：尽量读取 type 名称和常见字段。
    # 这让新平台组件即使暂未显式支持，也能以“未知消息段”形式进入文本。
    seg_type = _component_type_name(segment).lower()
    # 未能导入公开 Plain 时，通用对象也必须保留显式空文本。适配器会把空 Markdown
    # 转成 Plain(text="")，该位置要与 raw 对齐，缺失或读取失败的 text 则不能算空串。
    return seg_type, _component_data(segment, keep_empty_text=seg_type in {"plain", "text"})


def normalize_segments(raw_content: Any) -> list[Any]:
    """把任意消息内容归一化为消息段列表。

    参数:
        raw_content: 可以是消息段列表、单个消息段、纯文本、JSON 字符串，
            或包含 chain/message/content/origin 的平台字典。

    返回:
        消息段列表。纯文本会被包装为 text 段；空内容返回空列表。
    """

    if isinstance(raw_content, list):
        # 已经是消息段列表时直接返回。调用方如果要修改顶层列表，应再自行复制。
        return raw_content
    if isinstance(raw_content, dict):
        if raw_content.get("type"):
            # 有 type 的 dict 视为单个消息段，而不是继续拆它的 content/message。
            return [raw_content]
        # API 返回值可能把消息链放在不同字段里，按常见优先级逐个尝试。
        for key in ("chain", "message", "content", "origin"):
            nested = raw_content.get(key)
            # nested 是可能藏着消息链的字段值。按优先级递归归一化。
            normalized = normalize_segments(nested)
            if normalized:
                return normalized
        return []
    if isinstance(raw_content, str):
        raw_text = raw_content.strip()
        if not raw_text:
            return []
        # 有些平台把消息链 JSON 序列化成字符串返回。先尝试 JSON 解析，
        # 解析失败再把它当普通纯文本，避免误把 JSON 消息当一整段正文。
        parsed = safe_json_loads(raw_text)
        if parsed is not None:
            # parsed 是 JSON 字符串解析结果。如果它能归一化成消息链，就按结构处理。
            normalized = normalize_segments(parsed)
            if normalized:
                return normalized
        return [{"type": "text", "data": {"text": raw_content}}]
    if raw_content is None:
        # None 表示没有内容，返回空链。
        return []
    # 其他未知对象保留为单个槽位，让 normalize_segment 的未知对象兜底继续尝试读取字段。
    return [raw_content]


def _component_data(
    component: Any,
    keys: tuple[str, ...] | None = None,
    *,
    keep_empty_text: bool = False,
) -> dict[str, Any]:
    """从 AstrBot 组件对象读取一组字段。

    参数:
        component: AstrBot 消息组件对象。
        keys: 需要读取的属性名；不传时读取通用字段集合。
        keep_empty_text: 仅为通用文本组件保留显式 text=""，其余空字符串仍省略。

    返回:
        由可读字段组成的字典。属性读取异常或值为 None 时跳过该字段。
    """

    if keys is None:
        keys = (
            "text",
            "qq",
            "name",
            "nickname",
            "id",
            "message_id",
            "user_id",
            "file_",
            "file",
            "url",
            "path",
            "content",
            "message",
            "chain",
            "sender_id",
            "sender_nickname",
            "time",
        )

    data: dict[str, Any] = {}
    for key in keys:
        try:
            # 不先调用 hasattr：动态 property 抛异常时，hasattr 也会把异常向外传播，
            # 导致同组件后续仍可读的 name/url 字段全部丢失。逐字段 getattr 才能真正隔离。
            value = getattr(component, key)
        except Exception:
            # 字段不存在或代理读取失败都只跳过当前字段，继续尝试下一项。
            continue
        if value is not None and (value != "" or (keep_empty_text and key == "text")):
            # 不按真假过滤，保留 0、False 和需要参与匹配的空正文。
            data[key] = value
    return data


def _component_type_name(component: Any) -> str:
    """从未知组件对象中推断组件类型名称。

    参数:
        component: 未被显式识别的消息组件对象。

    返回:
        组件 type 的最后一级名称；解析失败时返回空字符串。
    """

    try:
        raw_type = getattr(component, "type", "") or ""
        # raw_type 可能是枚举，也可能已经是字符串。
        type_value = getattr(raw_type, "value", raw_type)
        # type_value 取枚举的 value；如果不是枚举，就用 raw_type 本身。
        text = str(type_value or "")
        # 枚举值常见形态类似 MessageType.IMAGE，这里只保留最后一级 image。
        if "." in text:
            text = text.rsplit(".", 1)[-1]
        return text
    except Exception:
        return ""


def _read_poke_target_id(component: Any) -> str:
    """读取 Poke 组件里的目标用户 ID。

    参数:
        component: AstrBot Poke 组件，可能提供 target_id() 方法。

    返回:
        目标 ID 字符串；方法不存在或调用失败时返回空字符串。
    """

    try:
        # AstrBot Poke 在部分版本提供 target_id() 方法；没有该方法或调用失败都返回空。
        target_id = component.target_id()
        return str(target_id or "").strip()
    except Exception:
        return ""
