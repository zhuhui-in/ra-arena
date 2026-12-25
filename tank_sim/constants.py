"""Global tuning constants for the HTNK 1v1 simulator.

All lengths are leptons (1 cell = 256 leptons, cell centre at +128).
Values mirror the retail rules/art data used by RA Arena (rulesmd.ini,
artmd.ini) and VERA20K's hard-coded map rules.
"""
from __future__ import annotations

CELL = 256
HALF_CELL = 128
MAP_W = 25
MAP_H = 25

# --- HTNK (Rhino heavy tank) -------------------------------------------------
STRENGTH = 400            # hit points (Strength=400)
SPEED_RAW = 6             # Speed=6
SPEED_BUDGET = 15         # ra2_speed_to_leptons_per_frame(6) = 15 per frame
DAMAGED_SPEED_FACTOR = 0.75  # DamagedSpeed at <= 50% health
ROT = 5                   # ROT=5 -> 1280 facing units/frame
ROT_RATE = 1280
TURN_POINT_COST = 7       # TrackProcess POINT_COST
CARDINAL_POINT = 11       # straight track point step (leptons)
DIAGONAL_POINT = 8        # diagonal track point step per axis
TURRET_RATE = 1280        # turret uses ROT too
FLH = (150, 0, 100)       # PrimaryFireFLH=150,0,100 (forward, lateral, height)
TURRET_OFFSET = 0

# --- 120mm cannon / Cannon projectile / AP warhead --------------------------
WEAPON_DAMAGE = 90
WEAPON_ROF = 65
ROF_JITTER_RANGE = (0, 2)  # uniform integer 0..2 from scenario RNG
WEAPON_RANGE = 1472        # Range=5.75 * 256 leptons
WEAPON_GRAVITY = 6.0       # Rules Gravity=6
WEAPON_PROJECTILE_ROT = 0
WARHEAD_CELL_SPREAD = 0.3
SPLASH_RADIUS = 76         # ftol(0.3 * 256) leptons
SPLASH_PERCENT_AT_MAX = 0.5
VERSES_HEAVY = 1.0         # AP vs heavy armor = 100%
ARMOR = "heavy"
DIRECT_HIT_RADIUS = 128    # 3D distance < 128 leptons intercepts

# --- Starting layout (Flat25x25.map) ----------------------------------------
DEFAULT_SEED = 1
DEFAULT_P1 = (13, 25, 64)   # cell x, cell y, facing byte (64 -> 0x4000 east)
DEFAULT_P2 = (18, 25, 192)  # facing byte 192 -> 0xC000 west

DIRECTION_NAMES = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
DIRECTION_DELTAS = [(0, -1), (1, -1), (1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1)]
ALLOWED_MOVE_DISTANCES = (1, 3, 5)

# ===========================================================================
# VERA-era mission / timer / track-engine constants (minimal HTNK coverage)
# ===========================================================================
# MissionType numeric ids used by VERA
MISSION_NONE = -1
MISSION_ATTACK = 1
MISSION_MOVE = 2
MISSION_AREA_GUARD = 4
MISSION_GUARD = 5
MISSION_STICKY = 6
MISSION_ENTER = 7
MISSION_HARVEST = 10
MISSION_HUNT = 15
MISSION_UNLOAD = 16
MISSION_SABOTAGE = 17
MISSION_RESCUE = 21
MISSION_DELIBERATE = 28

# Missions whose queued entry clears the passive-scan state.
PASSIVE_CLEAR_MISSIONS = frozenset({0, 7, 13, 14, 16, 18, 19, 20, 22, 23, 24, 28})

# Foot mission dispatch cadence (frames)
CADENCE_MOVE = 14
CADENCE_ATTACK = 14
CADENCE_GUARD = 26
CADENCE_JITTER_MAX = 2
# Passive acquire scan
PASSIVE_SCAN_DELAY = 45
PASSIVE_SCAN_MISSIONS = frozenset({MISSION_MOVE, MISSION_GUARD, MISSION_HARVEST})
TARGETING_DELAY = 27
AREA_GUARD_TARGETING_DELAY = 36
DWELL_BIAS = 5
IDLE_TURRET_DWELL = AREA_GUARD_TARGETING_DELAY + DWELL_BIAS  # 41
AREA_GUARD_SCAN_RADIUS_CELLS = 6  # lepton_to_cell(1472) + 1

# Fixed point helper bit patterns (binary64)
STOP_FRACTION_BITS = 0x3FD3333340000000   # ~0.3
RESIDUAL_RECIP_BITS = 0x3FC2492492492492  # 1/7
TERMINAL_RECIP_BITS = 0x3FB745D1745D1746  # 1/11
ONE_POINT_TWO_BITS = 0x3FF3333333333333

# Track engine
POINT_COST = TURN_POINT_COST  # 7 per paid track point
TERMINAL_FACING = [0, 0, 32, 32, 64, 96, 64, 32, 64, 64, 96, 160, 160, 64, 32, 192]
TURN_TRACK_TURNS_FLAG = 0x08  # two-node turn (consumes two direction words)
TUBE_STEP_DIRECTION = 8       # special "tube step" direction word
LEPTON_DELTAS = [(0, -256), (256, -256), (256, 0), (256, 256),
                 (0, 256), (-256, 256), (-256, 0), (-256, -256)]
GROUND_LEVEL_HEIGHT_LEPTONS = 104
REACH_VERTICAL_TOLERANCE = 2 * GROUND_LEVEL_HEIGHT_LEPTONS  # 208

# Facing / firing gates
PREAIM_FACING_TOLERANCE = 0x0800
DEFAULT_LAST_FIRE_FRAME = -100
INITIAL_REARM_START = 0
INITIAL_REARM_DURATION = 0

# Unit behavioural flags (HTNK)
KEEP_TARGET_ON_MOVE = False
MOBILE_FIRE = True
FIRE_WHILE_MOVING = True
OPPORTUNITY_FIRE = True

# Projectile collision / damage
DIRECT_HIT_RADIUS = 128        # 3D intercept radius (coord_distance < 128)
LADDER_DETONATION_COORD = 32   # 0x20
LADDER_DETONATION_TARGET = 42  # 0x2A OBJECT_DISTANCE_SPLASH
SPLASH_DAMAGE_SPREAD = SPLASH_RADIUS  # 76
