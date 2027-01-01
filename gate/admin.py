"""Commands for the operator of a place, on its computer: python -m gate.admin --place FOLDER ..."""
import argparse
import json
import re
import sqlite3
import time
from contextlib import closing
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from bang import Place
from naegong.goods import ADDED_RATING, NO_RATING, PRODUCTS, RECORD_ERASER
from naegong.profile import Refused

from .board import LINE
from .store import SCHEMA

MAX_BALANCE = 999_999_999       # as much as a deed can say
MAX_COUNT = (1 << 32) - 1     # the inventory's item count
RECORD_ITEMS = {*ADDED_RATING, NO_RATING, RECORD_ERASER}
CATALOG = {code: product for code, product in PRODUCTS.items()
           if not product.club and RECORD_ITEMS.isdisjoint(product.items)}


def positive(text: str) -> int:
    value = int(text)
    if not 0 < value <= MAX_BALANCE:
        raise argparse.ArgumentTypeError(f"expected a whole number from 1 to {MAX_BALANCE}")
    return value


def whole(text: str) -> int:
    value = int(text)
    if not 0 <= value <= MAX_COUNT:
        raise argparse.ArgumentTypeError(f"expected a whole number from 0 to {MAX_COUNT}")
    return value


def moment(text: str) -> int:
    """2027-02-05T20:00, by this computer's clock, or with a zone: 2027-02-05T20:00+09:00."""
    return int(datetime.fromisoformat(text).timestamp())


def write_down(folder: Path, table: str, **row: str) -> None:
    """For gate, which looks every few seconds while it runs."""
    with closing(sqlite3.connect(folder / "gate.db", timeout=10)) as db, db:
        db.executescript(SCHEMA)
        db.execute(f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                   tuple(row.values()))


def run(folder: Path, args: argparse.Namespace) -> None:
    if args.command == "notice":
        write_down(folder, "notices", text=args.text)
        print("It is shown in a few seconds, if gate runs.")
        return
    place = Place(folder)
    key = place.ledger.book.names.get(args.nickname)
    if key is None or args.nickname.startswith("@"):
        raise ValueError(f"No player with nickname {args.nickname!r}.")
    profile = place.player(key).profile
    if args.command == "show":
        print(json.dumps(dict(nickname=args.nickname, tp=profile.points, cubes=profile.cubes,
                              items={code: asdict(item) for code, item in profile.items.items()}),
                         ensure_ascii=False, indent=2))
        return
    if args.command == "grant-item":
        product = CATALOG.get(args.code)
        if product is None:
            raise ValueError(f"Product {args.code!r} is unavailable for grants. See catalog.")
        profile.add(product)
        words = f"grant-item {product.code}"
    elif args.command == "set-school":
        name = re.sub(r"[^\w ]", "", args.name).encode("cp949", "ignore")
        words = f"school {args.rank} {name.decode('cp949', 'ignore').strip()}"
    elif args.command == "news":
        words = f"post news {args.title}{LINE}{args.text}"
    elif args.command == "poll":
        words = f"poll {args.days} {LINE.join([args.question, *args.choices])}"
    elif args.command == "remove":
        words = f"remove {args.id}"
    elif args.command == "event":
        if not time.time() + 60 < args.begin < args.end:
            raise ValueError("An event begins in a minute at the earliest, and ends after that.")
        words = f"event {args.what} {args.times} {args.begin} {args.end}"
    else:
        words = f"{args.command} {args.amount}"
    write_down(folder, "grants", name=args.nickname, words=words)
    print(f"{args.nickname}: {words}. It is given in a few seconds, or as soon as gate runs.")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--place", type=Path, metavar="FOLDER", help="the place, as gate has it")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("catalog", help="list product codes available for grants")
    commands.add_parser("show", help="show a player's balances and items").add_argument("nickname")
    for command, help_text, argument, convert in (
        ("grant-item", "grant one shop product", "code", str.upper),
        ("grant-tp", "add TP", "amount", positive),
        ("grant-cubes", "add Happy Cubes", "amount", positive),
    ):
        grant = commands.add_parser(command, help=help_text)
        grant.add_argument("nickname")
        grant.add_argument(argument, type=convert)
    school = commands.add_parser("set-school", help="set a player's school and rank in it")
    school.add_argument("nickname")
    school.add_argument("name")
    school.add_argument("rank", nargs="?", type=whole, default=0)
    for command, help_text, *arguments in (
        ("news", "write news for the web site, by this player", "title", "text"),
        ("poll", "begin a poll there", "days", "question", "choices"),
        ("remove", "take a post, a reply or a poll off it, whoever wrote it", "id")):
        site = commands.add_parser(command, help=help_text)
        for argument in ("nickname", *arguments):
            site.add_argument(argument, type=positive if argument == "days" else str,
                              nargs="+" if argument == "choices" else None)
    event = commands.add_parser("event", help="let the games that begin in a time bring more")
    event.add_argument("nickname", help="who makes it")
    event.add_argument("what", choices=("tp", "rating"), help="rating: the 내공 that is won")
    event.add_argument("times", type=int, choices=range(2, 10))
    event.add_argument("begin", type=moment, help="2027-02-05T20:00, by this computer's clock")
    event.add_argument("end", type=moment)
    commands.add_parser("notice", help="show a text to everyone online").add_argument("text")
    args = parser.parse_args(argv)
    if args.command == "catalog":
        for code, product in CATALOG.items():
            print(f"{code}\t{product.tab}\t{product.name}")
        return
    if args.place is None:
        parser.error("--place is required for this command")
    try:
        run(args.place, args)
    except Refused:
        parser.exit(1, "Grant refused by the shop's inventory or eligibility rules.\n")
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
