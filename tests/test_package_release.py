"""版本、发行说明与实际安装包的一致性检查。所有构建均在内存或临时目录中完成。"""

import json
import posixpath
import re
import tempfile
import unittest
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from . import build_candidate as build


class ReleaseTests(unittest.TestCase):
    def test_versions_are_quoted_preserved_and_not_normalized_in_filenames(self):
        name = "astrbot_plugin_example"
        for version in ("2.0.0-beta-1", "2.0.0-Beta-1", "2.0.0-beta-12", "2.0.0-RC-1", "2.0.0", "2.1.0"):
            text = f'name: {name}\nversion: "{version}"\n'
            self.assertEqual(build.release_identity(text), (name, version))

    def test_invalid_duplicate_and_path_like_metadata_rejected(self):
        for version in (
            '2.0.0', '"2.0"', '"02.0.0"', '"v2.0.0"', '"2.0.0-Beta-0"', '"2.0.0-Beta-01"',
            '"2.0.0-beta-0"', '"2.0.0-beta-01"', '"2.0.0-beat-1"', '"2.0.0-beta-1.zip"',
            '"2.0.0-Beta-1.zip"', '"2.0.0/other"', '"2.0.0"\nversion: "2.0.1"',
        ):
            with self.subTest(version=version), self.assertRaises(ValueError):
                build.release_identity(f"name: astrbot_plugin_qa\nversion: {version}\n")
        with self.assertRaises(ValueError):
            build.release_identity('name: astrbot_plugin_qa/../bad\nversion: "2.0.0"')

    def test_build_rejects_outdated_docs_even_if_release_occurs_in_history(self):
        files = build.manifest(build.ROOT)
        for filename in ("README.md", "docs/INSTALL.md", "docs/BASIC_REPLY.md", "CHANGELOG.md"):
            changed = dict(files)
            changed[filename] = b"## 1.0.0\n\n\n\n\n" + files[filename]
            with (
                self.subTest(file=filename),
                patch.object(build, "manifest", return_value=changed),
                self.assertRaises(ValueError),
            ):
                build.pack(build.ROOT)

    def test_current_release_has_one_changelog_entry_with_exact_spelling(self):
        """同一版的图标和使用说明合并登记，大小写变动也不能多算一版。"""

        _, version = build.release_identity((build.ROOT / "metadata.yaml").read_text("utf-8-sig"))
        changes = (build.ROOT / "CHANGELOG.md").read_text("utf-8")
        entries = re.findall(r"^## +(\S+)", changes, re.MULTILINE)
        self.assertEqual([item for item in entries if item.casefold() == version.casefold()], [version])
        self.assertEqual(entries[0], version)

    def test_archive_uses_real_user_docs_and_all_local_links_resolve(self):
        name, version = build.release_identity((build.ROOT / "metadata.yaml").read_text("utf-8-sig"))
        filename, data = build.pack(build.ROOT)
        self.assertEqual(filename, f"{name}-{version}.zip")
        self.assertEqual(build.pack(build.ROOT), (filename, data))
        with ZipFile(BytesIO(data)) as archive:
            files = set(archive.namelist())
            self.assertEqual(len(files), len(archive.infolist()))
            logo = f"{name}/logo.png"
            self.assertIn(logo, files)
            self.assertEqual(archive.read(logo), (build.ROOT / "logo.png").read_bytes())
            for path in files:
                self.assertTrue(path.startswith(name + "/"))
                self.assertNotRegex(path, r"(^|/)(tests|data|__pycache__|\.git)(/|$)")
                self.assertTrue(path == logo or path.endswith((".py", ".md", ".json", ".yaml")))
                if not path.endswith(".md"):
                    continue
                raw = archive.read(path)
                self.assertEqual(raw, (build.ROOT / path.split("/", 1)[1]).read_bytes())
                for link in re.findall(r"\[[^\[\]\n]+\]\(([^)\n]+)\)", raw.decode("utf-8")):
                    target = link.split("#")[0]
                    if target and "://" not in target:
                        self.assertIn(posixpath.normpath(posixpath.join(posixpath.dirname(path), target)), files)
            self.assertIn(f"{name}/CHANGELOG.md", files)
            self.assertIn(f"{name}/README.md", files)
            self.assertNotIn(f"{name}/TECHNICAL_REFERENCE.md", files)

    def test_root_logo_is_the_recommended_square_png(self):
        png = (build.ROOT / "logo.png").read_bytes()
        self.assertEqual(png[:16], b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
        self.assertEqual(int.from_bytes(png[16:20], "big"), 256)
        self.assertEqual(int.from_bytes(png[20:24], "big"), 256)

    def test_user_examples_enable_only_the_named_group(self):
        from ..common.utils.config_reader import load_plugin_config

        for path in ("README.md", "docs/INSTALL.md", "docs/BASIC_REPLY.md"):
            text = (build.ROOT / path).read_text("utf-8")
            examples = re.findall(r"```json\s*\n(.*?)```", text, flags=re.S)
            self.assertTrue(examples, path)
            for example in examples:
                config = load_plugin_config(json.loads(example)).group_chat
                self.assertEqual(config.enabled_groups, ("123456",))
                self.assertEqual(config.takeover.groups, config.enabled_groups)
                self.assertTrue(config.takeover.enabled and config.reply.enabled)
                self.assertFalse(config.tools.enable_platform_tools or config.tools.enable_plugin_tools)

    def test_writing_same_version_never_replaces_different_bytes(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "candidate.zip"
            build.write_once(path, b"one")
            build.write_once(path, b"one")
            with self.assertRaises(FileExistsError):
                build.write_once(path, b"two")
            self.assertEqual(sha256(path.read_bytes()).digest(), sha256(b"one").digest())
