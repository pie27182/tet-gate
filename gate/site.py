"""What a web site (tet-site) asks for: POST /site, with JSON each way.

    {"op": "log in", "name": "alice", "password": "..."}        -> {"session": "...", "me": {...}}
    {"op": "sign up", "name": "alice", "password": "...", "gender": "F", "nickname": "Alice"}
                                                                the same, for a new player
    {"op": "me", "session": "..."}                              the own page
    {"op": "play", "session": "..."}                            -> {"name": "alice", "ticket": "..."}
    {"op": "enrol", "session": "...", "kind": "high", "name": "..."}
    {"error": "..."}                                            what is wrong

The methods of Site tell the rest: each is an op, with its words. Those that take a player need the
session. It is known in this place only, and not in the others; what is done goes to all."""
import json
import re
import secrets
import time
from collections import Counter

import gibo
from naegong import GRADES, ranks
from naegong.goods import PRODUCTS
from naegong.profile import FOR_EVER, SCHOOLS, Refused
from naegong.settings import ATTENDANCE, SCHOOL_DAYS, STAMP_GAMES

from .accounts import Accounts
from .board import BOARDS, LINE, PAGE, Post
from .channel import valid
from .settings import MESSAGE_LENGTH, POSTS_PAUSE, SESSION_HOURS, TEXT_LENGTH, TITLE_LENGTH

FOUND = 50                      # schools that a search shows
GRAPH_DAYS = 14                 # of the family's 내공
NO_NICKNAME = "this nickname is taken, or not of 4 to 12 letters and digits"
NAMES = {code: product.name for product in PRODUCTS.values() for code in product.items
         if len(product.items) == 1}


class Wrong(Exception):
    """Its text is for the player."""


