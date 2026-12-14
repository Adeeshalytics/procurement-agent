"""Command line: `procurement seed` runs the whole Stage 1 load in one command."""

import argparse
import sys
from pathlib import Path

from procurement.config import get_settings
from procurement.db.admin import owner_engine, setup_database
from procurement.generator.build import generate
from procurement.generator.writer import write_dataset
from procurement.seed.load import load_dataset


def _dataset_dir(seed: int, out: str | None) -> Path:
    return Path(out) if out else get_settings().data_dir / "generated" / f"seed-{seed}"


def cmd_generate(args) -> dict:
    out = _dataset_dir(args.seed, args.out)
    manifest = write_dataset(generate(args.seed), out)
    print(f"Generated seed {args.seed} into {out}")
    for name, value in manifest["counts"].items():
        print(f"  {name:<16} {value}")
    return manifest


def cmd_migrate(_args) -> None:
    setup_database(get_settings())
    print("Database migrated; roles and grants applied")


def cmd_load(args) -> dict[str, int]:
    settings = get_settings()
    dataset = _dataset_dir(args.seed, args.dir)
    engine = owner_engine(settings)
    try:
        counts = load_dataset(engine, dataset, settings.data_dir)
    finally:
        engine.dispose()
    print(f"Loaded {dataset}")
    return counts


def cmd_seed(args) -> int:
    cmd_migrate(args)
    args.out = None
    manifest = cmd_generate(args)
    args.dir = None
    counts = cmd_load(args)
    expected = manifest["counts"]
    print(f"\n{'table':<16} {'manifest':>9} {'database':>9}")
    ok = True
    for table, db_count in counts.items():
        want = expected.get(table)
        mark = "" if want == db_count else "  MISMATCH"
        ok = ok and want == db_count
        print(f"{table:<16} {want!s:>9} {db_count:>9}{mark}")
    print("\nSeed load OK" if ok else "\nSeed load FAILED: counts differ")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="procurement")
    sub = parser.add_subparsers(dest="command", required=True)

    g = sub.add_parser("generate", help="generate the synthetic dataset (PDFs + ground truth)")
    g.add_argument("--seed", type=int, default=42)
    g.add_argument("--out", help="output directory (default: data/generated/seed-<seed>)")

    sub.add_parser("migrate", help="apply migrations, roles and grants")

    ld = sub.add_parser("load", help="load a generated dataset into the database")
    ld.add_argument("--seed", type=int, default=42)
    ld.add_argument("--dir", help="dataset directory (default: data/generated/seed-<seed>)")

    s = sub.add_parser("seed", help="migrate, generate and load in one step")
    s.add_argument("--seed", type=int, default=42)

    args = parser.parse_args(argv)
    if args.command == "generate":
        cmd_generate(args)
        return 0
    if args.command == "migrate":
        cmd_migrate(args)
        return 0
    if args.command == "load":
        cmd_load(args)
        return 0
    return cmd_seed(args)


if __name__ == "__main__":
    sys.exit(main())
