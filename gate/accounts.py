"""The account service, which the launcher uses: a line of JSON each way.

    {"op": "register", "name": "alice", "password": "...", "gender": "F"}
    {"op": "login", "name": "alice", "password": "..."}
    {"op": "friends", "name": "alice", "ticket": "..."}         the rest is in friends.py
    {"ok": true, "ticket": "...", "servers": ["play.example.org", ...]}
    {"ok": false, "error": "..."}

"servers" are all places: the launcher goes to another one if this one is not there. It starts the
client with the ticket, and the client shows it when it enters a channel.
Whoever listens on the network can read it there, as the client's cipher has no secret: so it
expires, and passwords go nowhere but here, through TLS on a public server.
"""
import asyncio
import json
import logging
import re
import time
from collections import defaultdict, deque

import gibo

from .friends import Friends
from .settings import ACCOUNT_NAME, FAILED_LOGINS, PASSWORD_LENGTH
from .store import Store, seed_of

log = logging.getLogger("gate")


class Accounts:
    def __init__(self, store: Store):
        self.store = store
        self.friends = Friends(store)
        self.failures: dict[str, deque] = defaultdict(deque)    # when, by address

    async def serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        address = writer.get_extra_info("peername")[0]
        try:
            request = json.loads(await asyncio.wait_for(reader.readline(), 30))
            op = request.pop("op")
            capability = request.pop("launcher", None)
            if capability is not None and (op == "friends" or capability != "tet4-bag-v1"):
                raise ValueError("unsupported launcher capability")
            operation = {"register": self.register, "login": self.log_in,
                         "friends": self.show_ticket}[op]
            key, error = await self.check(address, operation, **request)
        except (ValueError, LookupError, TypeError, AttributeError):
            key, error = "", "bad request"
            self.failures[address].append(time.monotonic())
        if error:
            log.info("%s: %s", address, error)
            reply = dict(ok=False, error=error)
        else:
            ticket = request.get("ticket") or self.store.new_ticket(
                request["name"], key, shared_piece_bag=capability is not None)
            reply = dict(ok=True, ticket=ticket, servers=self.store.hosts)
            if capability is not None:
                reply["launcher"] = capability
        writer.write(json.dumps(reply).encode() + b"\n")
        if not error and "ticket" in request:
            await self.friends.serve(key, reader, writer)

    async def check(self, address: str, operation, *words, **named) -> tuple[str, str | None]:
        """What the operation says, unless too much from this address was wrong of late."""
        failures = self.failures[address]
        while failures and failures[0] < time.monotonic() - 60:
            failures.popleft()
        if len(failures) >= FAILED_LOGINS:
            return "", "too many attempts, wait a minute"
        key, error = await operation(*words, **named)
        if error:
            failures.append(time.monotonic())
        return key, error

    async def register(self, name: str, password: str, gender: str = "M"
                       ) -> tuple[str, str | None]:
        """The player's key, and what is wrong, if anything."""
        least, most = PASSWORD_LENGTH
        if not re.fullmatch(ACCOUNT_NAME, name):
            return "", "name: 3 to 12 of a-z, 0-9 and _"
        if not least <= len(password) <= most:
            return "", f"password: {least} to {most} characters"
        if gender not in ("M", "F"):
            return "", "gender: M or F"
        key = await key_of(name, password)
        return key, None if await self.store.add_account(name, key, gender) else "name taken"

    async def log_in(self, name: str, password: str) -> tuple[str, str | None]:
        """The same. It takes as long for a name that does not exist."""
        key = await key_of(name, password)
        return key, None if self.store.known(key) else "wrong name or password"

    async def show_ticket(self, name: str, ticket: str) -> tuple[str, str | None]:
        """The same."""
        key, gender, *_ = self.store.ticket_session(name, ticket)
        return key, None if gender else "log in again"


async def key_of(name: str, password: str) -> str:
    return await asyncio.to_thread(lambda: gibo.public(seed_of(name, password)))
