#!/usr/bin/env python3
"""Search scoped ArtWorkshop resources and report candidate coverage."""

import argparse
import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True

from contracts import read, require
from inventory import Inventory, fields


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    commands = parser.add_subparsers(dest="action", required=True)
    for name in ("search", "coverage"):
        command = commands.add_parser(name)
        command.add_argument("--input", required=True)
        command.add_argument("--fixture", action="store_true")
    args = parser.parse_args()
    payload = "query" if args.action == "search" else "scenarios"
    try:
        root = args.root.resolve(strict=True)
        require(root.is_dir(), "An existing ArtWorkshop directory is required")
        document = read(root, args.input, "library operation input")
        fields(document, {"schema", "library", payload}, "library operation input")
        catalog = read(root, document["library"], "catalog")
        inventory = Inventory(root, catalog, args.fixture)
        method = inventory.search if args.action == "search" else inventory.coverage
        print(json.dumps(method(document[payload]), ensure_ascii=False, sort_keys=True, allow_nan=False))
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"ArtWorkshop library: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
