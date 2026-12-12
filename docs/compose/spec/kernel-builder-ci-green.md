---
feature: kernel-builder-ci-green
status: delivered
updated: 2026-12-31
source: fix/concord-android-pub-modules
---

# Kernel-Builder CI 全绿（build-kernels）

## Report

**What was built** — `LM-Firefly/Kernel-Builder` 的 "Build Kernel Releases" 从连续 12+ 次
红跑到全绿。5 个 GPG 签名提交（`6be7d54`…`849c95d`）：unified 多运行时构建栈（7 通道
26 构建，产物统一 `libmihomocore.so` / Shell ABI v3）、KB 自管运行时补丁集
`patches/{concord,clash-rs,meow-rs}`、meow-rs 补丁重生成、smart 0002 对齐 vernesong、
`rustflags: ""` 关闭 `-D warnings` 提级、`RUSTC_BOOTSTRAP=1`（clash-rs stable 编译
`#![feature]`）、boring-sys 修复改从适配器目录 fetch（对齐构建解析版本）。
前置条件（模板先行，用户决策）：FlyCat `origin/Moes` 收到 unified 栈
（`6e4e315d`/`aeabcc09`）与 smart 0002 模板同步（`fb63e4e0`）。

**Verification** —

- `python -m unittest discover -s tests -q` → 18 tests OK
- `python scripts/kernel_builder.py validate-config …` → 26 builds 校验通过
- 补丁门禁：meow 0001+0002 顺序 apply、concord/clash-rs check、smart 0002
  check/apply/reverse 对各上游 tarball 全过
