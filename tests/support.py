"""Players who speak the client's side of the protocol, and a server of its own for each test."""
import asyncio
import json
import random
import secrets
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import gibo
from bang import net
from hgwire import pack
from hgwire.cipher import SHARE, streams
from hgwire.wire import Wire

from gate import game, server, store, web
from gate.settings import ACCOUNTS_PORT, WEB_PORT, ports

TIMEOUT = 5
SOCKETS = ports(1)


def make_places(folder: Path, host: str, number: int) -> list[Path]:
    """Folders of places that know each other."""
    seeds = [f"{each}" * 64 for each in range(1, number + 1)]
    listed = "".join(f"{gibo.public(seed)} {host}:{15011 + each}\n"
                     for each, seed in enumerate(seeds))
    folders = [folder / f"place{each}" for each in range(1, number + 1)]
    for each, seed in zip(folders, seeds):
        each.mkdir()
        (each / "key").write_text(seed)
        (each / "places").write_text(listed)
    return folders


def as_lists(value):
    """tet4-server has lists where hgwire has tuples and bytes, and so have these tests."""
    if isinstance(value, SimpleNamespace):
        return SimpleNamespace(**{name: as_lists(each) for name, each in vars(value).items()})
    return [as_lists(each) for each in value] if isinstance(value, (tuple, bytes)) else value


class PlayersTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.host = "127.0.0.1"         # the only one a Mac has
        if sys.platform != "darwin":
            self.host = "127." + ".".join(str(random.randint(1, 254)) for _ in range(3))

    async def account(self, **request) -> dict:
        reader, writer = await asyncio.open_connection(self.host, ACCOUNTS_PORT)
        writer.write(json.dumps(request).encode() + b"\n")
        reply = json.loads(await asyncio.wait_for(reader.readline(), TIMEOUT))
        writer.close()
        return reply

    async def player(self, account: str, nickname: str = "", gender: str = "M",
                     channel: int = 1, browser: bool = False) -> "Player":
        """A new player in the lobby."""
        reply = await self.account(op="register", name=account, password="test-pass-1",
                                   gender=gender)
        player = Player(self, account, nickname or account, Browser if browser else Socket)
        await player.enter_lobby(reply["ticket"], channel)
        return player

    async def in_room(self, *names: str, options: str = "Y000MNN") -> list["Player"]:
        """New players in a room of theirs, the first of them its host."""
        players = [await self.player(name) for name in names]
        await players[0].create_room(options=options, limit=6)
        for player in players[1:]:
            await player.join_room(1)
        return players


class ServerTest(PlayersTest):
    options: list[str] = []

    async def asyncSetUp(self):
        for patch in (mock.patch.object(store, "SCRYPT", dict(n=2, r=1, p=1, dklen=32)),
                      mock.patch.object(net, "GONE", 0), mock.patch.object(net, "AGAIN", .1),
                      mock.patch.object(game, "SHARE_DELAY", 0)):       # no need to be slow
            patch.start()
            self.addCleanup(patch.stop)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.places = make_places(Path(folder.name), self.host, 2)
        listening = server.listening(server.parse([str(self.places[0]), "--host", self.host,
                                                   *self.options]))
        self.lobby = await listening.__aenter__()
        self.addAsyncCleanup(listening.__aexit__, None, None, None)

    def change(self, player: "Player", **values) -> None:
        """Give a player's profile other values."""
        key = self.key(player.account)
        vars(self.lobby.store.book.players[key].profile).update(values)
        self.lobby.refresh(key)

    def key(self, account: str) -> str:
        return self.lobby.store.book.names[f"@{account}"]

    def online(self, account: str):
        return self.lobby.players[self.key(account)]

    def ticket(self, account: str) -> str:
        return self.lobby.store.new_ticket(account, self.key(account))


