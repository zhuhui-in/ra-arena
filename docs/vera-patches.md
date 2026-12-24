# Vendored VERA20K 补丁

基线：`third_party/vera20k` @ VERA20K v0.5.0（`f13dd5b2`）。只列已落地的补丁；编号与后端计划一致。文件相对于 `third_party/vera20k`。Rust 补丁点使用 `// ARENA-PATCH(n): …`，清单使用 `#`。

| 编号 | 文件：函数 / 项 | 用途 | 可上游化？ |
| --- | --- | --- | --- |
| 1 | `src/sim/world/world_orders.rs`: `infantry_per_cell_infiltrator_entry` | Arena 抵达事件后复查当前敌对关系、Spy 和 Spyable；拒绝时保留并遣离间谍 | 否：比赛规则 |
| 2 | `src/sim/temporal.rs`: `temporal_detonation`, `temporal_initiate_warp` | Arena 生效时阻止己方、盟友及未知归属的目标，含碉堡重定向 | 否：比赛规则 |
| 2 | `src/sim/temporal_tests.rs`: `arena_temporal_detonation_rechecks_ownership_before_releasing_previous_victim` | 命中前换主回归，兼测未开启的原始行为 | 否：比赛规则 |
| 1, 2 | `src/sim/world/{mod,sim_construction,world_orders,world_hash}.rs`；`src/sim/replay/{mod,player}.rs`: `ReplayStartup`, `ReplayPlayback::from_runtime` | 开局显式启用，存入回放（不改原存档格式），在共同播放路径恢复并验 hash；未开启时保持旧 hash | 否：比赛规则 |
| 3 | `src/sim/replay/{mod,player}.rs`: `replay_reader`, `ReplayEnding`, `ReplayLog::{startup_projection,ending}`, `ReplayPlayback` | 共享开局和封口结构；增长源的等帧、结束、失败和逐帧验哈希 | 可：通用 live replay cursor |
| 3 | `Cargo.toml`: `ra-arena-live-replay`；`Cargo.lock` | 使用仓库外部的共享流编解码器（manifest/lock 配套） | 否：Arena 路径和协议 |
| 3 | `src/app/frontend/launch.rs`: `ReplayLaunchRequest`, `parse_replay_args`；`src/app/handler.rs`: `accept_initialization_step` | 读取增长文件的开局，复用现有 loader | 部分：未封口的开局 |
| 3 | `src/app/match_diagnostics.rs`: `MatchDiagnostics::{install_playback,poll_live_replay,playback_status,playback_capture_ready}`；`src/app/match_runtime/sim_tick_driver.rs`: 回放步进准入 | 接到通用播放事务，等待期间保留 UI，只在封口后结束 | 可：通用等帧提示和调度 |
| 4 | `Cargo.toml`: `arena`, `ra-arena-viewer`；`build.rs`: `main`；`src/app/{mod,initialize}.rs`: 窗口标题、图标；`src/app/frontend/launch.rs`: Arena CLI 路由 | 独立工具入口、Windows 启动栈及修改版本标识；不沿用上游图标 | 否：Arena 产品入口 |
| 4 | `src/app/handler.rs`: `window_event`；`src/app/loading/transitions.rs`: 回放安装完成分支；`src/app/input_driver.rs` 与 `src/app/match_runtime/watching.rs` 中的展示视角切换 | 观察者起步，复用已有的只读镜头及视角键，屏蔽下令 | 部分：可用于一般回放 |
| 4 | `src/app/match_runtime/{sim_host,state}.rs`: `SimHost`、`MatchState::{presentation_owner,refresh_relation_colors}`；`src/app/input/commands.rs`: `preferred_local_owner` | 视角与记录的 PlayerPtr 分离，切换仅使表现缓存失效 | 可：通用独立回放视角 |
| 4 | `src/app/presentation/{frame,frame_cache,frame_scene,sidebar_render,building_anim}.rs`；`src/app/presentation/render/mod.rs`: shroud 绘制 | 由画面视角读取迷雾、侧栏、雷达、小地图和单位可见性 | 可：表现层视角 |
| 4 | `src/app/match_diagnostics.rs`: `configure_arena`, `arena_tick_hz`；`src/app/match_runtime/{frame_pacer,sim_tick_driver}.rs`: `PacingTimer`, `local_pacing_inputs`, `advance_one_simulation_frame` | 以记录帧率播放，核对选中房屋的雷达并报告回放结束 | 可：回放节拍和状态 |
| 4 | `src/app/handler.rs`: `resumed`, `accept_initialization_step`, `window_event`, `about_to_wait`；`src/app/{initialize,mod,match_diagnostics}.rs`: 窗口初始化、`finish_capture`, `arena_capture_pending` | 复用隐藏目标作末帧诊断读回；不依赖桌面重绘与焦点，未写出 PNG/回执时不得静默成功 | 可：通用回放捕获 |
| 4 | `src/app/frontend/{launch,skirmish}.rs`；`src/app/match_bootstrap.rs`；`src/app/loading/{pump,init}.rs`；`src/app/loading/pump/{tests,country_loading_tests}.rs` | 回放 `--replay-color` 按席位覆盖显示房屋颜色，写入 `LoadingStartup::Replay::display_colors`，不改记录开局和模拟 | 部分：回放显示覆盖 |
| 5 | `src/entry.rs`；`src/app/{mod,handler}.rs`；`src/app/frontend/launch.rs` | 启动命令驱动的客户端，把事件循环接到仓库外的控制模块；复用标准回放文件、地图绑定和错误出口 | 否：Arena 入口和协议 |
| 5 | `src/app/loading/pump.rs`；`src/app/match_runtime/{sim_tick_driver,watching}.rs`；`src/app/input/camera.rs`；`src/sim/replay/player.rs` | 无绘制载入/步进、复用逐帧校验；公开 seek 回执所需录制哈希；仅在表现层切换视角和跟随镜头 | 部分：通用 seek、只读镜头 |
| 6 | `src/app/{handler,frame}.rs`；`src/app/diagnostics/state.rs`；`src/app/loading/transitions.rs` | 按指定尺寸复用隐藏 GPU 目标，脚本可在任意停驻帧读回 BGRA；载入/跳转不绘制载入画面 | 可：可重复的离屏 capture |
| 6 | `src/app/input/camera.rs`；`src/app/presentation/render/{mod,build_instances,draw_passes}.rs` | 可单独隐藏信息与侧栏/命令栏；不绘制鼠标指针 | 部分：抽象叠加层 |
| 7 | `src/app/{frame,diagnostics/state,loading/transitions}.rs`；`src/app/match_runtime/sim_tick_driver.rs`；`src/app/presentation/{building_anim,sidebar_render}.rs`；`src/app/presentation/render/{mod,build_instances}.rs`；`src/ui/sidebar/power_bar_anim.rs` | 用回放帧和 tick_ms 驱动脚本画面；隔离音频、影片及桌面时钟；余额、电力和雷达使用稳定投影，表现 RNG 不碰模拟 | 可：时钟注入；部分：导演式稳定投影 |
| 8 | `src/sim/world/{mod,world_orders}.rs`: `ArenaAction`, `ControlProjection`, `Simulation::arena_action_for` | 显式发令房屋重用 core 点击查询，隔离临时 CellClass Dummy，不改变 PlayerPtr 或哈希 | 部分：通用只读动作查询 |
| 8 | `src/sim/vision/mod.rs`: `FogState::arena_cell_has_hostile_gap` | 联系人不使用受本方视野影响的 gap 渲染状态，只读查询实际敌方覆盖 | 部分：通用只读迷雾查询 |
| 8 | `src/sim/world/world_orders.rs`、`src/app/input/commands.rs` | P5b：公开按席查询、机场无线电接纳、炸弹记录、超时空源确认；共用力场对象判定。只读接口 `arena_can_undeploy` 复用现有的建筑收起条件 | 部分：通用只读动作查询 |
| 10 | `src/sim/production/{mod,factory}.rs`: `FactoryView::pause_reason` | 只读返回手动、自动、缺钱或完成 | 可：通用暂停原因 |
| 11 | `src/sim/world/world_commands.rs` | Arena 批量执行时重查普通指令执行者、对象警戒、集结点、主工厂、断电、存档目标、碉堡、围墙和炸弹的当前归属 | 否：比赛规则 |
| 13 | `src/sim/replay/player.rs`: `ReplayEnding::terminal_score` | 只读访问已存终局成绩供视频标题使用，不改回放格式或模拟 | 可：通用回放元数据 |
| 14 | `src/sim/building_entry.rs`、`src/sim/world/{mod,sim_construction,world_hash}.rs`、`src/sim/replay/player.rs` | Arena 对局禁止回收狂兽人，包括运输载具中的乘员。规则随回放开局记录，旧回放默认关闭 | 否：比赛规则 |
| 15 | `src/sim/world/master_frame.rs`、`src/sim/replay/player.rs` | Arena 按存活方结束时，在当前帧生成终局比分。文件与实时回放复算这一尾步并校验哈希；拆分后的 crate 通过 `Simulation::arena_replay_flags` 读取开局开关 | 否：Arena 终局规则 |
| 16 | `src/sim/world/{mod,sim_construction,world_hash,house_defeat}.rs`、`src/sim/replay/player.rs` | 防守场景保留各方淘汰状态，跳过本地胜负音频等待和退出请求。开关进入初始哈希，随回放恢复，缺省关闭 | 否，场景裁决规则 |
| 17 | `src/sim/world/shroud_refresh.rs`、`src/sim/replay/player.rs` | 关闭初始黑幕时让所有受控人类席位执行相同揭图。回放启动信息使用可选标记，旧回放保留原路径 | 否，Arena 多席开局 |
| 18 | `src/sim/combat/record_kill.rs` | 复盘专用线程观察器在终结记账前读取死亡，过滤重复、换主和出售回调 | 否，无持久状态 |
| 19 | `src/sim/replay/{mod,player,blueprint,initial_units}.rs` | 读取顶层 `arena_initial_units`，在恢复开局会话与核对开局哈希前用引擎常规构造/放置流程重建 frame 0 对象，供观战器与主机复核共享 | 否：Arena 开发自测 |

