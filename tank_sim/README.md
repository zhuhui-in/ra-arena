# tank_sim — Python 1v1 HTNK 帧级仿真器

用纯 Python（标准库）重写的 VERA20K 1v1 坦克帧引擎，用于替代较慢的 `ra-arena-vera` 锁步引擎做快速对局与搜索。逐帧状态与 VERA 对齐（静态对射、8 方向移动、移动中开火、受损减速、近距离互射等场景均 0 mismatch），进程内跑完一局约 10–20 ms。

**支持范围（最小包络）**
- 单位：HTNK 1v1（seat 0 = p1，seat 1 = p2）
- 地图：`Flat25x25` 平地，高度 z = 0
- 指令：`attack`、`wait`、`move <DIR> <1|3|5>`（8 方向，每 16 帧一个决策 tick；缺省指令为 `attack`）

规则细节和逐帧验证记录见 [`HANDOFF.md`](HANDOFF.md)。

## 环境

- Python 3.13（`C:/Users/zhuhu/.workbuddy/binaries/python/versions/3.13.12/python.exe`），无第三方依赖
- 在仓库根目录运行，并设置 `PYTHONPATH` 指向仓库根：

```powershell
cd D:\feng\ra-arena
$env:PYTHONPATH = 'D:\feng\ra-arena'
$py = 'C:\Users\zhuhu\.workbuddy\binaries\python\versions\3.13.12\python.exe'
```

## 命令行用法

```powershell
# 双方静止对射（seed 1，最多 600 帧，实际 277 帧结束）
& $py -m tank_sim --p1 "attack" --p2 "attack" --seed 1 --frames 600

# p1 先向北东走 1 格再攻击；p2 第一 tick 等待，之后默认 attack
& $py -m tank_sim --p1 "move NE 1;attack" --p2 "wait" --seed 1 --frames 600

# 保存结果 JSON 和逐帧轨迹（JSONL）
& $py -m tank_sim --p1 "move E 3;attack" --p2 "attack" --seed 2 --frames 600 --out result.json --trace trace.jsonl
```

常用参数：

| 参数 | 说明 |
| --- | --- |
| `--p1` / `--p2` | 每个决策 tick 一条指令，用 `;` 分隔。支持 `attack`（可简写 `a`）、`wait`（`w`/`none`）、`move NE 1`（方向 `N/NE/E/SE/S/SW/W/NW` 或 `0`–`7`，距离 `1`/`3`/`5`）。省略的 tick 默认 `attack` |
| `--orders` | JSON 文件 `{"p1": [...], "p2": [...]}`，与 `--p1`/`--p2` 二选一 |
| `--seed` | 随机种子（ROF jitter 等 draw），默认 1 |
| `--frames` | 最大帧数，默认 600 |
| `--p1-pos` / `--p2-pos` | 初始位置 `x,y,facingByte`，默认 `13,25,64` / `18,25,192` |
| `--jitter` | 显式指定每发 ROF jitter 序列（如 `0,2,0,1`，两方按各自开火序号取用）；省略时由内置 `SimRng(seed)` 抽取 |
| `--out` | 结果 JSON 输出路径 |
| `--trace` | 逐帧快照 JSONL 输出路径 |
| `--quiet` | 不打印结果 JSON |

输出示例：

```json
{"winner": "p2", "frames": 277, "end_frame": 277, "p1_hp": 0, "p2_hp": 40, "p1_alive": false, "p2_alive": true}
```

## Python API

```python
from tank_sim import Simulation, run_match, parse_sequence

# 方式一：便捷函数，返回 (sim, result)
sim, result = run_match(
    ["move NE 1", "attack"],   # p1 每个 tick 的指令（字符串或 ("move", dir, dist) 元组）
    ["attack"],                # p2
    seed=1,
    max_frames=600,
    trace=None,                # 可选：trace(snapshot) 回调，每帧调用一次
    rof_jitters=None,          # 可选：{0: [...], 1: [...]} 或列表，按 seat 开火序号覆盖 ROF jitter
)

# 方式二：手动逐帧推进（set_orders 接收 parse_order/parse_sequence 解析后的指令）
sim = Simulation(seed=1, p1=(13, 25, 64), p2=(18, 25, 192), max_frames=600)
sim.set_orders(0, parse_sequence(["move NE 1", "attack"]))
sim.set_orders(1, parse_sequence(["attack"]))
snap = sim.step()      # 推进一帧，返回该帧 snapshot
result = sim.run()     # 一直跑到分出胜负或达到 max_frames
```

`snapshot` 结构：

```python
{
  "frame": 42,
  "tanks": [
    {"id": 1, "x": ..., "y": ..., "z": 0, "cell": [cx, cy], "hp": 400, "hp_pct": 100,
     "alive": True, "facing": ..., "barrel": ..., "mission": 1}
  ],
  "projectiles": [[x, y, z], ...],
}
```

`result` 字段：`winner`（`"p1"` / `"p2"` / `"draw"`）、`frames`、`end_frame`（未分胜负为 `None`）、`p1_hp`、`p2_hp`、`p1_alive`、`p2_alive`。每局请新建 `Simulation` 实例。

## 与 VERA 引擎对照

`tank_sim.compare_vera` 会调用 `runtime/tank-sim-oracle/oracle.py` 跑一次真实 VERA 锁步对局，缓存逐帧快照后与 Python 引擎比对坦克格子/血量档位/炮弹位置（16-lepton 桶），并自动从 VERA 观测提取 ROF jitter 注入比对。

```powershell
# 首次运行：调用 VERA 并生成快照缓存（需要已构建 target/release/ra-arena-vera.exe）
& $py -m tank_sim.compare_vera --name cmp_base --p1 attack --p2 attack --seed 1 --frames 600

# 复用已有缓存快照
& $py -m tank_sim.compare_vera --name cmp_base --p1 attack --p2 attack --seed 1 --frames 600 --no-run

# 移动场景（p2 参数传空串表示默认 attack）
& $py -m tank_sim.compare_vera --name cmp_movene --p1 "move NE 1" --p2 "" --seed 1 --frames 600
```

输出 `scenario=... compared=... mismatch_frames=0 categories={'tank': 0, 'hp': 0, 'proj': 0}` 即逐帧一致。注意：1 格距离内同 tick 出膛命中的炮弹不会出现在 VERA 快照里，`compare_vera` 的 jitter 推断只能覆盖可见炮弹；这类场景需显式给 `rof_jitters` 比对。

## 数据文件

`tank_sim/data/` 下的 `sine_table.bin`、`atan_table.bin`、`tracks.json` 为从 VERA20K 规则提取的查表数据，运行时必需，请勿删除。

## 已知简化

- 仅覆盖上述 1v1 / 平地 / 8 方向 Move & Attack 范围；不支持其他单位、地形、建筑、多单位。
- 炮弹无友伤、无出界处理；近距离同格命中按 VERA `near_target` 分支简化。
- `Find_Path` 为简化桩（覆盖直线/单次转向路径）；`retaliate` 射程判断用 `_in_range` 近似。