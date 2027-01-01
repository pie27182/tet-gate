"""Friends, whispers and guilds (친구, 귓말, 길드). The client leaves them to a messenger and a web
site, for which the launcher stands in: a connection to it stays open while its player plays, with
lines of JSON both ways.

    {"op": "add", "name": "bob"}                        ask, or agree to being asked
    {"op": "remove", "name": "bob"}                     a friend, or a request
    {"op": "whisper", "name": "bob", "text": "hi"}
    {"op": "guild", "name": "Night Owls"}               be in it from the next login on; "": none
    {"op": "school", "name": "Seoul High", "rank": 3}   the same for the school and the rank in it
    {"op": "field", "field": "SE9D..."}                 the player's field (tools/watch.py); without
                                                        one: this launcher can show those of others

    {"event": "friend", "id": 7, "name": "bob", "gender": "M", "rating": 1200,
     "channel": 1, "room": 3, "options": "Y000MNN"}     no channel: offline; no room: in the lobby
    {"event": "request", ...}                           bob asks; the same as of a friend
    {"event": "no friend", ...}                         not any more; and "no request"
    {"event": "asked", "name": "bob"}                   the request is on its way
    {"event": "whisper", "name": "bob", "text": "hi"}
    {"event": "error", "name": "bob", "text": "..."}    what is wrong with the last line
    {"event": "unwatched"}                              nobody wants the field now
    {"event": "game", "game": 5, "items": true, "players": [{"seat": 0, "name": "bob", ...}]}
                                                        what the player watches (client/views.py)
    {"event": "field", "seat": 0, "field": "SE9D..."}   and a field in it

A launcher connects to any place, whichever channel its player is in.
"""
import asyncio
import json
import logging
import re

from .settings import MAX_BACKLOG, MAX_FRIENDS, ROLL_CALL, WHISPER_LENGTH
from .store import Store

log = logging.getLogger("gate")


class Line:
    """The connection to a launcher."""

    def __init__(self, writer: asyncio.StreamWriter):
        self.writer = writer
        self.known: dict[int, dict] = {}        # what it was told of friends and requests, by id
        self.shows_fields = False
        self.game: dict | None = None           # the last that it was told of

    def send(self, **event) -> None:
        self.writer.write(json.dumps(event).encode() + b"\n")
        if self.writer.transport.get_write_buffer_size() > MAX_BACKLOG:
            self.writer.transport.abort()


