"""Native math primitives ported from VERA20K (retail-compatible tables).

All positions are in leptons (1 cell = 256 leptons). Angles are 16-bit
facing words: 0x4000 = east, 0xC000 = west, north = 0, increasing clockwise.

x87 arithmetic is emulated with exact rational arithmetic truncated toward zero
to 53 significant bits (`chop53`), which is load-bearing: a tiny negative
velocity added to an integer coordinate must land just below the integer, not
round back to it.
"""
from __future__ import annotations

import math
import os
import struct
from fractions import Fraction

DATA_DIR = os.path.join(os.path.dirname(__file__), "data")


# ---------------------------------------------------------------------------
# x87 chop-to-53-bits arithmetic
# ---------------------------------------------------------------------------
def _chop_frac(fr: Fraction) -> float:
    if fr == 0:
        return 0.0
    neg = fr < 0
    a = -fr if neg else fr
    num, den = a.numerator, a.denominator
    e = num.bit_length() - den.bit_length()
    # Adjust to 2**e <= a < 2**(e+1) exactly.
    while True:
        if e >= 0:
            if num < (den << e):
                e -= 1
                continue
        elif (num << (-e)) < den:
            e -= 1
            continue
        break
    while True:
        if e + 1 >= 0:
            if num >= (den << (e + 1)):
                e += 1
                continue
        elif (num << (-(e + 1))) >= den:
            e += 1
            continue
        break
    shift = 52 - e
    if shift >= 0:
        n = (num << shift) // den
    else:
        n = num // (den << (-shift))
    val = math.ldexp(float(n), e - 52)
    return -val if neg else val


def add(a: float, b: float) -> float:
    return _chop_frac(Fraction(a) + Fraction(b))


def sub(a: float, b: float) -> float:
    return _chop_frac(Fraction(a) - Fraction(b))


def mul(a: float, b: float) -> float:
    return _chop_frac(Fraction(a) * Fraction(b))


def div(a: float, b: float) -> float:
    if b == 0:
        return math.copysign(math.inf, a) if a != 0 else math.nan
    return _chop_frac(Fraction(a) / Fraction(b))


def store_f64(a: float) -> float:
    return _chop_frac(Fraction(a))


def _f32_bits(x: float) -> int:
    # x87 `FSTP m32real` under the chop control word: truncate toward zero,
    # not round-to-nearest (a value 1 ulp below a perfect square must stay
    # below it: 6083.999... -> f32 < 6084.0 changes Sqrt_Approx to 77.99).
    return struct.unpack("<I", struct.pack("<f", f32(x)))[0]


def _bits_f32(b: int) -> float:
    return struct.unpack("<f", struct.pack("<I", b & 0xFFFFFFFF))[0]


def f32(x: float) -> float:
    """Store to binary32 with truncation toward zero (x87 chop mode)."""
    if x == 0 or not math.isfinite(x):
        return x
    neg = x < 0
    a = -x if neg else x
    fr = Fraction(a)
    num, den = fr.numerator, fr.denominator
    e = num.bit_length() - den.bit_length()
    while True:
        if e >= 0:
            if num < (den << e):
                e -= 1
                continue
        elif (num << (-e)) < den:
            e -= 1
            continue
        break
    while True:
        if e + 1 >= 0:
            if num >= (den << (e + 1)):
                e += 1
                continue
        elif (num << (-(e + 1))) >= den:
            e += 1
            continue
        break
    shift = 23 - e
    if shift >= 0:
        n = (num << shift) // den
    else:
        n = num // (den << (-shift))
    if n >= (1 << 24):
        n >>= 1
        e += 1
    val = _bits_f32(((127 + e) << 23) | (n & 0x7FFFFF))
    return -val if neg else val


def ftol(x: float) -> int:
    """Truncate toward zero (Math::ftol)."""
    if not math.isfinite(x):
        return 0
    return int(x)


def i16(x: int) -> int:
    x &= 0xFFFF
    return x - 0x10000 if x & 0x8000 else x


