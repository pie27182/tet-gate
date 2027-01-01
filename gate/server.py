"""gate FOLDER [--host ADDRESS] [--web FOLDER] ...: a place for the players of Hangame Tetris.

FOLDER is a place as bang has it, with "key" and "places". It is one channel of the game, and its
number is that of its line in "places". The channels of all places are in the list that players get,
and everything that they have is the same in all."""
import argparse
import asyncio
import logging
import signal
import ssl
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path

from bang import Place
from bang.net import Net
from hgwire import ProtocolError

from . import channel, front, game
from .accounts import Accounts
from .players import ClientLobby
from .settings import (
    ACCOUNTS_PORT,
    DIRECTORY_PORT,
    PLACES_PORT,
    ROLL_CALL,
    WEB_PORT,
    ports,
)
from .site import Site
from .store import Store
from .web import Door, forward

log = logging.getLogger("gate")


def main(argv: list[str] | None = None) -> int:
    options = parse(argv)
    logging.basicConfig(level=options.log_level, format="%(asctime)s %(levelname)s %(message)s")
    try:
        asyncio.run(run(options))
    except asyncio.CancelledError:
        log.info("stopped")
        return 0
    except (OSError, ValueError) as error:
        log.error("%s", error)
    return 1


def parse(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="gate", description=__doc__.partition("\n")[0])
    add = parser.add_argument
    add("folder", type=Path, metavar="FOLDER", help="with key and places")
    add("--host", default="127.0.0.1", metavar="ADDRESS",
        help="listen here (default: %(default)s, for this computer only; 0.0.0.0: everywhere)")
    add("--web", type=Path, metavar="FOLDER",
        help="serve the browser client that is in this folder (default: none)")
    add("--site", type=Path, metavar="FOLDER",
        help="and the web site that is in this folder; the game is at /play/ then (default: none)")
    add("--web-port", type=int, default=WEB_PORT, metavar="PORT",
        help="the port for browsers, for all channels (default: %(default)s)")
    add("--tls-cert", type=Path, metavar="PEM",
        help="certificate for the account service and for browsers")
    add("--tls-key", type=Path, metavar="PEM", help="and its private key")
    add("--log-level", default="INFO", choices=["DEBUG", "INFO", "WARNING"],
        help="DEBUG shows every message (default: %(default)s)")
    options = parser.parse_args(argv)
    if bool(options.tls_cert) != bool(options.tls_key):
        parser.error("--tls-cert and --tls-key go together")
    if options.site and not options.web:
        parser.error("--site goes with --web")
    for folder in filter(None, (options.web, options.site)):
        if not (folder / "index.html").is_file():
            parser.error(f"there is no index.html in {folder}")
    return options


async def run(options: argparse.Namespace) -> None:
    loop, stop = asyncio.get_running_loop(), asyncio.current_task().cancel
    for each in signal.SIGINT, signal.SIGTERM:
        signal.signal(each, lambda *_: loop.call_soon_threadsafe(stop))
    async with listening(options) as lobby:
        log.info("ready as channel %d", lobby.number)
        while True:
            await asyncio.sleep(ROLL_CALL)
            channel.call_the_roll(lobby)


@asynccontextmanager
async def listening(options: argparse.Namespace):
    """The sockets are open; gives the lobby."""
    net = Net(Place(options.folder))
    store = Store(net)
    host, _, port = net.place.places[net.place.key].rpartition(":")
    lobby = ClientLobby(store, host or "127.0.0.1")
    channel_port, game_port = ports(lobby.number)
    accounts = Accounts(store)
    services = {channel_port: partial(channel.serve, lobby), game_port: partial(game.serve, lobby),
                DIRECTORY_PORT: partial(front.serve, store), ACCOUNTS_PORT: accounts.serve}
    if options.web:
        def find(port: int):
            if port in services:
                return services[port]
            there = store.host_of(port)
            return there and partial(forward, there, port)

        services[options.web_port] = Door(
            options.web, find, store.ranks, Site(store, accounts, lobby.refresh).answer,
            options.site).serve
    others = asyncio.create_task(net.run(options.host, int(port or PLACES_PORT)))
    servers = []
    try:
        for port, service in services.items():
            servers.append(await asyncio.start_server(
                partial(guard, service), options.host, port,
                ssl=certificate(options) if port in (ACCOUNTS_PORT, options.web_port) else None))
        yield lobby
    finally:
        for server in servers:
            server.close()
        await channel.close(lobby)
        for player in lobby.players.values():
            player.game = None                  # no more news of rooms
        lobby.players.clear()
        others.cancel()
        await asyncio.gather(others, return_exceptions=True)
        store.close()
        net.place.db.close()


def certificate(options: argparse.Namespace) -> ssl.SSLContext | None:
    if options.tls_cert is None:
        return None
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    context.load_cert_chain(options.tls_cert, options.tls_key)
    return context


async def guard(service, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    """One connection, whatever comes through it."""
    address = writer.get_extra_info("peername")[0]
    try:
        await service(reader, writer)
    except (EOFError, OSError, asyncio.TimeoutError):
        pass                                    # it has gone
    except ProtocolError as error:
        log.info("%s: %s", address, error)
    except Exception:
        log.exception("%s", address)
    finally:
        writer.close()
