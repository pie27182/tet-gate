"""Two places with the players of both, and what is left when one of them is gone."""
import asyncio
import json
import time
from contextlib import asynccontextmanager
from unittest import mock

from naegong import match
from naegong.profile import Day

from gate import admin, channel, friends, server
from gate.settings import ACCOUNTS_PORT, DIRECTORY_PORT

from .support import TIMEOUT, Player, ServerTest


class PlacesTest(ServerTest):
    @asynccontextmanager
    async def second(self):
        """Another place on this computer, with ports of its own."""
        with (mock.patch.object(server, "ACCOUNTS_PORT", ACCOUNTS_PORT + 1),
              mock.patch.object(server, "DIRECTORY_PORT", DIRECTORY_PORT - 1)):
            async with server.listening(server.parse(
                    [str(self.places[1]), "--host", self.host])) as lobby:
                await self.until(lambda: self.lobby.store.net.even and lobby.store.net.even)
                yield lobby

    async def until(self, true):
        for _ in range(50 * TIMEOUT):
            if true():
                return
            await asyncio.sleep(0.02)
        self.fail("it did not happen")

    async def ask(self, port: int, **request):
        reader, writer = await asyncio.open_connection(self.host, port)
        self.addCleanup(writer.close)
        writer.write(json.dumps(request).encode() + b"\n")
        return json.loads(await asyncio.wait_for(reader.readline(), TIMEOUT)), reader, writer

    async def test_one_player_everywhere(self):
        alice = dict(name="alice", password="test-pass-1")
        async with self.second() as other:
            first = await self.player("alice", "Alice")
            self.assertTrue(other.store.place.deed(other.store.book.names["@alice"], "grant-tp 70"))
            reply, *_ = await self.ask(ACCOUNTS_PORT + 1, op="register", **alice)
            self.assertEqual(reply["error"], "name taken")
            reply, *_ = await self.ask(ACCOUNTS_PORT + 1, op="login", **alice)
            first.lobby.close()
            await self.until(lambda: not self.lobby.players)
            again = Player(self, "alice", "Alice")
            await again.enter_lobby(reply["ticket"], channel=2)
            self.assertEqual(self.lobby.store.channels(), {1: (self.host, 0), 2: (self.host, 1)})
            again.lobby.say("Shop_ReqBuyProductToS", code="PF0HT10005D003", quantity=1)
            self.assertEqual((await again.lobby.hear("Shop_ResBuyProductToC")).result, 0)
        await self.until(lambda: not self.lobby.store.net.links)
        # That place is gone. This one has it all, and everything works.
        reply, *_ = await self.ask(ACCOUNTS_PORT, op="login", **alice)
        again = Player(self, "alice", "Alice")
        await again.enter_lobby(reply["ticket"])
        self.assertEqual(self.online("alice").profile.points, 1000 + 70 - 150)
        self.assertEqual(list(self.online("alice").profile.items), ["T10005"])
        await self.player("bobby", "Bobby")

    async def test_friends_in_two_places(self):
        with mock.patch.object(friends, "ROLL_CALL", 0.1):
            async with self.second() as other:
                alice = await self.player("alice", "Alice")
                await alice.create_room()
                reply, *_ = await self.ask(ACCOUNTS_PORT + 1, op="register", name="bobby",
                                           password="test-pass-1")
                bob = Player(self, "bobby", "Bobby")
                await bob.enter_lobby(reply["ticket"], channel=2)
                await self.until(lambda: self.lobby.store.account_of("Bobby"))
                _, a_reads, a_writes = await self.ask(ACCOUNTS_PORT, op="friends", name="alice",
                                                      ticket=self.ticket("alice"))
                self.assertEqual(reply["servers"], [self.host, self.host])
                _, b_reads, b_writes = await self.ask(ACCOUNTS_PORT + 1, op="friends", name="bobby",
                                                      ticket=reply["ticket"])

                async def hear(reader, event):
                    while True:
                        line = await asyncio.wait_for(reader.readline(), TIMEOUT)
                        if line.strip() and (said := json.loads(line))["event"] == event:
                            return said

                def say(writer, **request):
                    writer.write(json.dumps(request).encode() + b"\n")

                say(a_writes, op="add", name="Bobby")
                asks = await hear(b_reads, "request")
                self.assertEqual((asks["name"], asks["channel"], asks["room"]), ("Alice", 1, 1))
                say(b_writes, op="add", name="Alice")
                self.assertEqual((await hear(a_reads, "friend"))["channel"], 2)
                await self.until(lambda: len(other.store.net.there) == 1)
                say(a_writes, op="whisper", name="Bobby", text="안녕")
                self.assertEqual((await hear(b_reads, "whisper"))["text"], "안녕")

    async def test_what_was_shown_is_what_the_records_say(self):
        """Who is out early sees what the game has brought, before there is a record of it."""
        with mock.patch.object(match, "SHORTEST_GAME", 0):
            async with self.second() as other:
                players = await self.in_room("alice", "bobby", "carol", options="N000MNN")
                alice, bob, carol = players
                names = ["alice", "bobby", "carol", "", "", ""]
                alice.room.say("Room_OrderTypeLetsGameStartTetris", players=names, teams=[0] * 6)
                await carol.room.hear("Room_OrderTypeLetsGameStartOkTetris")
                await bob.die(lines=9, speed=40.1234567, attack_speed=3.3, max_combo=4)
                mini = await bob.room.hear("Room_OrderTypeMiniGameReportTetrisToC")
                self.assertEqual(mini.rating, 5)
                shown = self.online("bobby").profile
                self.assertEqual(shown.points, 1004)
                await self.until(lambda: other.store.profile(self.key("bobby")).points == 1004)
                alice.lobby.close()                             # leaves the game
                await self.until(lambda: len(self.lobby.players) == 2)
                await carol.die(lines=20, speed=50)
                await carol.room.hear("Room_OrderTypeLetsGameEndTetrisToC")
                self.assertEqual(self.lobby.store.place.ledger.going, {})
                record = self.lobby.store.place.ledger.last[self.key("bobby")]
                self.assertEqual([(seat.place, seat.how) for seat in record.seats],
                                 [(2, "left"), (3, "stay"), (1, "stay")])
                await self.until(lambda: not other.store.place.ledger.going)
                for store in self.lobby.store, other.store:
                    own = store.profile(self.key("bobby"))
                    self.assertEqual((own.record, own.points), (shown.record, shown.points))
                    self.assertEqual(store.profile(self.key("carol")).record.rating, 15)

    async def test_play_bonus_is_shown_and_replicated(self):
        with (mock.patch.object(match, "SHORTEST_GAME", 0),
              mock.patch.object(match, "PLAY_TP_FROM", 1)):
            async with self.second() as other:
                alice, bob = await self.in_room("alice", "bobby")
                for number in range(1, 31):
                    alice.room.say("Room_OrderTypeLetsGameStartTetris", players=["alice", "bobby"] + [""] * 4,
                                   teams=[0] * 6)
                    await bob.room.hear("Room_OrderTypeLetsGameStartOkTetris")
                    await alice.die(lines=1)
                    await bob.die()
                    rows = (await bob.room.hear("Room_OrderTypeLetsGameEndTetrisToC")).reports
                    points = {1: 15, 30: 95}.get(number, 5)
                    self.assertEqual([(row.member, row.tp) for row in rows], [("bobby", 6), ("alice", points)])
                key = self.key("alice")
                await self.until(lambda: other.store.profile(key).points == 1250)
                self.assertEqual(self.lobby.store.profile(key).points, 1250)

    async def test_daily_and_weekly_prizes_are_replicated(self):
        async with self.second() as other:
            names = ("alice", "bobby", "carol", "dave")
            for name in names:
                await self.player(name)
            primary = self.lobby.store
            for name, gain, qualifying in zip(names, (100, 80, 60, 200), (10, 10, 10, 9)):
                profile = primary.book.players[self.key(name)].profile
                for day in (18, 19, 24):
                    profile.days[f"2027-01-{day}"] = Day(10, gain, gain, qualifying)
            with mock.patch.object(time, "time", return_value=match.PLAY_TP_FROM + 10 * 86400):
                self.assertEqual(other.store.award_prizes(), set())
                self.assertEqual(primary.award_prizes(), {self.key(name) for name in names[:3]})
                self.assertEqual(primary.award_prizes(), set())
                self.assertEqual(len(primary.book.podiums), 4)
                await self.until(lambda: other.store.book.podiums == primary.book.podiums)
                self.assertEqual([other.store.profile(self.key(name)).points for name in names],
                                 [3900, 2740, 2000, 1000])
                prizes = primary.ranks()["prizes"]
                self.assertEqual(prizes["daily"]["start"], "2027-01-24")
                self.assertEqual(prizes["weekly"]["winners"][0], ("alice", 2000))

    async def test_the_operator(self):
        alice = await self.player("alice", "Alice")
        for words in (["grant-tp", "Alice", "500"], ["grant-cubes", "Alice", "2"],
                      ["grant-item", "Alice", "pf0ht10005d003"],
                      ["set-school", "Alice", "서울고등학교!", "3"], ["notice", "Hello"],
                      ["event", "Alice", "tp", "2", "2099-02-05T20:00+09:00",
                       "2099-02-05T23:00+09:00"]):
            admin.main(["--place", str(self.places[0]), *words])
        for words in (["grant-tp", "Nobody", "5"], ["grant-item", "Alice", "PX"],
                      ["event", "Alice", "tp", "2", "tomorrow", "2099-02-05"],
                      ["event", "Alice", "tp", "2", "2026-02-05", "2099-02-05"]):
            with self.assertRaises(SystemExit):
                admin.main(["--place", str(self.places[0]), *words])
        channel.call_the_roll(self.lobby)
        self.assertEqual((await alice.lobby.hear("Shop_ChangePointInfoToC")).amount, 1500)
        own = self.online("alice").profile
        self.assertEqual((own.cubes, own.school, own.school_rank, list(own.items)),
                         (2, "서울고등학교", 3, ["T10005"]))
        self.assertEqual(self.lobby.store.book.events, [("tp", 2, 4073972400, 4073983200)])
        self.assertEqual((await alice.lobby.hear("Notice_NoticeToC")).text, "Hello")