class Site:
    OPEN = {"schools", "students", "board", "topic", "polls"}       # for everybody
    OWN = {"me", "player", "enrol", "attend", "post", "reply", "like", "hide", "vote", "buy", "gift",
           "play", "log_out"}

    def __init__(self, store, accounts: Accounts, refresh):
        self.store, self.accounts, self.refresh = store, accounts, refresh
        self.sessions: dict[str, tuple[str, str, float]] = {}       # the player, its account, until when
        self.posted: dict[str, float] = {}                          # when a player wrote last

    async def answer(self, text: bytes, address: str) -> dict:
        try:
            request = json.loads(text)
            op = request.pop("op").replace(" ", "_")
            session = request.pop("session", "")
            if op in ("log_in", "sign_up"):
                return await getattr(self, op)(address, **request)
            if op in self.OPEN:
                return getattr(self, op)(self.player_of(session), **request)
            if op not in self.OWN:
                raise ValueError
            key = self.player_of(session)
            if not key:
                raise Wrong("log in")
            if op == "log_out":
                del self.sessions[session]
                return {}
            if op == "play":
                account = self.sessions[session][1]
                return dict(name=account, ticket=self.store.new_ticket(account, key))
            return getattr(self, op)(key, **request)
        except Wrong as wrong:
            return dict(error=str(wrong))
        except Refused:
            return dict(error="the rules do not allow this")
        except (ValueError, LookupError, TypeError, AttributeError, RecursionError):
            return dict(error="bad request")

    # ---- who it is

    async def sign_up(self, address: str, name: str, password: str, gender: str, nickname: str
                      ) -> dict:
        if not valid(nickname) or self.store.account_of(nickname):
            raise Wrong(NO_NICKNAME)            # before there is an account
        _, error = await self.accounts.check(address, self.accounts.register, name, password, gender)
        if error:
            raise Wrong(error)
        return await self.log_in(address, name, password, nickname)

    async def log_in(self, address: str, name: str, password: str, nickname: str = "") -> dict:
        """The nickname is only for who has none yet, and then it is needed."""
        key, error = await self.accounts.check(address, self.accounts.log_in, name, password)
        if key and error and not self.store.has_account(name):
            raise Wrong("new ID: choose a nickname")        # and then sign up
        if error:
            raise Wrong(error)
        if not self.store.nickname(key):
            if not nickname:
                raise Wrong("choose a nickname")
            if not valid(nickname) or not await self.store.rename(key, nickname):
                raise Wrong(NO_NICKNAME)
        now = time.time()
        self.sessions = {each: one for each, one in self.sessions.items() if one[2] > now}
        session = secrets.token_hex(16)
        self.sessions[session] = key, name, now + SESSION_HOURS * 3600
        return dict(session=session, **self.me(key))

    def player_of(self, session: str) -> str:
        key, _, until = self.sessions.get(session, ("", "", 0))
        return key if until > time.time() and self.store.known(key) else ""

    def deed(self, key: str, words: str) -> None:
        self.store.deed(key, words)
        self.refresh(key)

    # ---- the own page

    def me(self, key: str) -> dict:
        profile = self.store.profile(key)
        record, month = profile.record, profile.month
        return dict(me=dict(
            name=self.store.nickname(key), grade=GRADES[record.grade][0], rating=record.rating,
            wins=record.wins, losses=record.losses, speed=record.speed,
            attack=record.attack_speed, combo=record.max_combo, tp=profile.points,
            cubes=profile.cubes, guild=profile.guild,
            items=[dict(code=code, name=NAMES.get(code, code), count=item.count,
                        until=item.end if 0 < item.end < FOR_EVER else 0)
                   for code, item in profile.items.items()],
            gifts=[dict(code=gift.code, name=PRODUCTS[gift.code].name, sender=gift.sender,
                        message=gift.message) for gift in profile.gifts],
            school=dict(kind=profile.school_kind, name=profile.school,
                        rank=self.store.school_rank(key),
                        free=profile.school_since and profile.school_since + SCHOOL_DAYS * 86400),
            attendance=dict(
                month=profile.day[:7], days=sorted(int(day[8:]) for day in month),
                streak=profile.current_play_streak,
                stamps=sum(day.games for day in month.values()) // STAMP_GAMES,
                gifts=[dict(days=days, code=code, name=PRODUCTS[code].name, taken=
                            f"{profile.day[:7]} {days}" in profile.attended)
                       for days, code in ATTENDANCE.items()]),
            family=self.family(key)))

    def family(self, key: str) -> list[dict]:
        """The player and its friends."""
        online = {row["name"]: bool(row["channel"]) for row in self.store.friends(key)
                  if row["event"] == "friend"}
        today = time.time()
        dates = [gibo.day(int(today) - ago * 86400) for ago in reversed(range(GRAPH_DAYS))]
        rows = []
        for name in [self.store.nickname(key), *online]:
            profile = self.store.profile(self.store.account_of(name))
            record, rating, graph = profile.record, None, []
            for date in dates:
                rating = profile.days[date].rating if date in profile.days else rating
                graph.append(rating)
            rows.append(dict(name=name, online=online.get(name), grade=GRADES[record.grade][0],
                             rating=record.rating, speed=record.speed, days=len(profile.month),
                             today=profile.day in profile.days, graph=graph))
        return sorted(rows, key=lambda row: -row["rating"])

    def player(self, key: str, name: str) -> dict:
        """What everybody who is logged in may see of a player: no more than the game shows of it."""
        other = self.store.account_of(name)
        if not other:
            raise Wrong("there is no such player")
        profile = self.store.profile(other)
        record, players = profile.record, self.store.book.players.values()
        today = [player.key for player, _ in ranks.daily(players, self.store.today)]
        return dict(player=dict(
            name=name, grade=GRADES[record.grade][0], best=GRADES[record.best_grade][0],
            rating=record.rating, wins=record.wins, losses=record.losses,
            rank=record.plays and 1 + sum(
                each.profile.record.rating > record.rating for each in players
                if each.name and each.profile.record.plays),
            today=today.index(other) + 1 if other in today else 0,
            single={mode: dict(rank=self.store.rank(at, profile)[0],
                               best=solo.top[0][0] if solo.top else 0)
                    for at, (mode, solo) in enumerate(zip(gibo.SINGLE, profile.solo))},
            school=dict(kind=profile.school_kind, name=profile.school,
                        rank=profile.school_rank)))

    def enrol(self, key: str, kind: str, name: str) -> dict:
        if kind not in SCHOOLS:
            raise Wrong("which kind of school is it?")
        self.deed(key, f"enrol {kind} {school_name(name)}")
        return self.me(key)

    def attend(self, key: str, days: int) -> dict:
        self.deed(key, f"attend {int(days)}")
        return self.me(key)

    # ---- the shop

    def buy(self, key: str, code: str) -> dict:
        self.affordable(key, code)
        self.deed(key, f"buy {code} 1")
        return self.me(key)

    def gift(self, key: str, code: str, to: str, message: str = "") -> dict:
        receiver = self.store.account_of(to)
        if not receiver:
            raise Wrong("there is no such player")
        self.affordable(key, code)
        words = lines(message, MESSAGE_LENGTH).replace(LINE, " ") if message.strip() else ""
        self.deed(key, f"give {code} 1 {receiver} {words}".rstrip())
        self.refresh(receiver)
        return self.me(key)

    def affordable(self, key: str, code: str) -> None:
        if not PRODUCTS[code].club and PRODUCTS[code].price > self.store.profile(key).points:
            raise Wrong("you do not have enough TP")

    # ---- schools

    def schools(self, key: str, text: str, kind: str = "") -> dict:
        """Those that have these letters in their names."""
        text = text.casefold().strip()
        return dict(schools=[
            dict(kind=school.kind, name=school.name, points=school.points, members=school.members)
            for each in SCHOOLS if kind in ("", each) for school in self.store.schools()[each]
            if text in school.name.casefold()][:FOUND])

    def students(self, key: str, kind: str, name: str, month: str = "") -> dict:
        """The ranking in a school; its first three are the MVPs."""
        month = month or self.store.today[:7]
        players = self.store.book.players.values()
        return dict(month=month, students=[
            dict(name=player.name, points=won / ranks.SHARE,
                 grade=GRADES[player.profile.record.grade][0], rating=player.profile.record.rating)
            for player, won in ranks.students(players, month, kind, name)[:100]])

    # ---- boards

    def board(self, key: str, board: str, page: int = 1) -> dict:
        if board not in (*BOARDS, "best"):
            raise Wrong("there is no such board")
        posts, first = self.store.board.of(board), (max(int(page), 1) - 1) * PAGE
        replies = Counter(post.to for post in self.store.board.of("reply"))
        return dict(pages=max(-(-len(posts) // PAGE), 1), posts=[
            dict(self.shown(post, key), replies=replies[post.id], text=None)
            for post in posts[first:first + PAGE]])

    def topic(self, key: str, id: str) -> dict:
        post = self.store.board.find(id)
        if not post or post.kind not in BOARDS:
            raise Wrong("it is not there any more")
        return dict(post=self.shown(post, key),
                    replies=[self.shown(each, key) for each in self.store.board.replies(id)])

    def shown(self, post: Post, key: str) -> dict:
        title, *text = post.text if post.kind != "reply" else ["", *post.text]
        return dict(id=post.id, time=post.time, author=self.store.nickname(post.author),
                    board=post.kind, title=title, text="\n".join(text), likes=len(post.likes),
                    liked=key in post.likes, own=key == post.author)

    def post(self, key: str, board: str, title: str, text: str) -> dict:
        if board not in BOARDS[1:]:             # the news are the operators'
            raise Wrong("nobody can write there")
        title = lines(title, TITLE_LENGTH).replace(LINE, " ")
        self.write(key, f"post {board} {title}{LINE}{lines(text, TEXT_LENGTH)}")
        return self.board(key, board)

    def reply(self, key: str, id: str, text: str) -> dict:
        self.topic(key, id)
        self.write(key, f"reply {id} {lines(text, TEXT_LENGTH)}")
        return self.topic(key, id)

    def write(self, key: str, words: str) -> None:
        if time.monotonic() < self.posted.get(key, -POSTS_PAUSE) + POSTS_PAUSE:
            raise Wrong(f"wait {POSTS_PAUSE} seconds between two posts")
        self.store.deed(key, words)
        self.posted[key] = time.monotonic()

    def like(self, key: str, id: str) -> dict:
        if not self.topic(key, id)["post"]["liked"]:
            self.store.deed(key, f"like {id}")
        return self.topic(key, id)

    def hide(self, key: str, id: str) -> dict:
        post = self.store.board.find(id)
        if not post or post.author != key:
            raise Wrong("it is not yours")
        self.store.deed(key, f"hide {id}")
        return {}

    # ---- polls

    def polls(self, key: str) -> dict:
        return dict(polls=[self.poll(post, key) for post in self.store.board.of("poll")[:PAGE]])

    def poll(self, post: Post, key: str) -> dict:
        question, *choices = post.text
        votes = Counter(choice for _, _, choice in post.votes.values())
        return dict(id=post.id, question=question, time=post.time, ends=post.ends,
                    open=post.ends > time.time(), voted=post.votes.get(key, (0, "", None))[2],
                    choices=[dict(text=text, votes=votes[at]) for at, text in enumerate(choices)])

    def vote(self, key: str, id: str, choice: int) -> dict:
        post = self.store.board.find(id)
        if (not post or post.kind != "poll" or post.ends <= time.time()
                or type(choice) is not int or not 0 <= choice < len(post.text) - 1):
            raise Wrong("this poll is over")
        if post.votes.get(key, (0, "", None))[2] != choice:
            self.store.deed(key, f"vote {id} {choice}")
        return self.polls(key)


def lines(text: str, longest: int) -> str:
    """As a deed can have it."""
    text = "\n".join(" ".join(line.split()) for line in text.strip().splitlines())
    text = re.sub("\n{3,}", "\n\n", re.sub(r"[\0-\x09\x0b-\x1f\x7f]", "", text))
    if not text or len(text.encode()) > longest:
        raise Wrong(f"write something, but no more than {longest} bytes")
    return text.replace("\n", LINE)


def school_name(name: str) -> str:
    """As the original client can show it."""
    name = " ".join(re.sub(r"[^\w ]", "", name).split())
    try:
        if not 2 <= len(name.encode("cp949")) <= 40:
            raise Wrong("the name of a school has 2 to 40 letters")
    except UnicodeEncodeError:
        raise Wrong("the game cannot show this name: use Korean, Latin or Cyrillic letters"
                    ) from None
    return name
