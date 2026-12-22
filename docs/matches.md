# 对局配置与输出

Arena（.NET 8）默认调用 `ra-arena-vera`，以一个无头 VERA20K 主机推进 2–8 席。正式复测只采用 Linux x64（cgroups 轻量隔离）的 staged C++ 和 VERA 无头锁步；本地 [CnCNet 兼容后端](cncnet.md) 不参与排名。布置与启动见[项目入口](../README.md)。

## 黑幕和当前视野

VERA 的 `shroud` 默认 `true`，`fogOfWar` 默认 `false`。两项独立设置。常规房间按真人开局保留黑幕。娱乐自测可将两项设为 `false`，让每个受控席位开场已探索地图。开启战争迷雾仍按当前视线显示接触。初始揭图不会取消裂缝、伪装、隐形、探测和战败后的视野限制。旧主机和 CnCNet 后端不支持显式关闭黑幕。正式决策间隔维持 16 帧。

## MoonBit 本地构建与复现

Windows x64 下先用 `cargo build --release --locked -p ra-arena-wasm-worker` 准备 worker。对主办方已审核的本地单文件策略，可在仓库根目录运行以下命令。编译器在当前用户权限下运行，两个临时目录只用于检查可复现性。不要对未审核的外部提交运行此命令。

```powershell
python tools/stage-moonbit.py --source examples/moonbit-sdk/opening/bot.mbt --toolchain runtime/moonbit-toolchain --out runtime/moonbit-opening
```

工具只复制指定的源码和仓库 SDK 构建文件。两次独立 release 构建须通过 worker 模块检查并产生相同字节。输出目录必须是新目录。构建日志写到标准错误。将标准输出的单个 JSON 对象作为 `bots` 中的一个值，保留 `sha256` 和 `receiptSha256`。前者固定模块，后者固定模块旁的 `build.json`。裁判检查两份摘要、实际 worker、当前 SDK 和协议定义，并把回执中的工具链、编译器和源码摘要记入比赛清单。源码与编译器信息来自生成回执的本机，回执没有签名，不能证明第三方提交的来源。直接指定 `{"kind":"wasm","path":"bot.wasm"}` 也可用于不带构建回执的实验。

WASM 席位使用 Windows VERA 无头锁步、进程 CPU 限额和 AppContainer。普通运行和资格赛不计分，独立混排赛季需要显式启用。`--ranked-cpp` 仍只接受符合条件的 C++ 和内置 AI 席位。

### 实验对局的资格记录

`tests/wasm/check_modes.py` 和 `tests/wasm/check_combat.py` 支持 `--report` 写入新的 JSON 文件。查看各自的 `--help` 获取输入参数。仅在全部检查完成后写出报告，存放在本地 `reports/` 或 `runtime/` 下。

- 开局测试按地图摘要、模式、规则哈希与房间选项记录两种席位顺序，核对实际生产、移动、首帧和增量，再移除模块副本复算。到达帧上限只算开局测试通过。
- 战术测试使用 `tests/wasm/rally-cpp` 的本地构建和 `tests/wasm/rally.mbt`。固定席位名、阵营、起点与种子，比较 C++ 镜像、MoonBit 镜像和两种混排的逐帧命令、哈希、终局分数和胜方。终局计分会在同一逻辑帧多写一条哈希。
- 生产对照使用 `check_combat.py --production`，将 `--cpp` 指向用新版工具构建的 `tests/wasm/opening-cpp`。脚本构建 MoonBit SDK 的 `opening`，在 Battle 上分别跑两种同语言组合及双向混排，核对双方实际建成的电厂和兵营、步兵训练、移动及全部 2400 帧。删除临时模块后用原对局配置验证每份回放。
- 战术和生产对照都要求本次 C++ 构建回执带有 SDK 和定义摘要。三个测试分别验证开局、战术终局和生产一致性，正式排名资格另行核验。

### 独立混排赛季

