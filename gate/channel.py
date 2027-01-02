"""The channel socket: login, the lobby with its players and rooms, profiles, the shop."""
import asyncio
import logging
import re
import time

from hgwire import Message, pack
from naegong.goods import EMBLEM, NICKNAME_CHANGE, PRODUCTS, TITLE
from naegong.profile import Profile, Record, Refused
from naegong.rating import GRADES
from naegong.settings import GRADE_REWARD

from . import game, views
from .connection import Connection, Handlers, broadcast
from .lobby import SEATS, Room
from .players import FAILED, Client, ClientLobby, report
from .settings import FAREWELL, MAX_PLAYERS, SILENCE

BAD_TICKET, NO_NICKNAME = 1, 20005          # results of a login
WRONG_PASSWORD = "비밀번호가 틀렸습니다."
NO_PLACE = "게임 중이거나 빈자리가 없는 방입니다."
# Texts of Hangame's (10106, 10110 and 10123 in HgKor3.dll), in lines as wide as the notice.
FULL = "제한인원수가 넘어서\n참여할 수 없습니다.\n다른 경기장을 이용해\n주시기 바랍니다."
IN_USE = ("고객님의 ID가 사용중입니다.\nID도용의 우려가 있으니\n"
          "비밀번호를 확인한 후\n변경하시기 바랍니다.")
STOPS = "현재 임시 점검관계로 곧\n서비스가 중지됩니다.\n이용에 불편을 드려서\n죄송합니다."

log = logging.getLogger("gate")
on = Handlers()


async def serve(lobby: ClientLobby, reader, writer) -> None:
    client = Connection(reader, writer)
    await client.welcome()
    player = await log_in(client, lobby)
    if player is None:
        return
    try:
        async for message in messages(client, SILENCE):
            if lobby.players.get(player.account) is player:     # and not sent away
                on.handle(player, message)
    finally:
        leave(player)


async def messages(client: Connection, patience: float | None = None):
    """Those that are in the table, one after the other, until the client has gone."""
    while (batch := await asyncio.wait_for(client.receive(), patience)) is not None:
        for message in batch:
            if message.name:
                yield message


async def log_in(client: Connection, lobby: ClientLobby) -> Client | None:
    """The ticket, then the nickname, which a new player chooses here, then the channel."""
    account, gender, nickname = "", None, ""
    launcher_piece_bag = False
    async for message in messages(client):
        request = message.fields
        match message.name:
            case "AuthToS":
                account, gender, nickname, launcher_piece_bag = lobby.store.ticket_session(
                    request.key.member, request.ticket)
                client.send(pack("AuthToC", login_result=0 if gender else BAD_TICKET))
                if not gender:
                    log.info("%s: no login for %r", client.name, request.key.member)
                    return None
                client.name = request.key.member
            case "Channel_GetUserIdByMemberIdToS":
                client.send(pack("Channel_GetUserIdToC", member=nickname,
                                 login_result=0 if nickname else NO_NICKNAME))
            case "Channel_CheckUserIdToS":
                client.send(check(lobby, request.member))
            case "Channel_MakeUserIdToS" if gender and not nickname:
                if valid(request.member) and await lobby.store.rename(account, request.member):
                    nickname = request.member
                client.send(pack("Channel_MakeUserIdToC", member=request.member,
                                 result=int(not nickname)))
            case "Channel_EnterChannelByUserIdToS" if nickname:
                error = FULL if len(lobby.players) >= MAX_PLAYERS else (
                    None if await arrive(lobby, account) else IN_USE)
                if not error:
                    return enter(client, lobby, account, nickname, gender, launcher_piece_bag)
                client.send(pack("Channel_BanishToC", reason=error))    # and the client ends
    return None


async def arrive(lobby: ClientLobby, account: str) -> bool:
    """A player is in one channel only. Who comes from another may still be leaving that."""
    for _ in range(10):
        if await lobby.store.arrive(account, lobby.number):
            return True
        await asyncio.sleep(0.2)
    return False


