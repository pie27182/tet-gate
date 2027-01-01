# tet-gate

문: the server for the original client of Hangame Tetris, `Tet4.exe` 1.3.4, as it is, and for browsers: the lobby,
rooms, shop, friends, guilds and accounts. Everything that players have is kept by [bang], the same in many equal places.

**Here:** who comes in, and the answer to all that a client or the web site says. **Not here:** how messages are written
([hgwire]), what games and goods are worth ([naegong]), records ([bang]), the pages ([web], [tet-site]).

    mkdir place
    gibo key place/key                      shows the public half
    nano place/places                       a line for every place, see bang
    gate place --host 0.0.0.0 --tls-cert cert.pem --tls-key key.pem --web tet-web/page --site tet-site --web-port 443

A line of `places` for each place, in the same order everywhere:

    a09aa5f4... play.example.org:15010
    17cb79fb... friend.example:15010

Every place is a channel in the client's own list, 자유서버1, 자유서버2 and so on. Players of one channel play
together. Who has an account has it in all of them, with the same name and password, 내공, TP, things and friends.
If a place is gone its channel is, too, and the others go on; if only one is left, everything works there.

| port | for |
|---|---|
| 10455 | accounts and friends: the launcher |
| 15000 | the list of channels |
| 15001, 15002 | the first channel; the second has 15003 and 15004, and so on |
| 15010 | the other places, or what the list says |
| 8080, or `--web-port` | browsers, for all channels: the web site at `/`, the game at `/play/`; without `--site` the game at `/` |

Players come with [tet-launch], which learns here of all places and takes one that is there, or open the address in a
browser and need nothing else.

[tet-site] is the web site for it, served here with `--site`, or from anywhere else. It asks the address of the browsers:
`/ranks.json` says how many play in each channel, and who is best. What it sends to `/site` is for those who log in
or sign up there: their page, schools, boards and polls, and the ticket with which the game at `/play/` lets them in. What they do is a record like a game, so every place has it. Only the
login is known to one place alone.

`place/gate.db` has reports, notices and tickets, and can be deleted; `place/records.db` has all that players have.

## The operator

`python -m gate.admin --place place` and one of these, on the computer of the place. It goes to all places within
seconds. NICKNAME is who gets it, or who says it.

    grant-tp NICKNAME 500                           also grant-cubes; grant-item NICKNAME PRODUCT, by "catalog"
    notice "Twice the TP until 11"                  runs through the lobby of everyone online
    event NICKNAME tp 2 2027-02-05T20:00 2027-02-05T23:00    games begun then bring twice the TP; or "rating"
    news NICKNAME "We are open" "Come in"           for the web site, as are these two
    poll NICKNAME 7 "Which mode?" Race Items
    remove NICKNAME ID                              a post, a reply or a poll

## A player is a key

It is made from the name of the account and the password, in any place. A password is kept nowhere and goes to no
other place. But who has the records can try passwords on them, as with any server that has accounts: take
only people whom you trust into `places`, and a password that you use nowhere else.

## The program

| | |
|---|---|
| `server.py`, `settings.py` | the start, the sockets, the numbers |
| `accounts.py`, `friends.py` | what the launcher asks for |
| `front.py`, `channel.py`, `game.py` | the list of channels, a lobby, a room |
| `players.py`, `lobby.py`, `views.py`, `connection.py` | who is there, and what they see |
| `store.py`, `records.py` | what the lobby wants of bang, and a game as a record |
| `web.py` | files and WebSockets for browsers |
| `site.py`, `board.py` | what the web site asks for; its boards and polls |
| `admin.py` | the operator |
| `tests/` | `python -m unittest`: a server, and players who speak the client's side |

**To answer a new message:** its layout goes into `messages.txt` of [hgwire], and a function with `@on("NAME")` into
`channel.py` or `game.py`. A message whose answer is not known stays without one. A new deed goes into [naegong].

Needs Python 3.10 or later, [bang] and [hgwire], and nothing else:

    pip install git+https://github.com/pie27182/tet-gate

A part of [tet-pcbang](https://github.com/pie27182/tet-pcbang), which has the map and [the rules for changes][rules].

[naegong]: https://github.com/pie27182/tet-naegong
[web]: https://github.com/pie27182/tet-web
[tet-site]: https://github.com/pie27182/tet-site
[tet-launch]: https://github.com/pie27182/tet-launch
[bang]: https://github.com/pie27182/tet-bang
[hgwire]: https://github.com/pie27182/tet-hgwire
[rules]: https://github.com/pie27182/tet-pcbang/blob/main/CONTRIBUTING.md
