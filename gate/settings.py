"""What this server decides for itself. What games and the shop bring is in naegong."""

# Ports. The launcher knows all but the channels', which the directory tells the client.
ACCOUNTS_PORT = 10455
DIRECTORY_PORT = 15000
CHANNEL_PORT = 15001            # of the first channel. Each has two, for its lobby and its
                                # rooms: the first 15001 and 15002, the second 15003 and 15004
RANKED, RANKS_PAUSE = 100, 10        # players in ranks.json, seconds until it is made again
WEB_PORT = 8080                 # for browsers
PLACES_PORT = 15010             # for the other places, if the list says none for this one

# Capacity.
MAX_PLAYERS = 2000              # in a channel: news of its lobby goes to every one of them
MAX_FRAME = 1 << 16             # bytes in a frame of a WebSocket
MAX_BACKLOG = 1 << 20           # bytes that a client may leave unread before it is cut off
ROLL_CALL = 5                   # seconds between looks for players who are no longer here
SILENCE = 60                    # seconds without a word from a client, which is asked for one
                                # at every roll call, until it counts as gone
FAREWELL = 10                   # seconds for the players to go when the server stops

# Accounts.
ACCOUNT_NAME = r"[a-z0-9_]{3,12}"
PASSWORD_LENGTH = 8, 128
TICKET_HOURS = 12               # how long a login is good for starting the client
FAILED_LOGINS = 10              # a minute from one address
SCRYPT = dict(n=2 ** 14, r=8, p=1, dklen=32)

# The web site.
SESSION_HOURS = 24 * 7          # how long one stays logged in there
POSTS_PAUSE = 15                # seconds between two posts of a player
TITLE_LENGTH, TEXT_LENGTH = 150, 1700           # bytes; a deed has 2000
MESSAGE_LENGTH = 200            # bytes, with a gift
MAX_REQUEST = 1 << 13           # bytes that it may send at once

REPORT_PAUSE = 10               # seconds between two reports of the same player
MAX_FRIENDS = 200               # the original's limit, by a text of the client
WHISPER_LENGTH = 200            # characters; the client's line has room for fewer


def ports(number: int) -> tuple[int, int]:
    """Of a channel: its channel socket (the lobby) and its game socket (the rooms)."""
    port = CHANNEL_PORT + 2 * (number - 1)
    return port, port + 1