def enter(client: Connection, lobby: ClientLobby, account: str, name: str, gender: str,
          launcher_piece_bag: bool = False) -> Client:
    client.name = name
    profile = lobby.store.profile(account)
    player = Client(account, name, gender, profile, guild=profile.guild, lobby=lobby,
                    channel=client, launcher_piece_bag=launcher_piece_bag)
    client.send(pack("Channel_EnterChannelToC", **views.channel(lobby), room_size=SEATS))
    client.send(*views.own_record(player))
    client.send(views.cubes(player))
    client.send(views.day(player))
    lobby.tell(*views.arrival(player))
    lobby.players[account] = player
    log.info("%s has come: %d here", name, len(lobby.players))
    return player


def leave(player: Client) -> None:
    lobby = player.lobby
    if lobby.players.get(player.account) is not player:
        return
    if player.room:
        player.game.close()
        game.leave(player)
    forget_room(player)
    del lobby.players[player.account]
    lobby.store.depart(player.account)
    lobby.tell(views.departure(player))
    log.info("%s has gone: %d here", player.name, len(lobby.players))


def send_away(players: list[Client], reason: str, times: int = 3) -> None:
    """The clients show the reason, and end at a click. One in a room only goes back to the
    lobby, and has to hear it again there."""
    broadcast([player.channel for player in players], pack("Channel_BanishToC", reason=reason))
    if times > 1:
        asyncio.get_running_loop().call_later(2, send_away, players, reason, times - 1)


async def close(lobby: ClientLobby) -> None:
    """The server stops. Nobody loses a game by that."""
    for room in lobby.rooms.values():
        room.match = None
    send_away(list(lobby.players.values()), STOPS)
    end = time.monotonic() + FAREWELL
    while lobby.players and time.monotonic() < end:
        await asyncio.sleep(0.1)


def call_the_roll(first: ClientLobby, *others: ClientLobby) -> None:
    """The players hear what has run out, that a new day has begun, and what the operators have
    to say, and are asked for a word: a client that is there says one by itself."""
    store = first.store
    actions = store.give_grants()
    prizes = store.award_prizes()
    lobbies = (first, *others)
    earlier = [store.net.there[key] for key in store.net.even if key < store.place.key]
    for lobby in lobbies:
        for account, player in lobby.players.items():
            if any(account in there for there in earlier):
                send_away([player], IN_USE, times=1)
                player.channel.close()
                continue
            granted = actions.get(account, ())
            if granted or account in prizes or player.profile.outdated(time.time()):
                old = player.profile
                lobby.refresh(account)
                show_changes(player, old, inventory="grant-item" in granted)
                if "grant-cubes" in granted:
                    player.channel.send(views.cubes(player))
        lobby.tell(pack("Channel_DetectGhostToC"))
    for notice, text in store.notices(first.notice).items():
        for lobby in lobbies:
            lobby.notice = notice
            lobby.show_notice(text)
        store.tell_all(notice=[text])


# ---- The lobby

@on("Channel_GetMemberListToS")
def list_players(player: Client, _) -> None:
    players = player.lobby.players.values()
    player.channel.send(
        pack("Channel_GetMemberListToC", **views.channel(player.lobby),
             members=[views.member(each) for each in players]),
        pack("Channel_OrderTypeGetMemberListTetrisToC",
             profiles=[views.shown(each) for each in players]))


@on("Channel_GetRoomListToS")
def list_rooms(player: Client, _) -> None:
    player.channel.send(views.rooms(player.lobby))
    for room in player.lobby.rooms.values():
        if room.friends_only:
            player.lobby.show(room)


@on("Item_GetItemStateToS")
def lobby_opens(player: Client, _) -> None:
    """The reply lets the client stay. The shop's goods follow, for the dialogs of the lobby
    that sell some: the client itself asks for them only when the shop opens. The list is long,
    so all who come within a second get it together."""
    player.channel.send(pack("Item_GetItemStateToC"))
    newcomers = player.lobby.newcomers
    newcomers.append(player.channel)
    if len(newcomers) == 1:
        asyncio.get_running_loop().call_later(1, send_goods, newcomers)


def send_goods(newcomers: list[Connection]) -> None:
    broadcast(newcomers, views.goods())
    newcomers.clear()


