"""What the web site asks for (site.py), and the boards, in any order of their records."""
import asyncio
import json
import random
import tempfile
import time
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase, mock

import gibo
from naegong.profile import Day

from gate import admin, site
from gate.board import LINE, Board
from gate.settings import FAILED_LOGINS, MAX_REQUEST, WEB_PORT

from .support import TIMEOUT, ServerTest


class SiteTest(ServerTest):
    async def asyncSetUp(self):
        pause = mock.patch.object(site, "POSTS_PAUSE", 0)
        pause.start()
        self.addCleanup(pause.stop)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        Path(folder.name, "index.html").write_text("x")
        self.options = ["--web", folder.name]
        await super().asyncSetUp()

    async def post(self, body: bytes, path: str = "/site") -> tuple[int, dict]:
        reader, writer = await asyncio.open_connection(self.host, WEB_PORT)
        self.addCleanup(writer.close)
        writer.write(f"POST {path} HTTP/1.1\r\nContent-Length: {len(body)}\r\n\r\n".encode() + body)
        head = (await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), TIMEOUT)).decode()
        size = int(head.split("Content-Length: ")[1].split("\r")[0])
        text = await reader.readexactly(size)
        return int(head.split()[1]), json.loads(text) if text else {}

    async def ask(self, op: str, session: str = "", **words) -> dict:
        _, reply = await self.post(json.dumps(dict(op=op, session=session, **words)).encode())
        return reply

    async def log_in(self, name: str) -> str:
        await self.player(name)
        return (await self.ask("log in", name=name, password="test-pass-1"))["session"]

    async def test_who_it_is(self):
        session = await self.log_in("alice")
        self.assertEqual((await self.ask("me", session))["me"]["tp"], 1000)
        await self.account(op="register", name="bobby", password="test-pass-1")
        reply = await self.ask("log in", name="bobby", password="test-pass-1")
        self.assertEqual(reply["error"], "choose a nickname")
        for nickname in "alice", "no", "a b c d":
            reply = await self.ask("log in", name="bobby", password="test-pass-1", nickname=nickname)
            self.assertIn("taken", reply["error"])
        reply = await self.ask("log in", name="bobby", password="test-pass-1", nickname="Robert")
        self.assertEqual(reply["me"]["name"], "Robert")
        self.assertEqual(await self.ask("log out", session), {})
        for wrong in "", session, 7, [session]:
            self.assertIn("error", await self.ask("me", wrong))
        for body in b"", b"[]", b"{}", b'{"op": "player_of"}', b'{"op": "deed"}', b"[" * 5000:
            self.assertEqual(await self.post(body), (200, {"error": "bad request"}), body)
        self.assertEqual((await self.post(b"{}", "/other"))[0], 404)
        self.assertEqual((await self.post(b" " * (MAX_REQUEST + 1)))[0], 404)
        for _ in range(FAILED_LOGINS):
            reply = await self.ask("log in", name="alice", password="test-pass-2")
        self.assertEqual(reply["error"], "wrong name or password")
        reply = await self.ask("log in", name="alice", password="test-pass-1")
        self.assertIn("too many", reply["error"])

    async def test_a_new_player(self):
        carol = dict(name="carol", password="test-pass-1", gender="F")
        self.assertEqual((await self.ask("log in", name="carol", password="test-pass-1"))["error"],
                         "new ID: choose a nickname")
        for wrong in (dict(nickname="no"), dict(nickname=7), dict(nickname="Carol", gender="x"),
                      dict(nickname="Carol", password="short")):
            self.assertIn("error", await self.ask("sign up", **carol | wrong))
        reply = await self.ask("sign up", **carol, nickname="Carol")
        self.assertEqual(reply["me"]["name"], "Carol")
        self.assertEqual((await self.ask("sign up", **carol, nickname="Carla"))["error"],
                         "name taken")
        ticket = await self.ask("play", reply["session"])
        store = self.lobby.store
        self.assertEqual(store.ticket_session(ticket["name"], ticket["ticket"])[1:3], ("F", "Carol"))
        self.assertEqual(await self.ask("play"), {"error": "log in"})

    async def test_a_school(self):
        alice, bob = await self.log_in("alice"), await self.log_in("bobby")
        for kind, name in ("high x", "School"), ("high", "!"), ("high", "ไทย"), ("high", "x" * 41):
            self.assertIn("error", await self.ask("enrol", alice, kind=kind, name=name))
        for session in alice, bob:
            reply = await self.ask("enrol", session, kind="high", name=" Lincoln  <№ 5> ")
        self.assertEqual(reply["me"]["school"]["name"], "Lincoln 5")
        self.assertIn("error", await self.ask("enrol", alice, kind="middle", name="Other"))
        month = gibo.day(int(time.time()))[:7]
        for name, won in ("alice", 250), ("bobby", 900):
            vars(self.lobby.store.book.players[self.key(name)].profile).update(
                schools={month: {"high Lincoln 5": won}, "2026-01": {"high Lincoln 5": 100}})
        self.lobby.store._schools_until = self.lobby.store._ranks_until = 0
        found = await self.ask("schools", text="lincoln")
        self.assertEqual(found["schools"], [dict(kind="high", name="Lincoln 5", points=11.5,
                                                 members=2)])
        students = (await self.ask("students", kind="high", name="Lincoln 5"))["students"]
        self.assertEqual([(one["name"], one["points"]) for one in students],
                         [("bobby", 9), ("alice", 2.5)])
        self.assertEqual((await self.ask("me", alice))["me"]["school"]["rank"], 2)
        self.assertEqual(self.lobby.store.profile(self.key("alice")).school_rank, 2)  # in the game
        ranks = self.lobby.store.ranks()
        self.assertEqual(ranks["schools"]["high"][0]["best"], ["bobby", "alice"])
        self.assertEqual(ranks["hall"]["2026-01"]["high"][0]["points"], 2)

    async def test_the_shop(self):
        alice, bob = await self.log_in("alice"), await self.log_in("bobby")
        me = (await self.ask("buy", alice, code="PF0HT10004D003"))["me"]
        self.assertEqual((me["tp"], [item["name"] for item in me["items"]]),
                         (750, ["unlimited hold"]))
        reply = await self.ask("gift", alice, code="PF0HT10005D007", to="bobby",
                               message=" For\n you ")
        self.assertEqual(reply["me"]["tp"], 400)
        gift, = (await self.ask("me", bob))["me"]["gifts"]
        self.assertEqual(gift, dict(code="PF0HT10005D007", name="next", sender="alice",
                                    message="For you"))
        for op, words in (("buy", dict(code="PF0HT10004D030")), ("buy", dict(code="x 1")),
                          ("buy", dict(code="PM0HT10002D030")), ("buy", dict(code=7)),
                          ("gift", dict(code="PF0TT10015C001", to="bobby")),
                          ("gift", dict(code="PF0HT10004D003", to="nobody")),
                          ("gift", dict(code="PF0HT10004D003", to="bobby", message="x" * 300))):
            self.assertIn("error", await self.ask(op, alice, **words), words)
        self.assertIn("error", await self.ask("buy", "", code="PF0HT10004D003"))
        self.assertEqual((await self.ask("me", alice))["me"]["tp"], 400)

    async def test_attendance_and_the_family(self):
        alice, bob = await self.log_in("alice"), await self.log_in("bobby")
        profile = self.lobby.store.book.players[self.key("alice")].profile
        month = gibo.day(int(time.time()))[:7]
        profile.days = {f"{month}-{day:02}": Day(4, 50, 100 + day) for day in range(1, 12)}
        profile.play_day, profile.play_streak = gibo.day(int(time.time())), 8
        for one, other in ("alice", "bobby"), ("bobby", "alice"):
            self.lobby.store.befriend(self.key(one), self.key(other))
        self.assertIn("error", await self.ask("attend", alice, days=20))
        me = (await self.ask("attend", alice, days=10))["me"]
        self.assertEqual((me["attendance"]["days"], me["attendance"]["stamps"]),
                         (list(range(1, 12)), 4))
        self.assertEqual(me["attendance"]["streak"], 8)
        self.assertEqual([gift["taken"] for gift in me["attendance"]["gifts"]],
                         [True, False, False])
        self.assertEqual([gift["name"] for gift in me["gifts"]], ["출석의 달인"])
        self.assertIn("error", await self.ask("attend", alice, days=10))
        family = (await self.ask("me", bob))["me"]["family"]
        self.assertEqual({row["name"]: (row["days"], row["online"]) for row in family},
                         {"alice": (11, True), "bobby": (0, None)})

    async def test_another_player(self):
        alice, _ = await self.log_in("alice"), await self.player("bobby", "Robert")
        today = gibo.day(int(time.time()))
        for name, rating, won in ("alice", 900, 0), ("bobby", 700, 30):
            profile = self.lobby.store.book.players[self.key(name)].profile
            profile.record.rating, profile.record.wins = rating, 2
            profile.days = {today: Day(1, won, rating)}
        self.lobby.store.deed(self.key("bobby"), "enrol high School")
        bob = (await self.ask("player", alice, name="Robert"))["player"]
        self.assertEqual((bob["rating"], bob["rank"], bob["today"], bob["single"]["forty"],
                          bob["school"]),
                         (700, 2, 1, dict(rank=0, best=0), dict(kind="high", name="School", rank=0)))
        self.assertEqual((await self.ask("player", alice, name="alice"))["player"]["today"], 0)
        self.assertNotIn("tp", bob)
        for name in "@bobby", "bobby", "", "nobody":
            self.assertIn("error", await self.ask("player", alice, name=name))
        self.assertEqual((await self.ask("player", name="Robert"))["error"], "log in")

    async def test_boards(self):
        alice, bob = await self.log_in("alice"), await self.log_in("bobby")
        self.assertIn("error", await self.ask("post", "", board="free", title="a", text="b"))
        for board, title, text in (("news", "a", "b"), ("free", " ", "b"), ("free", "a", ""),
                                   ("free", "a", "é" * 900)):
            self.assertIn("error", await self.ask("post", alice, board=board, title=title,
                                                  text=text))
        reply = await self.ask("post", alice, board="free", title="Hi\nall",
                               text="one\x00\n\n\n\ntwo")
        id = reply["posts"][0]["id"]
        self.assertEqual(reply["posts"][0]["title"], "Hi all")
        await self.ask("reply", bob, id=id, text="<b>hello</b>")
        topic = await self.ask("like", bob, id=id)
        self.assertEqual((topic["post"]["text"], topic["post"]["likes"], topic["post"]["liked"]),
                         ("one\n\ntwo", 1, True))
        self.assertEqual([each["text"] for each in topic["replies"]], ["<b>hello</b>"])
        self.assertEqual((await self.ask("board", board="free"))["posts"][0]["replies"], 1)
        self.assertEqual((await self.ask("board", board="best"))["posts"], [])
        self.assertIn("error", await self.ask("hide", bob, id=id))
        self.assertEqual(await self.ask("hide", alice, id=id), {})
        self.assertIn("error", await self.ask("topic", id=id))
        with mock.patch.object(site, "POSTS_PAUSE", 60):
            self.assertIn("wait", (await self.ask("post", alice, board="free", title="a",
                                                  text="b"))["error"])

    async def test_the_operators(self):
        session = await self.log_in("alice")

        def command(*words):
            with redirect_stdout(StringIO()):
                admin.main(["--place", str(self.places[0]), *words])
            self.lobby.store.give_grants()

        command("news", "alice", "We are open", "Come in")
        command("poll", "alice", "7", "Which mode?", "Race", "Items")
        news, = (await self.ask("board", board="news"))["posts"]
        poll, = (await self.ask("polls"))["polls"]
        self.assertEqual((news["title"], poll["question"], poll["open"], poll["voted"]),
                         ("We are open", "Which mode?", True, None))
        for choice in 0, 1:
            poll, = (await self.ask("vote", session, id=poll["id"], choice=choice))["polls"]
        self.assertEqual(([each["votes"] for each in poll["choices"]], poll["voted"]), ([0, 1], 1))
        for choice in 2, -1, True, "0":
            self.assertIn("error", await self.ask("vote", session, id=poll["id"], choice=choice))
        command("remove", "alice", news["id"])
        self.assertEqual((await self.ask("board", board="news"))["posts"], [])


class BoardTest(TestCase):
    def test_any_order(self):
        """Places get the records of each other in any order."""
        def record(number, player, words):
            return SimpleNamespace(id=f"{number:064x}"[::-1], time=number, deed=words,
                                   seats=[SimpleNamespace(key=player)])

        a, b = (record(number, "a", "").id[:16] for number in (1, 2))
        records = [record(1, "a", f"post free T{LINE}x"), record(2, "a", f"poll 1 Q{LINE}x{LINE}y"),
                   record(3, "b", f"like {a}"), record(4, "b", f"vote {b} 0"),
                   record(5, "b", f"vote {b} 1"), record(6, "b", f"reply {a} r"),
                   record(7, "b", f"hide {a}"), record(8, "b", "buy x 1")]
        for _ in range(50):
            random.shuffle(records)
            board = Board(SimpleNamespace(deeds=lambda *words: records))
            self.assertEqual((board.find(a).likes, board.find(b).votes["b"][2],
                              [each.text for each in board.replies(a)]), ({"b"}, 1, [["r"]]))
        board.hear(record(9, "a", f"remove {a}"))
        self.assertIsNone(board.find(a))
