# RA Arena 观战器

`ra-arena-viewer` 是改造的桌面客户端：**Modified build, based on VERA20K**。请自备与主机相同的零售《尤里的复仇》素材及地图；项目不分发 EA 数据。使用仓库锁定的 Rust 1.98.0，从项目根目录构建：

```powershell
$env:CARGO_TARGET_DIR = Join-Path (Get-Location) 'target'
cargo build --release --locked -p ra-arena-vera
cargo +1.98.0 build --manifest-path third_party/vera20k/Cargo.toml --locked --profile fast -p vera20k --features arena --bin ra-arena-viewer
```

以上设置统一了产物目录。未设置 `CARGO_TARGET_DIR` 时，主机在 `target/release`，观战器在 `third_party/vera20k/target/fast`。以下示例假设各终端已将 `$env:RA2_DIR` 设为零售安装目录。

## 实时观战

先在一个终端启动主机，输出文件须不存在：

```powershell
.\target\release\ra-arena-vera run --config examples/vera-hard-match.json --replay-out match.json --controller scripted --live-out match.jsonl --live-pace realtime
```

等 `match.jsonl` 创建后，在另一个终端启动：

```powershell
.\target\fast\ra-arena-viewer --arena-follow match.jsonl --ra2-dir "$env:RA2_DIR"
```