class Friends:
    def __init__(self, store: Store):
        self.store = store
        self.lines: dict[str, Line] = {}        # those of the launchers here, by key
        store.hears.update(event=self.event, show=self.show, field=self.field)

    async def serve(self, account: str, reader: asyncio.StreamReader, writer) -> None:
        line = self.lines[account] = Line(writer)
        try:
            request = {}
            while True:
                if self.lines.setdefault(account, line) is line:    # a second login may have gone
                    self.say_that_it_is_here(account, line)
                if request.get("op") != "field":        # these come fast, and change no friends
                    self.show(account)
                try:
                    request = await asyncio.wait_for(reader.readline(), ROLL_CALL)
                except asyncio.TimeoutError:
                    writer.write(b"\n")         # or a router between the two forgets them
                    request = {}
                    continue
                if not request:
                    break
                request = json.loads(request)
                if request.get("op") == "field":
                    line.shows_fields = True
                    if not self.pass_on(account, request.get("field")):
                        line.send(event="unwatched")
                elif error := self.answer(account, **request):
                    line.send(event="error", name=request["name"], text=error)
        except (ValueError, TypeError) as error:
            log.info("%s: %s", account, error)
        finally:
            if self.lines.get(account) is line:
                del self.lines[account]
                self.store.net.move(f"line {account}", None)

    def say_that_it_is_here(self, account: str, line: Line) -> None:
        """To all places, and whether it can show fields."""
        name = f"line {account}"
        if self.store.net.here.get(name) != [line.shows_fields]:
            self.store.net.move(name, [line.shows_fields])

    def place_of(self, account: str) -> tuple[str, list] | None:
        """Where the player's launcher is connected."""
        return self.store.net.find(f"line {account}")

    def tell(self, account: str, what: str, *words) -> None:
        """Do something for the launcher of a player, here or in its place."""
        if account in self.lines:
            self.store.hears[what](account, *words)
        elif found := self.place_of(account):
            self.store.net.tell(found[0], {what: [account, *words]})

    def event(self, account: str, event: dict) -> None:
        if line := self.lines.get(account):
            line.send(**event)

    def field(self, account: str, game: dict, seat: int, field: str) -> None:
        if line := self.lines.get(account):
            if line.game != game:
                line.game = game
                line.send(event="game", **game)
            line.send(event="field", seat=seat, field=field)

    def show(self, account: str, again: str = "") -> None:
        """Tell a player what is new about the friends, and of this one in any case."""
        if line := self.lines.get(account):
            line.known = {id: row for id, row in line.known.items() if row["name"] != again}
            now = {row["id"]: row for row in self.store.friends(account)}
            for id, row in line.known.items():
                if id not in now or now[id]["event"] != row["event"]:
                    line.send(**{**row, "event": "no " + row["event"]})
            for id, row in now.items():
                if row != line.known.get(id):
                    line.send(**row)
            line.known = now

    def pass_on(self, account: str, field: str | None) -> bool:
        """A player's field, to those who sit its game out; False if there are none."""
        game = self.store.game(account) if field else None
        if not game or account not in game["playing"]:
            return False
        viewers = [viewer for viewer in game["viewers"]
                   if (found := self.place_of(viewer)) and found[1][0]]
        for viewer in viewers:
            self.tell(viewer, "field", game["shown"], game["playing"][account], field)
        return bool(viewers)

    def answer(self, account: str, op: str, name: str, text: str = "",
               rank: int = 0) -> str | None:
        """Do what a line says; what is wrong with it, if anything."""
        if op == "guild":
            return self.enter_guild(account, name)
        if op == "school":
            return self.enter_school(account, name, rank)
        friend, own_name = self.store.account_of(name), self.store.nickname(account)
        if not friend or not own_name:
            return "is not a player"
        match op:
            case "add":
                known = self.lines[account].known.values()
                if friend == account:
                    return "is you"
                if any(row["name"] == name and row["event"] == "friend" for row in known):
                    return "is your friend already"
                if self.store.asked(account) >= MAX_FRIENDS:
                    return f"cannot be added: you can have up to {MAX_FRIENDS} friends"
                if not self.store.befriend(account, friend):
                    self.lines[account].send(event="asked", name=name)
                    self.tell(friend, "show", own_name)     # and once more, if asked before
            case "remove":
                self.store.part(account, friend)
            case "whisper":
                if self.store.room(friend) == 0:
                    return "is in Single Mode, where no whispers arrive"
                if not self.place_of(friend):
                    return "cannot get whispers now"
                self.tell(friend, "event", dict(event="whisper", name=own_name,
                                                text=text[:WHISPER_LENGTH]))
        self.tell(friend, "show")

    def enter_guild(self, account: str, name: str) -> None:
        """What the client can take of the name: it has 20 bytes for it, and puts it into the
        addresses of pages as it is."""
        name = re.sub(r"[^\w ]", "", name).encode("cp949", "ignore")[:20]
        self.store.deed(account, f"guild {name.decode('cp949', 'ignore').strip()}")

    def enter_school(self, account: str, name: str, rank: int = 0) -> str | None:
        """The client only shows a player's school and rank in it (0x0047C1D0)."""
        if not isinstance(rank, int) or isinstance(rank, bool) or not 0 <= rank <= 0xFFFFFFFF:
            return "rank: 0 to 4294967295"
        if not isinstance(name, str):
            return "school: a name"
        name = re.sub(r"[^\w ]", "", name).encode("cp949", "ignore")
        self.store.deed(account, f"school {rank} {name.decode('cp949', 'ignore').strip()[:100]}")
        return None
