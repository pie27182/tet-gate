"""What is written down of a game, for bang to keep."""
import time

import gibo
from naegong.match import Match, Mode

from .players import Client, ClientLobby

MODES = dict(zip(Mode, gibo.MODES))
DAY = 86400000                          # ms


def a_cube(profile) -> None:
    profile.cubes += 1


def seat_of(player: Client, number: int, team: int) -> gibo.Seat:
    last = player.lobby.store.place.ledger.last.get(player.account)
    return gibo.Seat(number, team, player.account, last.id if last else "-", player.name, place=1)


def begin(match: Match) -> None:
    players = sorted(match.teams, key=lambda player: player.seat)
    place = players[0].lobby.store.place
    when = place.time_for(player.account for player in players)
    match.record = gibo.Record(MODES[match.mode], when, "", [
        seat_of(player, player.seat + 1, match.teams[player])
        for player in players], match.host.seat + 1 if match.host in match.teams else 0)
    match.seats = dict(zip(players, match.record.seats))


def out(match: Match, player: Client) -> None:
    """The player is out of it now."""
    figures, seat = match.out[player], match.seats[player]
    seat.ms = min(int(match.seconds * 1000), DAY)
    if figures is None:
        seat.how = "left"
        return
    seat.lines, seat.sent, seat.combo = figures.lines, figures.attack_lines, figures.max_combo
    seat.speed = round(figures.speed * 1000)
    seat.attack = round(figures.attack_speed * 1000)
    seat.score = (int(figures.percent * 100) if match.mode is Mode.PAINTING else figures.cleared)


def end(lobby: ClientLobby, match: Match) -> None:
    """It is over, and from now on the record says what it has brought."""
    places = match.places()
    for player, seat in match.seats.items():
        seat.place, seat.cube = places[player], int(player in match.cubes)
    match.record.ms = min(int(match.seconds * 1000), DAY)
    lobby.store.seal(match, match.record)
    lobby.refresh(*(player.account for player in match.teams))


def solo(player: Client, mode: int, result: int) -> None:
    """A game of Single Mode; 0: the forty lines were not cleared."""
    began = player.solo_started or time.time()
    seat = seat_of(player, 1, 0)
    ms = min(int((time.time() - began) * 1000), DAY)
    if gibo.SINGLE[mode] != "forty":
        seat.score = min(result, 10**9 - 1)
    elif result:
        seat.lines, ms = 40, min(result, DAY)
    seat.ms = ms
    place = player.lobby.store.place
    place.seal(gibo.Record(gibo.SINGLE[mode], place.time_for([player.account], began), "", [seat],
                           ms=ms))
