"""Arena placement on two distinct hosts and after losing one of them."""

import asyncio
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from bang import Place, net
from naegong.profile import Day
from naegong.settings import PLAY_TP_FROM

from gate import server, store

from .support import TIMEOUT, Browser, Player, PlayersTest, make_places


@unittest.skipIf(sys.platform == "darwin", "needs two loopback addresses")
class ArenasTest(PlayersTest):
    async def asyncSetUp(self):
        for patch in (mock.patch.object(store, "SCRYPT", dict(n=2, r=1, p=1, dklen=32)),
                      mock.patch.object(net, "GONE", .1), mock.patch.object(net, "AGAIN", .05)):
            patch.start()
            self.addCleanup(patch.stop)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        prefix, _, last = self.host.rpartition(".")
        self.hosts = self.host, f"{prefix}.{253 if last == '254' else 254}"
        self.places = make_places(Path(folder.name), self.host, 2)
        self.page = Path(folder.name) / "web"
        self.page.mkdir()
        (self.page / "index.html").write_text("test")
        rows = [line.split() for line in (self.places[0] / "places").read_text().splitlines()]
        self.keys = [key for key, _ in rows]
        for place in self.places:
            (place / "places").write_text("".join(f"{key} {host}:{address.rpartition(':')[2]}\n"
                for (key, address), host in zip(rows, self.hosts)))

    def serve(self, number):
        return server.listening(server.parse([str(self.places[number]), "--host", self.hosts[number],
                                              "--web", str(self.page)]))

    def configure(self, *owners):
        plan = "".join(f"{number} {self.keys[owner]}\n" for number, owner in enumerate(owners, 1))
        for place in self.places:
            (place / "arenas").write_text(plan)

    async def until(self, condition):
        for _ in range(50 * TIMEOUT):
            if condition():
                return
            await asyncio.sleep(.02)
        self.fail("it did not happen")

    async def test_one_arena_survives_its_preferred_host_and_does_not_move_back_busy(self):
        self.configure(0)
        async with self.serve(1) as backup:
            async with self.serve(0) as primary:
                await self.until(lambda: primary.store.net.even and backup.store.net.even)
                self.assertEqual(backup.store.channels(), {1: (self.hosts[0], 0)})
                alice = await self.player("alice")
                token = primary.store.new_ticket("alice", primary.store.account_of("alice"))
                await self.until(lambda: backup.store.ticket_session("alice", token)[1])
                alice.lobby.close()
                await self.until(lambda: not primary.players)
                self.host = self.hosts[1]
                browser = Player(self, "alice", "alice", Browser)
                await browser.enter_lobby(token)
                self.assertEqual(len(primary.players), 1)
                self.assertEqual(len(backup.players), 0)
                browser.lobby.close()
                await self.until(lambda: not primary.players)
            await self.until(lambda: backup.store.net.ready and not backup.store.net.links)
            self.host = self.hosts[1]
            self.assertEqual(backup.store.channels(), {1: (self.hosts[1], 0)})
            alice = Player(self, "alice", "alice")
            await alice.enter_lobby(token)
            await alice.create_room()
            async with self.serve(0) as returned:
                await self.until(lambda: returned.store.net.even and returned.store.channel_counts()[self.keys[1]][1])
                self.assertEqual(returned.store.channels(), {1: (self.hosts[1], 1)})
                bobby = await self.player("bobby")
                await bobby.join_room(1)
                self.assertEqual(len(backup.rooms[1].players), 2)
                self.assertEqual(len(returned.rooms), 0)
                bobby.lobby.close()
            alice.lobby.close()
            await self.until(lambda: not backup.players)

    async def test_more_arenas_than_hosts_with_independent_room_lists(self):
        self.configure(0, 0, 1)
        async with self.serve(0) as primary, self.serve(1) as backup:
            await self.until(lambda: primary.store.net.even and backup.store.net.even)
            self.assertEqual(primary.store.channels(), {1: (self.hosts[0], 0), 2: (self.hosts[0], 0), 3: (self.hosts[1], 0)})
            alice = await self.player("alice", channel=1)
            bobby = await self.player("bobby", channel=2)
            for player in alice, bobby:
                self.assertEqual(await player.create_room(), 1)
            rooms = [primary.store.lobbies[each].rooms[1] for each in (1, 2)]
            self.assertEqual([room.host.name for room in rooms], ["alice", "bobby"])
            self.assertEqual(dict((n, count) for n, (_, count) in primary.store.channels().items()), {1: 1, 2: 1, 3: 0})
            alice.lobby.close()
            bobby.lobby.close()
            await self.until(lambda: not any(lobby.players for lobby in primary.store.lobbies.values()))

    async def test_data_replica_does_not_host_players_or_block_prizes(self):
        self.configure(0)
        peer = net.Net(Place(self.places[0]))
        port = int(peer.place.places[peer.place.key].rpartition(":")[2])
        task = asyncio.create_task(peer.run(self.hosts[0], port))
        try:
            async with self.serve(1) as backup:
                await self.until(lambda: peer.even and backup.store.net.even)
                self.assertEqual(backup.store.channels(), {1: (self.hosts[1], 0)})
                self.host = self.hosts[1]
                players = [await self.player(name) for name in ("alice", "bobby", "carol")]
                for rank, player in enumerate(players, 1):
                    key = backup.store.account_of(player.name)
                    backup.store.book.players[key].profile.days["2027-01-16"] = Day(10, 100 - rank, 100, 10)
                with mock.patch.object(time, "time", return_value=PLAY_TP_FROM + 2 * 86400):
                    self.assertEqual(len(backup.store.award_prizes()), 3)
                await self.until(lambda: peer.place.ledger.book.podiums == backup.store.book.podiums)
                for player in players:
                    player.lobby.close()
                await self.until(lambda: not backup.players)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            peer.place.db.close()

    async def test_a_busy_peer_port_fails_startup(self):
        async with await asyncio.start_server(lambda reader, writer: writer.close(), self.hosts[0], 15011):
            with self.assertRaises(OSError):
                async with self.serve(0):
                    self.fail("started without replication")