地图 `plot` 不需要新增 vendored 补丁：`src/rules/object_type/reader.rs` 已读取 `SpySat`，`src/sim/world/sim_frame_upkeep.rs` 的 `assess_house_spy_sat` 已处理卫星启停、揭图和重置本席黑幕。Arena 只在自己的 host 投影（`engines/vera/host/src/contacts.rs`、`actions.rs`、`view.rs`）按会话 `FogOfWar` 选择当前视线或已揭开格；敌方裂缝、隐形与无效对象过滤保持有效，不改模拟状态。

## 依赖与功能开关检查

在仓库根目录运行 `python tests/check-vera-workspaces.py`。本地已缓存依赖时可以加 `--offline`。测试使用 Rust 1.98.0，分别按两个工作区的锁文件解析本机依赖。它检查 host 和 spike 的模拟依赖、worker 的扩展模块与 ABI 来源，并验证客户端关闭默认功能、单独开启 `arena` 以及同时使用默认功能和 `arena` 时的功能传播。编译与运行测试另用 `cargo test --workspace --locked --release` 和[播放器测试](vera-viewer.md)。

## 版本与回退

补丁版本 `arena-3` 对应 VERA20K v0.5.0。基准主机和播放器播放 `arena-3` 或未带引擎标识的诊断 v7 回放；带旧版 v0.4.9 标识或防守计时开关而引擎不匹配的回放会被拒绝，需要分别启动保留的旧工具。`arena-adaptive-1` 标识由 live-replay 分派给配套自适应程序。

