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


def _print_item(a) -> None:
    print(
        f"\n{a.item_id}  item {a.item_no}: {a.material_name} ({a.pharmacopoeia_grade})"
        + ("  [row awaits review]" if a.item_validation_status == "needs_review" else "")
    )
    for q in a.quotes:
        price = f"{q.price.total_usd} USD" if q.price else "not priced"
        print(
            f"  {q.quote_id}  {q.supplier_id}/{q.manufacturer_id}  {q.verdict:<13}  {price:>14}  {q.reason}"
        )
        for c in q.checks:
            if c.result != "pass":
                cites = ", ".join(
                    f"{x.section} {x.clause_no}" + (f" p.{x.page}" if x.page else "") for x in c.citations
                )
                print(f"      {c.check}: {c.result} - {c.reason}  [{cites}]")
        if q.rfq_documents:
            print(f"      RFQ needed for: {', '.join(q.rfq_documents)}")
        print(f"      samples: {'waived' if q.samples.waived else 'required'} - {q.samples.reason}")
    sel = a.selection
    line = f"  selection: {sel.result} - {sel.reason}"
    if sel.price:
        line += (
            f"\n    {sel.selected_quote_id}: {sel.price.unit_price_usd} x {sel.price.quantity_kg} kg = "
            f"{sel.price.total_usd} USD C&F; commission {sel.price.commission_rate:%} = "
            f"{sel.price.commission_usd} USD (separate)"
        )
    print(line)


def cmd_check(args) -> int:
    from procurement.rules import assess_item, config_from_settings
    from procurement.rules.loaders import dataset_inputs, db_inputs, quoted_item_ids

    cfg = config_from_settings(get_settings())
    if args.dir:
        inputs = [
            i
            for k, i in sorted(dataset_inputs(Path(args.dir), args.tender).items())
            if not args.item or k == args.item
        ]
    else:
        engine = owner_engine(get_settings())
        try:
            with engine.connect() as conn:
                ids = [args.item] if args.item else quoted_item_ids(conn, args.tender)
                inputs = [db_inputs(conn, i) for i in ids]
        finally:
            engine.dispose()
    if not inputs:
        print("No quoted items found.")
        return 1
    for i in inputs:
        _print_item(assess_item(i, cfg))
    return 0


def cmd_mcp(args) -> int:
    from procurement.mcp_server.server import run

    run("stdio" if args.stdio else "http", host=args.host, port=args.port)
    return 0


def cmd_agent(args) -> int:
    from procurement.agent.run import cmd_run, cmd_trace

    return cmd_run(args) if args.agent_command == "run" else cmd_trace(args)


def cmd_eval(args) -> int:
    from procurement.evals.report import format_comparison, format_summary, load

    if args.eval_command == "report":
        docs = [load(Path(f)) for f in args.files]
        print(format_summary(docs[0]) if len(docs) == 1 else format_comparison(docs[0], docs[1]))
        return 0
    from procurement.evals.runner import QuotaExhausted, run_eval

    try:
        path = run_eval(
            case_ids=args.cases.split(",") if args.cases else None,
            repeats=args.repeats,
            resume=Path(args.resume) if args.resume else None,
        )
    except QuotaExhausted:
        return 2
    print()
    print(format_summary(load(path)))
    print(f"\nSaved {path}")
    return 0


def _read_password(args) -> str:
    import getpass
    import os

    if args.password_env:
        password = os.environ.get(args.password_env, "")
        if not password:
            raise SystemExit(f"{args.password_env} is not set")
        return password
    first = getpass.getpass("Password (at least 12 characters): ")
    if first != getpass.getpass("Repeat it: "):
        raise SystemExit("The passwords do not match.")
    return first


def cmd_user(args) -> int:
    from sqlalchemy.exc import IntegrityError

    from procurement.api import auth

    engine = owner_engine(get_settings())
    try:
        if args.user_command == "list":
            for u in auth.list_users(engine):
                state = "active" if u.is_active else "disabled"
                print(f"{u.username:<20} {u.display_name:<30} {state:<9} {u.created_at:%Y-%m-%d}")
            return 0
        if args.user_command == "add":
            try:
                auth.add_user(engine, args.username, args.name or args.username, _read_password(args))
            except IntegrityError:
                print(f"Could not add {args.username}: the name is taken or not allowed (a-z, 0-9, . _ -).")
                return 1
            except ValueError as exc:
                print(f"Could not add {args.username}: {exc}.")
                return 1
            print(f"Added {args.username}.")
            return 0
        if args.user_command == "password":
            try:
                done = auth.set_password(engine, args.username, _read_password(args))
            except ValueError as exc:
                print(f"Not changed: {exc}.")
                return 1
        else:
            done = auth.set_active(engine, args.username, args.user_command == "enable")
        print(f"Done for {args.username}." if done else f"No user {args.username}.")
        return 0 if done else 1
    finally:
        engine.dispose()


