# 开发用初始部队（`initialUnits`）

## 目的

单位微操和数值自测需要排除发展、建造和随机出生点的影响。主机 `ra-arena-vera` 原先只能通过 `unitCount` 指定初始单位**数量**，具体类型由引擎从国家的 `AllowedToStartInMultiplayer` 候选池随机抽取，无法在 frame 0 摆放指定单位或建筑。

`initialUnits` 允许在 `rules: "tactical"` 且 `unitCount: 0` 的对局里直接列出每个席位的起始对象，例如“我方一辆犀牛坦克，对方一座苏军哨戒炮”。该入口**只供本地开发自测**，不参与排名或混排计分，也不改变正常比赛路径。

## 配置

### Arena 裁判配置

在 `ArenaConfig` 顶层增加 `initialUnits`：

```json
{
  "rules": "tactical",
  "map": "PCOFDUNE.MAP",
  "bots": {
    "contender": { "kind": "cpp", "path": "../cpp-bots/contestant" }
  },
  "lineup": [
    { "bot": "contender", "side": 0, "waypoint": 0 },
    { "bot": "contender", "side": 8, "waypoint": 1 }
  ],
  "initialUnits": [
    { "seat": 0, "type": "HTNK" },
    { "seat": 1, "type": "NALASR", "x": 82, "y": 54 }
  ],
  "unitCount": 0,
  "shroud": false,
  "fogOfWar": false,
  "seed": 20261222,
  "scenarioSeed": 20261222,
  "intervalFrames": 16,
  "maxFrames": 20000,
  "repeats": 1,
  "trace": "none"
}
```

- `maxFrames` 需要按测试场景放宽。默认或过小的上限会让对局以 `timeout` 结束，而不是分出胜负。例如 400 HP 的犀牛坦克拆 400 HP 的哨戒炮在 `PCOFDUNE.MAP` 上实际用了 1738 帧。
- 提供 `initialUnits` 且未显式写 `unitCount` 时，裁判与主机都按 `unitCount: 0` 处理；显式写了非 0 会被拒绝。
- `lineup` 的席位顺序即 `seat` 索引。若使用 `seats` 直配，`seat` 对应 `seats` 数组顺序。

### 主机配置

纯主机 `ra-arena-vera run/verify` 的 `MatchConfig` 接收同样的字段（camelCase）：

```json
{
  "map": "PCOFDUNE.MAP",
  "seed": 20261222,
  "rules": "tactical",
  "unitCount": 0,
  "seats": [
    { "name": "P1", "country": 0, "color": 0, "startWaypoint": 0 },
    { "name": "P2", "country": 8, "color": 1, "startWaypoint": 1 }
  ],
  "initialUnits": [
    { "seat": 0, "type": "HTNK" },
    { "seat": 1, "type": "NALASR" }
  ]
}
```

### 字段说明

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `seat` | 是 | 从 0 开始的席位索引，对应 `lineup` 或 `seats` 顺序。 |
| `type` | 是 | rulesmd 对象 ID，区分大小写，例如 `HTNK`（犀牛重型坦克）、`NALASR`（苏军哨戒炮）、`SMCV`/`AMCV`（基地车）。 |
| `x`、`y` | 否 | 绝对地图格坐标，必须同时提供；省略时放在该席出生点。范围 0–511。 |
| `facing` | 否 | 朝向 0–255；省略时朝北（0）。 |

起点附近找不到空位时，移动单位会在出生点周围半径 8 格内按环形顺序寻找可放置格；显式给出 `x`/`y` 时只尝试该格，不自动挪位。建筑使用引擎的 `can_place_building_at` 检查地基，移动单位检查地形、占位和可通行区域，规则同正常开局放置。

初始任务：建筑固定 `Guard`；受控席（Bot 席位）的移动单位默认 `Guard`；内置 AI 席的移动单位默认 `AreaGuard`。

## 与正常对局的关系

启用 `initialUnits` 时：

- 取代随机初始部队和额外起始单位，不发放基地车或初始兵力，除非在 `initialUnits` 里显式列出。
- 只允许 `rules: "tactical"`（`full` 模式必须为基地开局，会被拒绝）。
- 只允许 `unitCount: 0`。
- 不能与 `gameMode`/`stockMode`、`defense`、`lobby`、Land Rush、`unverifiedObjective` 同用。
- 暂不支持与 `--live-out` 同用。
- 不进入排名或混排计分。