@on("Chatting_HanChatStringToS")
def chat(player: Client, request) -> None:
    """For everybody, or from the tab Guild for the members of that."""
    line, players = request.chat, player.lobby.players.values()
    line.member = player.name
    if line.guild:
        line.guild = player.guild
        players = [each for each in players if each.guild == player.guild]
    broadcast([each.channel for each in players], pack("Chatting_HanChatStringToC", chat=line))


@on("Channel_OrderTypeRefreshMemberToS")
def refresh_member(player: Client, request) -> None:
    if member := player.lobby.find(request.member):
        player.channel.send(views.new_record(member))


on("Channel_ComplaintSvcKorToS")(report)


# ---- Rooms

def entrance(player: Client, room: Room) -> dict:
    """What the client needs to enter a room."""
    return dict(views.channel(player.lobby), **player.lobby.game_socket, room=room.number,
                title=room.title, password=room.password, limit=room.limit, options=room.options,
                k200e="G")


def forget_room(player: Client) -> None:
    """Close a room that the player created and never entered."""
    room, player.admitted = player.admitted, None
    if room and room.creator is player and not room.players:
        player.lobby.close(room)


@on("Channel_AutoEnterRoomToS", "Channel_CreateRoomToS")
def create_room(player: Client, request) -> None:
    """By the button of the lobby, or in a free place of the list: if somebody was faster there,
    the player joins that room. For Single Mode the options are empty: they came with the request
    before."""
    lobby = player.lobby
    forget_room(player)
    room = lobby.rooms.get(request.room)
    if (room and refusal(player, room, "") is None and not request.password
            and "F" not in room.options + request.options):
        player.admitted = room
        player.channel.send(pack("Channel_CreateRoomToC", **entrance(player, room)))
        return
    room = None
    if not request.options:
        room = player.admitted = Room(0, player, request.title, "", player.solo_options, 1)
    elif player.profile.may_create_room:
        room = lobby.create_room(player, request.room, request.title, request.password,
                                 request.options, request.limit)
    if room is None:
        player.channel.send(pack("Channel_CreateRoomToC", result=FAILED))
        return
    if room.number:
        if not player.profile.room_host:
            lobby.deed(player.account, "room")
        lobby.show(room)
    player.channel.send(pack("Channel_CreateRoomToC", **entrance(player, room)))


@on("Room_OrderTypeAutoEnterSingleModeRoomTetrisToS")
def single_mode(player: Client, request) -> None:
    player.solo_options = request.options
    player.channel.send(pack("Room_OrderTypeAutoEnterSingleModeRoomTetrisToC", **{
        **vars(request), **player.lobby.game_socket, "member": ""}))


def refusal(player: Client, room: Room | None, password: str) -> str | None:
    """Why the player may not join, if so."""
    if room is None or player.account in room.banished:
        return ""                           # the client has words of its own for that
    if room.password not in ("", password):
        return WRONG_PASSWORD
    return NO_PLACE if room.full else None


@on("Channel_GameJoinRoomToS")
def join_room(player: Client, request) -> None:
    room = player.lobby.rooms.get(request.room)
    error = refusal(player, room, request.password)
    if error is not None:
        player.channel.send(pack("Channel_GameJoinRoomToC", result=FAILED, error=error))
        return
    forget_room(player)
    player.admitted = room
    player.channel.send(pack("Channel_GameJoinRoomToC", **entrance(player, room)))


@on("Channel_InviteGameToMemberToS")
def invite(player: Client, request) -> None:
    room, target = player.room, player.lobby.find(request.target)
    if room and target and not target.room:
        target.channel.send(pack("Channel_InviteGameToMemberToC", member=player.name,
                                 room=room.number, message=request.message,
                                 password=room.password))
    else:
        player.channel.send(pack("Channel_ResponseInviteGameToC", member=request.target,
                                 inviter=player.name, answer=1))


@on("Channel_ResponseInviteGameToS")
def answer_invitation(player: Client, request) -> None:
    if inviter := player.lobby.find(request.inviter):
        inviter.channel.send(pack("Channel_ResponseInviteGameToC", member=player.name,
                                  inviter=inviter.name, answer=request.answer))