上游 v0.5.0 将模拟进一步拆分为 core、snapshot、runtime、world、production、radiation 等 crate，回放实现移入 `src/sim/replay/`，实体热数据改为 `EntityStore` SoA；host 通过 `EntityStore` 读取生命、任务和状态。比赛沿用旧版团队 AI，使用 `previous_vera_slots` 固定原生席位的规则，回放启动记录恢复相同选择。Arena 规则开关在普通构造路径初始化，随启动记录恢复并进入状态哈希。

vendored 树中的修改包含补丁 `ARENA-PATCH(1)` 至 `ARENA-PATCH(18)`；`src/app/frontend/skirmish.rs`、`src/app/loading/init.rs`、`src/app/match_bootstrap.rs` 等回放颜色覆盖属于表现层扩展，不改模拟状态。

仓库根目录以 Rust 1.98.0 和根锁文件构建 host。播放器使用 vendored 锁文件和 `arena` feature。覆盖旧程序之前，保留 v0.4.3 的 `ra-arena-vera`、`ra-arena-viewer` 和对应锁文件于 `runtime/vera-legacy/0.4.3/`。旧版源码可从升级前的提交 `72529902e` 重新构建。运行时仅从可执行程序所属的 `target` 同级目录查找这组文件。版本不匹配时停止，不要改写回放版本。分派范围见[回放协议](vera-protocol.md)。

