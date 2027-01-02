"""Optional channel placement, separate from the list of peers."""


def load(path, peers: dict[str, str]) -> dict[int, str]:
    """One channel number and, optionally, the key of its preferred host per line."""
    if not path.is_file():
        return {}
    arenas = {}
    for line in path.read_text().splitlines():
        words = line.partition("#")[0].split()
        if not words:
            continue
        number = int(words[0])
        preferred = words[1] if len(words) >= 2 else ""
        if (len(words) > 2 or not 1 <= number <= 999 or number in arenas
                or preferred and preferred not in peers):
            raise ValueError(f"bad arena in {path}: {line}")
        arenas[number] = preferred
    if not arenas:
        raise ValueError(f"no arenas in {path}")
    return dict(sorted(arenas.items()))