# ---- Profiles, emblems and titles, nicknames

@on("Channel_OrderTypeGetDisplayMemberInfoTetrisToS")
def show_profile(player: Client, request) -> None:
    player.channel.send(views.profile(player.lobby.store, request.member, request.kind))


@on("Channel_OrderTypeChangeDisplayMemberInfoToS")
def wear(player: Client, request) -> None:
    player.lobby.deed(player.account, f"wear {request.emblem} {request.title or '-'}")
    player.lobby.tell(views.new_decorations(player))


@on("Channel_RequestDeleteEmblemToS")
def delete_emblem(player: Client, request) -> None:
    throw_away(player, request.code, EMBLEM, "Channel_ResponseDeleteEmblemToC")


@on("Channel_RequestDeleteAliasToS")
def delete_title(player: Client, request) -> None:
    throw_away(player, request.code, TITLE, "Channel_ResponseDeleteAliasToC")


def throw_away(player: Client, code: str, kind: str, reply: str) -> None:
    if not code.startswith(kind):
        player.channel.send(pack(reply, code=code, done=0))
        return
    old = player.profile
    done = code in player.profile.items
    if done:
        player.lobby.deed(player.account, f"drop {code}")
    player.channel.send(pack(reply, code=code, done=done))
    show_changes(player, old)


def plain(text: str) -> str:
    """A player's words as a record takes them: in one line, and what is no text left out."""
    return " ".join(re.sub("[\0-\x1f\x7f\ud800-\udfff]", " ", text).split(" "))[:100]


def valid(nickname: str) -> bool:
    """As the client has it: letters, digits and Hangul, and 4 to 12 bytes."""
    return (re.fullmatch("[a-zA-Z0-9가-힣]+", nickname) is not None
            and 4 <= len(nickname.encode("cp949", "replace")) <= 12)


def check(lobby: ClientLobby, nickname: str) -> Message:
    free = valid(nickname) and not lobby.store.account_of(nickname)
    return pack("Channel_CheckUserIdToC", member=nickname, result=int(not free))


@on("Channel_CheckUserIdToS")
def check_nickname(player: Client, request) -> None:
    player.channel.send(check(player.lobby, request.member))


@on("Channel_OrderTypeChangeUserIdTetrisToS")
def ask_for_name(player: Client, request) -> None:
    """The other places have to agree."""
    task = asyncio.create_task(rename(player, request))
    player.lobby.tasks.add(task)
    task.add_done_callback(player.lobby.tasks.discard)


async def rename(player: Client, request) -> None:
    """The client asks twice. The player gets its record again, as its client keeps that by the
    name; for the others somebody goes and somebody comes."""
    lobby, old, new = player.lobby, player.name, request.member
    if new == old:
        return
    if (NICKNAME_CHANGE not in player.profile.items or player.room or not valid(new)
            or not await lobby.store.rename(player.account, new)):
        player.channel.send(pack("Channel_OrderTypeChangeUserIdTetrisToC", old=old, member=new,
                                 result=1, message="위 닉네임은 사용하실 수 없습니다."))
        return
    lobby.refresh(player.account)
    log.info("%s is %s now", old, new)
    lobby.tell(views.departure(player), but=player)
    player.name = player.channel.name = new
    lobby.tell(*views.arrival(player), but=player)
    player.channel.send(pack("Channel_OrderTypeChangeUserIdTetrisToC", old=old, member=new))
    player.channel.send(*views.own_record(player))
    player.channel.send(views.inventory(player))


# ---- The shop

@on("Shop_GetShopInfoToS")
def list_goods(player: Client, _) -> None:
    player.channel.send(views.goods())


@on("Shop_GetInventoryInfoToS")
def list_inventory(player: Client, _) -> None:
    player.lobby.refresh(player.account)                # a gift may have come
    player.channel.send(views.inventory(player))


@on("Shop_GetPointInfoToS")
def show_points(player: Client, request) -> None:
    player.channel.send(pack("Shop_GetPointInfoToC", kind=request.kind,
                             amount=player.profile.points if request.kind == "TP" else 0))


