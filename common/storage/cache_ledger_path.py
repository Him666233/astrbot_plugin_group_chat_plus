"""定位完整聊天记录目录和单个会话的 SQLite 文件，不读取历史内容。"""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path

from ..utils.history_session import validate_history_session


# 与 metadata.yaml 的 name 一致，避免使用安装目录名导致改名后找不到历史。
PLUGIN_DATA_NAME = "astrbot_plugin_chat_plus_rebuild"


def _checked_directory(value: str | Path) -> Path:
    """拒绝空目录，避免把框架返回的空串当作当前工作目录。"""

    if not value or not str(value).strip():
        raise ValueError("AstrBot 返回的插件数据目录为空")
    return Path(value)


def _plugin_data_directory() -> Path:
    """优先使用公开插件目录接口；仅未安装 AstrBot 的离线环境使用相对路径。"""

    try:
        from astrbot.api.star import StarTools
    except ImportError as exc:
        if isinstance(exc, ModuleNotFoundError) and exc.name == "astrbot":
            return Path("data") / "plugin_data" / PLUGIN_DATA_NAME
        # 旧版未导出 StarTools 时才走另一个公开入口，框架依赖损坏不应被掩盖。
        if exc.name not in {"astrbot.api", "astrbot.api.star"}:
            raise
        get_data_dir = None
    else:
        get_data_dir = getattr(StarTools, "get_data_dir", None)

    if callable(get_data_dir):
        # 目录创建失败（权限、磁盘等）交给上层隔离，不能悄悄改到工作目录存另一份历史。
        return _checked_directory(get_data_dir(PLUGIN_DATA_NAME))

    from astrbot.api.util import get_astrbot_plugin_data_path

    return _checked_directory(get_astrbot_plugin_data_path()) / PLUGIN_DATA_NAME


def resolve_history_root() -> Path:
    """在框架分配的插件数据目录内划出完整聊天记录目录。"""

    return _plugin_data_directory() / "full_history"


def resolve_ai_history_root() -> Path:
    """AI 的已交付回合有自己的文件、编号与清理策略，不改变入站库布局。"""

    return _plugin_data_directory() / "ai_history"


def history_path(root: Path, scope: str, conversation_id: str) -> Path:
    """按归属和完整 UMO 定位文件。这里只生成路径，查询不存在的会话不会建库。"""

    validate_history_session(scope, conversation_id)
    # 原始 UMO 可能含斜线、冒号、保留文件名或很长的平台 ID。摘要固定为 64 位
    # 小写十六进制，兼容两类文件系统的大小写和命名规则，不直接拼接任何外部路径。
    digest = sha256(conversation_id.encode("utf-8")).hexdigest()
    return root / scope / f"{digest}.sqlite3"
