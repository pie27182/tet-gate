"""A client's channel socket or game socket (hgwire), and functions for its messages."""
import logging

from hgwire import MAGIC, Message, ProtocolError, unframe
from hgwire.wire import Wire, broadcast, read

__all__ = ("Connection", "Handlers", "broadcast")

log = logging.getLogger("gate")


class Connection(Wire):
    def __init__(self, reader, writer):
        super().__init__(reader, writer)
        self.address = writer.get_extra_info("peername")[0]
        self.name = self.address                # in the log

    async def receive(self) -> list[Message] | None:
        """The client's next messages; None once it has gone. It goes on after a broken one."""
        try:
            frame = await read(self.reader, self.theirs.decrypt if self.theirs else bytes)
        except (EOFError, ConnectionError):
            return None
        if frame[:4] != MAGIC:
            raise ProtocolError("a frame without its mark")
        try:
            messages = unframe(frame)
        except ProtocolError:
            log.exception("%s", self.name)
            return []
        for message in messages:
            log.debug("%s <- %s", self.name, message)
        return messages

    def close(self) -> None:
        self.writer.close()


class Handlers(dict):
    """Functions by the name of the message that each takes:

        on = Handlers()

        @on("Shop_GetPointInfoToS")
        def points(player, request): ...
    """

    def __call__(self, *names: str):
        def add(function):
            self.update(dict.fromkeys(names, function))
            return function
        return add

    def handle(self, player, message: Message) -> None:
        """Call the function for a message, if any. The client goes on if it fails."""
        if message.name in self:
            try:
                self[message.name](player, message.fields)
            except Exception:
                log.exception("%s: %s", player.name, message.name)