class Player:
    room_capability = ""

    def __init__(self, test: PlayersTest, account: str, name: str, socket: type | None = None):
        self.test, self.account, self.name = test, account, name
        self.connect = (socket or Socket).connect

    async def enter_lobby(self, ticket: str, channel: int = 1) -> None:
        lobby_port, self.game_port = ports(channel)
        self.lobby = lobby = await self.connect(self.test, lobby_port)
        lobby.say("AuthToS", key=dict(member=self.account, game_id="TET4"), ticket=ticket,
                  method="TicketAuthByMemberId")
        self.test.assertEqual((await lobby.hear("AuthToC")).login_result, 0)
        lobby.say("Channel_GetUserIdByMemberIdToS", member=self.account)
        known = await lobby.hear("Channel_GetUserIdToC")
        if known.login_result == 20005:
            lobby.say("Channel_MakeUserIdToS", member=self.name)
            self.test.assertEqual((await lobby.hear("Channel_MakeUserIdToC")).result, 0)
        lobby.say("Channel_EnterChannelByUserIdToS", member=self.name, game_id="TET4")
        self.test.assertEqual((await lobby.hear("Channel_EnterChannelToC")).result, "")
        await lobby.hear("Channel_OrderTypeDayCntInfoTetrisToC")

    async def create_room(self, title: str = "room", password: str = "", options: str = "Y000MNN",
                          limit: int = 2) -> int:
        """Its number."""
        self.lobby.say("Channel_AutoEnterRoomToS", member=self.name, room=0xFFFFFFFF, title=title,
                       password=password, options=options, limit=limit, k200e="G")
        entrance = await self.lobby.hear("Channel_CreateRoomToC")
        await self.enter_room(entrance)
        return entrance.room

    async def join_room(self, room: int, password: str = "") -> None:
        self.lobby.say("Channel_GameJoinRoomToS", member=self.name, room=room, password=password)
        await self.enter_room(await self.lobby.hear("Channel_GameJoinRoomToC"))

    async def enter_room(self, entrance) -> None:
        self.test.assertEqual((entrance.result, entrance.game_host, entrance.game_port),
                              ("", self.test.host, self.game_port))
        self.room = await self.connect(self.test, self.game_port)
        self.room.say("Room_EnterRoomToS", room=entrance.room, member=self.name, role="v4e",
                      k52e=self.room_capability)
        self.test.assertEqual((await self.room.hear("Room_EnterRoomToC")).result, "")

    async def die(self, **figures) -> None:
        """Out of the game; returns once everyone has heard it."""
        self.room.say("Room_OrderTypeIWillDieTetris", out=1, **figures)
        await self.room.hear("Room_OrderTypeIWillDieTetris")


class Socket(Wire):
    """The client's end of a channel socket or a game socket."""

    @classmethod
    async def connect(cls, test: PlayersTest, port: int) -> "Socket":
        socket = cls(*await asyncio.open_connection(test.host, port))
        test.addCleanup(socket.close)
        share = secrets.token_bytes(SHARE)
        socket.writer.write(share)
        reply = await asyncio.wait_for(socket.reader.readexactly(SHARE), TIMEOUT)
        socket.ours, socket.theirs = streams(share, reply)
        socket.heard = []           # messages of a batch not asked for yet
        return socket

    def say(self, name: str, /, **fields) -> None:
        self.send(pack(name, **fields))

    async def hear(self, name: str):
        """The fields of the next message with this name. Others before it are passed over, as
        the client takes each for itself."""
        while True:
            while self.heard:
                message = self.heard.pop(0)
                if message.name == name:
                    return as_lists(message.fields)
            self.heard = await asyncio.wait_for(self.receive(), TIMEOUT)
            if self.heard is None:
                raise EOFError(f"closed before {name}")

    async def is_closed(self) -> bool:
        """Whether the server closes the connection, after what it still has to say."""
        while await asyncio.wait_for(self.receive(), TIMEOUT) is not None:
            pass
        return True

    def close(self) -> None:
        self.writer.close()


class Browser(Socket):
    """The same in a browser: through a WebSocket, and not encrypted."""

    @classmethod
    async def connect(cls, test: PlayersTest, port: int) -> "Browser":
        reader, writer = await web_socket(test, port)
        socket = cls(reader, writer)
        socket.writer.write(bytes(SHARE))
        socket.heard = []
        return socket


async def web_socket(test: PlayersTest, port: int, *headers: str) -> tuple:
    """A WebSocket to a service: a reader and a writer of what is in its frames."""
    reader, writer = await asyncio.open_connection(test.host, WEB_PORT)
    test.addCleanup(writer.close)
    writer.write("\r\n".join([f"GET /{port} HTTP/1.1", "Upgrade: websocket", *headers,
                              "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==", "", ""]).encode())
    head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), TIMEOUT)
    test.assertIn(b"s3pPLMBiTxaQ9kYGzzhZRbK+xOo=", head)        # as in RFC 6455
    stream = asyncio.StreamReader()
    unpacking = asyncio.create_task(web.unpack(reader, stream))
    test.addCleanup(unpacking.cancel)
    return stream, web.Frames(writer)
