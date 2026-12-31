# tank-duel —— VERA20K 上的 1v1 HTNK C++ bot 工作总结

目标：在 Flat25x25 上，P1（本 bot）对阵「只会 attack」的 P2，尽可能提高胜率。
初始条件：随机初始位置（离地图边缘 > 5 格）、双方 L2 距离 ≥ 6 格、8 向朝向随机。
交付物：`runtime/tank-duel/main.cpp` + `bot.json`（本分支 `feature/tank-duel-bot`）。

## 1. 游戏关键数值（由 tank_sim / VERA 实测）

- HP 400，单发伤害 90 → **5 发致死**；射程 1472 lepton（5.75 格）。
- ROF = 65 + jitter(0..2)，实测间隔 65 / 66 / 67 各约 1/3；炮弹飞行 ≈ 11 帧。
- bot 视野每 16 帧（一个 tick）一次：己方/敌方只给**整数格子坐标** + 生命百分比；
  若敌方炮弹正在飞，`enemyProjectiles` 里会出现 `{x,y,z}`（**lepton**，格心 = 格×256+128），
  炮弹只飞 11 帧 < 16 帧，所以**每发最多在一个 tick 边界被看到一次**（约 69% 概率能看到）。
- 指令在 tick 边界生效：`attack`（会自动推进到射程内，停下后开火）、`move`（行军期间不射击）、`wait`（guard，不射击）。
- 静止开火时炮弹无提前量、落点必在目标格 → 必中；目标在移动/急刹时 P2 的提前量可能失准。
  P1 受击后速度 ×0.75（hp<50% 为残血）。

## 2. 当前策略（main.cpp）

**阶段一（hp ≥ 50%）**
- 未对齐（adx>0 且 ady>0）：沿差值较小的坐标轴朝敌方方向 `move`（长度 1/3/5 格）。
- 已对齐（adx==0 或 ady==0）：直接 `attack`（超距时 attack 也会推进并一进射程就开火）。

**阶段二（hp < 50%）**
- 首次看到 hp<50 的 tick 记为 `D`（触发）；用 dx=ex-ux、dy=ey-uy 判方位，按方位执行配方
  （rel = tick − t0，rel ≥ 6 后一直 attack）：
  - E：move S3, wait, attack, attack, move SE3, wait
  - S：move W3, wait, attack, attack, move SW3, wait
  - W：move N3, wait, attack, attack, move NW3, wait
  - N：move NE5, move NE5, attack, attack, move N5, move N5
- 触发时 `t0`（rel=0 的 tick）在 {D, D+1, D+2} 中自适应选择（见 §4）；整局没见过敌弹则回退 D+1。
- 若触发瞬间两车不在同一条坐标轴上（`g_dodge_dir == 0`），不跑配方，直接一直 attack。

设计意图：在某个 16 帧边界上发 `attack` 急刹时，恰好落在 P2 开火后 0~4 帧（δ∈[−4..0]）：
P2 的提前量按 P1 刹车前的速度算，炮弹落点与 P1 实际格偏差 > 溅射半径 → P2 失手。
**只要 P2 前 5 发里失 1 发，P1 就抢先打死它**；否则 P2 先 5 中，P1 输。

## 3. 版本演进与成绩

| 版本 | 改动 | VERA 48 局随机 | 标准 4 格 canon (E/S/W/N) | scen_E 8 局 |
|---|---|---|---|---|
| v0 初始 | 阶段一「对齐且超距」发 `wait`（guard） | 25/48（14 胜 19 负 11 平） | 2/4 | — |
| v1 `658738e` | 阶段一对齐后无条件 `attack` | **33/48（68.75%，33 胜 15 负 0 平）** | 2/4 | 5/8 |
| v2 `69a1650` | 用 `enemyProjectiles` 估相位，t0 自适应 | **36/48（75.0%）** | **4/4** | 6/8 |

换种子复测（同批场景两版各跑一遍）：

| 场景集（各 48 局） | 固定 t0 = D+1（v1） | 自适应 t0（v2） |
|---|---|---|
| seed 2027+777（原批次） | 33/48 | 36/48 |
| seed 31415 | 31/48（17 负） | 34/48（34 胜 13 负 1 平） |
| seed 27182 | 27/48（27 胜 19 负 2 平） | 32/48（32 胜 14 负 2 平） |
| 合计 144 局 | 91/144（63.2%） | **102/144（70.8%）** |

（注：VERA 的 "VERA draw" 是双方同帧互毁，单独计为平，不计入负场。）

Python 引擎（tank_sim，`%TEMP%\ra-tank-harness\pysim_*.py`）上的对应结果：
- 阶段一 wait→attack：48 局 × 5 种子 93/240（39%）→ 168/240（70%），与 VERA 一致。
- 自适应 t0（288 局，seeds 1–6）：固定 D+1 201/288（69.8%）、oracle 222/288（77.1%）、
  只用 tick 边界可见敌弹的可观测版 222/288（77.1%）；模拟丢 30%/50% 观测不降（75.0%/78.5%）。

## 4. 关键发现

### 4.1 52% → 68.75% 的原因

