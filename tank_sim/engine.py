"""Frame-accurate 1v1 HTNK simulator, VERA-aligned frame engine (minimal coverage).

Scope: HTNK vs HTNK on Flat25x25 (z = 0), Attack / Move (8 dirs, dist 1/3/5) /
Wait orders committed every 16 binary frames.

Frame timing (VERA convention):
  * internal ``bf`` starts at 0.  Step k processes frame ``now = k`` and the
    returned snapshot is labelled frame ``k + 1`` (i.e. the state after the
    frame whose logic ran at binary frame ``k``).
  * per frame, for each living tank in seat order (p1, p2):
      promote(missions) -> AI counter / clear passive -> dispatch foot mission
      -> passive acquire step -> Foot AI tail (clear idle latch)
      -> drive locomotor (Process_Movement + track paid loop)
      -> fire visit (Fire_At_Target then Facing_Update/apply)
      -> promote_one
  * end of frame: ``now % 16 == 0`` commits player commands, then every shell
    advances one ballistic step.  Then bf += 1.
"""
from __future__ import annotations

import heapq
import json
import math
import os
import struct

from . import ballistics as bl
from . import constants as C
from . import native as nm
from .rng import SimRng

_DATA_DIR = os.path.join(os.path.dirname(__file__), "data")
with open(os.path.join(_DATA_DIR, "tracks.json"), encoding="utf-8") as _tf:
    _TRACKDATA = json.load(_tf)
TURN_TRACKS = _TRACKDATA["turn_tracks"]
RAW_TRACKS = _TRACKDATA["tracks"]  # str(raw_index) -> [[x, y, facing], ...]

_TERMINAL_FACING = C.TERMINAL_FACING


def _f64(bits: int) -> float:
    return struct.unpack("<d", struct.pack("<Q", bits & 0xFFFFFFFFFFFFFFFF))[0]


STOP_FRACTION = _f64(C.STOP_FRACTION_BITS)
RESIDUAL_RECIP = _f64(C.RESIDUAL_RECIP_BITS)
TERMINAL_RECIP = _f64(C.TERMINAL_RECIP_BITS)


def _f32(x: float) -> float:
    return struct.unpack("<f", struct.pack("<f", float(x)))[0]


# PathFinding (VERA20K / gamemd corridor A*) constants for an open,
# single-layer flat map.  The ordinal tiebreaks are the float32 constants at
# 0x0081872C; the heap priority weights Chebyshev distance by 9/8, while the
# paid step cost stays 1 + direction tiebreak.
_DIR_TIEBREAK = tuple(
    struct.unpack("<f", struct.pack("<I", bits))[0]
    for bits in (
        0x3A83126F, 0x3BA3D70A, 0x3B03126F, 0x3BC49BA6,
        0x3B449BA6, 0x3BE56042, 0x3B83126F, 0x3C03126F,
    )
)
_CORRIDOR_WEIGHT = 1.125
_CORRIDOR_TURN_COST = 1.0 / 16.0
_CORRIDOR_POSITIONING_RADIUS = 8

# ApproachTarget ring search (HTNK: WEAPON_RANGE 1472 -> internal range 1344;
# search radius 1164, one further ring every -256 while radius > 204).
_APPROACH_ACCEPT_RANGE = 1344
# VERA's StopWhenInRange gate admits the approach stop slightly before the
# firing range check (trace: center distance 1486 still stops on frame 17 while
# the first shot at 1462 is frame 18; WEAPON_RANGE is 1472).  Keep the firing
# check exact and model that approach-stop leeway separately.
_STOP_WHEN_IN_RANGE_SLACK = 16
_APPROACH_RADII = (1164, 908, 652, 396)
_APPROACH_OFFSETS = (
    0, 1, -1, 2, -2, 3, -3, 4, -4, 5, -5, 6, -6, 8, -8,
    16, -16, 24, -24, 32, -32, 48, -48, 64, -64,
)
_CELL_SEARCH_BOUND = 64


def _cell_in_map(cx: int, cy: int) -> bool:
    """MapClass::In_Bounds diamond for Size=0,0,25,25."""
    if cx < 0 or cy < 0:
        return False
    near = C.MAP_W
    far = C.MAP_W + C.MAP_H * 2
    return near < cx + cy <= far and abs(cx - cy) < near


def i16(x: int) -> int:
    return nm.i16(x)


def _trunc_div(a: int, b: int) -> int:
    q = abs(a) // abs(b)
    return -q if (a < 0) != (b < 0) else q


def _trunc(x: float) -> int:
    return int(x)