从帧 0 播放，以记录中的帧率（默认 45 Hz）前进，不跳帧追赶。暂时没有新帧时显示 **Waiting for host…**，镜头和视角仍可操作。收到封口并核对末态后停在最后画面；收到主机错误、管道断开或哈希不符时停止并显示错误。若文件写入者被强制终止而未写错误记录，观战器无法把 EOF 与暂时缺帧区分，此时用 `Esc` 退出。文件与管道细节见[协议](vera-protocol.md#实时回放流p2a)。

## 已完成回放

```powershell
.\target\fast\ra-arena-viewer --arena-replay match.json --ra2-dir "$env:RA2_DIR"
.\target\release\ra-arena-vera verify --replay match.json
```

自定义地图需能从零售安装目录找到，或与回放放在同一目录（也会查找上一级）。JSONL 文件不因封口变成普通 JSON；用 `--arena-follow` 重看 JSONL，用 `--arena-replay` 打开 `--replay-out` 的完整回放。带开发自测 `arena_initial_units` 的回放也会在开局哈希校验前自动重建记录的 frame 0 对象，无需再带主机配置。

`--arena-replay` 可重复传入 `--replay-color 玩家名=色表名`，按回放中的玩家名覆盖显示配色。色表名来自游戏的 `[Colors]`，例如 `Orange` 和 `Green`，两项均不区分 ASCII 大小写。配色只用于渲染，回放文件和模拟校验不变。

```powershell
.\target\fast\ra-arena-viewer --arena-replay match.json --ra2-dir "$env:RA2_DIR" `
  --replay-color claude-opus-5-5=Orange --replay-color gpt-6-2-sol=Green
```

可用 `--arena-replay` 的 `--replay-capture <绝对路径.png>` 诊断末帧。路径须在源码仓库外且文件（包括同名 `.json`）均不存在。观战器用隐藏窗口和 GPU 渲染，写出 1280×960 PNG 与同名 JSON 哈希校验回执后退出。需要指定帧或录制视频时，改用下文的控制模式。

## 自适应 VERA 陪练回放

[安装专用播放器](../engines/vera/adaptive/README.md) 后，新版 `--arena-replay` 根据引擎标记自动转入 `native-vera` 的全图观战。Windows 下按 Esc 或 F10 打开菜单，空格暂停或继续，减号和加号调速。F1 到 F5 分别选择 0.25×、0.5×、1×、2×、4×。该播放器只支持完成后的桌面回放，不支持下方常规播放器的席位切换、配色、实时跟随或脚本控制。

## 操作及限制

| 操作 | 按键 |
| --- | --- |
| 切换视角 | `Tab` 在观察者和人类席位之间轮换；`0` 直接看全图，`1`/`2` 直接看对应人类席位的迷雾视角；内置 AI 席位可用下文的脚本控制选择 |
| 移动镜头 | 方向键、在战场右键拖动、在可用的小地图上点击 |
| 缩放 | 滚轮；中键恢复视距 |
| 退出 | `Esc` 或关闭窗口 |

切换只改变显示，不改命令归属、局内房屋控制或帧哈希。观战器不选中单位，也不能给任何席位下令。

## 脚本控制与离屏渲染（P2b）

制作有片头、字幕和多段镜头的 MP4，请用 Arena 的 [视频导演工具](video.md)；下面是底层 JSONL 控制协议。

```powershell
Get-Content -Encoding UTF8 director.jsonl |
  .\target\fast\ra-arena-viewer --arena-control stdin --offscreen --resolution 1280x720 --ra2-dir "$env:RA2_DIR"
```

可选 `--arena-replay match.json` 在启动时打开回放，返回 `id:null` 的开局回执（之后不必发 `open`）。否则可先查询 `status`，再发 `open`。`--resolution WxH` 默认 1280×960，宽 320–4096、高 240–4096，另受 GPU 尺寸限制。`--offscreen` 复用隐藏窗口与 GPU 纹理，不显示桌面窗口、不需要 swapchain 重绘，但仍需要可运行 winit 和 wgpu 的环境；不是无桌面/无 GPU 的主机模式。不加 `--offscreen` 则显示脚本驱动的窗口，游戏输入仍被屏蔽。

### 传输与命令

请求是 UTF-8 JSON Lines，一行一个对象（最多 64 KiB，LF 或 CRLF），必须有 `id` 和 `cmd`。每条指令按顺序执行，写完结果后 flush：

```jsonl
{"id":1,"ok":true,"result":{"open":false,"offscreen":true}}
{"id":2,"ok":false,"error":{"code":"command_failed","message":"no replay is open"}}
```

`id` 原样回传；不能解析或缺少 `id` 的行用 `null`。未知字段、非法类型等返回 `bad_request`；命令执行失败返回 `command_failed`，载入或回退过程失败可返回 `replay_failed`。错误通常不关闭会话。若 seek 校验失败，重新 `open` 后继续。`stdin` 模式读 stdin、写 stdout，日志不混入协议。Windows 可用 `--arena-control '\\.\pipe\NAME'` 连接调用方预先创建的双向字节模式命名管道，读写同一管道；建议发一条、等一个回执。Unix 可用已创建的 FIFO 替代 stdin，结果仍写 stdout。相对路径以 viewer 工作目录为基准。若将 BGRA 写入另一条命名管道，调用方须先创建管道并在等待控制回执的同时读取像素；否则写入可能阻塞。

| `cmd` | 字段与语义 |
| --- | --- |
| `open` | `replay`：完整 Arena 离线 Skirmish 回放路径；`resolution` 可选 `WxH`。校验并停在帧 0，视角与镜头复位。 |
| `seek` | `frame`：非负 sim 帧号。停在指定帧并返回实际 `state_hash`、`recorded_hash`（16 位十六进制）和 `elapsed_ms`。 |
| `step` | `frames`：有符号整数，相对当前帧跳转；负数回退。校验同 `seek`。 |
| `view` | `player`：`"observer"` 全图、`1`/`2` 按记录的启动席位（包括内置 AI）、或房屋名 / 玩家显示名（ASCII 不区分大小写）。不改变 sim 哈希。 |
| `camera` | `cell:[x,y]` 固定在地图格、`follow_unit:<稳定实体 ID>` 跟随当前在场的实体（消失时回到初始锚点）、`home:true` 回开局镜头、`blend:{"from":[x,y],"to":[x,y],"amount":0.5}` 在两格的世界坐标间插值；四者互斥。可另指定绝对 `zoom`（0.5–4.0）和增量 `pan:[dx,dy]`（世界像素）。改锚点时清除旧 pan，不用墙钟平滑。 |
| `overlay` | `info:bool` 控制状态消息和计时器；`sidebar:bool` 控制侧栏/命令栏，隐藏后战场填满画面。可一起或单独设置，默认两项都开。 |
| `render` | `format:"png"` 写一个 PNG，`path` 不给时用 `arena-frame-<6位帧号>.png`；`format:"raw"` 必须给 `path`，写紧凑 BGRA8（自左向右、自上而下，无头或行填充）到独立文件或已有的二进制管道。回执含 `path`、`frame`、`width`、`height`、`bytes`、`sha256` 和 `elapsed_ms`；`hash:false` 省略 SHA-256。不推进 sim。 |
| `video_meta` | 只读：地图、席位（含名字、开局格 `start`、终局 `score`）、有记录时的赢家席号。锁定时抑制对手开局格和双方分数。 |
| `video_probe` | 仅未锁定的观察者可用：按稳定 ID 排序的在场活实体摘要 `[[id,x,y,hp], ...]`，用于自动导演。 |
| `play` | `fps`（整数 1–240）、`until_frame`（不含）、`out`。路径中含 `{index}` 时，写 PNG 序列（从 `000000` 起）；否则写连续 BGRA8 到一个新文件或已有二进制管道。按回放 `tick_hz` 取样 `start + floor(index × tick_hz / fps)`；可复用或跳过画面，但所有经过的 sim 帧照常推进与校验。最后停在 `until_frame`，返回 `frames_written` 和末态。不是按墙钟播放；I/O 失败时可能留下部分输出。 |
| `status` | 返回是否打开、当前/最后帧、哈希、视角、尺寸及 `presentation_ms` 等。不改变状态。 |
| `quit` | 回执后退出，不要求对端先关闭 stdin 或命名管道；输入关闭也会结束。 |

`--lock-view 1|2` 在打开回放时绑定指定出生席位；拒绝 `view`、`video_probe` 和 `follow_unit`。锁定席位落败时输出黑帧，避免原版战败揭图；不会改变模拟状态。

示例 `director.jsonl`：

```jsonl
{"id":1,"cmd":"open","replay":"match.json","resolution":"1280x720"}
{"id":2,"cmd":"seek","frame":1500}
{"id":3,"cmd":"view","player":1}
{"id":4,"cmd":"camera","cell":[135,80],"zoom":1.25}
{"id":5,"cmd":"render","format":"png","path":"base.png"}
{"id":6,"cmd":"play","fps":30,"until_frame":1650,"out":"video-{index}.png"}
{"id":7,"cmd":"quit"}
```

普通输出文件须不存在，父目录须已创建。例中 45 Hz 回放按 30 fps 导出 100 张 PNG；有 ffmpeg 时可用 `ffmpeg -framerate 30 -i video-%06d.png -c:v libx264 -pix_fmt yuv420p video.mp4`。若改为单个 `out:"video.bgra"`，输入参数是 `-f rawvideo -pixel_format bgra -video_size 1280x720 -framerate 30 -i video.bgra`。

### 确定性、性能与限制

控制模式关闭音频和桌面输入；表现时间使用 `frame × tick_ms`（默认 22 ms），固定视口、相机与指令时序，不使用墙钟驱动 HUD、雷达或战场动画。侧栏余额、雷达开合和电力取稳定值；交互式回放提示由 JSON 回执替代。不播放实时影片、屏幕震荡或需要先前合成画面的全屏超时空效果。依赖合成历史的短暂特效（如电弧或弹道尾迹）仍按同一脚本复现，不保证换一种画面采样顺序也能得到完全一样的特效。逐字节一致性只在同一机器、GPU、驱动、图形后端、软件配置与素材下验证。

向前跳转只推进差量；回退重新载入开局并快速推进到目标，复杂度为场景载入加 `O(目标帧数)` 的无绘制模拟。尚未缓存 `GameSnapshot` 关键帧。经过的记录用正常回放游标逐条校验，目标帧必须有确切哈希；末帧还校验封口与同帧号的终局尾步。仅支持已封口、由 Arena 主机生成的回放；增长流请继续用 `--arena-follow`，不受控制模式影响。裁判与主机不加载渲染器。

实测（Windows / AMD Radeon / Vulkan，`fast` 构建，XMP02T2、960×720）：0→1500 约 5.0–5.8 秒，1500→300（含重新载入）约 4.3–6.1 秒；单张 PNG 约 111–185 ms，30 fps 批量导出 100 张 PNG 约 2.7–4.1 秒（含模拟、GPU 读回、编码和写盘）。这两次运行与回归测试并行，不是独占机器的基准。两次独立进程各输出的 103 张 PNG 和一张 BGRA 逐字节一致；1500→300→1500 后，以同样的视角和镜头渲染，第 1500 帧 PNG 也完全相同。

控制语法、视频取样和表现时钟单测不需要零售素材或 GPU：

```powershell
cargo +1.98.0 test --manifest-path third_party/vera20k/Cargo.toml --locked --profile fast -p vera20k --features arena,test-focus --lib arena_
```
