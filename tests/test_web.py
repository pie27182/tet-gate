"""Browsers: the files of their client, and players who come through a WebSocket."""
import asyncio
import json
import tempfile
from pathlib import Path
from unittest import mock

from hgwire import U32, pack, unframe
from hgwire.wire import read as read_frame
from naegong.profile import Record, Solo

from gate import server
from gate.settings import ACCOUNTS_PORT, DIRECTORY_PORT, FAILED_LOGINS, WEB_PORT

from .support import TIMEOUT, ServerTest, web_socket


class WebTest(ServerTest):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        (self.folder / "secret").write_text("not for everyone")
        (self.folder / "site").mkdir()
        (self.folder / "site" / "index.html").write_text("<title>Tetris</title>")
        (self.folder / "site" / "big.js").write_bytes(b"/" * 200_000)
        (self.folder / "pages" / ".git").mkdir(parents=True)
        (self.folder / "pages" / ".git" / "config").write_text("not for everyone")
        (self.folder / "pages" / "index.html").write_text("<title>The site</title>")
        self.options = ["--web", str(self.folder / "site"), "--site", str(self.folder / "pages")]
        await super().asyncSetUp()

    async def ask(self, reader, writer, path: str, method: str = "GET", **headers) -> tuple:
        lines = "".join(f"{name.replace('_', '-')}: {value}\r\n" for name, value in headers.items())
        writer.write(f"{method} {path} HTTP/1.1\r\n{lines}\r\n".encode())
        head = (await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), TIMEOUT)).decode()
        headers = dict(line.split(": ") for line in head.split("\r\n")[1:] if line)
        size = int(headers.get("Content-Length", 0)) if method == "GET" else 0
        return int(head.split()[1]), headers, await reader.readexactly(size)

    async def test_files(self):
        """All of them through one connection."""
        reader, writer = await asyncio.open_connection(self.host, WEB_PORT)
        self.addCleanup(writer.close)
        status, headers, page = await self.ask(reader, writer, "/play/")
        self.assertEqual((status, page), (200, b"<title>Tetris</title>"))
        self.assertEqual(headers["Content-Type"], "text/html; charset=utf-8")
        status, _, _ = await self.ask(reader, writer, "/play/", If_None_Match=headers["ETag"])
        self.assertEqual(status, 304)
        status, headers, script = await self.ask(reader, writer, "/big.js?1")
        self.assertEqual((status, len(script)), (200, 200_000))
        self.assertEqual(headers["Content-Type"], "text/javascript")
        status, headers, _ = await self.ask(reader, writer, "/big.js", "HEAD")
        self.assertEqual((status, headers["Content-Length"]), (200, "200000"))
        _, _, table = await self.ask(reader, writer, "/messages.txt")
        self.assertIn(b"\nChatting_ChatStringToS ", table)
        for path in "/nothing", "/../secret", "/%2e%2e/secret", "//etc/passwd", "/15001", "/.git/config":
            self.assertEqual((await self.ask(reader, writer, path))[0], 404, path)

    async def test_the_web_site(self):
        """It is what an address shows, and what it asks is sent to /site, where it once was."""
        reader, writer = await asyncio.open_connection(self.host, WEB_PORT)
        self.addCleanup(writer.close)
        for path, new in (("/play", "/play/"), ("/site", "/"), ("/site/", "/"),
                          ("/site/poll.html?id=7", "/poll.html?id=7"),
                          ("/site//a.example", "/a.example"), ("/site/%0d%0aA:%20b", "/%0D%0AA%3A%20b")):
            status, headers, _ = await self.ask(reader, writer, path)
            self.assertEqual((status, headers["Location"]), (301, new))
        for path in "/", "/index.html?1":
            self.assertEqual((await self.ask(reader, writer, path))[::2],
                             (200, b"<title>The site</title>"))
        writer.write(b'POST /site HTTP/1.1\r\nContent-Length: 11\r\n\r\n{"op":"me"}')
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), TIMEOUT)
        self.assertIn(b"200 OK", head)

    async def test_ranks(self):
        """For a web site: nobody who has not played is in them."""
        alice, bob = await self.player("alice"), await self.player("bobby")
        self.change(bob, solo=[Solo(), Solo(1, [[61234, 0]]), Solo(2, [[900, 0], [5, 0]])])
        self.change(alice, solo=[Solo(), Solo(1, [[50000, 0]]), Solo(1, [[700, 0]])],
                    record=Record(rating=1200, wins=3, losses=1))
        reader, writer = await asyncio.open_connection(self.host, WEB_PORT)
        self.addCleanup(writer.close)
        status, headers, text = await self.ask(reader, writer, "/ranks.json")
        self.assertEqual((status, headers["Access-Control-Allow-Origin"]), (200, "*"))
        ranks = json.loads(text)
        self.assertEqual(ranks["figures"]["wins"], [[["alice", 3]], [], []])
        self.assertEqual({name: ranks[name] for name in ("channels", "rating", "single")}, {
            "channels": [{"number": 1, "host": self.host, "players": 2}],
            "rating": [{"name": "alice", "grade": "평민(하)", "rating": 1200, "wins": 3,
                        "losses": 1}],
            "single": {"marathon": [], "forty": [["alice", 50000], ["bobby", 61234]],
                       "ultra": [["bobby", 900], ["alice", 700]]}})

    async def test_what_is_no_request(self):
        reader, writer = await asyncio.open_connection(self.host, WEB_PORT)
        self.addCleanup(writer.close)
        writer.write(b"\x16\x03\x01\r\n\r\n")
        self.assertEqual(await asyncio.wait_for(reader.read(), TIMEOUT), b"")

    async def test_accounts_and_the_directory(self):
        reader, writer = await web_socket(self, ACCOUNTS_PORT)
        request = dict(op="register", name="alice", password="test-pass-1", gender="F")
        writer.write(json.dumps(request).encode() + b"\n")
        reply = json.loads(await asyncio.wait_for(reader.readline(), TIMEOUT))
        self.assertTrue(reply["ok"])
        reader, writer = await web_socket(self, DIRECTORY_PORT)
        body = pack("CDS_ReqSelect", transaction=1, table="COMMON").body
        writer.write(U32.pack(len(body)) + body)
        message, = unframe(await asyncio.wait_for(read_frame(reader), TIMEOUT))
        self.assertEqual(message.fields.rows[0][4], "15001")

    async def test_a_page_of_another_site(self):
        for origin, status in ("http://tet4.test:8080", 101), ("https://other.test", 403):
            reader, writer = await asyncio.open_connection(self.host, WEB_PORT)
            self.addCleanup(writer.close)
            answer = await self.ask(reader, writer, f"/{DIRECTORY_PORT}", Host="tet4.test:8080",
                                    Origin=origin, Sec_WebSocket_Key="dGhlIHNhbXBsZSBub25jZQ==")
            self.assertEqual(answer[0], status)

    async def test_the_address_behind_a_web_server(self):
        """Who guesses passwords is not let in for a while; the others are."""
        async def log_in(address: str) -> str:
            reader, writer = await web_socket(self, ACCOUNTS_PORT,
                                              f"X-Forwarded-For: 192.0.2.9, {address}")
            writer.write(b'{"op": "login", "name": "nobody", "password": "test-pass-1"}\n')
            return json.loads(await asyncio.wait_for(reader.readline(), TIMEOUT))["error"]

        for _ in range(FAILED_LOGINS):
            self.assertEqual(await log_in("192.0.2.1"), "wrong name or password")
        self.assertIn("too many", await log_in("192.0.2.1"))
        self.assertEqual(await log_in("192.0.2.2"), "wrong name or password")

    async def test_another_channel_at_the_same_address(self):
        """It is in another place; here both are on one computer."""
        with (mock.patch.object(server, "ACCOUNTS_PORT", 10456),
              mock.patch.object(server, "DIRECTORY_PORT", 14999)):
            second = server.listening(server.parse([str(self.places[1]), "--host", self.host]))
            lobby = await second.__aenter__()
        while not self.lobby.store.net.even or not lobby.store.net.even:
            await asyncio.sleep(0.05)
        self.addAsyncCleanup(second.__aexit__, None, None, None)
        alice = await self.player("alice", channel=2, browser=True)
        await alice.create_room()
        self.assertEqual(list(lobby.players), [self.key("alice")])
        alice.room.say("Chatting_ChatStringToS", role="v4e", member="alice", k41e="가" * 5000)
        self.assertEqual((await alice.room.hear("Chatting_ChatStringToC")).k41e, "가" * 5000)
        alice.lobby.close()
        self.assertTrue(await alice.room.is_closed())

    async def test_one_room_for_both_kinds_of_players(self):
        alice = await self.player("alice", browser=True)
        bob = await self.player("bobby")
        await alice.create_room()
        await bob.join_room(1)
        for one, other in (alice, bob), (bob, alice):
            one.room.say("Chatting_ChatStringToS", role="v4e", member=one.name, k41e="가" * 100)
            for each in one, other:
                heard = await each.room.hear("Chatting_ChatStringToC")
                self.assertEqual((heard.member, heard.k41e), (one.name, "가" * 100))
        alice.room.close()
        self.assertEqual((await bob.room.hear("Room_DeleteMemberToC")).member, "alice")