主办方可以在 Windows x64 上用 `RaArenaElo --mixed-config` 运行独立的双循环赛。该入口不打开常规 EloService 的数据目录，不向既有榜单写分，不改变 `bots/` 的提交规则。每个新赛季从 1500 分开始，K 为 32。每对选手抽取一个种子，交换席位和起点各打一场。阵营跟随选手。每份配置限定一张地图、一个模式、一套规则和一组参赛构建。当前支持 `yr:battle`、`yr:duel`、`yr:meatgrind` 和 `yr:navalwar` 的双席 Short Game。固定 AI、组队、任务目标和自定义裁决不进入这条计分路径。

先用显式模式运行一场不计分的基准局，指定两个独立的外部席位、起点和最终使用的房间选项。下一步使用基准局清单和经过审核的本地构建生成配置。示例中两个参赛目录分别来自 C++ 和 MoonBit 构建工具，`--entrant` 的三个参数为选手名、阵营编号和构建目录。配置文件和输出目录须使用新路径。

```powershell
python tools/mixed-policy.py --baseline runs/baseline/manifest.json --arena dotnet/Arena/bin/Release/net8.0/RaArena.exe --host target/release/ra-arena-vera.exe --game runtime/yr --entrant Alpha 0 runtime/alpha --entrant Beta 3 runtime/beta --out runtime/mixed.json
$elo = "dotnet/EloService/bin/Release/net8.0/RaArenaElo.exe"
& $elo --mixed-config runtime/mixed.json --out runs/qualification
```

资格赛会核对实际加载的地图与规则、强制选项、选手构建和运行进程，并用回放独立复核对局状态、胜方和终局哈希。锁步参数为 16 帧决策间隔、每步 600 ms CPU、4000 ms 软墙钟、8000 ms 首步墙钟、16000 ms 硬墙钟、每席 256 MiB、最多 128 条指令。限制不能通过命令行放宽。两种语言各自使用统一工具链。工具只接受主办方可信配置，构建回执和资格文件没有数字签名。

`season.json` 记录每场的席位、种子、帧数、胜方、回放摘要和状态哈希。资格赛不产生积分。须完成全部换位且至少有一场跨语言对局由引擎裁决终局，才会生成 `qualification.json`。只有帧数封顶的资格赛保留报告，命令返回非零。通过验收的资格目录另附 `qualification-table.json`。技术资格不能代替赛事审核。主办方核准后，使用原始配置和完整保留的资格目录启动单独计分的赛季。

```powershell
& $elo --mixed-config runtime/mixed.json --out runs/mixed-season --ranked-mixed runs/qualification/qualification.json
```

计分前重新检查资格赛报、按席位记录的结果和回放文件。配置按原始字节固定，包括本机路径。更换地图、模式、规则、参赛构建、引擎或裁判后须重新生成并核验。回放可用 `ra-arena-vera verify --ra2-dir GAME --replay REPLAY --config ENGINE_MATCH` 独立复核。`ENGINE_MATCH` 指对应的 `match-XXXX/run/engine/round-1.json`。正常达到帧上限的计分局按和局处理。出现弃权、未完成的回放、平台计时故障或验证失败时，赛季保留诊断目录，不发布积分。

## 配置与赛程