def cmd_api(args) -> int:
    import uvicorn

    uvicorn.run("procurement.api.app:create_app", factory=True, host=args.host, port=args.port)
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


def cmd_demo(args) -> int:
    from procurement import demo

    settings = get_settings()
    if args.demo_command == "record":
        path = demo.record(settings, Path(args.out) if args.out else demo.DEMO_FILE)
        print(f"Saved {path}")
        return 0
    from procurement.db.admin import owner_engine

    doc = json.loads(Path(args.file or demo.DEMO_FILE).read_text(encoding="utf-8"))
    engine = owner_engine(settings)
    try:
        added = demo.load_runs(engine, doc)
    finally:
        engine.dispose()
    print(", ".join(f"{k} {v}" for k, v in added.items()))
    return 0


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

    ck = sub.add_parser("check", help="run the compliance rules on a tender's quoted items")
    ck.add_argument("tender")
    ck.add_argument("--item", help="one item id, e.g. T01-005")
    ck.add_argument("--dir", help="read a dataset directory instead of the database")

    mc = sub.add_parser("mcp", help="run the MCP server (Streamable HTTP at /mcp, or stdio)")
    mc.add_argument("--stdio", action="store_true")
    mc.add_argument("--host", default="127.0.0.1")
    mc.add_argument("--port", type=int, default=8001)

    ag = sub.add_parser("agent", help="run the agent, or show a run's trace")
    agsub = ag.add_subparsers(dest="agent_command", required=True)
    ar = agsub.add_parser("run", help="run the agent on one item, or on every quoted item of a tender")
    ar.add_argument("tender")
    ar.add_argument("--item", help="one item id, e.g. T01-021")
    ar.add_argument("--url", help="use an MCP server over HTTP, e.g. http://127.0.0.1:8001/mcp")
    ar.add_argument("--allow-quote-rfq", action="store_true", help="with --item: may stage QUOTE RFQs")
    at = agsub.add_parser("trace", help="print a run step by step")
    at.add_argument("run_id")

    ev = sub.add_parser("eval", help="run the eval set, or report on saved runs")
    evsub = ev.add_subparsers(dest="eval_command", required=True)
    er = evsub.add_parser("run", help="run the eval cases against a fresh eval database")
    er.add_argument("--cases", help="comma-separated case ids, e.g. C01,S02 (default: all)")
    er.add_argument("--repeats", type=int, default=3)
    er.add_argument("--resume", help="a saved results file to continue")
    ep = evsub.add_parser("report", help="summarize a saved run, or compare two")
    ep.add_argument("files", nargs="+", help="one results file, or two to compare")

    us = sub.add_parser("user", help="manage the people who can sign in to the web app")
    ussub = us.add_subparsers(dest="user_command", required=True)
    ussub.add_parser("list", help="list users")
    ua = ussub.add_parser("add", help="add a user (asks for the password)")
    ua.add_argument("username")
    ua.add_argument("--name", help="display name")
    ua.add_argument("--password-env", help="read the password from this environment variable instead")
    upw = ussub.add_parser("password", help="set a new password; signs the user out everywhere")
    upw.add_argument("username")
    upw.add_argument("--password-env", help="read the password from this environment variable instead")
    for name, text in (("disable", "stop a user signing in"), ("enable", "let a user sign in again")):
        ussub.add_parser(name, help=text).add_argument("username")

    api = sub.add_parser("api", help="run the FastAPI server for the web app")
    api.add_argument("--host", default="127.0.0.1")
    api.add_argument("--port", type=int, default=8000)

    dm = sub.add_parser("demo", help="record runs for the public demo, or load the recording")
    dmsub = dm.add_subparsers(dest="demo_command", required=True)
    dmsub.add_parser(
        "record", help="run the agent on the demo items (model calls) and save the runs"
    ).add_argument("--out", help="output file (default: backend/demo/recorded_runs.json)")
    dmsub.add_parser("load", help="load the recorded runs into the database (as the owner)").add_argument(
        "--file", help="recording to load (default: backend/demo/recorded_runs.json)"
    )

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
        "check": cmd_check,
        "mcp": cmd_mcp,
        "agent": cmd_agent,
        "eval": cmd_eval,
        "user": cmd_user,
        "demo": cmd_demo,
        "api": cmd_api,
    }
    if args.command in handlers:
        result = handlers[args.command](args)
        if args.command == "parse":
            return 0 if result["summary"]["passed"] else 1
        return result if args.command in ("check", "agent", "eval", "user", "demo") else 0
    return cmd_seed(args)


if __name__ == "__main__":
    sys.exit(main())
