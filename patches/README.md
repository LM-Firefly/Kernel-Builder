Place shared mihomo patch files in `patches/common` and reference that directory with the
top-level `patches` field in `kernel-builder.json`. The builder applies this patch set to every
mihomo channel that does not declare its own directory; a channel-specific set (`patches/meta`,
`patches/smart`, `patches/ebpf`) fully replaces it.

Rust runtimes use their own per-runtime directories — `patches/concord`, `patches/clash-rs`, and
`patches/meow-rs` — which the workflow copies to `.github/patches/<runtime>` in the template. The
top-level `patches/common` set is never applied to non-mihomo channels.

Patch files are applied after the template repository's own patches. Keep patches small and make
them apply cleanly to every selected upstream ref.

`patches/go` holds Go toolchain patches mirrored byte-identical from FlyCat's
`.github/patches/go`. The workflow copies the directory to `.github/patches/go` in the template
so every mihomo channel builds with it, independent of whether the pinned template ref already
carries the files; the template's `go_core.py` applies them to GOROOT via `go build -overlay`.
Keep both sides in sync when editing.