- `run --config FILE --out NEW_DIR` 必填配置及新目录。`--round N` 只跑该轮（从 1 开始）；省略运行整张赛程。`Ctrl+C` 停止。`bots` 中的 `kind: "cpp"` 指向预构建目录，相对路径以配置文件目录为基准，而非当前目录。
- `rules: "full"` 开基地，`unitCount: 0` 无额外起始单位，默认 Short Game，可用 `shortGame: false`。`rules: "tactical"` 不开基地（默认四起始单位）。公开示例：[完整遭遇战](../examples/cpp-vs-brutal.json)、[起始部队镜像自测](../examples/cpp-tactical.json)；使用最小模板的 staging 即可运行，不依赖三支基准陪练。
- VERA `lineup` 逐席列出 `{ "bot": 名称, "side"?: 国家, "team"?: 0–3, "waypoint"?: 0–7 }`。名单可用 `bots` 中的名字或 `native-easy` / `native-medium` / `native-brutal` / `native-vera`（完整模式）；内置 AI 排在外部进程席后。同一 bot 多席有独立进程及视野，主持席名可能带序号，计分仍汇总至 bot。
- `players` 可设 2–8 或 `"max"`（地图上限）；`fill` 补足 `lineup`。`teams: 2` 到 `4` 可轮流分配未显式指定的队伍；不设也未指定队伍时为 FFA。同队开局结盟，胜者队的每席计为胜者。未指定出生点时使用 `waypoints` 和地图可用出生点；`repeats` 可轮换出生点。`scenarioSeed` 固定引擎初始种子，省略则由对局种子派生。
- [自适应 VERA](../engines/vera/adaptive/README.md) 仅供非排名开发陪练。可在单挑配置中指定 `"nativeAiDifficulty": "vera"`，或在 `lineup` 中安排多个 `native-vera` 联手施压。经典 AI 与自适应 AI 使用不同引擎，不能混在同一局。
- `nativeAiSide` 是单外部 bot 对内置 AI 的 1v1 遭遇战简写，需要 `rules: "full"`。P1 外部、P2 内置 AI；`side` / `nativeAiSide` 为[国家编号](bot-api.md#国家编号)。默认难度为 Hard；遭遇战命令在至少一场经验证的 P1 胜利时返回 0，否则返回 2（配置或执行出错另计）。零售规则的内置 Hard AI 可获一次性开局经济奖励，生产前置与数量限制也不同于人类席。`nativeBrutalVerified` 证明对手身份和难度，不证明地图或规则未经修改，也不保证 VERA 与原版行为相同。

## 实验模式与固定 AI

RA Arena 在 VERA 无头完整对局中支持下列 `gameMode` 值。

| 配置 | 引擎行号 | 模式类 |
| --- | --- | --- |
| `yr:battle` | 1 | Battle |
| `yr:freeforall` | 2 | FreeForAll |
| `yr:cooperative` | 3 | Cooperative |
| `yr:megawealth` | 5 | ManBattle |
| `yr:duel` | 6 | ManBattle |
| `yr:meatgrind` | 7 | ManBattle |
| `yr:navalwar` | 8 | ManBattle |
| `yr:teamgame` | 9 | Battle |

自由混战不接受分队。团队模式要求每席有队伍，至少两个不同队伍。所有显式模式会在加载后核对实际的双向联盟。

显式指定 `gameMode` 时，先重新构建支持 `stock-layer-pin-v1` 和 `map-pin` 的 host。可用 `ra-arena-vera mode-info --stock-mode 5 --ra2-dir GAME_DIR` 检查巨富模式。裁判按引擎原始行号查询覆盖文件名、文件 SHA-256 和按加载顺序排列的包含文件摘要，将 `stockLayer` 写入 manifest 和每轮引擎配置。启动和带配置的回放验证都会重新核对，缺失、空规则层或摘要不符会导致失败。旧引擎配置缺少该字段时仍可读取，未选模式时使用 Battle。

使用 `ra-arena-vera map-catalog --ra2-dir GAME_DIR` 查询本机 PKT 目录。用 `map-info --name NAME_OR_FILE --ra2-dir GAME_DIR` 查看地图原始声明、起点、容量和零售 MIX 对应的目录候选。同名独立文件不继承零售目录。目录行号和标签仅供查找，不会自动选择引擎模式。

比赛清单分别记录 `mapSha256`、`forcedOptionsSha256`、`roundHashes` 下的合并规则哈希及 `effectiveMode` 中的覆盖文件与包含文件摘要。选手只接收按席投影的规则信息。

显式模式仅供非排名试跑，缺少对应规则文件会中止。选手可协商 `match-info-v1` 接收本席公开信息。未指定模式时保持原有启动方式。

以下配置片段为两名参赛者保留轮换起点，另设一个固定 AI。需要在同一配置中提供地图和 `bots`。

```json
{
  "rules": "full",
  "gameMode": "yr:battle",
  "lineup": [{"bot":"Alpha"}, {"bot":"Beta"}],
  "fixedAi": [{"slot":3, "side":4, "team":1, "difficulty":"easy"}],
  "repeats": 2
}
```

`fixedAi[].slot` 使用从 1 开始的目录编号。上例占用起点 `waypoint=2`，与参赛者显式指定的起点冲突时拒绝开局。`slot` 与 `side` 必填，难度默认为 hard。固定 AI 不参与 `teams` 自动分队，省略 `team` 时独立作战。

`players` 和 `lineup` 仅包含参赛席。`players: "max"` 会扣除固定 AI 的席数。固定 AI 仍参与标准淘汰并保留在对局结果中，积分表排除固定席。固定席设置本身不定义任务胜负。

## 实验性限时防守

在显式模式的非排名对局中，给每席指定队伍 0 或 1，两队均须有人。在配置中加入 `defense` 对象，填写以下字段。

| 字段 | 约束 |
| --- | --- |
| `version` | 1 |
| `mapSha256` | 目标地图的小写 SHA-256 |
| `rulesHash` | 实际加载的 16 位小写十六进制规则哈希 |
| `team` | 防守队的编号 |
| `deadlineFrame` | 逻辑帧，范围为 1 至对局上限 |
| `phaseFrame` | 可省略。若提供，须为正数且早于截止帧 |

可先用相同设置运行普通试验，从 `manifest.json` 读取 `mapSha256` 和 `roundHashes` 中的 `rulesHash`。地图或规则不符时不会开始策略回调。该策略由主办方显式配置，不读取地图脚本中的声明。

也可由主办方审核 `<地图名>.arena.toml` 后，在对局 JSON 中填写 `"scenario": {"path":"Isle.arena.toml","sha256":"文件原始字节的小写 SHA-256"}`，与 `defense` 二选一。相对路径从配置文件所在目录解析。只读取显式指定的文件，摘要用于固定审核版本。比赛清单保留声明引用和解析出的策略，回放复核无需重新读取作者文件。

版本 1 只接受公开的两队限时防守。下例中的三个摘要须替换为基准局清单中的实值，`forcedOptionsSha256` 绑定房间强制选项。防守队以外的另一队进攻。允许省略 `phaseFrame`。

```toml
version = 1
gameMode = "yr:battle"
mapSha256 = "替换地图摘要"
rulesHash = "替换规则哈希"
forcedOptionsSha256 = "替换强制选项摘要"
objective = "defense"
visibility = "public"
defendingTeam = 0
phaseFrame = 48
deadlineFrame = 96
```

文件使用 UTF-8 无 BOM，最多 8192 字节。每行一个键值对，只支持双引号内的小写英文字母、数字和冒号，或无前导零的非负十进制整数。允许空行和整行 `#` 注释。未知字段、重复键、脚本、其他目标和非公开条件都会被拒绝。选手只收到裁判投影的角色和当前阶段目标。

在每个逻辑帧末，若防守方全部败北则进攻方获胜，双方同时全部败北为平局。此判定先于截止帧判定。防守方存活到截止帧则胜利。提前消灭进攻方不会单独触发防守成功。防守局要求主机声明 `defense-clock-v1`，保留各席淘汰状态并继续推进到场景裁决帧。回放开局保存该开关，旧回放缺省关闭。如果引擎提前停止且无法裁决，记为无效局。阶段帧只切换目标，变化在下一次决策时可见。

在普通淘汰局中，若所有存活席位属于同一支显式队伍且已有席位出局，所有存活队员共同获胜。提前淘汰终局在同一逻辑帧追加一次比分记录。防守局按裁决返回胜方全队，不追加普通淘汰的比分记录。`tests/wasm/check_terminals.py` 使用已构建的 `tests/wasm/sell-cpp` 检查同帧淘汰、平局和固定 AI 提前出局。

防守对局结束时 RA Arena 用引擎配置和回放复算，核对策略、种子、各席起点与队伍、逐帧状态和终局。手动复核可用以下命令。

```powershell
ra-arena-vera verify --config engine/round-1.json --replay replays/round-1.json --ra2-dir GAME_DIR
```

`--config` 在核验防守局时用于指定独立可信的引擎配置。只拿到回放文件时可以检查内部一致性，无法独立证明主办方采用的策略。

## 地图

选择顺序为 `--map` > `map` > `veraMap`。命令行地图路径相对当前目录，配置地图路径相对配置文件。VERA 可直接从正版素材加载零售地图名，未选图时用 `XMP02T2.MAP`。显式 `waypoints`、`rally` 优先于地图默认值。

| 别名 | 地图文件 | 默认 1v1 出生点 | 默认集结点 |
| --- | --- | --- | --- |
| `ice` | 冰天雪地 `XMP32S8.MAP`（8 席） | 0 `(39,82)`、6 `(146,76)` | `(100,100)` |
| `hail-mary` | 万福玛利亚 `XHAILMARY.MAP`（2 席） | 0 `(79,109)`、1 `(89,61)` | `(84,85)` |
| `egypt` | 埃及之旅 `TOUROFEGYPT.MAP`（6 席） | 1 `(41,91)`、4 `(91,41)` | `(66,66)` |
| `dune` | 沙丘一角 `PCOFDUNE.MAP`（2 席） | 0 `(56,81)`、1 `(82,54)` | `(69,68)` |
| `b2` | 正式锦标赛地图 B `XTN04T2.MAP`（2 席） | 0 `(89,124)`、1 `(93,58)` | `(88,88)` |
| `plot` | 每人一小块地无矿柱版 `YiKuaiDi.yrm`（8 席） | 0 `(32,54)`、4 `(68,47)` | `(52,52)` |
| `plot-ore` | 同图有矿柱版 `YiKuaiDiOre.yrm`（8 席） | 0、4 | `(52,52)` |

两个竞赛版本分别放在 `runtime/maps/YiKuaiDi.yrm` 和 `runtime/maps/YiKuaiDiOre.yrm`；不拿同名改图替换。无矿柱版可从[社区地图包](https://www.wancili.com/thread-78990-1-1.html)提取。别名核验 SHA-256：`plot` 为 `e5b375fd96078566ca689e3327f6419cbe2968637447531ee3089320803f4821`，`plot-ore` 为 `ae35dbad1f3c269edac49dc7008778034cb6752700ff869fb8e2249cf48f85b2`。获取经校验的无矿柱版后，运行 `python tools/make-plot-ore.py runtime/maps/YiKuaiDi.yrm runtime/maps/YiKuaiDiOre.yrm` 生成同版矿柱图；脚本核验输入和输出 SHA-256，不覆盖已有地图。`plot` 版开局黑幕下基地车只有本地视野；展开建造厂触发该图的卫星视野，丢失最后一个有效来源会重置本席黑幕。关闭灰雾不等于关闭黑幕，也不取消隐形或裂缝发生器限制。某些地图出生点需移动基地车后才能展开。

## 开发用初始部队（非排名）

单位微操或数值自测可在 `rules: "tactical"`、`unitCount: 0` 的配置里增加 `initialUnits`，直接指定 frame 0 的对象。`seat` 从 0 起，对应 `lineup` 或本轮的席位顺序；`type` 是 rulesmd 的对象 ID，例如 `HTNK`（犀牛重型坦克）和 `NALASR`（苏军哨戒炮）。省略 `x`/`y` 时放在该席出生点或附近的空闲格，省略 `facing` 时朝北（0）。受控席的移动单位默认 Guard，内置 AI 席默认 AreaGuard；建筑用 Guard。

```json
"initialUnits": [
  { "seat": 0, "type": "HTNK" },
  { "seat": 1, "type": "NALASR", "x": 82, "y": 54 }
]
```

该入口取代随机初始部队，只供本地开发自测：必须关闭基地且不发放额外起始单位，不能和 `gameMode`、`defense`、`lobby`、Land Rush、`unverifiedObjective`、`--live-out` 同用，也不进入排名或混排计分。回放在顶层记录 `arena_initial_units`，复核时必须带原配置：`ra-arena-vera verify --config ENGINE_CONFIG --replay REPLAY`；不带 `--config` 的回放校验会明确拒绝。实现位于主机 `engines/vera/host/src/initial_units.rs`，完整字段、约束和复核流程见[开发用初始部队](initial-units.md)。

## 时间与记录

VERA 以 45 帧/游戏秒换算。`maxGameMinutes` 取 1–60，完整模式默认 10 分钟；战术模式未指定分钟时为 4500 帧。显式 `maxFrames`（30–216000）优先于分钟数。`matchSeconds` 是独立的全局墙钟保护（并非游戏秒）；VERA 默认取 30 分钟与游戏时间三倍加 `loadSeconds` 的较大值。锁步不按实时节流；`--timing realtime` 的逾期决策按等待处理。BOT CPU/墙钟预算见[进程协议](bot-protocol.md#计时限制和弃权)。原版速度表见 [CnCNet 指南](cncnet.md#原版计时)。

`manifest.json` 登记有效限制、后端和指纹等；`results.jsonl` 每轮记录状态、各席、帧数、`gameTimeFrames`、`gameTimeSeconds` 及 `botWorkers`（按席的外部 bot 工作进程类型）。无效轮次不计分。`standings.json` 是本次运行的胜/和/负（3/1/0）统计，不等同[统一 Elo](evaluation.md)。超时、预算弃权和正常结束须区分；统计的提交指令次数不等于实际入队或产生效果。完整 VERA 回放可校验，提前终止可能不生成完整回放。

## 外部房间目录预检

主办方可用 `RaArena catalog --ini MPMaps.ini --entry "Maps\Yuri's Revenge\xmp10s4"` 检查某节，省略 `--entry` 可列出全部声明。当前审核基于 [CnCNet 目录快照](https://raw.githubusercontent.com/CnCNet/cncnet-yr-client-package/70be34cc6924859aceab2cb10b4feb7086835686/package/INI/MPMaps.ini)。列表序号 `listIndex` 和启动行 `spawnRow` 分别记录。仅在目录字节摘要及节名同时匹配时，Hard Survival 预留 3 号席，Get To The Chopper 预留 5 号席。席号从 1 起，起点从 0 起。其余条目的预留和可参赛人数为 null，不能从简介推断。

在 `rules=full` 的多席配置中加入以下字段。目录路径相对配置文件，两个摘要分别取自 `catalog` 的 `sha256` 和 host 的 `map-info` 的 `sourceSha256`，均为小写十六进制。

```json
{
  "map": "XMP10S4.MAP",
  "gameMode": "yr:navalwar",
  "lobby": {
    "path": "MPMaps.ini",
    "sha256": "57790ed006fadc41dd00dc09e168bfb7518ffe6847ee545a56a3056b57f90429",
    "entry": "Maps\\Yuri's Revenge\\xmp10s4",
    "tag": "Naval War",
    "mapSha256": "<替换为实图摘要>",
    "allowUnsupported": true
  }
}
```

开局前核对上架状态、标签、已知启动行、实图容量、全部起点坐标和经审核的固定 AI 位置。目录的 `MinPlayers` 按占用的总席数核对，包含固定 AI。清单的 `maxCompetitorSeats` 从实图容量扣除固定 AI，首帧的 `competitorSeats` 记录实际参赛人数。

显式模式的每轮引擎配置用 `mapSha256` 固定地图源文件。host 在首帧前和带配置回放验证时核对启动记录里的地图摘要。回放迁移到其他目录后仍可验证。

平台不执行目录附带的地图代码和强制选项，默认拒绝未支持的规则。显式设置 `allowUnsupported` 仅允许按配置指定的原版模式试跑，清单保留声明并标记 `lobbyRulesApplied=false`。外部目录禁入混排计分。无法确认目标且未绑定已核验防守规则时，选手只收到 unknown 和 custom，结果为 invalid，无胜方。

抢地盘可以在上述目录中另行指定[已核验的 Land Rush.ini](https://raw.githubusercontent.com/CnCNet/cncnet-yr-client-package/70be34cc6924859aceab2cb10b4feb7086835686/package/INI/Map%20Code/Land%20Rush.ini)。例如在双人房间配置中加入以下字段，两个相对路径以房间配置所在目录为准。

```json
{
  "map": "XMP09DU.MAP", "rules": "full", "gameMode": "yr:duel", "unitCount": 2,
  "lobby": {
    "path": "MPMaps.ini", "sha256": "57790ed006fadc41dd00dc09e168bfb7518ffe6847ee545a56a3056b57f90429",
    "entry": "Maps\\Yuri's Revenge\\xmp09du", "tag": "Land Rush",
    "mapSha256": "bef3027fdeec01bde0e619f6ddd260b1a3cb3f2e2333f9e574a108733c32c773",
    "landRushIni": "Land Rush.ini"
  }
}
```

平台核对文件原始字节、目录声明与原版 Duel 地图资格，启动和回放均检查第 6 行合并后的九项开局设置。通过后公开模式为 `cncnet:landrush`，清单以 `mapCodeSha256` 和 `verified-stock-equivalent` 记录规则来源。此路径不接受额外强制选项、固定 AI、任务或 `allowUnsupported`。仅有启动行号无法确认抢地盘规则。

这类试跑要求主机声明 `unverified-objective-v1`。裁判将 `unverifiedObjective=true` 写入引擎配置，回放记录 `arena_unverified_objective=true`。即使一方提前出局，也不追加普通淘汰比分尾帧。模拟运行到引擎自行终止或帧数上限。用原配置复算时，`verified trial` 只确认试跑无效、无胜者及对应摘要。删除单方标记会导致复算失败。历史上没有记录该标记的外部任务回放不能单独证明目标已核验。

## 分阶段任务（实验版 2）

沿用上文的两队防守配置、地图和规则摘要，要求 host 声明 `defense-v2`。在 `.arena.toml` 中将 `version` 改为 2，删除 `phaseFrame`，保留 `deadlineFrame = 96`，加入以下声明。

```toml
stage1 = "any"
stage1end = 48
stage1goal1 = "score:150"
stage1goal2 = "capture:60:75"
stage2 = "all"
stage2end = 96
stage2goal1 = "protect:60:75"
stage2goal2 = "eliminate"
```

示例中的格子需替换为实际地图中唯一的开局建筑锚点。每个阶段和目标均从 1 连续编号，各自最多 8 项。阶段按时间顺序执行，`all` 要求全部满足，`any` 要求至少一项满足。中间边界须为决策间隔的整数倍，最后一个边界等于截止帧。只支持这种两层组合。

| 条件 | 对防守队的判定 |
| --- | --- |
| `hold` | 存活到阶段末 |
| `score:N` | 阶段末本队各席的引擎实时原始分之和至少为正整数 N，不加终局奖励 |
| `eliminate` | 阶段末对方全队败北 |
| `capture:X:Y` | 阶段末本队拥有绑定的原建筑 |
| `protect:X:Y` | 自本阶段首个逻辑帧末起，每帧末本队都拥有绑定的原建筑 |

按开局 `rx,ry` 绑定，建筑消失后原地重建无法替代。双方同时败北判平，防守队先败北立即判负，优先于同帧目标结算。其余条件仅在阶段末结算。未达成即判进攻队胜，全部阶段成功则防守队胜。引擎提前终止而无裁决时整局无效。固定 AI 参与所属队的存活与分数判定，不进入选手积分表。

### 防守目标的公开范围

双方看到防守队当前阶段的条件，角色由 `role` 区分。目标数组第一项为组合方式，后续各项依次是条件。`s1g2` 代表第一阶段第二个条件，`publicTarget` 为分数门槛或跨阶段稳定的站点代号。不会下发场景坐标、原始对象 ID、实时隐藏归属或后续阶段内容。站点代号不能用于下单。回放会在开局重新绑定对象并逐帧检查。

## 资格表的统计口径

每份 `qualification-table.json` 只统计一个模式和规则组合。汇总时核对 `format`、`gameMode`、地图摘要、`rulesHash`、`forcedOptionsSha256`、`policyVersion` 和 `policySha256`。表中 `rounds` 为从 1 开始的局号，胜、负、和、帧数封顶分列。此表用于复核，不能作为计分凭证。

- `paired` 来自通过校验的混排资格赛。每对选手以相同种子交换席位，按选手和 p1、p2 分行。局号对应 `season.json` 的对局顺序。计分赛季不重复发资格表。
- `defense` 来自全部完成回放核验的非计分防守任务。策略摘要涵盖防守条件、固定 AI 与任务声明。以队号、攻守角色、参赛成员组合分行，每队每局只记一次。只有固定 AI 的队伍不出行。局号对应 `results.jsonl` 中的 id。未验证目标、故障或缺少裁决时不发布整组统计。

## 合作模式试跑

`yr:cooperative` 使用原版第 3 行和 `MPCoopMD.ini`。当前支持零售 PKT 标明 cooperative 且起点为 0 至 3 的四席地图。host 须公开 `coop-seats-v1`。两名外部选手在队伍 0，两个固定 AI 在队伍 1。下面的片段需另配 `bots`。

```json
{
  "map": "C1A01MD.MAP",
  "gameMode": "yr:cooperative",
  "rules": "full",
  "lineup": [
    {"bot": "First", "side": 0, "team": 0},
    {"bot": "Second", "side": 1, "team": 0}
  ],
  "fixedAi": [
    {"slot": 3, "side": 6, "team": 1, "difficulty": "hard"},
    {"slot": 4, "side": 7, "team": 1, "difficulty": "hard"}
  ]
}
```

未声明裁决时可采集开局和规则摘要，结果为 invalid。选择经审核的 `defense` 或 `scenario` 后，队伍胜利写入 `winners`，只有两名选手进入本次运行的积分表。该入口没有验证原版战役进度和任务脚本，不授予原版任务通关或混排资格。

## 从回放恢复指定席位的公开规则

在比赛输出目录执行以下命令。席位和帧都从 0 开始。示例选择第一席在第 1200 帧决策前的规则。

```powershell
ra-arena-vera verify --config engine/round-1.json --replay replays/round-1.json --ra2-dir GAME_DIR --rules-at 0,1200
```

使用主办方保存的原始引擎配置。回放本身不记录外部控制器的决策间隔。核验器从开局逐帧推进，在每个决策点按该席可见的生产候选累积类型，保留曾经出现的条目，更新当前前置条件。完成全局哈希和裁决核验后，读取 `verified rules` 行的 JSON。仅接受成功退出且包含完整校验摘要的输出。

- `typeRules` 按首次公开的顺序排列，未映射的可选值为 null。`stockPrerequisitesMet` 表示此帧满足前置条件的基础类型。`ruleUpdates` 只计类型或前置条件变化的发布次数。单独切换任务阶段也会推进选手协议的版本号。
- 经核验的防守局另有 `defense`，包含当时角色、目标状态及当前阶段目标。建筑位置使用已公开的代号。任务边界上的结算属于上一阶段，仍有下一次决策时才展示新阶段。
- 支持显式原版模式的独立对战、组队、固定 AI 和绑定防守策略的对局。合作模式须绑定防守策略。不能选择原生 AI、非决策帧、终局后的帧或比分尾帧。该诊断只恢复规则与目标，不重建选手内存、私有策略或订单回执。
