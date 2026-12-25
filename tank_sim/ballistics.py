"""Projectile launch and flight math (HTNK 120mm Cannon / Arcing)."""
from __future__ import annotations

import math

from . import native as nm

GRAVITY = 6.0
ONE_POINT_TWO = 0x3FF3333333333333


def _bits_f64(bits: int) -> float:
    import struct
    return struct.unpack("<d", struct.pack("<Q", bits))[0]


LEAD_SPEED_FACTOR = _bits_f64(0x3FECCCCCCCCCCCCD)  # 0.9


def weapon_launch_speed(distance: int, gravity: float = GRAVITY) -> int:
    product = nm.mul(nm.mul(float(distance), gravity), _bits_f64(ONE_POINT_TWO))
    stored = nm.store_f64(product)
    root = nm.sqrt_approx(stored)
    return nm.ftol(root)


def fireat_launch_distance(source, target) -> int:
    dx = target[0] - source[0]
    dy = target[1] - source[1]
    squared = dx * dx + dy * dy
    return nm.ftol(nm.sqrt_approx(float(squared)))


def _arc_angle(range_: int, height: int, speed: int, gravity: float, high_root: bool):
    if height > 0:
        return _bits_f64(0x3FE921D9F4D37C12)
    zero = 0.0
    h = float(height)
    s = float(speed)
    g = gravity
    r = float(range_)
    speed2 = nm.mul(s, s)
    base = nm.store_f64(nm.sub(speed2, nm.mul(h, g)))
    range2 = nm.store_f64(nm.mul(r, r))
    speed4 = nm.mul(nm.mul(speed2, s), s)
    cross = nm.mul(nm.mul(speed2, h), g)
    disc = nm.store_f64(nm.sub(nm.sub(speed4, nm.add(cross, cross)), nm.mul(nm.mul(g, g), range2)))
    if disc < zero:
        return None
    if range_ == 0:
        if height == 0:
            return None
        if speed == 0:
            return nm.acos_lookup(0.0)  # lookup_angle(0) approx
        return nm.acos_lookup(0.0)
    ratio = nm.div(nm.mul(h, h), range2)
    denominator_half = nm.add(ratio, 1.0)
    denominator = nm.store_f64(nm.add(denominator_half, denominator_half))
    root = nm.sqrt_approx(disc)
    numerator = nm.sub(base, root) if high_root else nm.add(root, base)
    quotient = nm.store_f64(nm.div(numerator, denominator))
    if quotient < zero:
        return None
    if speed == 0:
        return nm.acos_lookup(0.0)
    argument = nm.store_f64(nm.div(nm.sqrt_approx(quotient), s))
    return nm.store_f64(nm.acos_lookup(argument))


def fireat_arc_pitch(range_: int, height: int, speed: int, gravity: float, high_root: bool):
    first = _arc_angle(range_, height, speed, gravity, high_root)
    if first is None:
        return None
    second = _arc_angle((range_ + 1) & 0xFFFFFFFF if range_ >= 0xFFFFFFFF else range_ + 1,
                        height, speed, gravity, False)
    invert = (not high_root) and (second is None or second < first)
    return nm.facing16_from_angle(-first if invert else first)


def launch_velocity(source, aim, speed: int, gravity: float = GRAVITY):
    """FireAt launch: returns (vx, vy, vz, pitch) with binary64 velocity."""
    x = float(aim[0] - source[0])
    y = float(aim[1] - source[1])
    z = float(aim[2] - source[2])
    x2 = nm.store_f64(nm.mul(x, x))
    distance = nm.ftol(nm.sqrt_approx(nm.add(nm.add(nm.mul(z, z), nm.mul(y, y)), x2)))
    speed = speed if speed < distance // 2 else distance // 2
    heading = nm.facing16_from_delta(aim[0] - source[0], aim[1] - source[1])
    scale = nm.div(float(speed), nm.sqrt_approx(10000.0))
    seed_x = nm.store_f64(nm.mul(scale, 100.0))
    seed_y = nm.store_f64(nm.mul(scale, 0.0))
    if seed_x == 0.0 and seed_y == 0.0:
        seed_x = 100.0
    horizontal_seed = nm.store_f64(nm.sqrt_approx(nm.add(nm.mul(seed_x, seed_x), nm.mul(seed_y, seed_y))))
    hr = nm.radians_from_facing16(heading)
    cos_h = nm.cos_from_table(hr)
    sin_h = nm.sin_from_table(hr)
    vx = nm.store_f64(nm.mul(cos_h, horizontal_seed))
    vy = nm.store_f64(-nm.mul(sin_h, horizontal_seed))
    vz = 0.0
    horizontal_range = nm.ftol(nm.sqrt_approx(nm.add(nm.mul(y, y), x2)))
    pitch = fireat_arc_pitch(horizontal_range, int(z), speed, gravity, False)
    if pitch is None:
        return None
    magnitude = nm.store_f64(nm.sqrt_approx(nm.add(nm.add(nm.mul(vx, vx), nm.mul(vy, vy)), nm.mul(vz, vz))))
    pr = nm.radians_from_facing16(pitch)
    cosp = nm.cos_from_table(pr)
    sinp = nm.sin_from_table(pr)
    vx = nm.store_f64(nm.mul(cosp, vx))
    vy = nm.store_f64(nm.mul(cosp, vy))
    vz = nm.store_f64(nm.mul(sinp, magnitude))
    return vx, vy, vz, pitch


def lead_aim(aim, target_facing: int, distance: int, shot_speed: int, target_speed: int):
    """led_target_coordinate offset for a moving unit target."""
    numerator = nm.mul(float(target_speed),
                       nm.div(float(distance), nm.mul(float(shot_speed), LEAD_SPEED_FACTOR)))
    lead = nm.ftol(numerator)
    if lead == 0:
        return aim
    angle = nm.radians_from_facing16(target_facing)
    cos_a = nm.cos_from_table(angle)
    sin_a = nm.sin_from_table(angle)
    x = nm.ftol(nm.add(nm.mul(cos_a, float(lead)), float(aim[0])))
    y = nm.ftol(nm.sub(float(aim[1]), nm.mul(sin_a, float(lead))))
    return (x, y, aim[2])


class Projectile:
    """One flying shell: integer position + persistent binary64 velocity."""

    __slots__ = ("owner", "pos", "velocity", "target", "speed", "pitch", "alive")

    def __init__(self, owner, pos, velocity, target=None, speed=0, pitch=0):
        self.owner = owner
        self.pos = list(pos)  # floats holding integer values
        self.velocity = list(velocity)
        self.target = target
        self.speed = speed
        self.pitch = pitch
        self.alive = True

    def step(self, gravity: float = GRAVITY):
        """One BulletClass::AI ballistic step: gravity, move, integer-truncate."""
        vel = self.velocity
        vel[2] = nm.store_f64(nm.sub(vel[2], gravity))
        for i in range(3):
            cand = nm.add(self.pos[i], vel[i])
            self.pos[i] = float(nm.ftol(cand))
        return tuple(int(p) for p in self.pos)
