#!/usr/bin/env python3
"""Offline DS1512+ SPI image reconstruction; never accesses hardware.

Requires original and fresh *full* SPI dumps and the patched 2 MiB BIOS extracted
from the original dump, after independent firmware-volume/PE verification.
Offsets are from ONE observed ICH10R board, not a discovery mechanism.
"""
import argparse
import hashlib
from pathlib import Path

SPI_SIZE = 0x400000
BIOS_START = 0x11000
BIOS_SIZE = 0x200000
DXE_SIZE = 0x180000
DXE_END = BIOS_START + DXE_SIZE
ERASE_SIZE = 0x1000

def digest(data):
    return hashlib.sha256(data).hexdigest()

def reconstruct(original, fresh, patched):
    if len(original) != SPI_SIZE or len(fresh) != SPI_SIZE:
        raise ValueError("Both SPI dumps must be exactly 4 MiB")
    if len(patched) != BIOS_SIZE:
        raise ValueError("Patched BIOS region must be exactly 2 MiB")
    bios = original[BIOS_START:BIOS_START + BIOS_SIZE]
    if bios[DXE_SIZE:] != patched[DXE_SIZE:]:
        raise ValueError("Patched BIOS changes data outside the expected DXE FV")
    if fresh[BIOS_START:DXE_END] != bios[:DXE_SIZE]:
        raise ValueError("Fresh DXE FV differs from original; rebuild from fresh dump")
    if fresh[:BIOS_START] != original[:BIOS_START]:
        raise ValueError("Descriptor/GbE prefix differs; investigate before continuing")
    candidate = fresh[:BIOS_START] + patched[:DXE_SIZE] + fresh[DXE_END:]
    changed = [i for i in range(SPI_SIZE) if fresh[i] != candidate[i]]
    if not changed:
        raise ValueError("No changed bytes; nothing to patch")
    first, last = changed[0], changed[-1]
    lo = first // ERASE_SIZE * ERASE_SIZE
    hi = ((last + ERASE_SIZE) // ERASE_SIZE * ERASE_SIZE) - 1
    if not (BIOS_START <= lo <= first <= last <= hi < DXE_END):
        raise ValueError("Changes or erase alignment outside DXE FV")
    if candidate[:lo] != fresh[:lo] or candidate[hi+1:] != fresh[hi+1:]:
        raise ValueError("Unexpected change outside selected write region")
    return candidate, lo, hi, first, last, len(changed)

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--original", required=True, type=Path)
    p.add_argument("--fresh", required=True, type=Path)
    p.add_argument("--patched-bios", required=True, type=Path)
    p.add_argument("--output", required=True, type=Path)
    p.add_argument("--layout", required=True, type=Path)
    args = p.parse_args()
    if args.output.resolve() == args.layout.resolve():
        p.error("output and layout must be distinct")
    if args.output.exists() or args.layout.exists():
        p.error("refusing to overwrite an existing output or layout")
    try:
        inputs = [x.read_bytes() for x in (args.original, args.fresh, args.patched_bios)]
        candidate, lo, hi, first, last, count = reconstruct(*inputs)
        with args.output.open("xb") as f:
            f.write(candidate)
        with args.layout.open("x") as f:
            f.write(f"{lo:08x}:{hi:08x} dxe\n")
    except (OSError, ValueError) as exc:
        p.error(str(exc))
    for label, data in zip(("Original SPI", "Fresh SPI", "Patched BIOS"), inputs):
        print(f"{label} SHA256: {digest(data)}")
    print(f"Candidate SHA256: {digest(candidate)}")
    print(f"Changed bytes: {count}; first 0x{first:08x}, last 0x{last:08x}")
    print(f"Layout: {lo:08x}:{hi:08x} dxe")
    print("Offline checks passed. This does not certify firmware bootability.")

if __name__ == "__main__":
    main()
