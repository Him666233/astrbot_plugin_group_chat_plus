"""在临时 AstrBot 根目录验证本地候选包。以独立进程运行，绝不加载已有部署。"""

import argparse
import asyncio
import os
import sys
from contextlib import chdir
from hashlib import sha256
from importlib import import_module
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from astrbot_compat_upgrade import install_previous, previous_bytes, verify_upgrade
from build_candidate import ROOT, pack, release_identity


def candidate(path):
    """只接受本次构建或与本地源码构建字节完全相同的归档。"""

    filename, data = pack(ROOT)
    if path is not None:
        if path.name != filename or path.read_bytes() != data:
            raise ValueError("指定候选与当前工作目录的构建结果不符")
        expected = sha256(data).hexdigest() + "  " + filename
        if path.with_name(filename + ".sha256").read_text(encoding="ascii").strip() != expected:
            raise ValueError("候选包校验文件不符")
    return data


def check_user_docs(manager, name, info):
    """直接用宿主的面板服务读取安装后的用户手册与版本记录。"""

    from astrbot.dashboard.services.plugin_service import PluginService

    service = PluginService(None, manager)
    readme = service.get_plugin_readme(name)[0]["content"]
    changes = service.get_plugin_changelog(name)[0]["content"]
    assert readme == info["readme"] == (ROOT / "README.md").read_text(encoding="utf-8")
    assert changes == (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    print("Dashboard PASS | README | CHANGELOG")


async def check_installed_logo(manager, star, installed):
    """确认面板读取的是安装目录中随包提供的图标。文件令牌只用测试替身。"""

    from astrbot.dashboard.services.plugin_service import PluginService

    logo = installed / "logo.png"
    assert Path(star.logo_path).resolve() == logo
    assert logo.read_bytes() == (ROOT / "logo.png").read_bytes()
    token = AsyncMock(return_value="logo-test")
    url = await PluginService(None, manager).resolve_plugin_logo_url(star, token)
    token.assert_awaited_once_with(star.logo_path)
    assert url == "/api/file/logo-test"
    print("Logo PASS | installed logo.png | dashboard URL")


async def lifecycle(manager, root, data, previous):
    """替换宿主偏好存储和外部统计，保留真实的上传解包、注册、设置和重载。"""

    from astrbot.core.star import star_manager as sdk
    from packaging.version import Version

    name, version = release_identity((ROOT / "metadata.yaml").read_text(encoding="utf-8-sig"))
    assert name == "astrbot_plugin_chat_plus_rebuild"
    # 验证候选属于 2.0.0 的测试版。手动导入允许同版替换和从内部高序号包回退。
    parsed = Version(version)
    assert parsed.release == (2, 0, 0) and parsed.pre and parsed.pre[0] == "b"
    assert Version("2.0.0a1") < parsed < Version("2.0.0")
    installed = root / "data" / "plugins" / name
    if (
        Path(manager.plugin_store_path).resolve() != installed.parent
        or Path(manager.plugin_config_path).resolve() != root / "data" / "config"
        or installed.exists()
    ):
        raise RuntimeError("安装目录没有正确隔离")
    installed.parent.mkdir(parents=True, exist_ok=True)
    Path(manager.plugin_config_path).mkdir(parents=True, exist_ok=True)
    upload = root / "candidate.zip"
    prefs = SimpleNamespace(global_get=AsyncMock(return_value={}), get_async=AsyncMock(return_value={}))
    with (
        patch.object(sdk, "sp", prefs),
        patch.object(sdk, "legacy_setting", AsyncMock(return_value=[])),
        patch.object(sdk, "global_settings", AsyncMock(return_value={})),
        patch.object(sdk, "sync_command_configs", AsyncMock()),
        patch.object(sdk.Metric, "upload", AsyncMock()),
    ):
        baseline = None
        if previous is not None:
            baseline = await install_previous(manager, root, name, upload, previous)
        upload.write_bytes(data)
        info = await manager.install_plugin_from_file(str(upload))
        assert info["name"] == name and version in info["readme"]
        first = manager.context.get_registered_star(name)
        assert first.initialized and first.version == version
        assert first.author == "Him666233" and first.display_name == "Chat Plus 群聊助手"
        assert first.astrbot_version == ">=4.30.4,<5" and first.short_desc
        assert Path(sys.modules[first.module_path].__file__).resolve() == installed / "main.py"
        check_user_docs(manager, name, info)
        await check_installed_logo(manager, first, installed)
        if baseline is not None:
            await verify_upgrade(first, root, baseline)
        assert not first.star_cls.plugin_config.group_chat.takeover.enabled
        first.config["group_chat"]["takeover"].update(enabled=True, groups=["123"])
        first.config["group_chat"]["reply"]["enabled"] = True
        first.config["private_chat"]["ai_history"]["default_rounds"] = 0
        first.config.save_config()
        old = first.star_cls.group_receiver
        ok, error = await manager.reload(name)
        assert ok, error
        loaded = manager.context.get_registered_star(name)
        assert loaded.version == version
        assert old._sessions.closed and loaded.star_cls.group_receiver is not old
        await check_installed_logo(manager, loaded, installed)
        conf = loaded.star_cls.plugin_config
        assert conf.group_chat.takeover.groups == ("123",) and conf.group_chat.reply.enabled
        assert (
            conf.private_chat.ai_history.default_rounds == 0
            and conf.group_chat.ai_history.default_rounds == 2
        )
        module = loaded.module_path
        assert len(sdk.star_handlers_registry.get_handlers_by_module_name(module)) == 4
        # 卸载对象一定是刚才创建的临时副本。留下配置，以便核实卸载不误删用户设置。
        if loaded.root_dir_name != name or installed.resolve() != installed:
            raise RuntimeError("临时安装目录已变化")
        await manager.uninstall_plugin(name)
        assert not installed.exists() and manager.context.get_registered_star(name) is None
        assert not sdk.star_handlers_registry.get_handlers_by_module_name(module)
        assert (Path(manager.plugin_config_path) / f"{name}_config.json").is_file()
        print("Package PASS | install | save | reload | 4 handlers | uninstall | retained config")

    # 从相同归档再次提取。模拟脚本只放入临时副本，所有业务模块来自解包目录。
    upload.write_bytes(data)
    manager._updater._extract_plugin_archive(str(upload), str(installed))
    tests = installed / "tests"
    tests.mkdir()
    for script in (
        "__init__.py",
        "astrbot_compat_smoke.py",
        "astrbot_compat_tools.py",
        "astrbot_compat_model.py",
        "astrbot_compat_onebot.py",
    ):
        copyfile(ROOT / "tests" / script, tests / script)
    smoke = import_module(f"data.plugins.{name}.tests.astrbot_compat_smoke")
    await smoke.exercise(root)
    for key, obj in sys.modules.items():
        if key.startswith(f"data.plugins.{name}.") and getattr(obj, "__file__", None):
            assert Path(obj.__file__).resolve().is_relative_to(installed), key
    print("Packaged runtime PASS | all modules under temporary install | sha256", sha256(data).hexdigest())


async def run(root, data, previous):
    from astrbot import __version__
    from astrbot.api.star import Context
    from astrbot.core import astrbot_config
    from astrbot.core.star.plugin_service import PluginServiceRegistry
    from astrbot.core.star.star_manager import PluginManager

    assert __version__ in {"4.30.4", "4.30.5"}
    context = object.__new__(Context)
    context.service = PluginServiceRegistry()
    manager = PluginManager(context, astrbot_config)
    await lifecycle(manager, root, data, previous)


if __name__ == "__main__":
    if not __debug__ or "astrbot" in sys.modules:
        raise RuntimeError("请使用未加载 AstrBot 且未禁用断言的独立解释器")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", nargs="?", type=Path)
    parser.add_argument(
        "--replace-from", "--upgrade-from", dest="previous", type=Path,
        help="先安装经核验的内部包，再手动导入当前包，验证升级、同版本替换或回退",
    )
    args = parser.parse_args()
    package = candidate(args.archive)
    previous = previous_bytes(args.previous)
    with TemporaryDirectory(prefix="chatplus-package-") as directory, chdir(directory):
        root = Path(directory).resolve()
        os.environ.update(ASTRBOT_ROOT=str(root), ASTRBOT_RELOAD="0")
        sys.path[:] = [str(root), *(p for p in sys.path if Path(p).resolve() not in (ROOT, ROOT.parent))]
        asyncio.run(run(root, package, previous))
