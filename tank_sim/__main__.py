"""Command line entry point: python -m tank_sim ..."""
from __future__ import annotations

import argparse
import json
import sys

from . import constants as C
from . import parse_sequence, run_match


def _parse_pos(text, default):
    if not text:
        return default
    parts = [p.strip() for p in text.split(",")]
    if len(parts) != 3:
        raise argparse.ArgumentTypeError("position must be X,Y,FACING")
    return (int(parts[0]), int(parts[1]), int(parts[2]))


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="python -m tank_sim",
        description="Frame-accurate 1v1 HTNK duel simulator (Flat25x25, heights 0). "
                    "Orders are issued every 16 frames; only 'attack' and 8-direction "
                    "moves of 1/3/5 cells are supported.")
    ap.add_argument("--p1", default=None,
                    help="p1 orders per decision tick separated by ';', "
                         "e.g. \"attack;move NE 1;attack\". Missing ticks default to attack.")
    ap.add_argument("--p2", default=None, help="p2 orders, same format as --p1")
    ap.add_argument("--orders", metavar="JSON",
                    help='JSON file {"p1": [...], "p2": [...]} with one order per tick')
    ap.add_argument("--seed", type=int, default=C.DEFAULT_SEED, help="ROF jitter RNG seed")
    ap.add_argument("--frames", type=int, default=600, help="max frames")
    ap.add_argument("--p1-pos", default=None, help="x,y,facingByte (default 13,25,64)")
    ap.add_argument("--p2-pos", default=None, help="x,y,facingByte (default 18,25,192)")
    ap.add_argument("--out", default=None, help="write result JSON here")
    ap.add_argument("--trace", default=None,
                    help="write per-frame JSONL state (tanks + projectiles) here")
    ap.add_argument("--jitter", default=None,
                    help="explicit ROF jitter list per seat shot index, e.g. 0,2,0,1 "
                         "(applied to both seats; default: SimRng(seed) draws)")
    ap.add_argument("--quiet", action="store_true", help="do not print summary")
    args = ap.parse_args(argv)

    p1_seq, p2_seq = [], []
    if args.orders:
        data = json.load(open(args.orders, encoding="utf-8"))
        p1_seq = data.get("p1", [])
        p2_seq = data.get("p2", [])
    if args.p1 is not None:
        p1_seq = parse_sequence(args.p1)
    if args.p2 is not None:
        p2_seq = parse_sequence(args.p2)

    trace_f = None
    trace_fn = None
    if args.trace:
        trace_f = open(args.trace, "w", encoding="utf-8")

        def trace_fn(snap):
            trace_f.write(json.dumps(snap, separators=(",", ":")) + "\n")

    jitters = None
    if args.jitter:
        jitters = [int(x) for x in args.jitter.split(",") if x.strip() != ""]
    try:
        sim, result = run_match(
            p1_seq, p2_seq, seed=args.seed,
            p1=_parse_pos(args.p1_pos, C.DEFAULT_P1),
            p2=_parse_pos(args.p2_pos, C.DEFAULT_P2),
            max_frames=args.frames, trace=trace_fn, rof_jitters=jitters)
    finally:
        if trace_f is not None:
            trace_f.flush()
            trace_f.close()

    text = json.dumps(result, ensure_ascii=False)
    if args.out:
        open(args.out, "w", encoding="utf-8").write(text + "\n")
    if not args.quiet:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
