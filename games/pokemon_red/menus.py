"""Text boxes and menus, driven by what's written on screen: the screen buffer (wTileMap) holds the
letters, so options are found by name and the cursor ▶ is moved next to them."""

from __future__ import annotations

from .ram import cursor, find, in_battle, scene, screen_text, text_up, tiles


def choose(game, label: str, tries: int = 12) -> bool:
    """Moves the cursor ▶ next to an option written on screen and presses A."""
    for _ in range(tries):
        rows = tiles(game)
        target, at = find(rows, label), cursor(rows)
        if target is None or at is None:  # a menu draws over a few frames
            game.wait(0.2)
            continue
        if at[0] == target[0] and 0 < target[1] - at[1] <= 2:
            game.press("a")
            game.wait(0.3)
            return True
        rows_apart, cols_apart = target[0] - at[0], target[1] - at[1]
        game.press("down" if rows_apart > 0 else "up" if rows_apart < 0 else "right" if cols_apart > 0 else "left")
        game.wait(0.15)
    return False


def question(rows) -> bool:
    """A YES/NO choice is up."""
    return find(rows, "YES") is not None and find(rows, "NO") is not None and cursor(rows) is not None


def advance_text(game, answer: str = "", limit: int = 120) -> str:
    """Presses A through text, and waits out the scenes between (Oak walks up, talks, then leads
    you to his lab), until you can walk. At a YES/NO question it picks `answer` ("yes"/"no"), or
    stops and says the question (a nickname: always no); at another menu it stops. Says what it read."""
    read: list[str] = []
    waited = False
    for _ in range(limit):
        if not text_up(game) and not in_battle(game):
            if scene(game):
                waited = True
                game.wait(0.25)
                continue
            if not text_up(game):  # a scene can end in more text
                break
        rows, text = tiles(game), screen_text(game)
        if text and (not read or read[-1] != text):
            read.append(text)
        if question(rows):
            if "nickname" in text.lower():  # naming needs a keyboard screen: never
                choose(game, "NO")
                continue
            if not answer:
                return f"asks: {text}"
            choose(game, answer.upper())
            answer = ""
            continue
        if cursor(rows) is not None and "▼" not in text:
            return f"a menu is open: {text}"
        game.press("a")
        game.wait(0.4)
    else:
        said = " | ".join(read[-3:])
        return f"still going after {limit} tries" + (f", read: {said[-300:]}" if said else "")
    said = " | ".join(read[-3:])
    return (f"read: {said[-300:]}" if said else "no text") + (" (and waited through a scene)" if waited else "")