# ---------------------------------------------------------------------------
# Sine table (retail bytes, 10241 entries)
# ---------------------------------------------------------------------------
with open(os.path.join(DATA_DIR, "sine_table.bin"), "rb") as _f:
    _raw = _f.read()
SINE_TABLE = list(struct.unpack("<10241f", _raw))

PERIOD = 0x2000
QUARTER = 0x800


def _fold(angle_units: int):
    raw = int(angle_units)
    index = (int(raw / 2)) & 0x80001FFF
    if index >= 0x80000000:
        index -= 0x100000000
    wrapped_negative = False
    if index < 0:
        extended = ((index - 1) | 0xFFFFE000)
        if extended >= 0x80000000:
            extended -= 0x100000000
        index = extended + 1
        if index >= 0x80000000:
            index -= 0x100000000
        if index < 0:
            index = extended
            wrapped_negative = True
    return index, wrapped_negative


def sin_index(angle_units: int) -> int:
    folded, wrapped = _fold(angle_units)
    index = folded + PERIOD + 1 if wrapped else folded
    if angle_units & 1 and index < PERIOD - 1:
        index += 1
    return index


def cos_index(angle_units: int) -> int:
    folded, wrapped = _fold(angle_units)
    index = folded + PERIOD + QUARTER + 1 if wrapped else folded + QUARTER
    if angle_units & 1 and index < PERIOD + QUARTER - 1:
        index += 1
    return index


def sin_table(units: int) -> float:
    return SINE_TABLE[sin_index(units)]


def cos_table(units: int) -> float:
    return SINE_TABLE[cos_index(units)]


UNITS_PER_RADIAN = _bits_f32(0x4522F983)


def _from_table_units(radians: float) -> int:
    return ftol(f32(radians * UNITS_PER_RADIAN))


def sin_from_table(radians: float) -> float:
    return sin_table(_from_table_units(radians))


def cos_from_table(radians: float) -> float:
    return cos_table(_from_table_units(radians))


# ---------------------------------------------------------------------------
# Facing conversions
# ---------------------------------------------------------------------------
RADIANS_PER_FACING_UNIT = struct.unpack("<d", struct.pack("<Q", 0xBF19222D989F5E57))[0]
FACING_SCALE = struct.unpack("<d", struct.pack("<Q", 0xC0C45F07AF68ECEF))[0]
PI_OVER_TWO = struct.unpack("<d", struct.pack("<Q", 0x3FF921FB54442D18))[0]
PI = struct.unpack("<d", struct.pack("<Q", 0x400921FB54442D18))[0]

# Native arctangent table (4097 absolute f32 bit patterns, see
# VERA util/direction_tables/native_angle_table.rs).
with open(os.path.join(DATA_DIR, "atan_table.bin"), "rb") as _f:
    ATAN_BITS = struct.unpack("<4097I", _f.read())
ATAN_TABLE_LEN = 4097
ATAN_STEP = _bits_f32(0x3CC7FE84)
PI_OVER_TWO_F32 = _bits_f32(0x3FC90FDB)


def radians_from_facing16(word: int) -> float:
    return store_f64(mul(float(i16(word) - 0x3FFF), RADIANS_PER_FACING_UNIT))


def facing16_from_angle(angle: float) -> int:
    centered = sub(angle, PI_OVER_TWO)
    scaled = mul(centered, FACING_SCALE)
    return ftol(scaled) & 0xFFFF


def _native_atan2_f32(y: float, x: float) -> float:
    """Math::atan2 on binary32 inputs (f32 values as Python floats)."""
    if x == 0.0:
        if y == 0.0:
            return 0.0
        return PI_OVER_TWO_F32 if y > 0.0 else _bits_f32(0xBFC90FDB)
    ratio = div(y, x)
    table_position = div(ratio, ATAN_STEP)
    index = abs(ftol(table_position))
    if index < ATAN_TABLE_LEN:
        angle = _bits_f32(ATAN_BITS[index])
    else:
        angle = PI_OVER_TWO_F32
    if x < 0.0:
        angle = sub(PI, angle)
    if y < 0.0:
        angle = -angle
    return angle


