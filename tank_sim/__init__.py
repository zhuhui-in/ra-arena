"""RA Arena 1v1 HTNK Python simulator."""
from .engine import Simulation, Tank, Shell, Facing
from . import constants

__all__ = ["Simulation", "Tank", "Shell", "Facing", "constants", "parse_order", "run_match"]


def parse_order(text):
    """Parse one command: 'attack', 'wait', or 'move <DIR> <1|3|5>'."""
    if isinstance(text, (tuple, list)):
        return tuple(text)
    if isinstance(text, dict):
        op = text.get("op") or text.get("type")
        if op in ("attack", "wait"):
            return op
        if op == "move":
            return ("move", normalise_dir(text["dir"]), int(text["dist"]))
        raise ValueError(f"bad order dict: {text!r}")
    s = str(text).strip()
    low = s.lower()
    if low in ("attack", "a"):
        return "attack"
    if low in ("wait", "w", "none"):
        return "wait"
    parts = s.replace(",", " ").replace(":", " ").replace(";", " ").split()
    if not parts:
        return "attack"
    if parts[0].lower() == "move":
        if len(parts) != 3:
            raise ValueError(f"move order needs DIR and 1|3|5: {text!r}")
        d = normalise_dir(parts[1])
        dist = int(parts[2])
    else:
        # allow 'moveNE1' / 'NE1'
        token = parts[0]
        upper = token.upper()
        if upper.startswith("MOVE"):
            upper = upper[4:]
        d = normalise_dir(upper[:-1])
        dist = int(upper[-1])
    if dist not in constants.ALLOWED_MOVE_DISTANCES:
        raise ValueError(f"move distance must be 1, 3 or 5 (got {dist})")
    return ("move", d, dist)


def normalise_dir(token):
    t = str(token).strip().upper()
    aliases = {"N": 0, "NORTH": 0, "NE": 1, "NORTHEAST": 1, "E": 2, "EAST": 2, "SE": 3,
               "SOUTHEAST": 3, "S": 4, "SOUTH": 4, "SW": 5, "SOUTHWEST": 5, "W": 6,
               "WEST": 6, "NW": 7, "NORTHWEST": 7}
    if t in aliases:
        return aliases[t]
    if t.isdigit() and 0 <= int(t) <= 7:
        return int(t)
    raise ValueError(f"unknown direction: {token!r} (use N,NE,E,SE,S,SW,W,NW)")


def parse_sequence(text):
    """Parse 'attack;move NE 1;attack' into per-decision-tick order list."""
    if text is None:
        return []
    if isinstance(text, (list, tuple)):
        return [parse_order(o) for o in text]
    s = str(text).strip()
    if not s:
        return []
    return [parse_order(part) for part in s.split(";") if part.strip()]


def run_match(p1_orders, p2_orders, seed=constants.DEFAULT_SEED, p1=(None, None, None),
              p2=(None, None, None), max_frames=600, trace=None, rof_jitters=None):
    sim = Simulation(seed=seed, p1=p1, p2=p2, max_frames=max_frames, rof_jitters=rof_jitters)
    sim.set_orders(0, parse_sequence(p1_orders))
    sim.set_orders(1, parse_sequence(p2_orders))
    return sim, sim.run(trace=trace)