## 回放与复核

回放顶层会记录 `arena_initial_units`。复核时必须带原配置，让主机按相同顺序重新生成起始对象并逐帧校验：

```powershell
ra-arena-vera verify --config ENGINE_CONFIG --replay REPLAY --ra2-dir GAME_DIR
```

- 不带 `--config` 会报 `replay with initialUnits requires --config`。
- 带 `--config` 时会校验配置里的 `initialUnits` 与回放记录一致，不一致报 `replay does not match expected initialUnits`。
- 主机自测可生成引擎配置并通过 Arena 裁判回放验证，例如：

```powershell
dotnet run --project dotnet/Arena -c Release -- run --config runtime/init-units-smoke/arena.json --out runs/init-units-long
ra-arena-vera verify --config runs/init-units-long/engine/round-1.json --replay runs/init-units-long/replays/round-1.json --ra2-dir GAME_DIR
```

观战器可直接打开这类回放，无需额外配置。加载阶段会解析顶层的 `arena_initial_units`，在恢复开局会话和核对开局哈希前，按同一套构造与放置逻辑重建起始对象，再逐帧校验：

```powershell
.\target\fast\ra-arena-viewer --arena-replay runs/init-units-long/replays/round-1.json --ra2-dir "$env:RA2_DIR"
```

可用 `--replay-capture <绝对路径.png>` 写出末帧 PNG 与哈希校验回执；回执中的 `verification.checked_hashes` 应等于回放 `ticks` 数，`recorded_final_state_hash` 应等于最终哈希。

## 实现位置

| 文件 | 作用 |
| --- | --- |
| `engines/vera/host/src/config.rs` | `InitialUnit` 定义、`MatchConfig.initial_units` 解析和约束校验。 |
| `engines/vera/host/src/initial_units.rs` | 通过 `construct_object_limbo_at_height`、`reveal_constructed_object_at_height`、`mission_assign_exact` 放置对象；建筑和移动单位分别做可放置检查。 |
| `engines/vera/host/src/launch.rs` | 开局加载场景后、记录回放前调用 `initial_units::apply`；抽出 `start_cells` 并给回放复核复用。 |
| `engines/vera/host/src/lib.rs` | 禁止与 live 输出同用；把 `initialUnits` 写入回放。 |
| `engines/vera/host/src/replay.rs` | 读写并核对回放顶层的 `arena_initial_units`；复核时的重建由引擎共享回放加载器完成。 |
| `third_party/vera20k/src/sim/replay/initial_units.rs` | 回放加载阶段按记录重建起始对象：先于恢复开局会话落位，再供观战器和主机复核逐帧校验。 |
| `third_party/vera20k/src/sim/replay/blueprint.rs` | 从回放蓝图按席位顺序读取人类席与 AI 席的起始 waypoint。 |
| `third_party/vera20k/src/sim/replay/player.rs` | `ReplayLog` 解析 `arena_initial_units`，并在 `ReplayPlayback::prepare` 中调用重建。 |
| `third_party/vera20k/src/sim/replay/mod.rs` | 导出 `ArenaInitialUnit` 并挂载回放初始对象模块。 |
| `dotnet/Arena/MatchPlan.cs` | `ArenaConfig.InitialUnits` 定义与裁判侧校验。 |
| `dotnet/Arena/Backends/VeraBackend.cs` | 把 `initialUnits` 透传到每轮的引擎配置。 |
| `docs/matches.md` | 简要说明入口和复核要求。 |

## 已知边界

- 对象类型必须在当前地图的规则集中存在；不存在的 ID 会在开局报错，而不是静默忽略。
- 坐标是地图绝对格，不随席位旋转或换图自适应；换地图时需要重新确认坐标，或省略 `x`/`y` 使用出生点。
- 当前未给 Bot 增加“无基地车开局”的适配逻辑；现有 Bot 若依赖基地车，可在 `initialUnits` 中为其补一个 `SMCV`/`AMCV`，或改用完整模式。淘汰规则仍由引擎正常结算。
- 该入口仅用于数值和微操调试，不要用于正式提交或排名配置。
