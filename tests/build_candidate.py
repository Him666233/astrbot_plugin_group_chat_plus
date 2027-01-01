"""生成可重复校验的本地首测包。只收录运行文件、插件图标与用户文档，不执行安装或发布。"""

import re
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
_NUMBER = r"(?:0|[1-9][0-9]*)"
_VERSION = re.compile(rf"{_NUMBER}\.{_NUMBER}\.{_NUMBER}(?:-(?:Alpha|[Bb]eta|RC)-[1-9][0-9]*)?")


def release_identity(metadata):
    """只读取约定的两个顶层标量。原样保留预发行标签，禁止重复键和路径字符。"""

    def field(key):
        matches = re.findall(rf"^{key}[ \t]*:[ \t]*([^\r\n]*)", metadata, re.MULTILINE)
        if len(matches) != 1:
            raise ValueError(f"metadata.yaml 必须有唯一的 {key}")
        return matches[0].strip()

    name, value = field("name"), field("version")
    if not re.fullmatch(r"astrbot_plugin_[a-z0-9_]+", name):
        raise ValueError("安装名必须使用小写字母、数字和下划线")
    if len(value) < 2 or value[0] not in ("'", '"') or value[-1] != value[0]:
        raise ValueError("插件版本必须是带引号的 YAML 字符串")
    version = value[1:-1]
    if not _VERSION.fullmatch(version):
        raise ValueError("版本格式应为 X.Y.Z 或 X.Y.Z-beta-N 等约定的预发行格式")
    return name, version


def manifest(root):
    """名单从当前源码树读取，避免漏掉新模块或将开发环境、缓存与用户数据写入包。"""

    entries = [
        "__init__.py",
        "main.py",
        "metadata.yaml",
        "logo.png",
        "_conf_schema.json",
        "README.md",
        "CHANGELOG.md",
        "docs/INSTALL.md",
        "docs/BASIC_REPLY.md",
    ]
    for folder in ("common", "group_chat", "private_chat"):
        entries.extend(
            p.relative_to(root).as_posix()
            for p in (root / folder).rglob("*.py")
            if "__pycache__" not in p.parts
        )
    files = {}
    for name in sorted(entries):
        path = root / name
        if path.resolve() != path or not path.is_file():
            raise ValueError(f"文件不在源码目录或为链接 {name}")
        files[name] = path.read_bytes()
    return files


def pack(root):
    """固定文件顺序和时间。文件名仅接受元数据中明确的安装名与版本。"""

    files = manifest(root)
    meta = files["metadata.yaml"].decode("utf-8-sig")
    name, version = release_identity(meta)
    # 正文可以保留旧版本记录，首屏和更新日志的首个版本条目必须对应这次构建。
    for filename in ("README.md", "docs/INSTALL.md", "docs/BASIC_REPLY.md"):
        heading = files[filename].decode("utf-8-sig").splitlines()[:5]
        if not re.search(rf"(?<![\w.-]){re.escape(version)}(?![\w.-])", "\n".join(heading)):
            raise ValueError(f"{filename} 首屏版本与 metadata.yaml 不一致")
    first_release = re.search(r"^## +(\S+)", files["CHANGELOG.md"].decode("utf-8-sig"), re.MULTILINE)
    if not first_release or first_release[1] != version:
        raise ValueError("CHANGELOG.md 首个版本与 metadata.yaml 不一致")
    stream = BytesIO()
    with ZipFile(stream, "w") as archive:
        for key, data in sorted(files.items()):
            info = ZipInfo(f"{name}/{key}", date_time=(2026, 12, 28, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, data, compress_type=ZIP_DEFLATED, compresslevel=9)
    if stream.getbuffer().nbytes > 16 * 1024 * 1024:
        raise ValueError("ZIP 超过 AstrBot 插件市场 16 MB 限制")
    with ZipFile(stream) as check:
        if check.testzip() is not None or len(check.namelist()) != len(files):
            raise ValueError("ZIP 完整性检查失败")
        for key, data in files.items():
            if check.read(f"{name}/{key}") != data:
                raise ValueError(f"内容不一致 {key}")
    return f"{name}-{version}.zip", stream.getvalue()


def write_once(path, data):
    """同版不同内容不得覆盖已有候选。重新构建时须区分版本或另存目录。"""

    if path.exists() and path.is_file() and not path.is_symlink() and path.read_bytes() == data:
        return
    with path.open("xb") as handle:
        handle.write(data)


def build(target):
    name, data = pack(ROOT)
    target.mkdir(parents=True, exist_ok=True)
    if target.resolve() != target:
        raise ValueError("候选目录必须是本地真实目录")
    checksum = sha256(data).hexdigest()
    write_once(target / name, data)
    write_once(target / (name + ".sha256"), f"{checksum}  {name}\n".encode("ascii"))
    print(name, len(data), "bytes", checksum)


if __name__ == "__main__":
    build(ROOT.parent / "dist")