@on("Shop_RequestCanPurchaseToS")
def open_purchase(player: Client, request) -> None:
    refunds = player.profile.refunds(PRODUCTS[request.code])
    player.channel.send(pack("Shop_ResponseCanPurchaseToC", code=request.code, refunds=[
        dict(code=code, amount=amount) for code, amount in refunds.items()]))


@on("Channel_CheckCharacterIdExistToS")
def find_receiver(player: Client, request) -> None:
    account = player.lobby.store.account_of(request.member)
    record = player.lobby.store.profile(account).record if account else Record()
    player.channel.send(pack(
        "Channel_CheckCharacterIdExistToC", member=request.member, result=int(not account),
        rating=record.rating, grade=record.grade, grade_name=GRADES[record.grade][0]))


@on("Shop_ReqBuyProductToS")
def buy(player: Client, request) -> None:
    lobby, old, done = player.lobby, player.profile, False
    product, owner = PRODUCTS.get(request.code), player.account
    if request.gift:
        owner = lobby.store.account_of(request.receiver)
    try:
        if not product or not owner or request.gift and not product.gift:
            raise Refused
        what = f"{product.code} {request.quantity}"
        if request.gift:
            lobby.deed(player.account, f"give {what} {owner} {plain(request.message)}".rstrip())
            lobby.refresh(owner)
        else:
            lobby.deed(player.account, f"buy {what}")
        done = True
    except Refused:
        pass
    player.channel.send(pack(
        "Shop_ResBuyProductToC", code=request.code, quantity=request.quantity, gift=request.gift,
        receiver=request.receiver, result=int(not done), status="C" if done else ""))
    show_changes(player, old)
    other = lobby.players.get(owner)
    if done and other not in (None, player):
        other.channel.send(views.inventory(other))


@on("Shop_RequestUseGiftToS")
def use_gift(player: Client, request) -> None:
    old, done = player.profile, False
    try:
        player.lobby.deed(player.account, f"take {request.id}")
        done = True
    except Refused:
        pass
    player.channel.send(pack("Shop_ResponseUseGiftToC", **vars(request), result=int(not done)))
    show_changes(player, old)


@on("Shop_RequestReserveSurrenderToS")
def leave_club(player: Client, request) -> None:
    """Once the days paid are over; or stay after all."""
    player.lobby.deed(player.account, "leave" if request.renew == ord("N") else "stay")
    player.channel.send(pack("Shop_ResponseReserveSurrenderToC", **vars(request)))
    player.channel.send(views.inventory(player))


@on("Shop_RequestChangeLiqidMethodToS")
def pay_otherwise(player: Client, _) -> None:
    """There is nothing but TP."""
    player.channel.send(pack("Shop_ResponseChangeLiqidMethodToC", result=1))


def show_changes(player: Client, old: Profile, *, inventory: bool = False) -> None:
    """What a product or the time has changed."""
    new = player.profile
    if new is old:
        return
    player.channel.send(views.points(player))
    if inventory or any(getattr(new, part) != getattr(old, part)
                        for part in ("items", "gifts", "payments", "club")):
        player.channel.send(views.inventory(player))
    player.channel.send(views.day(player))
    if (new.emblem, new.title) != (old.emblem, old.title):
        player.lobby.tell(views.new_decorations(player))
    if new.record != old.record:
        player.lobby.tell(views.new_record(player))
        if new.record.best_grade > old.record.best_grade:
            player.channel.send(pack("Channel_LevelUpRewardToC", tp=GRADE_REWARD * (
                new.record.best_grade - old.record.best_grade)))


@on("Shop_RequestUseHappyCubeHammerToS")
def open_cube(player: Client, _) -> None:
    try:
        player.lobby.deed(player.account, "open")
        prize = player.profile.gifts[-1].code
    except Refused:
        player.channel.send(pack("Shop_ResponseUseHappyCubeHammerToC", result=1))
        return
    player.channel.send(pack("Shop_ResponseUseHappyCubeHammerToC", code=prize))
    player.channel.send(views.cubes(player))
    player.channel.send(views.inventory(player))