- **CI run [51960262036](https://github.com/LM-Firefly/Kernel-Builder/actions/runs/51960262036)：
  conclusion=success，0 failed / 0 skipped**（validate、7×detect、7×build、verify、
  package、publish 全绿；`notify-telegram` 在 base 即为注释状态，属既有现状）
- 评审：APPROVE（0 critical；7 minor 均为外观/既有项，见 spec 评审记录）
- 5 轮迭代过程见 S2.6；跨仓库教训见 Journey log

**2026-12-29 补丁刷新（concord 上游漂移，S2.1 预案执行）** — upstream `15280b63`
（share one accept loop）重构 `controller::run` 后 0001 套不上，run 52603697631 全 ABI 红。
按 S2.1「保持改动语义重新生成」：抽出泛化 `serve_connections`、新增 `#[cfg(unix)]
serve_unix`，`embed::listen_unix` 契约不变（FlyCat 适配器 L591 调用点不动）；KB/FlyCat
双副本字节一致。验证：`git apply --check` 对 concord@6c554b4e（CI 实取 commit）过、
反向 check 过、WSL `cargo check -p concord-controller -p concord-embed` 过、KB unittest
18 OK、独立评审 APPROVE（0 critical / 0 major / 1 minor）。待推送后 CI 复验（T9）。

**2026-12-31 meow-rs 补丁刷新（上游再漂移 + 0003 被吸收）** — run 52869662493 四 ABI
全红：0001/0002 在 CI 锁定 `28fb6ac5` 仍可套，但 `0003-global-declaration-order.patch`
对不上 `crates/meow-config/{src/lib.rs,tests/config_persistence_test.rs}`。上游
`6a2bfb0f`（#1310）已实现同一意图（auto-created GLOBAL 保持 YAML 声明顺序 +
`with_default_selected`），0003 整文件删除。当前 main tip `b7e9378` 上 0001/0002 也因
行号/结构漂移失败（main.rs、tun/route.rs 的 RouteOps 重构、Args 新增
`mihomo_dns_proxy_tags`/`mihomo_compat`），按 S2.2 对 tip 重生成 0001+0002；0001 补上
漏改的 `meow_app::module_refresh`。KB/FlyCat 双副本同步。


**2026-12-31 T11 delivered** - Upstream made concord bins/android core/platform private (adapter E0603); 0001 regenerated for be7821a (serve_unix/listen_unix preserved); 0002 restores pub mod. KB/FlyCat dual copies match. Verify: sequential apply/reverse all 0; cargo check controller+embed PASS; unittest 18; validate-config 26. Independent review APPROVE.
## [S1] Problem

`LM-Firefly/Kernel-Builder`（分支 `Moe`）的 "Build Kernel Releases" 最近两次 schedule 运行
（51848571222、51901658602）失败：**Build meow-rs arm64** 在应用模板补丁
`0001-embedded-run.patch` 时对不上 `meow-rs@main` 的 `crates/meow-app/src/main.rs:50`
（上游漂移），下游 Verify / Compress / Notify / Publish 全部跳过；其余 6 个通道全绿。

仓库已有一轮未提交 WIP（本会话早前工作）完成方向正确的重构：workflow 精简 175 行、
多运行时 builder 脚本（`source.py` 按 runtime 校验原生源契约、Shell ABI v3 符号校验）、
18 个本地单测全绿、`kernel-builder.json` 为 concord/clash-rs/meow-rs 声明 channel 级
`patches` 目录、新增 KB 自管补丁集 `patches/{concord,clash-rs,meow-rs}/`（workflow
`apply-patches` 先清空模板目标目录再复制，**整体替换**模板的运行时补丁）。

剩余缺口：KB 自己的 meow-rs 补丁（0001/0002）对当前 `main` 同样套不上；concord/clash-rs
的 KB 副本已核验可套（见 S2.1），不会让当前绿的通道回归。

## [S2] Design

### [S2.1 补丁接管核验（concord / clash-rs）

- KB `patches/concord/0001-unix-controller.patch` 对 `concord-net/concord@main`、
  `patches/clash-rs/0001-android-socket-protector.patch` 对 `oxi-proxy/clash-rs@master`
  已用 tarball + `git apply --check` 核验通过（2026-12-26）；若 CI 中仍失败则按原意
  重新生成（保持改动语义，只刷新上下文）。
  **2026-12-29 执行**：concord `15280b63` 重构 accept 循环使 0001 失效（run
  52603697631），已对 `6c554b4e` 重生成（外部契约不变，内部随上游改为泛化
  `serve_connections`）；刷新后需再过 apply + cargo check + 单测 + 评审（T6–T8 已过，
  T9 推送 CI 复验待办）。
- mihomo 系补丁（common/smart/ebpf）与模板 `.github/patches/mihomo/` 字节级一致，
  不改动。

### [S2.2 meow-rs 补丁重生成

- 对 `meow-rs/meow-rs@main` 当前 tip 重新生成
  `patches/meow-rs/{0001-embedded-run.patch,0002-android-vpn.patch}`，**保持原意**：
  0001 = 增加 `[lib] meow_embed`（embed.rs 入口）、`meow_app::` → `crate::` 重写、
  非桌面平台 cfg 门控 subcommands；0002 = Android TUN/VPN 支持。
- 方法：在 codeload main tarball 源码树上手工合入原补丁意图 → `git diff` 产出新补丁。
- 验收：两文件对 main tip `git apply --check` 均通过。

### [S2.3 本地验证（推送前门禁）

- `python -m unittest discover -s tests -q` → 18 tests OK。
- `python scripts/kernel_builder.py validate-config --env .env --config kernel-builder.json`
  → 26 builds 校验通过。
- meow-rs/concord/clash-rs 补丁 `git apply --check` 全通过（S2.1/S2.2）。

### [S2.4 CI 迭代至绿（签名提交）

- 用户已授权：**GPG 签名提交（pinentry 由用户输入 PIN）** + push 到 `origin/Moe`。
- push 触发 workflow（paths 覆盖 workflow/scripts/patches/kernel-builder.json/.env）；
  `concurrency: kernel-release-*` + `cancel-in-progress` 会取消旧运行，属预期。
- 每轮失败 → 修复 → 签名提交 → push → `gh run watch`/轮询；直到最新 run 全部 job
  success（validate-config、7×detect、7×build、verify-core、package-release、
  publish-release；`notify-telegram` 在 base 即为注释状态，不计验收）。
- **注意**：official 模式全绿会按设计发布 kernel Release 并发 Telegram 通知——这是该
  仓库每次 push/schedule 的既定行为，用户在批准本 spec 时知悉。

### [S2.5 边界与回退（修订：模板先行）

- **用户改选「模板先行」**：unified WIP 需要模板具备 `lib/native/adapters/*` 与
  `libmihomocore.so` 产出，这些在 FlyCat worktree 未提交——已将 FlyCat 全栈（两个签名
  提交 `6e4e315d`/`aeabcc09`）推到 `origin/Moes`，另推 smart 0002 同步（`fb63e4e0`）。
  此项原列 Out of Scope，经用户决策纳入执行。
- 不钉死 channel ref（保持分支跟随，与 mihomo 系补丁同样的漂移-刷新节奏）。
- 若某轮失败源于上游大幅重构导致补丁无法低成本刷新：记录 Journey，与用户对齐
  （钉 commit 或改上游策略）后再继续，不擅自改 ref 策略。

### [S2.6 迭代轮次记录（实现期修订）

1. **轮1**（`6be7d54`）：unified WIP 首推 → 26 失败（12 rust 缺模板 adapters / 10 mihomo
   缺 `libmihomocore.so` /4 smart 补丁漂移）→ 确认模板未就绪 + smart 既有漂移。
2. **模板先行**：FlyCat 三推解锁 adapters/`libmihomocore.so`/`--runtime`。
3. **轮2**（`7927fc3`）：smart 0002 对 vernesong 重生成（剔除上游已采纳的
   `BuildWebsocketHandshakeState(uCfg)` hunk）→ mihomo 系 + concord 全绿，剩
   clash-rs×4（E0554 `#![feature]` on stable）+ meow×3（boring-sys `_bindgen_ty_1`）。
4. **轮3**（`126a7e4`）：`setup-rust-toolchain` 默认 `RUSTFLAGS=-D warnings` 把第三方
   弃用告警打成硬错误 → `rustflags: ""`（action 官方禁用方式）。
5. **轮4**（`8b9c930`）：clash-rs 注入 `RUSTC_BOOTSTRAP=1`（上游 CI 同款）；boring-sys
   修复步骤从仅 concord 扩到 meow-rs → clash 全绿，meow 剩 3 ABI（fetch 打在
   meow 锁定的 5.2.0，构建却解析 5.7.2）。
6. **轮5**（`849c95d`）：fetch 改到适配器目录（无 lock，与构建解析一致）→
   **run 51960262036 全绿（success，0 failed / 0 skipped）**。

## [S3] Out of Scope

- ~~FlyCat 模板仓库改动~~（经用户决策已纳入，见 S2.5 修订）；Release 发布语义/命名；
  schedule 周期；Telegram 通知内容；上游仓库（meow-rs/concord/clash-rs）本身。

## Tasks

- [x] T1: meow-rs 补丁重生成 — acceptance: 0001+0002 对 main tip `git apply --check` 通过 (covers: S2.2)
- [x] T2: concord/clash-rs 补丁核验 — acceptance: 对 concord@main / clash-rs@master `git apply --check` 通过（已预核验，CI 复现失败则重生成）(covers: S2.1)
- [x] T3: 本地全量验证 — acceptance: unittest 18 OK + validate-config 26 builds + 三运行时补丁 check 全过 (covers: S2.3) (depends: T1, T2)
- [x] T4: 签名提交并推送 — acceptance: GPG 签名提交（用户输 pinentry PIN）push 到 origin/Moe，CI run 启动 (covers: S2.4) (depends: T3)
- [x] T5: CI 全绿 — acceptance: 最新 run 全部 job success（validate/detect/build/verify/package/publish；notify 在 base 即为注释状态），失败则迭代至绿 (covers: S2.4) (depends: T4)
- [x] T6: 重生成 concord 0001 补丁（2026-12-29 漂移） — acceptance: 对 concord@6c554b4e `git apply --check` 通过，`serve_unix`/`listen_unix` 外部契约不变，KB/FlyCat 双副本 SHA256 一致 (covers: S2.1)
- [x] T7: 编译与本地门禁 — acceptance: WSL `cargo check -p concord-controller -p concord-embed` 通过；KB unittest 18 OK (covers: S2.3) (depends: T6)
- [x] T8: 独立评审 — acceptance: APPROVE，0 critical / 0 major (depends: T7)
- [ ] T9: 推送并 CI 复绿 — acceptance: push 到 origin/Moe 后最新 run 全部 job success（失败则继续迭代） (covers: S2.4) (depends: T8)
- [x] T10: meow-rs 补丁对 tip 重生成 — acceptance: 删除 0003；0001+0002 对 `b7e9378` 顺序 `git apply --check` 通过；0001 保持 embed 契约（`embed_run` 4 参）并覆盖全部 `meow_app::`→`crate::`；0002 保持 Android TUN 继承 fd 意图（RouteGuard 按新 RouteOps 结构适配）；KB/FlyCat 补丁副本 SHA256 一致 (covers: S2.2)
- [x] T11: concord patch regen + android visibility - acceptance: 0001+0002 sequential git apply --check on be7821a; 0001 keeps serve_unix/listen_unix contract; 0002 restores pub mod core/platform so concord-adapter compiles; KB/FlyCat SHA256 match (covers: S2.1)

## Journey log

- **gh 默认仓库陷阱**：本机 `gh repo view` 解析到 `YumeYucca/Kernel-Builder`（上游），
  `gh run list`/`run view` 不带 `--repo` 时看的是上游的 run；LM-Firefly 自己的 run 必须
  显式 `--repo LM-Firefly/Kernel-Builder`。最初「最新失败=meow 补丁」的诊断对象是上游仓库。
- **多行 `-m` 提交命令被静默丢弃**：bash 工具对含多行中文引号参数的整条命令会无输出
  不执行（连前置 echo 都不打）；改用 `git commit -F <文件>` 稳定。GPG 本身秒过
  （agent 缓存），`--no-verify` 与 hook 无关（仓库无 hooks）。
- **模板先行**：KB unified 构建的前置条件是 FlyCat 模板侧（adapters/`libmihomocore.so`/
  `--runtime`）先落地；跨仓库依赖要先解锁模板再调 CI。
- **smart variant 在 CI 不生效**：`go_core` 的 variant 目录靠 `external.mihomo.suffix`
  含 "smart" 触发，而 CI 里 suffix 恒空 → 实际生效的是 KB `patches/smart/*` 顶层副本
  （apply-patches 清顶后复制）；修复只需改 KB 一份（模板 smart/ 副本按约定同步）。
- **boring-sys 版本错位**：适配器无 Cargo.lock，构建现解析 latest（5.7.2），而内核源码
  workspace 的 lock 钉旧版（5.2.0）——`cargo fetch` 必须在**适配器目录**执行才与构建一致。
- **concord `15280b63` accept-loop 重构打穿 0001**（2026-12-29）：上游把 `run` 的
  accept 体抽进 `platform::accept_loop` 后旧补丁行号失效。重生成时让 diff 把 `run`
  原 body 对齐成 `serve_connections` 的 body（上下文复用），hunk 看似「只插不删」——
  必须 `git apply --check` + 反向 check（补丁≡目标树）+ `cargo check` 三重验证，单看
  diff 目视会误判。生成补丁用 `git diff --output=<file>` 直写，勿走 PowerShell 管道
  （会把 LF 改写成 CRLF）。KB 与 FlyCat 的 concord 补丁副本保持 SHA256 一致。
- **补丁被上游吸收要整文件删，不要硬刷新**（2026-12-31）：meow 0003 的 GLOBAL 声明
  顺序修复被上游 #1310 原样采纳后，刷新上下文只会制造空 diff 或语义冲突；正确动作是
  删除补丁并确认上游测试覆盖原意图。CI 锁定 commit 与 main tip 可能不同（detect 时
  解析），`ref: main` 跟分支时必须对**当前 tip** 验证，不能只对 CI 日志里的旧 SHA。
- **FlyCat `lib/meow-rs/meow-rs` 是本地快照**（`temp: snapshot applied patches`），与
  上游 tip 可能差多个 commit；补丁门禁应对 codeload/clone 的上游树做，不能拿 FlyCat
  快照当真相。FlyCat `.github/patches/meow-rs` 与 KB 双副本仍需字节一致。

- Mojibake lesson 2026-12-31: U+9225 em-dash corruption during patch regen; equal-length UTF-8 fix; deleting + lines requires @@ count fix.

- concord android modules made private upstream (2026-12-31): bins/android mod core/mod platform private broke concord-adapter E0603; 0002 restores pub mod; 0001 regenerated for be7821a with serve_unix/listen_unix preserved.