## 完整文件清单

比较正式的 v0.5.0 树与已提交的 vendored 树可用 `git diff --name-only f13dd5b215f15ef6f887d689600f1a4b94aff509 HEAD:third_party/vera20k`。再用 `git status --short -- third_party/vera20k` 检查其上的本地修改。下列路径均相对于 `third_party/vera20k`：

- `Cargo.lock`
- `Cargo.toml`
- `build.rs`
- `src/app/diagnostics/state.rs`
- `src/app/external_launch.rs`
- `src/app/frame.rs`
- `src/app/frontend/launch.rs`
- `src/app/frontend/skirmish.rs`
- `src/app/handler.rs`
- `src/app/initialize.rs`
- `src/app/input/camera.rs`
- `src/app/input/commands.rs`
- `src/app/input_driver.rs`
- `src/app/leaf/Cargo.toml`
- `src/app/loading/init.rs`
- `src/app/loading/pump.rs`
- `src/app/loading/pump/country_loading_tests.rs`
- `src/app/loading/pump/tests.rs`
- `src/app/loading/transitions.rs`
- `src/app/match_bootstrap.rs`
- `src/app/match_diagnostics.rs`
- `src/app/match_runtime/frame_pacer.rs`
- `src/app/match_runtime/sim_host.rs`
- `src/app/match_runtime/sim_tick_driver.rs`
- `src/app/match_runtime/state.rs`
- `src/app/match_runtime/tactical_queries.rs`
- `src/app/match_runtime/watching.rs`
- `src/app/mod.rs`
- `src/app/presentation/building_anim.rs`
- `src/app/presentation/frame.rs`
- `src/app/presentation/frame_cache.rs`
- `src/app/presentation/frame_scene.rs`
- `src/app/presentation/render/build_instances.rs`
- `src/app/presentation/render/draw_passes.rs`
- `src/app/presentation/render/mod.rs`
- `src/app/presentation/sidebar_render.rs`
- `src/app/presentation/sidebar_surface.rs`
- `src/app/presentation/window_ui.rs`
- `src/app/renderer_state.rs`
- `src/app/state.rs`
- `src/app/state/platform.rs`
- `src/app/state/platform/focus.rs`
- `src/app/state/platform_window.rs`
- `src/entry.rs`
- `src/sim/building_entry.rs`
- `src/sim/combat/record_kill.rs`
- `src/sim/production/factory.rs`
- `src/sim/production/mod.rs`
- `src/sim/replay/blueprint.rs`
- `src/sim/replay/initial_units.rs`
- `src/sim/replay/mod.rs`
- `src/sim/replay/player.rs`
- `src/sim/temporal.rs`
- `src/sim/temporal_tests.rs`
- `src/sim/vision/mod.rs`
- `src/sim/world/house_defeat.rs`
- `src/sim/world/master_frame.rs`
- `src/sim/world/mod.rs`
- `src/sim/world/operations.rs`
- `src/sim/world/shroud_refresh.rs`
- `src/sim/world/sim_construction.rs`
- `src/sim/world/world_commands.rs`
- `src/sim/world/world_hash.rs`
- `src/sim/world/world_orders.rs`
- `src/ui/sidebar/power_bar_anim.rs`
