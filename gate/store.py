"""What the lobby asks for and tells: the players, who is where, tickets. All of it is the same in
every place (bang): what players have is counted from records, and the rest goes around."""
import asyncio
import hashlib
import json
import logging
import secrets
import sqlite3
import time
from bisect import bisect_left, bisect_right
from collections import Counter
from datetime import date

import gibo
from bang.net import Net
from naegong import Profile, Refused, ranks
from naegong.profile import FORTY_LINES
from naegong.rating import NAMES
from naegong.settings import PRIZE_TP

from . import arenas
from .board import Board
from .settings import CHANNEL_PORT, RANKED, RANKS_PAUSE, SCRYPT, TICKET_HOURS

SCHEMA = """
CREATE TABLE IF NOT EXISTS tickets (                    -- of the last login of each player
    key TEXT PRIMARY KEY, hash TEXT NOT NULL, account TEXT NOT NULL,
    shared INTEGER NOT NULL, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS reports (                    -- of players by players (신고)
    time REAL NOT NULL, channel INTEGER NOT NULL, reporter TEXT NOT NULL,
    reported TEXT NOT NULL, reason TEXT NOT NULL,
    chat TEXT NOT NULL);                                -- JSON: [time, player, text], ...
CREATE TABLE IF NOT EXISTS notices (                    -- of the operators, each shown once to
    id INTEGER PRIMARY KEY AUTOINCREMENT,               -- everyone online, in every place
    text TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS grants (                     -- of the operators, until they are given
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, words TEXT NOT NULL);
"""

log = logging.getLogger("gate")


def seed_of(account: str, password: str) -> str:
    """A player is a key, and this is its secret half: who knows the name and the password is the
    player, in every place. Slow on purpose: call it in a thread."""
    return hashlib.scrypt(password.encode(), salt=b"tet " + account.encode(), **SCRYPT).hex()


