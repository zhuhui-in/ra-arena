"""VERA20K SimRng port (250-word XOR-lag generator) used for ROF jitter."""
from __future__ import annotations

STATE_WORDS = 250
LAG = 0x67
SEED_TABLE_1 = [0xBAA96887, 0x1E17D32C, 0x03BCDC3C, 0x0F33D1B2]
SEED_TABLE_2 = [0x4B0F3B58, 0xE874F0C3, 0x6955C5A6, 0x55A7CA46]


def _u32(x: int) -> int:
    return x & 0xFFFFFFFF


def _i32(x: int) -> int:
    x &= 0xFFFFFFFF
    return x - 0x100000000 if x & 0x80000000 else x


def seeded_words(seed: int):
    seed = _u32(seed)
    words = [0] * STATE_WORDS
    for index in range(STATE_WORDS):
        previous = seed
        mixed = _u32(index)
        for r in range(4):
            inp = _u32(SEED_TABLE_1[r] ^ mixed)
            high = _i32(inp) >> 16
            low = inp & 0xFFFF
            square_mix = _u32(_i32((-(high * high) & 0xFFFFFFFF) + (low * low)))
            rotated = _u32((_i32(square_mix) >> 16) | ((square_mix << 16) & 0xFFFFFFFF))
            cross = _u32(high * low)
            nxt = _u32(_u32(_u32(rotated ^ SEED_TABLE_2[r]) + cross) ^ previous)
            previous = mixed
            mixed = nxt
        words[index] = mixed
    return words


class SimRng:
    def __init__(self, seed: int):
        self.words = seeded_words(seed)
        self.lead = 0
        self.lagged = LAG

    def next_u32(self) -> int:
        v = _u32(self.words[self.lead] ^ self.words[self.lagged])
        self.words[self.lead] = v
        self.lead += 1
        if self.lead >= STATE_WORDS:
            self.lead = 0
        self.lagged += 1
        if self.lagged >= STATE_WORDS:
            self.lagged = 0
        return v

    def next_range_u32_inclusive(self, low: int, high: int) -> int:
        if low > high:
            low, high = high, low
        if low == high:
            return low
        span = _u32(high - low)
        if span >= 0x7FFFFFFF:
            return _u32(low + 0x80000000)
        mask = 0xFFFFFFFF >> (32 - span.bit_length())
        while True:
            sample = self.next_u32() & mask
            if sample <= span:
                return _u32(low + sample)
