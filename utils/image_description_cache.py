"""
图片描述缓存模块
按图片原始字节的摘要共享描述，避免平台每次生成新临时路径导致重复转写。

核心设计原则：
1. 查找时逐行读取文件，不一次性加载到内存
2. 写入时使用追加模式，直接往文件末尾写
3. 超过限制时移除最旧的条目
4. 所有会话共享同一份缓存（不需要会话隔离）

文件格式：JSONL（每行一个JSON对象）
{"u":"sha256:内容摘要","d":"文字描述","t":时间戳}，兼容旧版的路径键。

作者: Him666233
版本: V1.2.4
"""

import asyncio
import hashlib
import json
import os
import time
import tempfile
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Optional
from weakref import WeakValueDictionary

from astrbot.api import logger

# 详细日志开关
DEBUG_MODE: bool = False


class ImageDescriptionCache:
    """
    图片描述缓存器

    主要功能：
    1. 根据图片标识查找已缓存的文字描述（逐行扫描，不全量加载）
    2. 将新的图片标识和描述追加到缓存文件
    3. 超过最大条目限制时自动清理最旧的记录
    4. 提供清空缓存的方法
    """

    def __init__(self, data_dir: str, max_entries: int = 500, enabled: bool = False):
        """
        初始化图片描述缓存

        Args:
            data_dir: 数据存储目录
            max_entries: 最大缓存条目数（正数）
            enabled: 是否启用缓存
        """
        self._enabled = enabled
        self._max_entries = max(10, min(max_entries, 10000))  # 硬限制10-10000
        self._cache_dir = Path(data_dir) / "image_cache"
        self._cache_file = self._cache_dir / "descriptions.jsonl"
        self._entry_count: int = 0  # 当前缓存条目计数（内存中维护）
        self._initialized = False
        # 同图并发时只让一个调用生成描述。无任务持有的锁自动释放。
        self._image_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
        self._generation = 0

        if self._enabled:
            self._init_storage()

    @staticmethod
    def _is_relative_to(base: Path, target: Path) -> bool:
        try:
            target.relative_to(base)
            return True
        except ValueError:
            return False

    @classmethod
    def _is_path_within_root(cls, root: Path, target: Path) -> bool:
        try:
            real_root = Path(root).resolve()
            real_target = Path(target).resolve()
        except Exception:
            return False
        return cls._is_relative_to(real_root, real_target)

    def _init_storage(self):
        """初始化存储目录和计数"""
        try:
            self._cache_dir.mkdir(parents=True, exist_ok=True)
            # 通过统计文件行数初始化计数器（不加载内容）
            self._entry_count = self._count_lines()
            self._initialized = True
            logger.info(
                f"[图片缓存] 已初始化，当前缓存 {self._entry_count} 条，"
                f"上限 {self._max_entries} 条，"
                f"文件: {self._cache_file}"
            )
        except Exception as e:
            logger.error(f"[图片缓存] 初始化失败: {e}")
            self._initialized = False

    def _count_lines(self) -> int:
        """
        统计缓存文件的行数（不加载内容到内存）

        Returns:
            文件行数
        """
        if not self._cache_file.exists():
            return 0
        count = 0
        try:
            with open(self._cache_file, "r", encoding="utf-8") as f:
                for _ in f:
                    count += 1
        except Exception:
            count = 0
        return count

    @property
    def enabled(self) -> bool:
        return self._enabled and self._initialized

    @property
    def entry_count(self) -> int:
        return self._entry_count

    @staticmethod
    def _content_key(image_path: str) -> str | None:
        """只读取平台已解析的文件，不额外下载、解码或修改原图。"""
        try:
            path = Path(image_path)
            if not path.is_file():
                return None
            digest = hashlib.sha256()
            with path.open("rb") as image:
                before = os.fstat(image.fileno())
                if not before.st_size:
                    return None
                for block in iter(lambda: image.read(256 * 1024), b""):
                    digest.update(block)
                after = os.fstat(image.fileno())
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                return None
            return "sha256:" + digest.hexdigest()
        except (OSError, ValueError, TypeError, OverflowError):
            # 暂时不可读时按未命中处理，原有识图流程仍可继续。
            return None

    async def get_or_describe(
        self,
        image_path: str,
        describe: Callable[[], Awaitable[str | None]] | None = None,
    ) -> str | None:
        """未提供回调时只查缓存。被动收集不等待其他消息的识图请求。"""
        generation = self._generation
        key = await asyncio.to_thread(self._content_key, image_path) if self.enabled else None
        if not key:
            return await describe() if describe else None
        if describe is None:
            return self.lookup(key, legacy_path=image_path)

        async with self._image_locks.setdefault(key, asyncio.Lock()):
            cached = self.lookup(key, legacy_path=image_path)
            if cached:
                return cached
            try:
                description = await describe()
            except Exception:
                # 识图失败时也可复用等待期间平台写入的结果，不能吞掉任务取消。
                existing = self.lookup(key) if generation == self._generation else None
                if existing:
                    return existing
                raise
            if generation != self._generation:
                return description
            existing = self.lookup(key)
            if not isinstance(description, str) or not description.strip():
                return existing
            if not existing:
                self.save(key, description)
            return description

    async def remember_platform_description(self, image_path: str, description: str) -> bool:
        """平台已有描述时直接写入，无需等待正在进行的模型调用。"""
        if not self.enabled or not description.strip():
            return False
        generation = self._generation
        key = await asyncio.to_thread(self._content_key, image_path)
        if not key or generation != self._generation or self.lookup(key):
            return False
        return self.save(key, description)

    def lookup(self, url: str, *, legacy_path: str | None = None) -> Optional[str]:
        """先匹配内容摘要。旧记录只在路径相同且文件没有更新时使用。"""
        if not self.enabled or not url:
            return None

        if not self._cache_file.exists():
            return None

        legacy_description = None
        try:
            with open(self._cache_file, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        entry = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(entry, dict):
                        continue
                    desc = entry.get("d")
                    if not isinstance(desc, str) or not desc.strip():
                        continue
                    if entry.get("u") == url:
                        return desc
                    if legacy_path and entry.get("u") == legacy_path:
                        try:
                            # 旧记录只精确到秒。同一秒内文件可能被覆盖，无法确认就重新识图。
                            if Path(legacy_path).stat().st_mtime < int(entry["t"]):
                                legacy_description = desc
                        except (OSError, KeyError, TypeError, ValueError, OverflowError):
                            continue
        except Exception as e:
            logger.warning(f"[图片缓存] 查找时发生错误: {e}")
        if legacy_description:
            # 旧条目保留至正常淘汰。以后同图即使移到别处也能按摘要复用。
            self.save(url, legacy_description)
        return legacy_description

    def save(self, url: str, description: str) -> bool:
        """沿用 JSONL 的 u/d/t 字段，新记录的 u 为内容摘要。"""
        if not self.enabled or not url or not description:
            return False

        try:
            entry = {
                "u": url,
                "d": description,
                "t": int(time.time()),
            }
            # 追加模式写入
            with open(self._cache_file, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            self._entry_count += 1

            if DEBUG_MODE:
                logger.info(
                    f"[图片缓存] 已保存: {url[:80]}... ({self._entry_count}/{self._max_entries})"
                )

            # 超过限制时清理
            if self._entry_count > self._max_entries:
                self._cleanup_oldest()
            return True

        except Exception as e:
            logger.warning(f"[图片缓存] 保存时发生错误: {e}")
            return False

    def _cleanup_oldest(self):
        """
        清理最旧的条目，保留最新的 max_entries * 0.8 条

        采用逐行读写方式：读取原文件 -> 跳过最旧的N行 -> 写入临时文件 -> 替换原文件
        """
        try:
            if not self._cache_file.exists():
                return

            # 计算需要保留的条目数（保留80%，给新条目留空间）
            keep_count = int(self._max_entries * 0.8)
            skip_count = self._entry_count - keep_count

            if skip_count <= 0:
                return

            logger.info(
                f"[图片缓存] 缓存条目 ({self._entry_count}) 超过上限 ({self._max_entries})，"
                f"清理最旧的 {skip_count} 条，保留 {keep_count} 条"
            )

            # 使用临时文件避免数据丢失
            temp_fd, temp_path = tempfile.mkstemp(
                dir=str(self._cache_dir), suffix=".tmp"
            )

            try:
                skipped = 0
                written = 0
                with open(self._cache_file, "r", encoding="utf-8") as src:
                    with os.fdopen(temp_fd, "w", encoding="utf-8") as dst:
                        for line in src:
                            if skipped < skip_count:
                                skipped += 1
                                continue
                            dst.write(line)
                            written += 1

                # 原子替换原文件（os.replace 跨平台，Windows/Linux/macOS 均可用）
                os.replace(temp_path, str(self._cache_file))

                self._entry_count = written
                logger.info(f"[图片缓存] 清理完成，当前缓存 {self._entry_count} 条")

            except Exception as e:
                # 清理临时文件
                try:
                    os.unlink(temp_path)
                except Exception:
                    pass
                raise e

        except Exception as e:
            logger.error(f"[图片缓存] 清理旧条目时发生错误: {e}")

    def clear(self) -> bool:
        """
        清空所有缓存

        Returns:
            True=成功，False=失败
        """
        try:
            data_root = self._cache_dir.parent.resolve()
            success = True
            if self._cache_file.exists():
                if (
                    self._is_path_within_root(data_root, self._cache_file)
                    and self._cache_file.is_file()
                    and not self._cache_file.is_symlink()
                ):
                    self._cache_file.unlink()
                else:
                    logger.warning(
                        "[图片缓存] 拒绝清理不安全的缓存路径: %s",
                        self._cache_file,
                    )
                    success = False
            # 兼容清理旧版残留路径 image_description_cache.json
            legacy_path = self._cache_dir.parent / "image_description_cache.json"
            if legacy_path.exists():
                if (
                    self._is_path_within_root(data_root, legacy_path)
                    and legacy_path.is_file()
                    and not legacy_path.is_symlink()
                ):
                    legacy_path.unlink()
                    logger.info(
                        "[图片缓存] 已清理旧版缓存文件 image_description_cache.json"
                    )
                else:
                    logger.warning(
                        "[图片缓存] 拒绝清理不安全的旧版缓存路径: %s",
                        legacy_path,
                    )
                    success = False
            self._entry_count = 0
            self._generation += 1
            if success:
                logger.info("[图片缓存] 缓存已清空")
            return success
        except Exception as e:
            logger.error(f"[图片缓存] 清空缓存失败: {e}")
            return False

    def get_stats(self) -> dict:
        """
        获取缓存统计信息

        Returns:
            包含统计信息的字典
        """
        file_size = 0
        try:
            if self._cache_file.exists():
                file_size = self._cache_file.stat().st_size
        except Exception:
            pass

        return {
            "enabled": self._enabled,
            "initialized": self._initialized,
            "entry_count": self._entry_count,
            "max_entries": self._max_entries,
            "file_size_bytes": file_size,
            "file_path": str(self._cache_file),
        }
