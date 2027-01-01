"""Web 认证状态与配置写入。临时文件只在目标所在目录创建。"""

import json
import os
import tempfile
from pathlib import Path


def atomic_write(path: Path, text: str, *, expected: bytes | None = None):
    """先写完并刷盘，再替换。配置在读取后发生变化时拒绝覆盖。"""
    if path.is_symlink():
        raise ValueError("拒绝写入链接")
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, delete=False,
        prefix=".chatplus-", suffix=".tmp",
    ) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        if expected is not None and path.read_bytes() != expected:
            raise ValueError("配置已在别处修改，请刷新后重试")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def save_json(path: Path, data: dict, *, expected: bytes | None = None):
    text = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)
    atomic_write(path, text, expected=expected)
