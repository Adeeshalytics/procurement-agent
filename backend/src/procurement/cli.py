"""Command line.

`procurement seed` runs the whole load in one command: migrate, generate, parse the PDFs,
load the parsed tenders and embed the clauses. `--source truth` loads ground truth instead
(no model calls; for offline runs and CI).
"""

import argparse
import json
import logging
import sys
from pathlib import Path

from procurement.config import get_settings
from procurement.db.admin import owner_engine, setup_database
from procurement.generator.build import generate
from procurement.generator.writer import write_dataset
from procurement.seed.load import load_dataset


def _generated_dir(seed: int) -> Path:
    return get_settings().data_dir / "generated" / f"seed-{seed}"


def _parsed_dir(seed: int) -> Path:
    return get_settings().data_dir / "parsed" / f"seed-{seed}"


def cmd_generate(args) -> dict:
    out = Path(args.out) if getattr(args, "out", None) else _generated_dir(args.seed)
    manifest = write_dataset(generate(args.seed), out)
    print(f"Generated seed {args.seed} into {out}")
    for name, value in manifest["counts"].items():
        print(f"  {name:<16} {value}")
    return manifest


def cmd_migrate(_args) -> None:
    setup_database(get_settings())
    print("Database migrated; roles and grants applied")


def cmd_parse(args) -> dict:
    from procurement.llm import get_llm
    from procurement.parsing.run import parse_dataset

    src, out = _generated_dir(args.seed), _parsed_dir(args.seed)
    if not (src / "manifest.json").exists():
        cmd_generate(args)
    llm = get_llm()
    print(f"Parsing {src} with {llm.provider}/{llm.model}")
    report = parse_dataset(src, out, llm)
    s = report["summary"]
    print(f"\n{'tender':<7} {'items exp/got':>13} {'clauses exp/got':>15} {'flagged':>8}  check")
    for t in report["tenders"]:
        print(
            f"{t['tender_id']:<7} {t['items_expected']:>6}/{t['items_parsed']:<6} "
            f"{t['clauses_expected']:>7}/{t['clauses_parsed']:<7} {t['items_flagged']:>8}  "
            f"{'pass' if t['passed'] else 'FAIL'}"
        )
    print(
        "\nAccuracy (code):  " + ", ".join(f"{k} {100 * v['rate']:.1f}%" for k, v in s["code_fields"].items())
    )
    print(f"Requirements:     {100 * s['requirements']['rate']:.1f}%")
    print(
        "Accuracy (model): " + ", ".join(f"{k} {100 * v['rate']:.1f}%" for k, v in s["model_fields"].items())
    )
    u = report["usage"]
    print(
        f"Model calls: {u['model_calls']} ({u['cached_calls']} from cache), "
        f"tokens in/out {u['input_tokens']}/{u['output_tokens']}"
    )
    print(f"Report: {out / 'report.md'}")
    print("\nParse check OK" if s["passed"] else "\nParse check FAILED")
    return report


def cmd_load(args) -> dict[str, int]:
    settings = get_settings()
    if getattr(args, "dir", None):
        dataset = Path(args.dir)
    else:
        dataset = _parsed_dir(args.seed) if args.source == "parsed" else _generated_dir(args.seed)
    engine = owner_engine(settings)
    try:
        counts = load_dataset(engine, dataset, settings.data_dir)
    finally:
        engine.dispose()
    print(f"Loaded {dataset}")
    return counts


def cmd_index(_args) -> int:
    from procurement.llm import get_llm
    from procurement.search import index_chunks

    llm = get_llm()
    engine = owner_engine(get_settings())
    try:
        n = index_chunks(engine, llm)
    finally:
        engine.dispose()
    print(f"Embedded {n} clauses with {llm.embedding_model}")
    return n


def cmd_search(args) -> int:
    from procurement.llm import get_llm
    from procurement.search import search

    engine = owner_engine(get_settings())
    try:
        with engine.connect() as conn:
            hits = search(conn, get_llm(), args.tender, args.query, k=args.k)
    finally:
        engine.dispose()
    if not hits:
        print("No clause supports an answer to this query.")
        return 0
    for h in hits:
        print(
            f"{h.citation()}  {h.heading}  [score {h.score}, keyword #{h.keyword_rank}, "
            f"vector #{h.vector_rank}, similarity {h.similarity}]"
        )
        print(f"    {h.text}")
        for a in h.amended_by:
            print(
                f"    -> amended by Section {a['section']}, {a['clause_no']} (page {a['page']}): {a['text']}"
            )
        if h.amends:
            print(f"    -> amends Section {h.amends['section']}, {h.amends['clause_no']}")
    return 0


def cmd_seed(args) -> int:
    cmd_migrate(args)
    args.out = None
    manifest = cmd_generate(args)
    ok = True
    if args.source == "parsed":
        report = cmd_parse(args)
        ok = report["summary"]["passed"]
        expected = json.loads((_parsed_dir(args.seed) / "manifest.json").read_text(encoding="utf-8"))[
            "counts"
        ]
    else:
        expected = manifest["counts"]
    args.dir = None
    counts = cmd_load(args)
    print(f"\n{'table':<16} {'expected':>9} {'database':>9}")
    for table, db_count in counts.items():
        want = expected.get(table)
        mark = "" if want == db_count else "  MISMATCH"
        ok = ok and want == db_count
        print(f"{table:<16} {want!s:>9} {db_count:>9}{mark}")
    if not args.no_embed:
        cmd_index(args)
    print(f"\nSeed load OK ({args.source})" if ok else "\nSeed load FAILED")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(prog="procurement")
    sub = parser.add_subparsers(dest="command", required=True)

    g = sub.add_parser("generate", help="generate the synthetic dataset (PDFs + ground truth)")
    g.add_argument("--seed", type=int, default=42)
    g.add_argument("--out", help="output directory (default: data/generated/seed-<seed>)")

    sub.add_parser("migrate", help="apply migrations, roles and grants")

    p = sub.add_parser("parse", help="parse the tender PDFs and score them against ground truth")
    p.add_argument("--seed", type=int, default=42)

    ld = sub.add_parser("load", help="load a dataset into the database")
    ld.add_argument("--seed", type=int, default=42)
    ld.add_argument("--source", choices=("parsed", "truth"), default="parsed")
    ld.add_argument("--dir", help="dataset directory (overrides --seed and --source)")

    sub.add_parser("index", help="embed clauses that have no embedding from the current model")

    sr = sub.add_parser("search", help="search a tender's clauses")
    sr.add_argument("tender")
    sr.add_argument("query")
    sr.add_argument("-k", type=int, default=5)

    s = sub.add_parser("seed", help="migrate, generate, parse, load and embed in one step")
    s.add_argument("--seed", type=int, default=42)
    s.add_argument("--source", choices=("parsed", "truth"), default="parsed")
    s.add_argument("--no-embed", action="store_true", help="skip clause embeddings (no model calls)")

    args = parser.parse_args(argv)
    handlers = {
        "generate": cmd_generate,
        "migrate": cmd_migrate,
        "parse": cmd_parse,
        "load": cmd_load,
        "index": cmd_index,
        "search": cmd_search,
    }
    if args.command in handlers:
        result = handlers[args.command](args)
        if args.command == "parse":
            return 0 if result["summary"]["passed"] else 1
        return 0
    return cmd_seed(args)


if __name__ == "__main__":
    sys.exit(main())
