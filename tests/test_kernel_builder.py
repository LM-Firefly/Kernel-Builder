from __future__ import annotations

import argparse
import hashlib
import json
import lzma
import os
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from scripts.kernel_builder import compress_core, fetch_source, release_version
from scripts.builder.config import validate_config
from scripts.builder.release import index_cores
from scripts.builder.source import apply_patches


class KernelBuilderTests(unittest.TestCase):
    def test_official_version_uses_channel_and_source_commit(self) -> None:
        commit = "988295c7" + "0" * 32

        self.assertEqual(release_version("ebpf", commit), "ebpf-988295c7")

    def test_custom_version_override_is_preserved(self) -> None:
        commit = "01234567" + "0" * 32

        self.assertEqual(release_version("custom", commit, "v1.2.3"), "v1.2.3")

    def test_official_release_name_and_tag_are_fixed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "outputs"
            with patch.dict(os.environ, {"GITHUB_RUN_ID": "987654321"}, clear=False):
                validate_config(
                    argparse.Namespace(
                        env=".env",
                        config="kernel-builder.json",
                        github_output=str(output),
                    )
                )
            values = dict(
                line.rstrip("\n").split("=", 1)
                for line in output.read_text(encoding="utf-8").splitlines()
            )
            self.assertEqual(values["release_tag"], "kernel")
            self.assertEqual(values["release_name"], "kernel")

    def test_compression_is_streamed_and_reversible(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "core.so"
            target = root / "core.so.xz"
            content = b"kernel-data-" * 100_000
            source.write_bytes(content)

            digest, size = compress_core(source, target, 6)

            self.assertEqual(digest, hashlib.sha256(target.read_bytes()).hexdigest())
            self.assertEqual(size, target.stat().st_size)
            with lzma.open(target, "rb") as compressed:
                self.assertEqual(compressed.read(), content)

    def test_fetch_source_uses_locked_commit_after_branch_moves(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            upstream = root / "upstream"
            upstream.mkdir()
            self.run_git(upstream, "init", "--quiet")
            self.run_git(upstream, "config", "user.email", "test@example.com")
            self.run_git(upstream, "config", "user.name", "Kernel Builder Test")
            source_file = upstream / "source.txt"
            source_file.write_text("first\n", encoding="utf-8")
            self.run_git(upstream, "add", "source.txt")
            self.run_git(upstream, "commit", "--quiet", "-m", "first")
            locked_commit = self.run_git(upstream, "rev-parse", "HEAD")

            source_file.write_text("second\n", encoding="utf-8")
            self.run_git(upstream, "commit", "--quiet", "-am", "second")

            lock_file = root / "upstream.json"
            lock_file.write_text(
                json.dumps({"commit": locked_commit}) + "\n", encoding="utf-8"
            )
            template = root / "template"
            fetch_source(
                argparse.Namespace(
                    root=str(template),
                    repository=str(upstream),
                    ref="main",
                    token="",
                    expected=str(lock_file),
                )
            )

            fetched = self.run_git(
                template / "lib/mihomo/mihomo", "rev-parse", "HEAD"
            )
            self.assertEqual(fetched, locked_commit)

    @staticmethod
    def run_git(directory: Path, *args: str) -> str:
        result = subprocess.run(
            ["git", "-C", str(directory), *args],
            check=True,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        return result.stdout.strip()


class ApplyPatchesTests(unittest.TestCase):
    def test_channel_set_fully_replaces_base(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp, "source")
            target = Path(tmp, "target")
            source.mkdir()
            target.mkdir()
            source.joinpath("0002-statistic-manager-callbacks.patch").write_text(
                "new\n", encoding="utf-8"
            )
            target.joinpath("0001-tun-android-uid-rules.patch").write_text(
                "stale\n", encoding="utf-8"
            )
            target.joinpath("0002-statistic-manager-callbacks.patch").write_text(
                "stale\n", encoding="utf-8"
            )
            apply_patches(argparse.Namespace(source=str(source), target=str(target)))
            self.assertEqual(
                sorted(p.name for p in target.glob("*.patch")),
                ["0002-statistic-manager-callbacks.patch"],
            )
            self.assertEqual(
                target.joinpath("0002-statistic-manager-callbacks.patch").read_text(
                    encoding="utf-8"
                ),
                "new\n",
            )

    def test_variant_subdirectory_survives_replace(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp, "source")
            target = Path(tmp, "target", "smart")
            source.mkdir()
            target.mkdir(parents=True)
            source.joinpath("0001-a.patch").write_text("a\n", encoding="utf-8")
            target.joinpath("0002-b.patch").write_text("b\n", encoding="utf-8")
            apply_patches(
                argparse.Namespace(source=str(source), target=str(target.parent))
            )
            self.assertTrue(target.joinpath("0002-b.patch").exists())
            self.assertTrue(target.parent.joinpath("0001-a.patch").exists())


class ConcordChannelTests(unittest.TestCase):
    def test_concord_channel_is_kind_marked_and_unpatched(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "outputs"
            validate_config(
                argparse.Namespace(
                    env=".env",
                    config="kernel-builder.json",
                    github_output=str(output),
                )
            )
            values = dict(
                line.rstrip("\n").split("=", 1)
                for line in output.read_text(encoding="utf-8").splitlines()
            )
            matrix = json.loads(values["matrix"])
            concord = next(channel for channel in matrix if channel["id"] == "concord")
            self.assertEqual(concord["kernelKind"], "concord")
            self.assertEqual(concord["patches"], "")
            mihomo = next(channel for channel in matrix if channel["id"] == "alpha")
            self.assertEqual(mihomo["patches"], "patches/common")

    def test_index_carries_both_core_kinds(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "alpha" / "arm64-v8a").mkdir(parents=True)
            (root / "alpha" / "arm64-v8a" / "libmihomo.so").write_bytes(b"m")
            (root / "concord" / "arm64-v8a").mkdir(parents=True)
            (root / "concord" / "arm64-v8a" / "libconcord.so").write_bytes(b"c")

            indexed = index_cores(root, "arm64-v8a")

            self.assertEqual(indexed["alpha"].name, "libmihomo.so")
            self.assertEqual(indexed["concord"].name, "libconcord.so")


if __name__ == "__main__":
    unittest.main()
