"""在临时安装中检查手动替换已知内部包后，历史和配置是否保持原样。"""

from hashlib import sha256
from importlib import import_module

# 归档包的原始版本用于核实替换前的安装对象，不参与当前候选版本的选择。
_VERIFIED_VERSIONS = {
    "69055066a8850b5e06062499464bfe804d23104670bb35d0084e50e2cbe5f891": "2.0.0a1",
    "ab08479c7adb6ac20a104a50189dee89c928adf5e30e9f6a898b73f10917ebf6": "2.0.0-Beta-1",
    "99802e9d6ce8ff1673dec62837fa5a036eb029de5d59e40e0406404b54f1f956": "2.0.0-Beta-2",
    "f5a134b2fca12314f65389f99e70b2f1968c77960694aad4e7d9e0b5d368c8d8": "2.0.0-Beta-3",
}


def previous_bytes(path):
    """只接受已核验的旧包，拒绝内容不明或已损坏的 ZIP。"""

    if path is None:
        return None
    data = path.read_bytes()
    if sha256(data).hexdigest() not in _VERIFIED_VERSIONS:
        raise ValueError("替换试验只接受已核验的内部构建")
    return data


def sample(number):
    """升级试验和消息调度使用不同的平台实例，避免串用测试数据。"""

    from astrbot.api.event import AstrMessageEvent
    from astrbot.api.message_components import Plain
    from astrbot.core.platform.astrbot_message import (
        AstrBotMessage,
        Group,
        MessageMember,
    )
    from astrbot.core.platform.message_type import MessageType
    from astrbot.core.platform.platform_metadata import PlatformMetadata

    message = AstrBotMessage()
    message.type = MessageType.GROUP_MESSAGE
    message.self_id = "888"
    message.group = Group("123", "测试")
    message.session_id = "123"
    message.message_id = str(number)
    message.sender = MessageMember("777", "群友")
    message.message_str = f"迁移问题{number}"
    message.message = [Plain(message.message_str)]
    message.raw_message = {}
    return AstrMessageEvent(
        message.message_str, message, PlatformMetadata("qa", "隔离测试", "qa-upgrade"), "123"
    )


async def append_fixture(star, root, number):
    """使用各自安装包中的入站收集器与问答仓储写入，不直接改表。"""

    package = star.module_path.removesuffix(".main")
    model = import_module(f"{package}.common.models.reply_round")
    memory = import_module(f"{package}.group_chat.memory_message")
    view_builder = import_module(f"{package}.group_chat.history_view")
    receiver = star.star_cls.group_receiver
    cfg = star.star_cls.plugin_config.group_chat
    repo, archive = receiver._repository, receiver._archive
    event = sample(number)
    assert repo.path_for("group", event.unified_msg_origin).resolve().is_relative_to(root)
    await receiver.collect_history(event)
    row = receiver._handoff.existing(event).collection
    assert row.status == "written"
    msg = memory.group_memory_message(row)
    assert archive.path_for(msg.source).resolve().is_relative_to(root)
    candidate = model.Candidate(msg, row.reception, event.message_str)
    view = await view_builder.freeze(repo, archive, (candidate,), (model.Grade(80, ()),), cfg, None)
    assert len(view.previous) == number - 1
    assert archive.begin(view)
    archive.transition(view, "submitted", 1)
    assert archive.confirm(view, 1, f"迁移回答{number}", cfg.ai_history)
    assert repo.count("group", event.unified_msg_origin) == number
    return archive.recent(msg.source, 2)


async def install_previous(manager, root, name, upload, previous):
    """使用固定假群号设置群私两侧不同的配置。"""

    upload.write_bytes(previous)
    await manager.install_plugin_from_file(str(upload))
    old = manager.context.get_registered_star(name)
    assert old.initialized and old.version == _VERIFIED_VERSIONS[sha256(previous).hexdigest()]
    old.config["group_chat"]["enabled_groups"] = ["123"]
    old.config["group_chat"]["queue"]["wait_timeout_seconds"] = 17
    old.config["private_chat"]["ai_history"]["default_rounds"] = 0
    old.config.save_config()
    snapshots = await append_fixture(old, root, 1)
    return old.star_cls.group_receiver, snapshots[0]


async def verify_upgrade(star, root, baseline):
    """保留旧轮全文和编号，追加新轮后原投递仍只返回重复回执。"""

    retired, old_round = baseline
    assert retired._sessions.closed
    assert star.star_cls.plugin_config.group_chat.queue.wait_timeout_seconds == 17
    assert star.star_cls.plugin_config.group_chat.enabled_groups == ("123",)
    assert star.star_cls.plugin_config.private_chat.ai_history.default_rounds == 0
    before, after = await append_fixture(star, root, 2)
    assert before == old_round and before["大块"] != after["大块"]
    assert after["助手"]["公开回复"] == "迁移回答2"
    replay = sample(1)
    receiver = star.star_cls.group_receiver
    await receiver.collect_history(replay)
    assert receiver._handoff.existing(replay).collection.status == "duplicate"
    assert receiver._repository.count("group", replay.unified_msg_origin) == 2
    print("Replacement PASS | preserved configs | both histories | append | original delivery deduplicated")