def _facing16_from_f32_pair(yf: float, xf: float) -> int:
    if xf == 0.0 and math.isfinite(yf):
        if yf == 0.0:
            return 0x3FFF
        return 0x0000 if yf > 0.0 else 0x7FFF
    if yf == 0.0 and math.isfinite(xf):
        return 0xC001 if xf < 0.0 else 0x3FFF
    return facing16_from_angle(_native_atan2_f32(yf, xf))


def facing16_from_delta(dx: int, dy: int) -> int:
    """Screen-relative delta -> facing word (0=N, clockwise)."""
    y = f32(float(-dy))
    x = f32(float(dx))
    return _facing16_from_f32_pair(y, x)


def facing16_between(frm, to) -> int:
    dy = f32(float(frm[1] - to[1]))
    dx = f32(float(to[0] - frm[0]))
    return _facing16_from_f32_pair(dy, dx)


# FLH quarter-facing step tables (native_trig.rs NATIVE_SIN_BY_STEP/COS_BY_STEP)
NATIVE_TRIG_MIN_STEP = -31
_NATIVE_SIN_BITS = [
    0xBE47C5C1, 0xBEC3EF15, 0xBF0E39D9, 0xBF3504F3, 0xBF54DB31, 0xBF6C835E, 0xBF7B14BE, 0xBF800000,
    0xBF7B14BE, 0xBF6C835E, 0xBF54DB31, 0xBF3504F3, 0xBF0E39D9, 0xBEC3EF15, 0xBE47C5C1, 0x250D3000,
    0x3E47C5C1, 0x3EC3EF15, 0x3F0E39D9, 0x3F3504F3, 0x3F54DB31, 0x3F6C835E, 0x3F7B14BE, 0x3F800000,
    0x3F7B14BE, 0x3F6C835E, 0x3F54DB31, 0x3F3504F3, 0x3F0E39D9, 0x3EC3EF15, 0x3E47C5C1, 0x00000000,
    0xBE463B4C, 0xBEC33544, 0xBF0DE638, 0xBF34BDCF, 0xBF54A346, 0xBF6C5CD3, 0xBF7B010E, 0xBF7FFFEC,
    0xBF7B2847, 0xBF6CA9C4, 0xBF5512FA, 0xBF354BFB, 0xBF0E8D65, 0xBEC4A8C7, 0xBE495018, 0xBAC90FD5,
    0x3E463B4C, 0x3EC33544, 0x3F0DE638, 0x3F34BDCF, 0x3F54A346, 0x3F6C5CD3, 0x3F7B010E, 0x3F7FFFEC,
    0x3F7B2847, 0x3F6CA9C4, 0x3F5512FA, 0x3F354BFB, 0x3F0E8D65, 0x3EC4A8C7, 0x3E495018,
]
_NATIVE_COS_BITS = [
    0x3F7B14BE, 0x3F6C835E, 0x3F54DB31, 0x3F3504F3, 0x3F0E39D9, 0x3EC3EF15, 0x3E47C5C1, 0xA58D3000,
    0xBE47C5C1, 0xBEC3EF15, 0xBF0E39D9, 0xBF3504F3, 0xBF54DB31, 0xBF6C835E, 0xBF7B14BE, 0xBF800000,
    0xBF7B14BE, 0xBF6C835E, 0xBF54DB31, 0xBF3504F3, 0xBF0E39D9, 0xBEC3EF15, 0xBE47C5C1, 0x250D3000,
    0x3E47C5C1, 0x3EC3EF15, 0x3F0E39D9, 0x3F3504F3, 0x3F54DB31, 0x3F6C835E, 0x3F7B14BE, 0x3F800000,
    0x3F7B2847, 0x3F6CA9C4, 0x3F5512FA, 0x3F354BFB, 0x3F0E8D65, 0x3EC4A8C7, 0x3E495018, 0x3AC90FD5,
    0xBE463B4C, 0xBEC33544, 0xBF0DE638, 0xBF34BDCF, 0xBF54A346, 0xBF6C5CD3, 0xBF7B010E, 0xBF7FFFEC,
    0xBF7B2847, 0xBF6CA9C4, 0xBF5512FA, 0xBF354BFB, 0xBF0E8D65, 0xBEC4A8C7, 0xBE495018, 0xBAC90FD5,
    0x3E463B4C, 0x3EC33544, 0x3F0DE638, 0x3F34BDCF, 0x3F54A346, 0x3F6C5CD3, 0x3F7B010E,
]
NATIVE_SIN_BY_STEP = [_bits_f32(b) for b in _NATIVE_SIN_BITS]
NATIVE_COS_BY_STEP = [_bits_f32(b) for b in _NATIVE_COS_BITS]


