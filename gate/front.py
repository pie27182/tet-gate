"""The directory of channels, the first server that a client asks. Its frames are plain. Every place
has one, and it names the channels of all places that are there."""
import logging

from hgwire import ProtocolError, frame, pack, unframe
from hgwire.wire import read

from .lobby import ROOMS
from .settings import MAX_PLAYERS, ports
from .views import ARENA, CHANNEL, GAME

COLUMNS = ("GameID", "SubID", "ChannelID", "ChannelIP", "ChannelPort", "ChannelName", "MaxMember",
           "MaxRoom", "MemberCnt")

log = logging.getLogger("gate")


async def serve(store, reader, writer) -> None:
    while True:
        message, = unframe(await read(reader))
        log.debug("%s <- %s", writer.get_extra_info("peername")[0], message)
        if message.name != "CDS_ReqSelect":
            raise ProtocolError(message)
        writer.write(frame(pack(
            "CDS_AnsSelect", transaction=message.fields.transaction, columns=COLUMNS,
            rows=[[str(value) for value in (
                GAME, ARENA, CHANNEL.format(number), host, ports(number)[0], f"자유서버{number}",
                MAX_PLAYERS, ROOMS, players)]
                for number, (host, players) in store.channels().items()])))
