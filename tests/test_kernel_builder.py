from __future__ import annotations

import argparse
import hashlib
import json
import lzma
import os
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from scripts.kernel_builder import (
    compress_core, fetch_source, package_release, release_version,
)
from scripts.builder.common import (
    CORE_NAME, DEFAULT_CONFIG, OFFICIAL_CHANNELS, RUNTIMES, channel_runtime,
)
from scripts.builder.config import validate_config
from scripts.builder.release import index_cores
from scripts.builder.source import (
    apply_patches, copy_artifact, required_symbols, valid_core, verify_core,
)


def build_elf64(symbols: list[tuple[str, int]]) -> bytes:
    """Minimal ELF64 ET_DYN (aarch64) carrying a .symtab with the given symbols."""
    shstr = b"\0.shstrtab\0.strtab\0.symtab\0"
    # name offsets in shstr: .shstrtab=1, .strtab=11, .symtab=19
    strtab = bytearray(b"\0")
    symtab = bytearray(24)  # null symbol
    for name, shndx in symbols:
        name_offset = len(strtab)
        strtab += name.encode("ascii") + b"\0"
        symtab += struct.pack("<IBBHQQ", name_offset, 0x12, 0, shndx, 0, 0)
    off_shstr = 64
    off_strtab = off_shstr + len(shstr)
    off_symtab = off_strtab + len(strtab)
    data_end = off_symtab + len(symtab)
    pad = (-data_end) % 8
    off_shdr = data_end + pad

    ehdr = bytearray(64)
    ehdr[0:4] = b"\x7fELF"
    ehdr[4] = 2  # ELFCLASS64
    ehdr[5] = 1  # ELFDATA2LSB
    ehdr[6] = 1  # EV_CURRENT
    struct.pack_into(
        "<HHIQQQIHHHHHH",
        ehdr,
        16,
        3,  # e_type: ET_DYN
        183,  # e_machine: EM_AARCH64
        1,  # e_version
        0,  # e_entry
        0,  # e_phoff
        off_shdr,
        0,  # e_flags
        64,  # e_ehsize
        56,  # e_phentsize
        0,  # e_phnum
        64,  # e_shentsize
        4,  # e_shnum
        1,  # e_shstrndx
    )

    def shdr(name_off, sh_type, offset, size, link=0, info=0, addralign=1, entsize=0):
        return struct.pack(
            "<IIQQQQIIQQ",
            name_off, sh_type, 0, 0, offset, size, link, info, addralign, entsize,
        )

    shdrs = b"".join(
        [
            shdr(0, 0, 0, 0, addralign=0),
            shdr(1, 3, off_shstr, len(shstr)),
            shdr(11, 3, off_strtab, len(strtab)),
            shdr(19, 2, off_symtab, len(symtab), link=2, info=1, addralign=8, entsize=24),
        ]
    )
    return bytes(ehdr) + shstr + bytes(strtab) + bytes(symtab) + b"\0" * pad + shdrs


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

    def test_apply_patches_rejects_empty_source(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(RuntimeError):
                apply_patches(
                    argparse.Namespace(source="", target=str(Path(tmp, "target")))
                )


class RuntimeChannelTests(unittest.TestCase):
    @staticmethod
    def validated_matrix() -> list[dict]:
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
        return json.loads(values["matrix"])

    def test_channel_runtime_parsing_and_default(self) -> None:
        self.assertEqual(channel_runtime({}), "mihomo")
        self.assertEqual(channel_runtime({"runtime": "clash-rs"}), "clash-rs")
        # kernelKind was removed; legacy entries fall back to mihomo.
        self.assertEqual(channel_runtime({"kernelKind": "concord"}), "mihomo")

    def test_official_channel_set_covers_all_runtimes(self) -> None:
        self.assertEqual(
            OFFICIAL_CHANNELS,
            {"alpha", "meta", "smart", "ebpf", "concord", "clash-rs", "meow-rs"},
        )
        self.assertEqual(RUNTIMES, ("mihomo", "concord", "clash-rs", "meow-rs"))

    def test_matrix_carries_runtime_and_per_runtime_patches(self) -> None:
        matrix = self.validated_matrix()
        by_id = {channel["id"]: channel for channel in matrix}

        self.assertEqual(set(by_id), OFFICIAL_CHANNELS)
        self.assertEqual(by_id["alpha"]["runtime"], "mihomo")
        self.assertEqual(by_id["concord"]["runtime"], "concord")
        self.assertEqual(by_id["clash-rs"]["runtime"], "clash-rs")
        self.assertEqual(by_id["meow-rs"]["runtime"], "meow-rs")

        # The top-level shared set applies to mihomo channels only; Rust
        # runtimes take their own per-runtime patch directory, which the
        # workflow targets at .github/patches/<runtime>.
        self.assertEqual(by_id["alpha"]["patches"], "patches/common")
        self.assertEqual(by_id["smart"]["patches"], "patches/smart")
        self.assertEqual(by_id["concord"]["patches"], "patches/concord")
        self.assertEqual(by_id["clash-rs"]["patches"], "patches/clash-rs")
        self.assertEqual(by_id["meow-rs"]["patches"], "patches/meow-rs")
        for channel in matrix:
            self.assertNotIn("kernelKind", channel)

    def test_index_carries_unified_core_name(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "alpha" / "arm64-v8a").mkdir(parents=True)
            (root / "alpha" / "arm64-v8a" / CORE_NAME).write_bytes(b"m")
            (root / "concord" / "arm64-v8a").mkdir(parents=True)
            (root / "concord" / "arm64-v8a" / CORE_NAME).write_bytes(b"c")

            indexed = index_cores(root, "arm64-v8a")

            self.assertEqual(indexed["alpha"].name, "libmihomocore.so")
            self.assertEqual(indexed["concord"].name, "libmihomocore.so")

    def test_copy_artifact_takes_unified_core_name(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "jniLibs" / "arm64-v8a"
            target = Path(temporary) / "out"
            source.mkdir(parents=True)
            (source / CORE_NAME).write_bytes(b"core")
            (source / "core-version.properties").write_text(
                "core.commit=abcdef01\n", encoding="utf-8"
            )
            (source / "source.json").write_text("{}", encoding="utf-8")

            copy_artifact(argparse.Namespace(source=str(source), target=str(target), core=""))

            self.assertEqual((target / CORE_NAME).read_bytes(), b"core")
            self.assertTrue((target / "core-version.properties").is_file())
            self.assertTrue((target / "source.json").is_file())


class VerifyCoreTests(unittest.TestCase):
    def test_required_symbols_follow_shell_abi(self) -> None:
        self.assertEqual(
            required_symbols(3), (b"kernel_run", b"kernel_descriptor")
        )
        self.assertEqual(
            required_symbols(4), (b"kernel_run", b"kernel_descriptor")
        )
        self.assertEqual(required_symbols(1), (b"MihomoMain", b"coreInit"))

    def test_valid_core_requires_both_v3_symbols(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            both = root / "both.so"
            both.write_bytes(
                build_elf64([("kernel_run", 1), ("kernel_descriptor", 1)])
            )
            only_run = root / "only-run.so"
            only_run.write_bytes(build_elf64([("kernel_run", 1)]))

            self.assertTrue(valid_core(both, "arm64-v8a", shell_abi=3))
            self.assertFalse(valid_core(only_run, "arm64-v8a", shell_abi=3))
            # Wrong ABI machine is rejected regardless of symbols.
            self.assertFalse(valid_core(both, "x86_64", shell_abi=3))

    def test_valid_core_keeps_legacy_symbols_below_shell_abi_3(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            core = Path(temporary) / "legacy.so"
            core.write_bytes(build_elf64([("MihomoMain", 1)]))

            self.assertTrue(valid_core(core, "arm64-v8a", shell_abi=1))
            self.assertFalse(valid_core(core, "arm64-v8a", shell_abi=3))

    def test_verify_core_checks_source_runtime(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            core_dir = root / "concord" / "arm64-v8a"
            core_dir.mkdir(parents=True)
            (core_dir / CORE_NAME).write_bytes(
                build_elf64([("kernel_run", 1), ("kernel_descriptor", 1)])
            )
            (core_dir / "source.json").write_text(
                json.dumps(
                    {
                        "repository": "https://github.com/concord-net/concord.git",
                        "ref": "main",
                        "commit": "a" * 40,
                        "templateCommit": "b" * 40,
                        "runtime": "concord",
                    }
                ),
                encoding="utf-8",
            )

            verify_core(
                argparse.Namespace(
                    root=str(root),
                    abi="arm64-v8a",
                    runtime="concord",
                    core="",
                    config=str(DEFAULT_CONFIG),
                )
            )
            with self.assertRaises(RuntimeError):
                verify_core(
                    argparse.Namespace(
                        root=str(root),
                        abi="arm64-v8a",
                        runtime="mihomo",
                        core="",
                        config=str(DEFAULT_CONFIG),
                    )
                )


class Schema4IndexTests(unittest.TestCase):
    def test_package_release_emits_schema4_runtime_index(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "verified"
            output = Path(temporary) / "release"
            abi = "arm64-v8a"
            core_dir = root / "alpha" / abi
            core_dir.mkdir(parents=True)
            (core_dir / CORE_NAME).write_bytes(b"core-bytes")
            commit = "a" * 40
            (core_dir / "core-version.properties").write_text(
                f"core.commit={commit[:8]}\n"
                f"core.displayVersion=alpha-{commit[:8]}\n",
                encoding="utf-8",
            )
            (core_dir / "source.json").write_text(
                json.dumps(
                    {
                        "repository": "https://github.com/MetaCubeX/mihomo.git",
                        "ref": "Alpha",
                        "commit": commit,
                        "templateCommit": "b" * 40,
                        "runtime": "mihomo",
                    }
                ),
                encoding="utf-8",
            )
            channels = json.dumps(
                [
                    {
                        "id": "alpha",
                        "name": "Mihomo Alpha",
                        "runtime": "mihomo",
                        "capabilities": [],
                    }
                ]
            )
            package_release(
                argparse.Namespace(
                    root=str(root),
                    output=str(output),
                    release_tag="kernel",
                    generated_at="2026-01-01T00:00:00Z",
                    release_repository="LM-Firefly/Kernel-Builder",
                    release_mode="official",
                    channels_json=channels,
                    version_override="",
                    builder_repository="LM-Firefly/Kernel-Builder",
                    builder_workflow="build-kernels.yml",
                    builder_run_id="1",
                    builder_sha="c" * 40,
                    template_repository="LM-Firefly/FlyCat",
                    template_ref="Moes",
                    go_version="1.26",
                    ndk_version="30.0.16248370",
                    abi=abi,
                    compression_level="1",
                    github_output="",
                )
            )
            manifest = json.loads(
                (output / "kernel-index.json").read_text(encoding="utf-8")
            )
            self.assertEqual(manifest["schemaVersion"], 4)
            self.assertEqual(len(manifest["kernels"]), 1)
            kernel = manifest["kernels"][0]
            self.assertEqual(kernel["runtime"], "mihomo")
            self.assertEqual(kernel["shellAbi"], 3)
            self.assertNotIn("kernelKind", kernel)
            self.assertEqual(kernel["asset"], "kernel-alpha.so.xz")
            self.assertEqual(kernel["version"], f"alpha-{commit[:8]}")


if __name__ == "__main__":
    unittest.main()