def cell_of(p) -> tuple:
    return (int(p[0]) // C.CELL, int(p[1]) // C.CELL)


def _cell(x: int, y: int) -> tuple:
    return (x // C.CELL, y // C.CELL)


def _signed16(w: int) -> int:
    return i16(w & 0xFFFF)


class Facing:
    """VERA FacingClass port (timer-based 16-bit facing interpolator)."""

    __slots__ = ("current", "prev", "start_frame", "duration_frames", "rot_per_frame")

    def __init__(self, word: int, rate: int = C.ROT_RATE):
        self.current = word & 0xFFFF
        self.prev = self.current
        self.start_frame = None
        self.duration_frames = 0
        self.rot_per_frame = rate & 0xFFFF

    def destination(self) -> int:
        return self.current

    def _remaining(self, frame: int) -> int:
        if self.start_frame is None:
            return 0
        if frame < self.start_frame:
            return self.duration_frames
        elapsed = frame - self.start_frame
        if elapsed >= self.duration_frames:
            return 0
        return self.duration_frames - elapsed

    def set(self, target: int, frame: int) -> bool:
        target &= 0xFFFF
        if target == self.current:
            return False
        if _signed16(self.rot_per_frame) > 0:
            self.prev = self.current_at(frame)
        else:
            self.prev = self.current
        self.current = target
        if _signed16(self.rot_per_frame) > 0:
            diff = _signed16((self.current - self.prev) & 0xFFFF)
            self.duration_frames = abs(diff) // self.rot_per_frame
            self.start_frame = frame
        return True

    def snap(self, target: int, frame: int) -> bool:
        target &= 0xFFFF
        animated = self.current_at(frame)
        if animated == target:
            self.start_frame = frame
            self.duration_frames = 0
            return False
        self.current = target
        self.prev = target
        self.start_frame = frame
        self.duration_frames = 0
        return True

    def current_at(self, frame: int) -> int:
        if _signed16(self.rot_per_frame) <= 0:
            return self.current
        remaining = self._remaining(frame)
        if remaining == 0:
            return self.current
        diff = _signed16((self.current - self.prev) & 0xFFFF)
        steps = abs(diff) // self.rot_per_frame
        if steps <= 0:
            return self.current
        per_step = _trunc_div(diff, steps)
        delta = per_step * remaining
        return (self.current - delta) & 0xFFFF

    def is_rotating(self, frame: int) -> bool:
        if _signed16(self.rot_per_frame) <= 0:
            return False
        return self._remaining(frame) != 0


class Shell:
    """Flying 120mm shell: integer-truncated position + persistent binary64 velocity."""

    __slots__ = ("owner", "pos", "velocity", "target", "speed", "pitch", "alive", "launch_target")

    def __init__(self, owner, pos, velocity, target=None, speed=0, pitch=0, launch_target=None):
        self.owner = owner  # seat
        self.pos = [float(pos[0]), float(pos[1]), float(pos[2])]
        self.velocity = [velocity[0], velocity[1], velocity[2]]
        self.target = target
        self.speed = speed
        self.pitch = pitch
        self.launch_target = launch_target
        self.alive = True


class Tank:
    def __init__(self, seat: int, x: int, y: int, facing_byte: int, eid: int):
        self.seat = seat
        self.id = eid
        self.x = int(x) * C.CELL + C.HALF_CELL
        self.y = int(y) * C.CELL + C.HALF_CELL
        self.z = 0
        self.hp = C.STRENGTH
        self.alive = True
        self.body = Facing((facing_byte & 0xFF) << 8, C.ROT_RATE)
        self.barrel = Facing((facing_byte & 0xFF) << 8, C.TURRET_RATE)
        # mission state
        self.mission_current = C.MISSION_GUARD
        self.mission_suspended = C.MISSION_NONE
        self.mission_queued = C.MISSION_NONE
        self.mission_bypass = 0
        self.mission_start_frame = 0
        self.ai_counter = 0
        self.dispatch_timer = (0, 0)  # (start, duration)
        # targeting
        self.attack_target = None  # Tank or None
        self.passively_acquired = False
        self.scan_timer = (0, C.PASSIVE_SCAN_DELAY)
        self.last_scan_frame = 0
        self.rearm_start = 0
        self.rearm_dur = 0
        self.last_fire_frame = C.DEFAULT_LAST_FIRE_FRAME
        self.turret_rotation_latch = False
        self.foot_idle_entry_latch = False
        # navigation
        self.navcom = None  # None or ("cell", cx, cy)
        self.track_dest = None  # None or (x, y, z)
        self.path = []  # remaining direction words
        # drive track progress
        self.turn_index = -1
        self.cursor = -1
        self.reversed = False
        self.residual = 0
        self.valid = False
        self.drive_dest = None  # VERA locomotor track_destination (set by Move_To/fresh head)
        self.head = None  # None or (x, y, z)
        self.track_turn_latched = False
        self.applied = 0.0  # f32 speed fraction published by fresh arm
        self.tgt_fraction = 0.0  # VERA locomotor track_target_fraction
        self.tgt_apply_next = False
        # bookkeeping
        self.shot_count = 0
        self.fired_this_frame = False

    # -- convenience -----------------------------------------------------
    @property
    def cell(self):
        return _cell(self.x, self.y)

    def coord(self):
        return (self.x, self.y, self.z)


class Simulation:
    def __init__(self, seed=C.DEFAULT_SEED, p1=(None, None, None), p2=(None, None, None),
                 max_frames=600, rof_jitters=None):
        p1 = tuple(C.DEFAULT_P1 if p1 is None else p1)
        p2 = tuple(C.DEFAULT_P2 if p2 is None else p2)
        p1 = tuple(C.DEFAULT_P1[i] if p1[i] is None else p1[i] for i in range(3))
        p2 = tuple(C.DEFAULT_P2[i] if p2[i] is None else p2[i] for i in range(3))
        self.max_frames = max_frames
        self.rng = SimRng(seed)
        self.rof_jitters = rof_jitters
        # mission-dispatch / scan jitter overrides (optional, for debugging)
        self.mission_jitters = None
        self.scan_jitters = None
        # Optional per-seat VERA draw sequences in call order (debug injection).
        self.draw_overrides = None
        self.draw_sequences = None
        self.draw_override_misses = []
        # VERA's approach path is prepared in the pre-move pass and becomes
        # the active navcom one frame later (verified against the frame-by-frame
        # south/north trace).
        self.path_delay_frames = 1
        self._pending_paths = []
        self.bf = 0
        self.frame = 0  # snapshot frame label (bf after the step)
        self.tanks = [Tank(0, p1[0], p1[1], p1[2], 2), Tank(1, p2[0], p2[1], p2[2], 3)]
        self.shells = []
        self.orders = [[], []]
        self.end_frame = None
        self.determined_winner = None

    # ------------------------------------------------------------------ API
    def set_orders(self, seat: int, orders):
        if isinstance(orders, tuple) and len(orders) == 3 and orders[0] == "move":
            # single parsed move order tuple ("move", dir, dist)
            orders = [orders]
        self.orders[seat] = list(orders)

    def _order_for_tick(self, seat: int, tick: int):
        seq = self.orders[seat]
        if tick < len(seq):
            o = seq[tick]
            if o is not None:
                return o
        return "attack"

    def opponent(self, tank: Tank):
        return self.tanks[1 - tank.seat]

    # ------------------------------------------------------- small helpers
    def _draw(self, low: int, high: int, seat: int = None, frame: int = None) -> int:
        if self.draw_sequences is not None and seat is not None:
            q = self.draw_sequences.get(seat)
            if q:
                return q.pop(0)
            self.draw_override_misses.append((seat, frame, low, high))
        if self.draw_overrides is not None and seat is not None and frame is not None:
            q = self.draw_overrides.get((seat, frame))
            if q:
                return q.pop(0)
            self.draw_override_misses.append((seat, frame, low, high))
        return self.rng.next_range_u32_inclusive(low, high)

    def _publish_fresh_speed(self, tank: Tank):
        tank.applied = C.DAMAGED_SPEED_FACTOR if tank.hp <= C.STRENGTH // 2 else 1.0
        tank.tgt_fraction = 1.0

    def _current_speed_leptons(self, tank: Tank) -> int:
        return nm.ftol(float(C.SPEED_BUDGET) * tank.applied)

    def _owner_current_speed(self, tank: Tank) -> int:
        # Foot4DB1A0: trunc(15 * applied speed fraction); stays 0 until the
        # fresh track arm publishes the fraction.
        return nm.ftol(float(C.SPEED_BUDGET) * tank.applied)

    # --------------------------------------------------------------- movement
    def _motion_state(self, tank: Tank) -> bool:
        if tank.drive_dest is not None:
            return True
        if tank.head is not None and (tank.head[0] != tank.x or tank.head[1] != tank.y):
            return True
        return False

    def _is_really_moving(self, tank: Tank) -> bool:
        return self._motion_state(tank) or bool(tank.path)

    def _path_word(self, tank: Tank, i: int):
        if 0 <= i < len(tank.path):
            return tank.path[i]
        return None

    def _enter_idle_mode(self, tank: Tank, now: int):
        if tank.foot_idle_entry_latch:
            return False
        tank.foot_idle_entry_latch = True
        # selection.queued_mission(): armed HTNK unit -> Guard / Attack; an
        # already queued mission (e.g. Attack) is not overwritten.
        if tank.mission_queued == C.MISSION_NONE:
            self._mission_queue(tank, C.MISSION_GUARD)
        return False

    def _mission_queue(self, tank: Tank, mid: int):
        if tank.mission_current == mid and tank.mission_queued in (mid, C.MISSION_NONE):
            return
        tank.mission_queued = mid

    def _assign_destination_cell(self, tank: Tank, cx: int, cy: int):
        delay = getattr(self, "path_delay_frames", 0)
        if delay > 0:
            self._pending_paths.append((self.bf + delay, tank, cx, cy))
            return
        self._install_destination_cell(tank, cx, cy)

    def _install_destination_cell(self, tank: Tank, cx: int, cy: int):
        tank.navcom = ("cell", cx, cy)
        tank.track_dest = (cx * C.CELL + C.HALF_CELL, cy * C.CELL + C.HALF_CELL, 0)
        # Foot Set_Destination_Internal -> Drive Move_To publishes the
        # locomotor destination immediately.
        tank.drive_dest = tank.track_dest
        cur = cell_of((tank.x, tank.y))
        # A new Find_Path installs a fresh direction queue.  The currently
        # active track arm keeps its head/turn progress until it completes.
        tank.path = self._path_words(cur, (cx, cy), tank)

    @staticmethod
    def _straight_path_words(cur, dest):
        dx = dest[0] - cur[0]
        dy = dest[1] - cur[1]
        sx = (dx > 0) - (dx < 0)
        sy = (dy > 0) - (dy < 0)
        words = []
        diag = min(abs(dx), abs(dy))
        if diag:
            d = C.DIRECTION_DELTAS.index((sx, sy))
            words.extend([d] * diag)
        rx = abs(dx) - diag
        ry = abs(dy) - diag
        if rx:
            words.extend([C.DIRECTION_DELTAS.index((sx, 0))] * rx)
        if ry:
            words.extend([C.DIRECTION_DELTAS.index((0, sy))] * ry)
        return words

    def _find_path_words(self, start, goal, blocked):
        """VERTICAL-slice corridor A* on the open Flat25x25 diamond.

        Simplified from VERA20K's Find_Path for a single ground-layer HTNK:
        no bridges/tubes, close-on-generation parent storage, 1 + direction
        tiebreak edge cost, WIDEN priority g + 9/8 Chebyshev distance, and
        the turn penalty when the straight favour applies (>8 cells).
        """
        if start == goal:
            return []
        if not _cell_in_map(goal[0], goal[1]):
            return self._straight_path_words(start, goal)
        if not _cell_in_map(start[0], start[1]):
            return self._straight_path_words(start, goal)

        favor_straight = (
            max(abs(goal[0] - start[0]), abs(goal[1] - start[1]))
            > _CORRIDOR_POSITIONING_RADIUS
        )

        def priority(g: float, cell) -> float:
            direct = max(abs(goal[0] - cell[0]), abs(goal[1] - cell[1]))
            return _f32(g + _f32(float(direct) * _CORRIDOR_WEIGHT))

        # closed[(x,y)] = (g, parent, direction_from_parent); write-once.
        closed = {(start[0], start[1]): (0.0, None, -1)}
        heap = []
        seq = 0

        def push_open(node):
            nonlocal seq
            seq += 1
            heapq.heappush(heap, (node[0], seq, node))

        def offer_child(held, child):
            if held is None:
                return child
            if child[0] < held[0]:
                push_open(held)
                return child
            push_open(child)
            return held

        def next_node(held):
            if held is None:
                if not heap:
                    return None
                return heapq.heappop(heap)[2]
            if heap and heap[0][0] <= held[0]:
                root = heapq.heappop(heap)[2]
                push_open(held)
                return root
            return held

        cur = (priority(0.0, start), start[0], start[1], 0.0, -1)

        while cur is not None:
            _, cx, cy, cur_g, pdir = cur
            held = None
            for d, (dx, dy) in enumerate(C.DIRECTION_DELTAS):
                nx = cx + dx
                ny = cy + dy
                if not _cell_in_map(nx, ny):
                    continue
                key = (nx, ny)
                if key in closed:
                    # Close-on-generation: a cell keeps its first parent/g.
                    continue
                if key in blocked:
                    continue
                edge = _f32(1.0 + _DIR_TIEBREAK[d])
                if favor_straight and pdir >= 0 and pdir != d:
                    edge = _f32(edge + _CORRIDOR_TURN_COST)
                g = _f32(cur_g + edge)
                f = priority(g, key)
                closed[key] = (g, (cx, cy), d)
                if key == goal:
                    words = []
                    cell = goal
                    while cell != start:
                        _, parent, direction = closed[cell]
                        words.append(direction)
                        cell = parent
                    words.reverse()
                    return words
                held = offer_child(held, (f, nx, ny, g, d))
            cur = next_node(held)
        return self._straight_path_words(start, goal)

    def _path_words(self, cur, dest, tank: Tank = None):
        if cur == dest:
            return []
        blocked = set()
        if tank is not None:
            for other in self.tanks:
                if other is tank or not other.alive:
                    continue
                blocked.add(other.cell)
        return self._find_path_words(
            (int(cur[0]), int(cur[1])), (int(dest[0]), int(dest[1])), blocked
        )

    def _navcom_stop(self, tank: Tank, now: int):
        tank.navcom = None
        tank.track_dest = None
        tank.drive_dest = None
        tank.path = []
        if tank.mission_current == C.MISSION_MOVE:
            self._enter_idle_mode(tank, now)

    def _track_move_to(self, tank: Tank):
        if tank.navcom is None:
            return
        cx, cy = tank.navcom[1], tank.navcom[2]
        tank.track_dest = (cx * C.CELL + C.HALF_CELL, cy * C.CELL + C.HALF_CELL, 0)
        tank.drive_dest = tank.track_dest
        if not tank.path:
            tank.path = self._path_words(cell_of((tank.x, tank.y)), (cx, cy), tank)

    # ------------------------------------------------------------ track data
    def _selected_raw(self, tank: Tank):
        ti = tank.turn_index
        if ti < 0 or ti >= len(TURN_TRACKS):
            return None
        turn = TURN_TRACKS[ti]
        raw = turn["short_track"] if tank.reversed else turn["normal_track"]
        if raw == 0 or str(raw) not in RAW_TRACKS:
            return None
        return raw, turn

    @staticmethod
    def _raw_point(raw: int, cursor: int):
        pts = RAW_TRACKS[str(raw)]
        if cursor < 0:
            return None
        if cursor < len(pts):
            p = pts[cursor]
            return (int(p[0]), int(p[1]), int(p[2]))
        if cursor == len(pts):
            tf = _TERMINAL_FACING[raw] if raw < len(_TERMINAL_FACING) else 0
            return (0, 0, tf)
        return None

    @staticmethod
    def _transform_point(x: int, y: int, facing: int, flags: int):
        tx, ty, tf = x, y, facing
        if flags & 1:
            tx, ty = ty, tx
            tf = (-tf - 0x40) & 0xFF
        if flags & 2:
            tx = -tx
            tf = (-tf) & 0xFF
        if flags & 4:
            ty = -ty
            tf = (-tf - 0x80) & 0xFF
        return tx, ty, tf

    @staticmethod
    def _fresh_turn_index(direction: int, second: int) -> int:
        d = direction & 7
        s = second & 7
        idx = d * 8 + s
        if TURN_TRACKS[idx]["normal_track"] == 0:
            idx = d * 8 + d
        return idx

    @staticmethod
    def _normalize_second(direction: int, second: int) -> int:
        if second < 0 or second >= 8:
            return direction
        return second

    def _fresh_arm_second(self, tank: Tank, direction: int):
        second = self._path_word(tank, 1)
        if second is None:
            dest = tank.track_dest
            if dest is not None:
                dist = nm.ftol(nm.sqrt_approx(float(
                    (dest[0] - tank.x) * (dest[0] - tank.x)
                    + (dest[1] - tank.y) * (dest[1] - tank.y)
                    + (dest[2] - tank.z) * (dest[2] - tank.z))))
                if dist > 0x200:
                    # Find_Path stub: regenerate straight words toward the destination cell.
                    if tank.navcom is not None and tank.navcom[0] == "cell":
                        tank.path = self._path_words(
                            cell_of((tank.x, tank.y)),
                            (tank.navcom[1], tank.navcom[2]),
                            tank,
                        )
                        second = self._path_word(tank, 1)
            return second
        return second

    def _track_fresh_arm(self, tank: Tank, direction: int, now: int):
        if direction == C.TUBE_STEP_DIRECTION:
            return False
        ddx, ddy = C.LEPTON_DELTAS[direction & 7]
        candidate = (tank.x + ddx, tank.y + ddy, tank.z)
        want = ((direction & 7) << 13) & 0xFFFF
        if tank.body.current_at(now) != want:
            tank.body.set(want, now)
            return False
        # accept
        self._publish_fresh_speed(tank)
        tank.drive_dest = candidate
        second = self._fresh_arm_second(tank, direction)
        second_n = self._normalize_second(direction, -1 if second is None else second)
        turn_index = self._fresh_turn_index(direction, second_n)
        tank.turn_index = turn_index
        tank.reversed = False
        tank.cursor = 0
        flags = TURN_TRACKS[turn_index]["flags"]
        two_node = bool(flags & C.TURN_TRACK_TURNS_FLAG)
        if not two_node:
            tank.head = candidate
            tank.valid = True
            tank.path = tank.path[1:] if tank.path else []
        else:
            ddx2, ddy2 = C.LEPTON_DELTAS[second_n & 7]
            tank.head = (candidate[0] + ddx2, candidate[1] + ddy2, candidate[2])
            tank.valid = True
            tank.path = tank.path[2:] if len(tank.path) >= 2 else []
        return False

    def _track_place(self, tank: Tank, x: int, y: int, now: int, facing=None):
        tank.x = int(x)
        tank.y = int(y)
        if facing is not None:
            tank.body.snap((facing & 0xFF) << 8, now)

    def _track_reached_destination(self, tank: Tank) -> bool:
        if tank.navcom is None or tank.navcom[0] != "cell":
            return False
        if cell_of((tank.x, tank.y)) != (tank.navcom[1], tank.navcom[2]):
            return False
        if tank.track_dest is not None:
            if abs(tank.z - tank.track_dest[2]) >= C.REACH_VERTICAL_TOLERANCE:
                return False
        return True

    def _process_movement(self, tank: Tank, now: int) -> bool:
        head_dir = self._path_word(tank, 0)
        moving = self._motion_state(tank)
        if not moving and head_dir is None:
            if tank.mission_current == C.MISSION_MOVE:
                self._enter_idle_mode(tank, now)
                return True
            return False
        if tank.track_dest is None:
            return False
        if head_dir is not None:
            self._track_fresh_arm(tank, head_dir, now)
            return False
        # no queued word: no-queue arm (Find_Path fallback, stubbed)
        if not self._is_really_moving(tank):
            return False
        if tank.navcom is not None and tank.navcom[0] == "cell":
            tank.path = self._path_words(
                cell_of((tank.x, tank.y)),
                (tank.navcom[1], tank.navcom[2]),
                tank,
            )
            head = self._path_word(tank, 0)
            if head is not None:
                self._track_fresh_arm(tank, head, now)
        return False

    def _process_active_locomotor(self, tank: Tank, now: int):
        if not tank.alive:
            return
        if tank.tgt_apply_next:
            tank.applied = tank.tgt_fraction
            tank.tgt_apply_next = False
        active = tank.valid and tank.turn_index != -1
        if not active:
            if tank.navcom is not None and tank.navcom[0] == "cell" \
                    and cell_of((tank.x, tank.y)) == (tank.navcom[1], tank.navcom[2]):
                self._navcom_stop(tank, now)
                return
            if tank.mission_current == C.MISSION_GUARD and not tank.valid \
                    and tank.track_dest is not None \
                    and tank.track_dest[0] == tank.x and tank.track_dest[1] == tank.y:
                self._navcom_stop(tank, now)
                return
            rotating = tank.body.is_rotating(now)
            completed = tank.track_turn_latched and not rotating
            tank.track_turn_latched = rotating
            if rotating:
                return
            if completed:
                pass  # per_cell(TurnComplete): no state impact for HTNK on flat ground
            moving = self._motion_state(tank)
            if tank.mission_current == C.MISSION_GUARD and not moving:
                return
            if not moving and self._path_word(tank, 0) is None:
                if tank.navcom is not None:
                    self._track_move_to(tank)
                return
            out = self._process_movement(tank, now)
            if out:
                return
        if not tank.alive:
            return
        # paid track loop
        if not (tank.valid and tank.turn_index != -1):
            return
        fresh_budget = self._current_speed_leptons(tank)
        self._run_track_points(tank, fresh_budget, now)

    def _run_track_points(self, tank: Tank, fresh_budget: int, now: int):
        budget = tank.residual + fresh_budget
        while budget > C.POINT_COST:
            sel = self._selected_raw(tank)
            if sel is None:
                return
            raw, turn = sel
            pt = self._raw_point(raw, tank.cursor)
            if pt is None:
                break
            terminal = (tank.cursor != 0 and pt[0] == 0 and pt[1] == 0) \
                or (tank.cursor == len(RAW_TRACKS[str(raw)]))
            if terminal:
                budget -= C.POINT_COST
                stored_head = tank.head
                cur = (tank.x, tank.y)
                if stored_head is not None:
                    dist = abs(stored_head[0] - cur[0]) + abs(stored_head[1] - cur[1])
                else:
                    dist = 0
                frac = nm.store_f64(nm.mul(float(dist), TERMINAL_RECIP))
                adj = nm.store_f64(nm.mul(nm.sub(1.0, frac), float(C.POINT_COST)))
                budget += nm.ftol(adj)
                if stored_head is not None:
                    self._track_place(tank, stored_head[0], stored_head[1], now, facing=None)
                tank.head = None
                tank.valid = False
                tank.turn_index = -1
                tank.cursor = 0
                tank.reversed = False
                tank.applied = 0.0
                reached = self._track_reached_destination(tank)
                if reached or tank.navcom is None:
                    tank.track_dest = None
                    tank.drive_dest = None
                if reached:
                    tank.navcom = None
                    tank.path = []
                    if tank.mission_current == C.MISSION_MOVE:
                        self._enter_idle_mode(tank, now)
                # track_navigation_idles
                if tank.navcom is None and tank.attack_target is None:
                    self._enter_idle_mode(tank, now)
                # VERA chains straight into the next fresh track within the
                # same pass only when the next waypoint direction is already
                # faced; a needed body turn starts on the following frame.
                if not reached and tank.track_dest is not None and tank.alive:
                    nxt = self._path_word(tank, 0)
                    if nxt is not None and nxt != C.TUBE_STEP_DIRECTION:
                        want = ((nxt & 7) << 13) & 0xFFFF
                        if tank.body.current_at(now) == want:
                            self._process_movement(tank, now)
                            if tank.valid and tank.turn_index != -1:
                                continue
                    # VERA's retry Process_Track admission refuses the retired
                    # selector and clears the (possibly negative) residual.
                    tank.residual = 0
                    budget = 0
                break
            budget -= C.POINT_COST
            flags = turn["flags"]
            tx, ty, tf = self._transform_point(pt[0], pt[1], pt[2], flags)
            head = tank.head if tank.head is not None else (tank.x, tank.y, tank.z)
            nx = head[0] + tx
            ny = head[1] + ty
            self._track_place(tank, nx, ny, now, facing=None)
            tank.body.snap((tf & 0xFF) << 8, now)
            tank.cursor += 1
        tank.residual = budget
        self._residual_step(tank, now)

    def _residual_step(self, tank: Tank, now: int):
        res = tank.residual
        if res < 1:
            return
        sel = self._selected_raw(tank)
        if sel is None:
            return
        raw, turn = sel
        pt = self._raw_point(raw, tank.cursor)
        if pt is None:
            return
        if tank.cursor != 0 and pt[0] == 0 and pt[1] == 0:
            return
        flags = turn["flags"]
        tx, ty, tf = self._transform_point(pt[0], pt[1], pt[2], flags)
        head = tank.head if tank.head is not None else (tank.x, tank.y, tank.z)
        full = (head[0] + tx, head[1] + ty)
        delta = [full[0] - tank.x, full[1] - tank.y, 0]
        factor = nm.f32(nm.mul(float(res), RESIDUAL_RECIP))
        scaled = self._interpolate([0, 0, 0], delta, factor)
        interp = (tank.x + scaled[0], tank.y + scaled[1])
        c_cur = _cell(tank.x, tank.y)
        c_int = _cell(interp[0], interp[1])
        c_full = _cell(full[0], full[1])
        if c_int == c_cur or c_int == c_full:
            chosen = interp
        elif res > 3:
            chosen = full
        else:
            chosen = (tank.x, tank.y)
        self._track_place(tank, chosen[0], chosen[1], now, facing=None)

    @staticmethod
    def _interpolate(first, second, factor):
        inv = nm.store_f64(nm.sub(1.0, factor))
        out = []
        for a, b in zip(first, second):
            v = nm.add(nm.mul(float(a), inv), nm.mul(float(b), factor))
            out.append(nm.ftol(v))
        return out

    # ------------------------------------------------------------- missions
    def _is_moving_now(self, tank: Tank, now: int) -> bool:
        # VERA LocomotorReadyState::is_moving_now for Drive:
        # turning_active || (slot_moving && head_to_nonnull && owner_speed > 0)
        if tank.body.is_rotating(now):
            return True
        if not self._motion_state(tank):
            return False
        if tank.head is None:
            return False
        return self._current_speed_leptons(tank) > 0

    def _promote(self, tank: Tank, now: int):
        q = tank.mission_queued
        if q == C.MISSION_NONE:
            return False
        if q != C.MISSION_ENTER:
            if tank.mission_current in (C.MISSION_STICKY, C.MISSION_RESCUE):
                return False
            if self._is_moving_now(tank, now):
                if tank.mission_current != C.MISSION_GUARD \
                        and not (tank.mission_current == C.MISSION_ATTACK and tank.attack_target is None) \
                        and tank.mission_bypass == 0:
                    return False
        tank.mission_current = q
        tank.mission_queued = C.MISSION_NONE
        tank.mission_bypass = 0
        tank.ai_counter = 0
        tank.mission_start_frame = now
        tank.dispatch_timer = (now, 0)
        return True

    def _dispatch_due(self, tank: Tank, now: int) -> bool:
        start, dur = tank.dispatch_timer
        return now >= start + dur

    def _in_range(self, tank: Tank, target: Tank) -> bool:
        if target is None or not target.alive:
            return False
        d = self._distance_3d((tank.x, tank.y, tank.z), (target.x, target.y, target.z))
        return d <= C.WEAPON_RANGE

    def _in_stop_when_in_range(self, tank: Tank, target: Tank) -> bool:
        """ApproachTarget.StopWhenInRange gate (slightly wider than firing)."""
        if target is None or not target.alive:
            return False
        d = self._distance_3d((tank.x, tank.y, tank.z), (target.x, target.y, target.z))
        return d <= C.WEAPON_RANGE + _STOP_WHEN_IN_RANGE_SLACK

    @staticmethod
    def _distance_3d(a, b) -> int:
        dx = float(a[0] - b[0])
        dy = float(a[1] - b[1])
        dz = float(a[2] - b[2])
        return nm.ftol(nm.sqrt_approx(float(dx * dx + dy * dy + dz * dz)))

    def _dir_to(self, tank: Tank, target: Tank) -> int:
        return nm.facing16_from_delta(target.x - tank.x, target.y - tank.y)

    def _facing_step_world_xy(self, x: int, y: int, facing_word: int, radius: int):
        # direction byte 0=N, 64=E, 128=S, 192=W; x=east, y=south.
        angle = (facing_word & 0xFFFF) * (2.0 * math.pi / 65536.0)
        nx = int(x + radius * math.sin(angle))
        ny = int(y - radius * math.cos(angle))
        return nx, ny

    def _approach_cell(self, tank: Tank, target: Tank):
        """ApproachTarget ring-cell choice (flat map, HTNK range constants).

        VERA walks radii 1164, 908, 652, 396 and angular offsets around the
        facing from the target toward the attacker, accepting the first clear
        in-map cell whose center is within the internal 1344-lepton range.
        """
        tx, ty = target.x, target.y
        facing = nm.facing16_from_delta(tank.x - tx, tank.y - ty)
        facing_byte = ((facing + 128) >> 8) & 0xFF
        for radius in _APPROACH_RADII:
            for offset in _APPROACH_OFFSETS:
                direction = ((facing_byte + offset) & 0xFF) << 8
                wx, wy = self._facing_step_world_xy(tx, ty, direction, radius)
                cx, cy = wx // C.CELL, wy // C.CELL
                if not _cell_in_map(cx, cy):
                    continue
                cell = (cx, cy)
                if cell == target.cell:
                    continue
                if any(other.alive and other.cell == cell for other in self.tanks):
                    continue
                center = (cx * C.CELL + C.HALF_CELL,
                          cy * C.CELL + C.HALF_CELL, 0)
                if self._distance_3d(center, (target.x, target.y, target.z)) \
                        > _APPROACH_ACCEPT_RANGE:
                    continue
                return cell
        return target.cell

    def _stop_when_in_range_step(self, tank: Tank, now: int):
        """Phobos ApproachTarget.StopWhenInRange (per-frame while approaching)."""
        t = tank.attack_target
        if tank.mission_current != C.MISSION_ATTACK or t is None or not t.alive:
            return
        if tank.navcom is None or not self._in_stop_when_in_range(tank, t):
            return
        if not self._is_really_moving(tank):
            return
        tank.navcom = None
        # StopMoving clears the destination; the retained track keeps its
        # head/cursor and brakes at the stop speed fraction.
        tank.track_dest = None
        tank.drive_dest = None
        tank.tgt_fraction = STOP_FRACTION
        tank.tgt_apply_next = True

    def _approach_target(self, tank: Tank, now: int):
        t = tank.attack_target
        if t is None or not t.alive:
            return
        if self._in_range(tank, t):
            self._stop_when_in_range_step(tank, now)
            return
        cell = self._approach_cell(tank, t)
        if tank.navcom != ("cell", cell[0], cell[1]):
            self._assign_destination_cell(tank, cell[0], cell[1])

    def _dispatch_foot_mission(self, tank: Tank, now: int):
        if not self._dispatch_due(tank, now):
            return
        m = tank.mission_current
        if m == C.MISSION_MOVE:
            moving_or_queued = self._motion_state(tank) or tank.mission_queued != C.MISSION_NONE
            if moving_or_queued:
                delay = C.CADENCE_MOVE + self._draw(0, C.CADENCE_JITTER_MAX, tank.seat, now)
            else:
                self._enter_idle_mode(tank, now)
                delay = 1
        elif m == C.MISSION_ATTACK:
            self._approach_target(tank, now)
            delay = C.CADENCE_ATTACK + self._draw(0, C.CADENCE_JITTER_MAX, tank.seat, now)
            if C.WEAPON_RANGE <= 0x200:
                delay //= 2
        elif m in (C.MISSION_GUARD, C.MISSION_STICKY):
            t = tank.attack_target
            if t is not None and t.alive:
                pass  # hover_attack_reanchor (no-op for HTNK)
            rearm_rem = (tank.rearm_start + tank.rearm_dur) - now
            if rearm_rem > 0:
                delay = rearm_rem
            else:
                delay = C.CADENCE_GUARD + self._draw(0, C.CADENCE_JITTER_MAX, tank.seat, now)
        else:
            return
        tank.dispatch_timer = (now, delay)
        tank.ai_counter += 1

    def _passive_acquire_step(self, tank: Tank, now: int):
        start, dur = tank.scan_timer
        due = now >= start + dur
        if not due or tank.mission_current not in C.PASSIVE_SCAN_MISSIONS:
            return
        tank.last_scan_frame = now
        if tank.mission_current == C.MISSION_AREA_GUARD:
            scan_dur = C.AREA_GUARD_TARGETING_DELAY
        else:
            scan_dur = C.TARGETING_DELAY + self._draw(0, C.CADENCE_JITTER_MAX, tank.seat, now)
        tank.scan_timer = (now, scan_dur)
        t = tank.attack_target
        if t is not None and tank.passively_acquired:
            err = self._get_fire_error(tank, t, now, check_range=True)
            if err in ("CANT", "ILLEGAL", "RANGE"):
                tank.attack_target = None
                tank.passively_acquired = False
        if tank.attack_target is None:
            cand = self._greatest_threat(tank)
            if cand is not None:
                prev = tank.attack_target
                tank.attack_target = cand
                if cand is not prev:
                    tank.passively_acquired = True

    def _greatest_threat(self, tank: Tank):
        # HTNK Guard mask: CanFireAt, radius lepton_to_cell(1472)+1 = 6 cells
        best = None
        best_score = None
        cellx, celly = tank.cell
        for other in self.tanks:
            if other is tank or not other.alive:
                continue
            if not self._in_range(tank, other):
                continue
            oc = other.cell
            cheb = max(abs(oc[0] - cellx), abs(oc[1] - celly))
            if cheb > C.AREA_GUARD_SCAN_RADIUS_CELLS - 1:
                continue
            # single enemy in 1v1: score = threat priority (positive)
            score = 1000
            if best_score is None or score > best_score:
                best_score = score
                best = other
        return best

    # --------------------------------------------------------------- firing
    def _rearm_remaining(self, tank: Tank, now: int) -> int:
        rem = tank.rearm_start + tank.rearm_dur - now
        return rem if rem > 0 else 0

    def _get_fire_error(self, tank: Tank, target, now: int, check_range: bool = True) -> str:
        if target is None or not target.alive:
            return "ILLEGAL"
        if self._rearm_remaining(tank, now) != 0:
            return "REARM"
        if check_range and not self._in_range(tank, target):
            return "RANGE"
        # HTNK is MobileFire=yes & FireWhileMoving=yes: movement restrictions skipped
        if tank.turret_rotation_latch and C.WEAPON_PROJECTILE_ROT == 0:
            return "ROTATING"
        direction = self._dir_to(tank, target)
        if self._facing_off(tank.barrel.current_at(now), direction, C.PREAIM_FACING_TOLERANCE):
            return "FACING"
        return "OK"

    @staticmethod
    def _facing_off(a: int, b: int, tol: int) -> bool:
        return abs(_signed16((a - b) & 0xFFFF)) > tol

    def _emit_fire(self, tank: Tank, target: Tank, now: int):
        aim_facing = tank.body.current_at(now)
        barrel_facing = tank.barrel.current_at(now)
        dx, dy, dz = nm.flh_world_delta(C.FLH[0], C.FLH[1], C.FLH[2], C.TURRET_OFFSET,
                                        barrel_facing, aim_facing, 0)
        muzzle = (tank.x + dx, tank.y + dy, dz)
        aim0 = (target.x, target.y, target.z)
        aim = aim0
        target_speed = self._owner_current_speed(target)
        if target_speed > 0 and self._is_moving_now(target, now):
            distance = self._distance_3d((tank.x, tank.y, tank.z), aim0)
            shot_speed = bl.weapon_launch_speed(distance)
            target_facing = target.body.current_at(now)
            aim = bl.lead_aim(aim0, target_facing, distance, shot_speed, target_speed)
        # FireAt passes the launch speed computed from the muzzle to the
        # UNLED target coordinate; the led aim only shapes the launch vector.
        speed = bl.weapon_launch_speed(bl.fireat_launch_distance(muzzle, aim0))
        launch = bl.launch_velocity(muzzle, aim, speed)
        if launch is None:
            return
        vx, vy, vz, pitch = launch
        launch_target = (target.x, target.y, target.z)
        shell = Shell(tank.seat, [float(muzzle[0]), float(muzzle[1]), float(muzzle[2])],
                      [vx, vy, vz], target=target, speed=speed, pitch=pitch,
                      launch_target=launch_target)
        self.shells.append(shell)
        jitter = None
        if self.rof_jitters is not None:
            if isinstance(self.rof_jitters, dict):
                seq = self.rof_jitters.get(tank.seat, [])
            else:
                seq = self.rof_jitters
            if tank.shot_count < len(seq):
                jitter = seq[tank.shot_count]
            else:
                jitter = 0
        if jitter is None:
            jitter = self._draw(C.ROF_JITTER_RANGE[0], C.ROF_JITTER_RANGE[1], tank.seat, now)
        rof = C.WEAPON_ROF + jitter
        tank.rearm_start = now
        tank.rearm_dur = rof
        tank.last_fire_frame = now
        tank.shot_count += 1

    def _facing_update(self, tank: Tank, now: int):
        initial_latch = tank.turret_rotation_latch
        target = tank.attack_target
        turret_dest = None
        idle_return = False
        # arm A: aim
        if not initial_latch and target is not None and target.alive:
            turret_dest = self._dir_to(tank, target)
        # arm B: idle return
        committed = tank.barrel.is_rotating(now)
        if not committed and (target is None or not target.alive):
            dwell_elapsed = (now - tank.last_fire_frame) >= C.IDLE_TURRET_DWELL
            if dwell_elapsed:
                nav_face = self._nav_destination_facing(tank, now)
                turret_dest = nav_face if nav_face is not None else tank.body.current_at(now)
                idle_return = True
        # apply_steps
        if turret_dest is not None and not idle_return:
            tank.barrel.set(turret_dest, now)
        latch = tank.barrel.is_rotating(now)
        if turret_dest is not None and idle_return:
            tank.barrel.set(turret_dest, now)
        tank.turret_rotation_latch = latch

    def _nav_destination_facing(self, tank: Tank, now: int):
        if tank.navcom is None or tank.navcom[0] != "cell":
            return None
        tx = tank.navcom[1] * C.CELL + C.HALF_CELL
        ty = tank.navcom[2] * C.CELL + C.HALF_CELL
        return nm.facing16_from_delta(tx - tank.x, ty - tank.y)

    def _fire_visit(self, tank: Tank, now: int):
        target = tank.attack_target
        if target is not None and target.alive:
            err = self._get_fire_error(tank, target, now, check_range=True)
            if err == "FACING":
                tank.barrel.set(self._dir_to(tank, target), now)
            elif err == "OK":
                self._emit_fire(tank, target, now)
        self._facing_update(tank, now)

    # ------------------------------------------------------------- commands
    def _apply_order(self, tank: Tank, order, now: int):
        if order is None:
            order = "attack"
        if isinstance(order, str):
            if order in ("wait", "w", "none"):
                return
            if order in ("attack", "a"):
                self._queue_attack(tank, now)
            return
        if len(order) >= 1 and order[0] == "attack":
            self._queue_attack(tank, now)
        elif len(order) >= 1 and order[0] == "wait":
            return
        elif len(order) >= 1 and order[0] == "move":
            d = int(order[1])
            dist = int(order[2])
            dx, dy = C.DIRECTION_DELTAS[d]
            cx, cy = tank.cell
            self._queue_base(tank, C.MISSION_MOVE)
            tank.attack_target = None
            tank.passively_acquired = False
            self._assign_destination_cell(tank, cx + dx * dist, cy + dy * dist)

    def _queue_base(self, tank: Tank, mid: int):
        if tank.mission_current == mid and tank.mission_queued in (mid, C.MISSION_NONE):
            return
        tank.mission_queued = mid

    def _queue_attack(self, tank: Tank, now: int):
        self._queue_base(tank, C.MISSION_ATTACK)
        enemy = self.opponent(tank)
        tank.attack_target = enemy if enemy.alive else None
        tank.passively_acquired = False
        # clear destination when attacking while idle / moving under a non-Attack mission
        if tank.mission_current != C.MISSION_ATTACK:
            self._drop_destination_for_attack(tank)

    def _drop_destination_for_attack(self, tank: Tank):
        """Foot null-destination (Stop_Moving): VERA navcom stop slows the
        retained track to the brake floor (0.3); head/turn/cursor/residual
        keep advancing until arrival."""
        was_moving = (tank.navcom is not None or tank.track_dest is not None
                      or tank.drive_dest is not None
                      or (tank.valid and tank.turn_index != -1))
        if was_moving:
            tank.navcom = None
            tank.track_dest = None
            tank.drive_dest = None
            tank.path = []
            tank.tgt_fraction = _f64(C.STOP_FRACTION_BITS)
            tank.tgt_apply_next = True

    # -------------------------------------------------------------- shells
    def _shells_advance(self, now: int):
        for shell in self.shells:
            if not shell.alive:
                continue
            self._advance_shell(shell, now)
        self.shells = [s for s in self.shells if s.alive]

    def _advance_shell(self, shell: Shell, now: int):
        """VERA BulletClass::AI / advance_after_head_local, simplified for flat map.

        gravity is applied to the scratch velocity BEFORE the candidate move;
        the committed position is the integer-truncated candidate each frame.
        """
        owner = self.tanks[shell.owner]
        prev = (nm.ftol(shell.pos[0]), nm.ftol(shell.pos[1]), nm.ftol(shell.pos[2]))
        prev_vel = [shell.velocity[0], shell.velocity[1], shell.velocity[2]]
        new_vz = nm.store_f64(nm.sub(prev_vel[2], C.WEAPON_GRAVITY))
        cand_f = [
            nm.store_f64(nm.add(float(prev[0]), prev_vel[0])),
            nm.store_f64(nm.add(float(prev[1]), prev_vel[1])),
            nm.store_f64(nm.add(float(prev[2]), new_vz)),
        ]
        cand = (nm.ftol(cand_f[0]), nm.ftol(cand_f[1]), nm.ftol(cand_f[2]))
        vel_next = [prev_vel[0], prev_vel[1], new_vz]
        old_height = prev[2]
        impact = False
        near = False
        chosen = cand
        target = shell.target
        target_alive = target is not None and target.alive
        lt = shell.launch_target
        if lt is None and target is not None:
            lt = (target.x, target.y, target.z)
        # ordinary_tail: same cell as launch_target while still above the
        # reach vertical tolerance -> impact + near_target (persistent velocity)
        if lt is not None and _cell(cand[0], cand[1]) == _cell(lt[0], lt[1]) \
                and old_height < C.REACH_VERTICAL_TOLERANCE:
            impact = True
            near = True
            vel_next = list(prev_vel)
        else:
            # nearest: only occupants of the candidate's cell are eligible
            best = None
            best_d = None
            if owner is not None:
                cand_cell = _cell(cand[0], cand[1])
                for other in self.tanks:
                    if other is owner or not other.alive:
                        continue
                    if other.cell != cand_cell:
                        continue
                    d = self._coord_distance(cand, (other.x, other.y, other.z))
                    if d < C.DIRECT_HIT_RADIUS and (best_d is None or d < best_d):
                        best_d = d
                        best = other
            if best is not None:
                impact = True
                chosen = (best.x, best.y, best.z)
                vel_next = list(prev_vel)
            elif not self._inside_map(cand[0], cand[1]):
                # left the map: removed without detonation
                shell.alive = False
                return
            elif self._vector_magnitude(vel_next) < 10 and old_height < 10:
                impact = True
        if not impact and cand[2] <= -208:
            # shared probe: ground penetration
            impact = True
            chosen = cand
        if not impact:
            shell.velocity = vel_next
            shell.pos = [float(cand[0]), float(cand[1]), float(cand[2])]
            return
        # raise_to_ground on impact
        if chosen[2] < 0:
            chosen = (chosen[0], chosen[1], 0)
        det = chosen
        if target_alive:
            tc = (target.x, target.y, target.z)
            if near:
                # final fuse snap (admitted for all in-scope hits) -> GetCoords
                det = tc
            else:
                cd = self._coord_distance(chosen, tc)
                td = self._distance_3d(chosen, tc)
                if cd < C.LADDER_DETONATION_COORD or td < C.LADDER_DETONATION_TARGET:
                    det = tc
        shell.alive = False
        self._apply_warhead(shell, det)

    @staticmethod
    def _vector_magnitude(v) -> int:
        x, y, z = float(v[0]), float(v[1]), float(v[2])
        return nm.ftol(nm.sqrt_approx(float(x * x + y * y + z * z)))

    def _coord_distance(self, a, b) -> int:
        return self._distance_3d(a, b)

    @staticmethod
    def _inside_map(x: int, y: int) -> bool:
        """MapClass::In_Bounds diamond for Size=0,0,25,25."""
        cx = x // C.CELL
        cy = y // C.CELL
        near = C.MAP_W
        far = C.MAP_W + C.MAP_H * 2
        s = cx + cy
        return near < s <= far and abs(cx - cy) < near

    def _apply_warhead(self, shell: Shell, impact):
        owner = self.tanks[shell.owner]
        for other in self.tanks:
            if other is owner or not other.alive:
                continue
            d = self._distance_3d(impact, (other.x, other.y, other.z))
            amt = self._warhead_damage(d)
            if amt > 0:
                self._damage(other, amt, attacker=owner)

    @staticmethod
    def _warhead_damage(d: int) -> int:
        spread = C.SPLASH_RADIUS  # ftol(CellSpread * 256)
        dmg = C.WEAPON_DAMAGE
        product = nm.ftol(float(dmg) * C.SPLASH_PERCENT_AT_MAX)
        if product != dmg and spread != 0:
            falloff = nm.ftol(float(dmg - product) * float(spread - d) / float(spread) + float(product))
        else:
            falloff = dmg
        scaled = nm.ftol(float(max(0, falloff)) * C.VERSES_HEAVY)
        return min(scaled, C.STRENGTH)

    # Missions whose MissionControl entry has Retaliate=yes (Move=no).
    _RETALIATE_MISSIONS = frozenset({
        C.MISSION_ATTACK, C.MISSION_GUARD, C.MISSION_AREA_GUARD,
        C.MISSION_STICKY, C.MISSION_HUNT,
    })

    def _damage(self, tank: Tank, amount: int, attacker=None):
        tank.hp -= amount
        if tank.hp <= 0:
            tank.hp = 0
            tank.alive = False
            return
        if attacker is not None and attacker is not tank and attacker.alive:
            self._damage_retaliate(tank, attacker)

    def _damage_retaliate(self, tank: Tank, attacker: Tank):
        """ReceiveDamage -> ShouldRetaliate -> retaliate_reaches ->
        Foot::Override_Mission(Attack, attacker, NULL): current archived into
        suspended (queued wins when present), NavCom suspended, target set,
        null destination, mission_start/dispatch untouched."""
        if tank.mission_current not in self._RETALIATE_MISSIONS:
            return
        if not self._in_range(tank, attacker):
            return
        susp = tank.mission_queued if tank.mission_queued != C.MISSION_NONE \
            else tank.mission_current
        tank.mission_suspended = susp
        tank.mission_current = C.MISSION_ATTACK
        tank.mission_bypass = 0
        tank.attack_target = attacker
        tank.passively_acquired = False
        self._drop_destination_for_attack(tank)

    # ---------------------------------------------------------------- frame
    def step(self):
        now = self.bf
        if self._pending_paths:
            still = []
            for due, tank, cx, cy in self._pending_paths:
                if due <= now:
                    if tank.alive:
                        self._install_destination_cell(tank, cx, cy)
                else:
                    still.append((due, tank, cx, cy))
            self._pending_paths = still
        # Phase 1: mission AI and pre-move decisions, all against the
        # frame-start world (VERA parallel actor admission / AI walk).
        for tank in self.tanks:
            tank.fired_this_frame = False
            if not tank.alive:
                continue
            self._promote(tank, now)
            # clear passive on queued clear-missions
            if tank.mission_queued in C.PASSIVE_CLEAR_MISSIONS:
                tank.passively_acquired = False
            self._dispatch_foot_mission(tank, now)
            self._passive_acquire_step(tank, now)
            self._stop_when_in_range_step(tank, now)
            # Foot AI tail
            tank.foot_idle_entry_latch = False
        # Phase 2: locomotor movement (VERA narrow-component movement pass).
        for tank in self.tanks:
            if not tank.alive:
                continue
            self._process_active_locomotor(tank, now)
        # Phase 3: ordered fire visits against post-move positions.
        for tank in self.tanks:
            if not tank.alive:
                continue
            # fire visit
            self._fire_visit(tank, now)
            # promote_one
            self._promote(tank, now)
        # end of frame: order commit + shells advance
        if now % 16 == 0:
            tick = now // 16
            for tank in self.tanks:
                self._apply_order(tank, self._order_for_tick(tank.seat, tick), now)
        self._shells_advance(now)
        self.bf += 1
        self.frame = self.bf
        if self.end_frame is None:
            alive = [t.alive for t in self.tanks]
            if not all(alive):
                self.end_frame = self.frame
                if alive[0] and not alive[1]:
                    self.determined_winner = "p1"
                elif alive[1] and not alive[0]:
                    self.determined_winner = "p2"
                else:
                    self.determined_winner = "draw"
        return self.snapshot()

    def snapshot(self, raw=True):
        tanks = []
        for t in self.tanks:
            tanks.append({
                "id": t.seat + 1,
                "x": t.x, "y": t.y, "z": t.z,
                "cell": list(t.cell),
                "hp": t.hp,
                "hp_pct": (t.hp * 100 // C.STRENGTH) // 5 * 5 if t.alive else 0,
                "alive": t.alive,
                "facing": t.body.current_at(self.bf),
                "barrel": t.barrel.current_at(self.bf),
                "mission": t.mission_current,
            })
        return {
            "frame": self.frame,
            "tanks": tanks,
            "projectiles": [[int(s.pos[0]), int(s.pos[1]), int(s.pos[2])] for s in self.shells],
        }

    def run(self, trace=None):
        if trace is not None:
            trace(self.snapshot())
        while self.frame < self.max_frames and self.end_frame is None:
            snap = self.step()
            if trace is not None:
                trace(snap)
        if self.end_frame is None:
            if self.frame >= self.max_frames:
                hp1, hp2 = self.tanks[0].hp, self.tanks[1].hp
                self.determined_winner = ("p1" if hp1 > hp2 else "p2" if hp2 > hp1 else "draw")
        return self.result()

    def result(self):
        t1, t2 = self.tanks
        return {
            "winner": self.determined_winner,
            "frames": self.frame,
            "end_frame": self.end_frame,
            "p1_hp": t1.hp,
            "p2_hp": t2.hp,
            "p1_alive": t1.alive,
            "p2_alive": t2.alive,
        }