def native_sin_cos_by_step(step: int):
    idx = step - NATIVE_TRIG_MIN_STEP
    if idx < 0 or idx >= len(NATIVE_SIN_BY_STEP):
        raise ValueError(f"FLH step {step} out of range")
    return NATIVE_SIN_BY_STEP[idx], NATIVE_COS_BY_STEP[idx]


def step32_from_facing16(f: int) -> int:
    return ((((f & 0xFFFF) >> 10) + 1) >> 1) & 0x1F


# ---------------------------------------------------------------------------
# Approximate sqrt (Sqrt_Approx) and Acos_lookup
# ---------------------------------------------------------------------------
def _build_sqrt_table():
    tbl = [0] * 16384
    for i in range(16384):
        if i < 8192:
            sig = 1.0 + i / 8192.0
        else:
            sig = 2.0 * (1.0 + (i - 8192) / 8192.0)
        tbl[i] = int((math.sqrt(sig) - 1.0) * 8388608.0)
    return tbl


SQRT_TABLE = _build_sqrt_table()


def sqrt_approx_bits(bits: int) -> int:
    bits &= 0xFFFFFFFF
    mantissa = bits & 0x007FFFFF
    unbiased = ((bits >> 23) & 0xFF) - 127
    if unbiased & 1:
        mantissa |= 0x00800000
    half_exp = unbiased >> 1
    return (SQRT_TABLE[mantissa >> 10] + (((half_exp + 127) & 0xFFFFFFFF) << 23)) & 0xFFFFFFFF


def sqrt_approx(x: float) -> float:
    """Sqrt_Approx on a double argument: store f32, table lookup."""
    b = _f32_bits(x) & 0x7FFFFFFF
    if b == 0:
        return 0.0
    return _bits_f32(sqrt_approx_bits(b))


ACOS_ENTRIES = [f32(math.asin(i / 2048.0 - 1.0)) for i in range(4097)]


def acos_lookup(arg: float) -> float:
    scaled = mul(add(arg, 1.0), _bits_f32(0xC5000000))  # -2048.0f
    index = -ftol(scaled)
    if index < 0:
        index = 0
    if index > 4096:
        index = 4096
    return sub(PI_OVER_TWO, ACOS_ENTRIES[index])


# ---------------------------------------------------------------------------
# FLH (muzzle offset)
# ---------------------------------------------------------------------------
def flh_world_delta(forward: int, lateral: int, height: int, turret_offset: int,
                    aim_facing: int, body_facing: int, burst_index: int = 0):
    """GetFLH world delta for a ground locomotor with flat basis."""
    aim_step = step32_from_facing16(aim_facing)
    body_step = step32_from_facing16(body_facing)
    lat = -lateral if burst_index % 2 == 1 else lateral
    sin_b, cos_b = native_sin_cos_by_step(body_step - 8)
    sin_r, cos_r = native_sin_cos_by_step(aim_step - body_step)
    fx, fy = float(forward), float(-lat)
    bx = f32(f32(float(turret_offset) + fx) * cos_r - fy * sin_r) if turret_offset else f32(fx * cos_r - fy * sin_r)
    by = f32(f32(float(turret_offset) + fx) * sin_r + fy * cos_r)
    px = f32(bx * cos_b - by * sin_b)
    py = f32(bx * sin_b + by * cos_b)
    return (ftol(px), ftol(-py), height)


def rotate_z_xy(x: float, y: float, sin_v: float, cos_v: float):
    return (f32(x * cos_v - y * sin_v), f32(x * sin_v + y * cos_v))
