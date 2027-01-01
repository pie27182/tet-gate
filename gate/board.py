"""The boards, the news and the polls of the web site. Each post is a deed (naegong), so every place has
them all. They are counted in no order: what is here is the same whichever record came first.

    post free TITLE¶TEXT        on a board: BOARDS; ¶ stands for the sign LINE
    reply ID TEXT               to a post
    like ID
    vote ID N                   in a poll; the last one counts
    hide ID                     one's own post, reply or poll
    remove ID                   anybody's: only admin.py says it
    post news TITLE¶TEXT        as well
    poll DAYS QUESTION¶CHOICE¶CHOICE..."""
from dataclasses import dataclass, field

LINE = "\u2028"                 # a deed has no other new line
BOARDS = ("news", "free", "friends")
WORDS = ("post", "reply", "like", "vote", "hide", "remove", "poll")
PAGE = 20
BEST = 3                        # likes that make a post one of the best


@dataclass
class Post:
    id: str
    time: int
    author: str                 # its key
    kind: str                   # a board, "reply" or "poll"
    text: list[str]             # lines: the title comes first
    to: str = ""                # of a reply: the post
    ends: int = 0               # of a poll
    likes: set = field(default_factory=set)
    votes: dict = field(default_factory=dict)       # by player: when and what


class Board:
    def __init__(self, place):
        self.posts: dict[str, Post] = {}
        self.gone: dict[str, set] = {}              # who has hidden what; "": an operator
        self.waiting: dict[str, list] = {}          # what is about a post that is not here yet
        for record in place.deeds(*WORDS):
            self.hear(record)

    def hear(self, record) -> None:
        """A new record of any kind."""
        word, _, rest = record.deed.partition(" ")
        if word not in WORDS:
            return
        player, (first, _, text) = record.seats[0].key, rest.partition(" ")
        id = record.id[:16]
        if word in ("post", "reply", "poll"):
            post = Post(id, record.time, player, first if word == "post" else word,
                        text.split(LINE))
            if word == "reply":
                post.to = first
            elif word == "poll":
                post.ends = record.time + int(first) * 86400
            self.posts[id] = post
            for late in self.waiting.pop(id, ()):
                self.hear(late)
        elif word == "hide" or word == "remove":
            self.gone.setdefault(first, set()).add(player if word == "hide" else "")
        elif first not in self.posts:
            self.waiting.setdefault(first, []).append(record)
        elif word == "like":
            self.posts[first].likes.add(player)
        else:
            votes, vote = self.posts[first].votes, (record.time, record.id, int(text))
            votes[player] = max(vote, votes.get(player, vote))

    def find(self, id: str) -> Post | None:
        """None: it is hidden, or there never was one."""
        post = self.posts.get(id)
        return None if not post or self.gone.get(id, set()) & {"", post.author} else post

    def of(self, kind: str) -> list[Post]:
        """The newest first; kind may also be "best"."""
        found = [post for post in map(self.find, self.posts) if post and (
            post.kind == kind or kind == "best" and post.kind in BOARDS
            and len(post.likes) >= BEST)]
        return sorted(found, key=lambda post: (-post.time, post.id))

    def replies(self, id: str) -> list[Post]:
        """The oldest first."""
        return [post for post in reversed(self.of("reply")) if post.to == id]