旧版阶段一「已对齐但超距」发 `wait`：这是 Guard 任务，既不射击也不推进；
而 P2 是 attack 任务，会自己贴进射程先开火。由于双方都是 5 发致死，P1 首发落后就是输：
- 例（#02 局）：P2 在 f=61 第一次开火，P1 到 tick7 / f=113 才第一次 `attack` 开火，落后 52 帧；
  之后 P1 发发命中仍被 P2 先打死。统计上 P1 首发的 Δ0 常落后 18~64 帧。
- 改成对齐即 `attack` 后：P1 与 P2 同时进入射程即开火；原先的 11 个「双方同帧互毁」平局也变成了胜利。

### 4.2 相位结构（Python 新版基线，144 局）

令 D = 首次观测 hp<50 的 tick，F4 = P2 第 4 发开火帧，δ = F4 − 16·(t0+2)（刹车边界 B = 16(t0+2)）：

| δ | 胜 / 负 | 胜率 |
|---|---|---|
| −4 ~ 0 | 35 / 3 | 92% |
| 1 ~ 6 | 41 / 12 | 77% |
| ≥ 7 | 5 / 0 | — |
| ≤ −5 | 21 / 27 | 47% |

t0 只能在 {D, D+1, D+2} 里选，B 每 16 帧一个格子；若不知道 P2 的开火相位，就只能赌。
在 δ ≤ −5 的 48 局里输了 27 局——这是当前 30% 负局的主要来源。

### 4.3 用 `enemyProjectiles` 反推 P2 开火帧（v2 的核心）

- 估已飞帧数：d = 炮弹到 P2 格心的距离（lepton）；v ≈ 0.933·⌊√(7.2·D)⌋（D = 两车格距 ×256）；
  已飞 ≈ round(d / v)；F̂ = 当前帧 − 已飞 + 1（+1 是经验偏差修正）。
  实测误差：0 帧 62%，±1 帧 36%，±2 帧 2%。
- 预测下一发：F̂4 = F̂_last + 66·k（取最近的落在当前帧之后的一发；ROF 65/66/67 均匀）。
- 选 t0：在 {D, D+1, D+2} 中挑使 δ̂ = F̂4 − 16(t0+2) 得分最高的：δ̂∈[−4..0] 得 3 分、
  [1..6] 得 2 分、≥7 得 1.5 分、其余 1 分（同分取 |δ̂+2| 最小）。
- 行为特征：触发时大约 1/3 选 t0=D、2/3 选 t0=D+1，D+2 几乎不选；
  由于每发 69% 概率能看到、且一发就能定相位，丢观测不敏感。

### 4.4 已试过但无效的方向（Python 验证均 ≤ 基线）

oracle t0 公式（原公式把边界放到 F4 之前 → δ∈[5,20]，方向反了）；周期性横向移动（dance）；
在边界上转向（turn，转向延迟 14~27 帧且新 move 不打断在途路径）；sync；hp ≤ 55 提前启动；
E 配方 t0+2 的 attack 改成 move SE/SW；attack_move（边走边打）。

## 5. 复现方式（本机 Windows）

构建（staging 目录在 `.gitignore` 的 `runtime/` 下，不提交；`--out` 目录需先删除）：

```powershell
cmd /c "call D:\feng\visual_studio\VC\Auxiliary\Build\vcvars64.bat >nul && python tools\build-cpp-bot.py --bot runtime/tank-duel --out runtime/cpp-bots/tank-duel"
```

评测（临时 harness，未入库；`%TEMP%\ra-tank-harness\harness.py`）：

```powershell
python "$env:TEMP\ra-tank-harness\harness.py" --bot runtime/cpp-bots/tank-duel `
    --scenarios "$env:TEMP\ra-tank-harness\scen_s31415_48.json" --tag mytag [--trace]
```

- 场景集：`scen_canon.json`（E/S/W/N 五格面对面 4 局）、`scen_E.json`（8 局）、
  `scen2027.json` + `scen777.json`（原 48 局）、`scen_s31415_48.json`、`scen_s27182_48.json`（各 48 局）。
- Python 引擎验证脚本：`pysim_p1var.py`（阶段一变体）、`pysim_adapt.py`（oracle 相位/δ 分布）、
  `pysim_obs_adapt.py`（可观测自适应 t0 + 观测丢失模拟）。
- 一个可能有用的观察：VERA 的 view JSON 键名是 camelCase（`enemyProjectiles`），且该键在多数 tick 缺失（不是空数组）。

## 6. 已知限制与后续可做

- 触发残血瞬间若双方不在同一坐标轴（`g_dodge_dir==0`）就不闪避；Python 随机局 96/96 都能对齐，VERA 尚未逐局核查。
- 估计 v 用自身格子坐标算 D（P1 移动时 P2 用提前量瞄准，会带来 ±1~2 帧误差）。
- 若预测来自 2 发以前（k≥2）的观测，ROF 抖动会累积（±2·√k 帧），选 t0 的命中率下降。
- 剩下 12~14 个负局主要是相位没抓准或触发前从未看到敌弹（回退 D+1）。