class Store:
    def __init__(self, net: Net):
        self.net, self.place = net, net.place
        self.arenas = arenas.load(self.place.folder / "arenas", self.place.places)
        self.net.here["gate"] = list(self.arenas)
        self.db = sqlite3.connect(self.place.folder / "gate.db", isolation_level=None)
        self.db.execute("PRAGMA journal_mode = WAL")
        self.db.executescript(SCHEMA)
        self.hears = {"ticket": self._keep_ticket}
        net.hear = self._hear
        self.place.news.append(self._look_again)
        self._asked = self._bests = None
        self._ranks, self._ranks_until = {}, 0
        self._schools, self._schools_until = {}, 0
        self._prizes_on, self._prize_news = "", set()
        self.board = Board(self.place)
        self.place.news.append(self.board.hear)

    def close(self) -> None:
        self.place.news.remove(self._look_again)
        self.place.news.remove(self.board.hear)
        self.db.close()

    def _hear(self, sender: str, said: dict) -> None:
        for what, words in said.items():
            if what in self.hears:
                self.hears[what](*words)

    def tell_all(self, **said) -> None:
        for place in self.net.links:
            self.net.tell(place, said)

    @property
    def book(self):
        return self.place.ledger.book

    def _look_again(self, record) -> None:
        if record.mode in gibo.SINGLE:
            self._bests = None
        elif record.deed.startswith(("friend", "part")):
            self._asked = None
        elif record.deed.startswith("rank-prize "):
            self._prize_news.update(record.deed.split()[3:])
            self._ranks_until = 0

    # ---- channels: one for each place, with the number of its line in the list of places

    @property
    def number(self) -> int:
        return list(self.place.places).index(self.place.key) + 1

    def channels(self) -> dict[int, tuple[str, int]]:
        """The address and the players of each that is there."""
        counts = self.channel_counts()
        return {number: (self.place.places[key].rpartition(":")[0], counts[key][number])
                for number, key in self.channel_owners(counts).items()}

    def channel_counts(self) -> dict[str, Counter]:
        presence = {**self.net.there, self.place.key: self.net.here}
        return {key: Counter(where[0] for account, where in present.items()
                             if len(account) == 64 and isinstance(where, list) and where)
                for key, present in presence.items()}

    def channel_owners(self, counts: dict[str, Counter] | None = None) -> dict[int, str]:
        if not self.arenas:
            return {number: key for number, key in enumerate(self.place.places, 1)
                    if key == self.place.key or key in self.net.links}
        available = [key for key, address in self.place.places.items()
                     if address != "-" and (key == self.place.key or key in self.net.even)]
        counts = self.channel_counts() if counts is None else counts
        owners = {}
        for number, preferred in self.arenas.items():
            hosts = [key for key in available if key == self.place.key
                     or number in self.net.there[key].get("gate", ())]
            occupied = [key for key in hosts if counts[key][number]]
            candidates = occupied or hosts
            if candidates:
                owners[number] = preferred if preferred in candidates else max(
                    candidates, key=lambda key: hashlib.sha256(f"{number} {key}".encode()).digest())
        return owners

    @property
    def hosts(self) -> list[str]:
        """Of all places that are not gone for good."""
        hosts = (address.rpartition(":")[0] for address in self.place.places.values())
        return [host for host in hosts if host]

    def host_of(self, port: int) -> str | None:
        """That of the channel that has this port."""
        return self.channels().get((port - CHANNEL_PORT) // 2 + 1, (None,))[0]

    # ---- accounts

    async def add_account(self, account: str, key: str, gender: str) -> bool:
        """False if the name is taken."""
        return await self._name(key, f"@{account}", f"enter {gender} {account}")

    def has_account(self, account: str) -> bool:
        return f"@{account}" in self.book.names

    async def rename(self, key: str, nickname: str) -> bool:
        """False if another player has the nickname, or this one may not change its own."""
        return await self._name(key, nickname, f"name {nickname}")

    async def _name(self, *what: str) -> bool:
        for _ in range(100):
            done = await self.net.name(*what)
            if done is not None:
                return done
            await asyncio.sleep(0.2)
        return False

    def known(self, key: str) -> bool:
        """Whether there is such a player. Another one may have got the name of its account, when
        two places did not see each other."""
        return key in self.book.players

    def new_ticket(self, account: str, key: str, *, shared_piece_bag: bool = False) -> str:
        """It is good in every place."""
        ticket = secrets.token_hex(16)
        words = (key, hashlib.sha256(ticket.encode()).hexdigest(), account,
                 int(shared_piece_bag), time.time() + TICKET_HOURS * 3600)
        self._keep_ticket(*words)
        self.tell_all(ticket=words)
        return ticket

    def _keep_ticket(self, *words) -> None:
        self.db.execute("INSERT OR REPLACE INTO tickets VALUES (?, ?, ?, ?, ?)", words)

    def ticket_session(self, account: str, ticket: str) -> tuple[str, str | None, str, bool]:
        """Whose ticket it is: the key, the gender, None if the ticket is not good, the nickname, ""
        before it is chosen, and whether the launcher shares pieces."""
        found = self.db.execute(
            "SELECT key, shared FROM tickets WHERE hash = ? AND account = ? AND expires > ?",
            (hashlib.sha256(ticket.encode()).hexdigest(), account, time.time())).fetchone()
        if not found or not self.known(found[0]):
            return "", None, "", False
        return found[0], self.gender(found[0]), self.nickname(found[0]), bool(found[1])

    def account_of(self, nickname: str) -> str | None:
        return self.book.names.get(nickname) if nickname[:1] != "@" else None

    def nickname(self, key: str) -> str:
        return self.book.players[key].name

    def gender(self, key: str) -> str:
        return self.book.players[key].gender

    # ---- who is where

    async def arrive(self, key: str, channel: int) -> bool:
        """False if the player is in some channel already."""
        while not self.net.ready:
            await asyncio.sleep(0.2)
        if self.channel_owners().get(channel) != self.place.key:
            return False
        return await self.net.come(key, [channel, None, None])

    def move(self, key: str, room: int | None = None, options: str | None = None) -> None:
        """Into a room, or back to the lobby."""
        self.net.move(key, [self.net.here[key][0], room, options])

    def room(self, key: str) -> int | None:
        """None: in the lobby, or offline."""
        return self._where(key)[1]

    def _where(self, key: str) -> list:
        found = self.net.find(key)
        return found[1] if found else [None, None, None]

    def depart(self, key: str) -> None:
        if key in self.net.here:
            self.net.move(key, None)

    # ---- games that somebody watches

    def show_game(self, channel: int, room: int, game: dict | None) -> None:
        """What those who watch it see of it; None: nobody does, or it is over."""
        name = f"game {channel} {room}"
        if game != self.net.here.get(name):
            self.net.move(name, game)

    def game(self, key: str) -> dict | None:
        """The one in the player's room."""
        found = self.net.find(key)
        if found:
            host, (channel, room, _) = found
            here = self.net.here if host == self.place.key else self.net.there.get(host, {})
            return here.get(f"game {channel} {room}")

    # ---- friends

    def asked(self, key: str) -> int:
        """How many a player has asked, or agreed to."""
        return len(self.book.players[key].friends)

    def befriend(self, key: str, friend: str) -> bool:
        """Ask another player, or agree to being asked; whether they are friends now."""
        self.place.deed(key, f"friend {friend}")
        return key in self.book.players[friend].friends

    def part(self, key: str, friend: str) -> None:
        """No friends any more, or never."""
        players = self.book.players
        if friend in players[key].friends or key in players[friend].friends:
            self.place.deed(key, f"part {friend}")

    def friends(self, key: str) -> list[dict]:
        """Who has asked this player, or agreed to, and where they are."""
        players = self.book.players
        if self._asked is None:
            self._asked = {}
            for each in players.values():
                for friend in each.friends:
                    self._asked.setdefault(friend, []).append(each.key)
        rows = []
        for other in self._asked.get(key, ()):
            channel, room, options = self._where(other)
            rows.append(dict(
                event="friend" if other in players[key].friends else "request",
                id=int(other[:8], 16) >> 1, name=players[other].name, gender=players[other].gender,
                rating=players[other].profile.record.rating, channel=channel, room=room,
                options=options))
        return rows

    # ---- profiles

    def profile(self, key: str) -> Profile:
        """As it is now."""
        player = self.place.player(key)
        if player.profile.school_kind:
            player.profile.school_rank = self.school_rank(key)
        return player.profile

    def deed(self, key: str, words: str) -> None:
        if not self.place.deed(key, words):
            raise Refused

    def rank(self, mode: int, profile: Profile) -> tuple[int, int]:
        """The place of a player's best in a Single Mode among everyone's, 0 for none, and how
        many have one."""
        if self._bests is None:
            solos = [player.profile.solo for player in self.book.players.values()]
            self._bests = [sorted(solo[each].top[0][0] for solo in solos if solo[each].top)
                           for each in range(3)]
        bests, top = self._bests[mode], profile.solo[mode].top
        if not top:
            return 0, len(bests)
        if mode == FORTY_LINES:
            return bisect_left(bests, top[0][0]) + 1, len(bests)
        return len(bests) - bisect_right(bests, top[0][0]) + 1, len(bests)

    # ---- for a web site

    @property
    def today(self) -> str:
        return gibo.day(int(time.time()))

    def schools(self) -> dict:
        """The ranking of this month."""
        if time.monotonic() > self._schools_until:
            self._schools_until = time.monotonic() + RANKS_PAUSE
            self._schools = ranks.schools(self.book.players.values(), self.today[:7])
        return self._schools

    def school_rank(self, key: str) -> int:
        """The player's in its school this month; 0: none."""
        player = self.book.players[key]
        return player.profile.school_kind and ranks.school_rank(
            self.book.players.values(), self.today[:7], player) or 0

    def _site_ranks(self) -> dict:
        players, month = self.book.players.values(), self.today[:7]
        over = {each for player in players for each in player.profile.schools} - {month}
        week = ranks.week_start(date.fromisoformat(self.today)).isoformat()
        prizes = {}
        for kind, start, winners in self.book.podiums:
            if kind not in prizes or start > prizes[kind]["start"]:
                prizes[kind] = dict(start=start, winners=[(self.nickname(key), amount)
                                    for key, amount in zip(winners, PRIZE_TP[kind])])
        return dict(
            daily=[(player.name, won) for player, won in
                   ranks.daily(players, self.today)[:RANKED]],
            weekly=[(player.name, won) for player, won in
                    ranks.standings(players, ranks.period("weekly", week))[:RANKED]],
            prizes=prizes,
            figures={name: [[(player.name, round(value, 1)) for player, value in
                             ranks.figures(players, what, group)[:RANKED]]
                            for group in range(len(ranks.GROUPS))]
                     for name, what in dict(attack="attack_speed", speed="speed",
                                            wins="wins").items()},
            month=month,
            schools={kind: [each._asdict() for each in those[:RANKED]]
                     for kind, those in self.schools().items()},
            hall={past: {kind: [each._asdict() for each in those[:3]] for kind, those in
                         ranks.schools(players, past, now=False).items()}
                  for past in sorted(over, reverse=True)[:12]})

    def ranks(self) -> dict:
        """Who is there, and the best: for a web site."""
        if time.monotonic() > self._ranks_until:
            self._ranks_until = time.monotonic() + RANKS_PAUSE
            players = [player for player in self.book.players.values() if player.name]
            rated = sorted((player for player in players if player.profile.record.plays),
                           key=lambda player: -player.profile.record.rating)
            self._ranks = dict(
                rating=[dict(name=player.name, grade=NAMES[record.grade], rating=record.rating,
                             wins=record.wins, losses=record.losses)
                        for player in rated[:RANKED] for record in [player.profile.record]],
                single={name: sorted(((player.name, player.profile.solo[mode].top[0][0])
                                      for player in players if player.profile.solo[mode].top),
                                     key=lambda best: best[1] if mode == FORTY_LINES else -best[1]
                                     )[:RANKED]
                        for mode, name in enumerate(gibo.SINGLE)},
                **self._site_ranks())
        channels = [dict(number=number, host=host, players=count)
                    for number, (host, count) in self.channels().items()]
        return dict(channels=channels, **self._ranks)

    # ---- reports, and what operators do (admin.py)

    def report(self, channel: int, reporter: str, reported: str, reason: str, chat: list[list[str]]) -> None:
        self.db.execute("INSERT INTO reports VALUES (?, ?, ?, ?, ?, ?)", (
            time.time(), channel, reporter, reported, reason, json.dumps(chat)))

    def notices(self, last: int) -> dict[int, str]:
        """Those after the last one."""
        return dict(self.db.execute("SELECT id, text FROM notices WHERE id > ?", (last,)))

    def give_grants(self) -> dict[str, set[str]]:
        """Does what operators have written down; what each player has got."""
        given = {}
        for id, name, words in self.db.execute("SELECT * FROM grants ORDER BY id").fetchall():
            self.db.execute("DELETE FROM grants WHERE id = ?", (id,))
            key = self.account_of(name)
            done = bool(key) and self.place.deed(key, words)
            log.info("%s for %s: %s", words, name, "done" if done else "NOT done")
            if done:
                given.setdefault(key, set()).add(words.partition(" ")[0])
        return given

    def award_prizes(self) -> set[str]:
        """The first active place seals one podium after all active places have caught up."""
        today = self.today
        judge = next((key for key, address in self.place.places.items()
                      if address != "-" and (key == self.place.key or key in self.net.even
                                            and "gate" in self.net.there[key])), None)
        if today != self._prizes_on and judge == self.place.key and self.net.ready:
            closed = {(kind, start) for kind, start, _ in self.book.podiums}
            going = {gibo.day(record.time) for record, _ in self.place.ledger.going.values()}
            waiting = False
            for kind, start in ranks.closed_periods(today):
                if (kind, start) in closed:
                    continue
                days = ranks.period(kind, start)
                if going.intersection(days):
                    waiting = True
                    continue
                scores = ranks.standings(self.book.players.values(), days, prizes=True)
                if len(scores) >= 3:
                    winners = [player.key for player, _ in scores[:3]]
                    self.place.deed(winners[0], f"rank-prize {kind} {start} {' '.join(winners)}")
            if not waiting:
                self._prizes_on = today
        paid, self._prize_news = self._prize_news, set()
        return paid
