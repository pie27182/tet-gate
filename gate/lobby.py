"""A channel: the players in its lobby, and their rooms."""
from dataclasses import dataclass

from naegong.match import Match
from naegong.profile import Profile

ROOMS, SEATS = 100, 6


@dataclass(eq=False)
class Player:
    account: str                        # its key
    name: str                           # the nickname, which everyone sees
    gender: str                         # "M" or "F"
    profile: Profile
    room: "Room | None" = None
    seat: int = 0
    watching: bool = False              # sits the room's games out
    admitted: "Room | None" = None      # may enter it: has created or joined it


class Room:
    def __init__(self, number: int, creator: Player, title: str, password: str, options: str,
                 limit: int):
        self.number = number                    # 1 to ROOMS; 0 for Single Mode, on no list
        self.creator = self.host = creator
        self.title, self.password = title, password
        self.options = options                  # the client's own text
        self.map = 0                            # the place in the client's list
        self.limit = min(max(limit, 1), SEATS)
        self.players: list[Player] = []         # by seat
        self.banished: set[str] = set()         # the keys of those that the host sent away
        self.match: Match | None = None

    @property
    def full(self) -> bool:
        return len(self.players) >= self.limit

    @property
    def friends_only(self) -> bool:
        return self.options[6:7] == "F"

    def add(self, player: Player) -> None:
        if not self.players:
            self.host = player              # somebody may be faster than the creator
        player.room, player.watching, player.admitted = self, False, None
        player.seat = min(set(range(self.limit)) - {other.seat for other in self.players})
        self.players.append(player)
        self.players.sort(key=lambda each: each.seat)

    def remove(self, player: Player) -> None:
        self.players.remove(player)
        player.room = None
        if player is self.host and self.players:
            self.host = self.players[0]


class Lobby:
    def __init__(self, store, number: int | None = None):
        self.number = store.number if number is None else number
        self.store = store
        self.players: dict[str, Player] = {}    # by key
        self.rooms: dict[int, Room] = {}

    def find(self, name: str) -> Player | None:
        return next((player for player in self.players.values() if player.name == name), None)

    def refresh(self, *accounts: str) -> None:
        """Something may have changed for these players."""
        for account in accounts:
            if account in self.players:
                self.players[account].profile = self.store.profile(account)

    def deed(self, account: str, words: str) -> None:
        """All of what these words say (naegong), or Refused."""
        self.store.deed(account, words)
        self.refresh(account)

    def bring(self, _, account: str, bring):
        """What a game brings a player, by a function that changes a profile: for the board. The
        player has it by records.py."""
        return bring(self.store.profile(account))

    def create_room(self, creator: Player, wanted: int, *settings) -> Room | None:
        """A room with the number wanted if that is free, or else with the first that is."""
        free = [number for number in range(1, ROOMS + 1) if number not in self.rooms]
        if not free:
            return None
        number = wanted if wanted in free else free[0]
        room = self.rooms[number] = creator.admitted = Room(number, creator, *settings)
        return room
