"""Compare the Python simulator against the real VERA/Arena engine.

Runs the VERA oracle (scripted Python bots, see runtime/tank-sim-oracle) and
diffs frame-by-frame snapshots: tank cells, hp buckets and projectile
positions (16-lepton buckets).  ROF jitter is aligned to the VERA run so the
comparison isolates physics and timing rather than RNG choice.

Usage:
  python -m tank_sim.compare_vera --name base --p1 "attack" --p2 "attack" \
      --seed 1 --frames 280 [--limit-frames 60] [--no-run] [--verbose]
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import pathlib
import subprocess
import sys

from . import constants as C
from . import run_match

ROOT = pathlib.Path(__file__).resolve().parent.parent
VERA = ROOT / "target" / "release" / "ra-arena-vera.exe"
ORACLE_DIR = ROOT / "runtime" / "tank-sim-oracle"
SNAP_DIR = ORACLE_DIR / "snaps"
sys.path.insert(0, str(ORACLE_DIR))


def _plan_from_orders(orders):
    """Convert simulator order list into oracle bot plan (default attack)."""
    plan = {}
    for tick, o in enumerate(orders):
        if isinstance(o, str):
            op = o
        else:
            op = o[0]
        if op == "attack":
            continue
        if op == "move":
            d = o[1]
            dist = o[2]
            dx, dy = C.DIRECTION_DELTAS[d]
            plan[tick] = {"op": "move", "dx": dx, "dy": dy, "dist": dist}
        elif op == "wait":
            plan[tick] = {"op": "wait"}
    return plan


def _get_snap(run, f):
    cfg = ROOT / "runs" / run / "engine" / "round-1.json"
    rep = ROOT / "runs" / run / "replays" / "round-1.json"
    r = subprocess.run([str(VERA), "verify", "--config", str(cfg), "--replay", str(rep),
                        "--review-frame", str(f)], capture_output=True, text=True)
    for line in r.stdout.splitlines():
        if line.startswith("SNAPSHOT "):
            return json.loads(line[9:])
    return None


def load_vera_snaps(run, limit=None):
    SNAP_DIR.mkdir(parents=True, exist_ok=True)
    cache = SNAP_DIR / f"{run}.jsonl"
    if cache.exists():
        rows = [json.loads(l) for l in cache.read_text(encoding="utf-8").splitlines() if l.strip()]
        if limit is None or len(rows) >= limit:
            return rows[:limit] if limit else rows
    rep = json.loads((ROOT / "runs" / run / "replays" / "round-1.json").read_text(encoding="utf-8"))
    n = len(rep["ticks"]) + 1
    want = list(range(n if limit is None else min(n, limit)))
    out = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(_get_snap, run, f): f for f in want}
        for fut in concurrent.futures.as_completed(futs):
            f = futs[fut]
            s = fut.result()
            if s is not None:
                out[f] = s
    rows = [out[f] for f in want if f in out]
    if limit is None:
        cache.write_text("\n".join(json.dumps(x) for x in rows), encoding="utf-8")
    return rows


def run_vera(name, p1_orders, p2_orders, seed=1, p1_pos=C.DEFAULT_P1, p2_pos=C.DEFAULT_P2,
             max_frames=600):
    import oracle
    plan1 = _plan_from_orders(p1_orders)
    plan2 = _plan_from_orders(p2_orders)
    out, r, res = oracle.run(name, plan1, plan2, seed=seed,
                             x1=p1_pos[0], y1=p1_pos[1], f1=p1_pos[2],
                             x2=p2_pos[0], y2=p2_pos[1], f2=p2_pos[2],
                             max_frames=max_frames)
    if r.returncode != 0:
        raise RuntimeError(f"VERA run failed rc={r.returncode}: {r.stderr[-500:]}")
    return res


def vera_frame_view(snap):
    rows = []
    for seat in ("p1", "p2"):
        objs = snap["players"][seat]["objects"]
        rows.append([(o[1], o[2], o[3]) for o in objs])
    projs = sorted([p[0] & ~15, p[1] & ~15, p[2] & ~15] for p in snap.get("projectiles", []))
    return rows, projs


def extract_jitters(vera_views):
    """Infer per-seat ROF jitter lists from VERA snapshot fire frames.

    A new shell first appears one flight step from its owner's muzzle.  At
    spawn the east-firing p1 shell has x ~3600+83 and the west-firing p2 shell
    x ~4590-84, far apart, so ownership is unambiguous.
    """
    fires = {0: [], 1: []}
    prev = []
    for f, (tanks, projs) in enumerate(vera_views):
        # projectiles advance monotonically; detect new shells by nearest-x
        unmatched = list(projs)
        for px, py, pz in prev:
            if not unmatched:
                break
            # shell moves ~84 in x per frame; pick nearest candidate
            best = min(range(len(unmatched)),
                       key=lambda i: abs(unmatched[i][0] - px) + abs(unmatched[i][1] - py))
            cand = unmatched[best]
            if abs(cand[0] - px) <= 130 and abs(cand[1] - py) <= 80:
                unmatched.pop(best)
        # remaining shells are freshly fired this frame
        for sx, sy, sz in unmatched:
            # p1 fires east (starts left), p2 fires west (starts right)
            owner = 0 if sx < 4100 else 1
            fires[owner].append(f)
        prev = projs
    jit = {}
    for seat in (0, 1):
        fr = fires[seat]
        jit[seat] = [fr[i + 1] - fr[i] - C.WEAPON_ROF for i in range(len(fr) - 1)]
    return jit, fires


def compare(name, p1_orders, p2_orders, seed=1, p1_pos=C.DEFAULT_P1, p2_pos=C.DEFAULT_P2,
            max_frames=600, limit_frames=None, run_engine=True, verbose=False):
    if run_engine:
        run_vera(name, p1_orders, p2_orders, seed, p1_pos, p2_pos, max_frames)
    snaps = load_vera_snaps(name, limit=limit_frames)
    views = [vera_frame_view(s) for s in snaps]
    jit, fires = extract_jitters(views)

    trace = []
    sim, result = run_match(
        p1_orders, p2_orders, seed=seed,
        p1=tuple(p1_pos), p2=tuple(p2_pos), max_frames=max_frames,
        trace=lambda s: trace.append(s), rof_jitters=jit)

    n = min(len(trace), len(views))
    diffs = []
    cat_counts = {"tank": 0, "hp": 0, "proj": 0}
    for f in range(n):
        s = trace[f]
        vt, vp = views[f]
        mt = [[], []]
        for t in s["tanks"]:
            if t["alive"]:
                mt[t["id"] - 1].append((t["cell"][0], t["cell"][1], t["hp_pct"]))
        vv = [[tuple(x) for x in row] for row in vt]
        tank_ok = mt == vv
        mp = sorted([[p[0] & ~15, p[1] & ~15, p[2] & ~15] for p in s["projectiles"]])
        proj_ok = mp == vp
        if not tank_ok:
            if [x[:2] for row in mt for x in row] != [x[:2] for row in vv for x in row]:
                cat_counts["tank"] += 1
            if [x[2] for row in mt for x in row] != [x[2] for row in vv for x in row]:
                cat_counts["hp"] += 1
        if not proj_ok:
            cat_counts["proj"] += 1
        if not tank_ok or not proj_ok:
            diffs.append((f, mt, vv, mp, vp))
    return {
        "name": name, "frames_compared": n,
        "mismatch_frames": len(diffs), "categories": cat_counts,
        "first_diffs": diffs[:10], "jitters": jit, "fires": fires,
        "sim_result": result, "trace": trace, "views": views, "verbose": verbose,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="Compare tank_sim against VERA engine")
    ap.add_argument("--name", required=True)
    ap.add_argument("--p1", default="attack")
    ap.add_argument("--p2", default="attack")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--frames", type=int, default=600)
    ap.add_argument("--limit-frames", type=int, default=None)
    ap.add_argument("--no-run", action="store_true", help="reuse existing VERA run")
    ap.add_argument("--p1-pos", default="13,25,64")
    ap.add_argument("--p2-pos", default="18,25,192")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args(argv)
    from . import parse_sequence
    p1 = parse_sequence(args.p1)
    p2 = parse_sequence(args.p2)
    p1pos = tuple(int(x) for x in args.p1_pos.split(","))
    p2pos = tuple(int(x) for x in args.p2_pos.split(","))
    r = compare(args.name, p1, p2, args.seed, p1pos, p2pos, args.frames,
                args.limit_frames, run_engine=not args.no_run, verbose=args.verbose)
    print(f"scenario={r['name']} compared={r['frames_compared']} "
          f"mismatch_frames={r['mismatch_frames']} categories={r['categories']}")
    print("sim_result:", json.dumps(r["sim_result"], ensure_ascii=False))
    print("jitters:", r["jitters"], "fires:", r["fires"])
    for f, mt, vv, mp, vp in r["first_diffs"][:8]:
        print(f"  f{f}: tanks mine={mt} vera={vv}")
        if mp != vp:
            print(f"      proj mine={mp} vera={vp}")
    return 0 if r["mismatch_frames"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
