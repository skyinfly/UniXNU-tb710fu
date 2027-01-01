#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Inject TB710FU rounded-corner /product properties and /chosen/text-fixups from board.toml into kernel.macho.adt."""

import argparse
import re
import struct
import tomllib
from pathlib import Path

from adt_set_defaults import enc_node
from check_adt_identity import name_of, read_nodes

CS_TEXT_FIXUP_MAX = 64
CS_TEXT_FIXUP_BYTES = 16


def validate_text_fixups(entries: list[str]) -> list[str]:
    if len(entries) > CS_TEXT_FIXUP_MAX:
        raise ValueError(f"text_fixups has {len(entries)} entries > {CS_TEXT_FIXUP_MAX}")
    seen: set[tuple[str, int]] = set()
    for entry in entries:
        if len(entry) >= 160:
            raise ValueError(f"text_fixup entry exceeds 160-byte XNU buffer: {entry}")
        parts = entry.split(",")
        if len(parts) != 4:
            raise ValueError(f"Malformed text_fixup entry: {entry}")
        name, off_hex, orig_hex, repl_hex = parts
        if not name or len(name) >= 64:
            raise ValueError(f"Invalid target name in text_fixup: {entry}")
        if not re.fullmatch(r"[0-9a-fA-F]+", off_hex):
            raise ValueError(f"Invalid hex offset in text_fixup: {entry}")
        off = int(off_hex, 16)
        if off % 4 != 0:
            raise ValueError(f"Unaligned ARM64 offset 0x{off:x} in text_fixup: {entry}")
        orig = bytes.fromhex(orig_hex)
        repl = bytes.fromhex(repl_hex)
        if not orig or len(orig) != len(repl) or len(orig) > CS_TEXT_FIXUP_BYTES:
            raise ValueError(f"Invalid orig/repl length in text_fixup: {entry}")
        if (off & 0x3fff) + len(orig) > 0x4000:
            raise ValueError(f"text_fixup crosses 16 KiB page boundary: {entry}")
        key = (name, off)
        if key in seen:
            raise ValueError(f"Duplicate text_fixup target {name}+0x{off:x}")
        seen.add(key)
    return entries


def set_property(props: list[tuple[str, bytes]], key: str, value: bytes) -> None:
    for idx, (k, _) in enumerate(props):
        if k == key:
            props[idx] = (key, value)
            return
    props.append((key, value))


def inject_rounded_corners(blob: bytes, config: dict) -> bytes:
    tree = read_nodes(blob)
    if enc_node(tree) != blob:
        raise ValueError("Input ADT does not round-trip unchanged")
    _, children = tree

    product_nodes = [c for c in children if name_of(c) == "product"]
    chosen_nodes = [c for c in children if name_of(c) == "chosen"]
    if len(product_nodes) != 1 or len(chosen_nodes) != 1:
        raise ValueError("Expected exactly one /product and one /chosen node in ADT")

    prod_u32 = config.get("adt", {}).get("product", {}).get("u32", {})
    for key in ("artwork-device-subtype", "has-round-cornered-mac-display", "partially-occluded-display"):
        if key in prod_u32:
            set_property(product_nodes[0][0], key, struct.pack("<I", int(prod_u32[key])))

    entries = validate_text_fixups(list(config.get("payload", {}).get("text_fixups", [])))
    if entries:
        table = b"".join(e.encode("ascii") + b"\0" for e in entries)
        set_property(chosen_nodes[0][0], "text-fixups", table)

    updated = enc_node(tree)
    if read_nodes(updated) != tree:
        raise ValueError("Updated ADT failed round-trip readback verification")
    return updated


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adt", required=True, type=Path)
    parser.add_argument("--board", default=Path(__file__).resolve().parents[1] / "board.toml", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()

    config = tomllib.loads(args.board.read_text(encoding="utf-8"))
    updated = inject_rounded_corners(args.adt.read_bytes(), config)
    args.out.write_bytes(updated)
    count = len(config.get("payload", {}).get("text_fixups", []))
    print(f"OK: injected rounded-corner /product u32 flags and {count} /chosen/text-fixups entries -> {args.out} ({len(updated)} B)")


if __name__ == "__main__":
    main()
