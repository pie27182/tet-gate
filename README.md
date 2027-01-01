# tet-gate

문: the server for the original client of Hangame Tetris, `Tet4.exe` 1.3.4, as it is, and for browsers. It is
[tet4-server], with the same lobby, rooms, shop, friends, guilds and accounts, and nearly the same code. What
is new is below it: everything that players have is kept by [bang], the same in many equal places.

    mkdir place
    gibo key place/key                      shows the public half
    nano place/places                       a line for every place, see bang
    gate place --host 0.0.0.0 --tls-cert cert.pem --tls-key key.pem --web dist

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
| 8080 | browsers, for all channels |

Players come with [tet-launch], which learns here of all places and takes one that is there, or open the address in a browser and need nothing else.

[tet-site] is the web site for it. At the same address as the browsers' it reads `/ranks.json`: how many play in each channel,
and who is best. `/site` is for those who log in there: their page, schools, boards and polls. What they do is a record
like a game, so every place has it. Only the login is known to one place alone.

`python -m gate.admin --place place grant-tp NICKNAME 500` and the like are for the operator. So are the news of the site, its polls, and posts that
have to go:

    python -m gate.admin --place place news NICKNAME "We are open" "Come in"
    python -m gate.admin --place place poll NICKNAME 7 "Which mode?" Race Items
    python -m gate.admin --place place remove NICKNAME ID

`place/gate.db`
has reports, notices and tickets, and can be deleted; `place/records.db` has all that players have.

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

Needs Python 3.10 or later, [bang] and [hgwire], and nothing else:

    pip install git+https://github.com/pie27182/tet-gate

[tet4-server]: https://github.com/pie27182/tet4-server
[tet-site]: https://github.com/pie27182/tet-site
[tet-launch]: https://github.com/pie27182/tet-launch
[bang]: https://github.com/pie27182/tet-bang
[hgwire]: https://github.com/pie27182/tet-hgwire
