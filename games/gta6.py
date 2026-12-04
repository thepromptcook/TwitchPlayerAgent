"""GTA VI skills for AI mode ([game].skills in games/gta6.toml): routines that play on their own at
frame rate while the planner thinks, and the minimap reading the planner gets each decision. How
skills work: twitchplayeragent/agent.py.

Unverified: GTA VI's minimap position and route colors below are guesses from earlier GTA games.
Tune them from a screenshot of the Xbox app (the planner's `state` line says whether a route is
found)."""

import math

from twitchplayeragent.agent import skill

FPS = 15  # Game.tick() rate
MINIMAP = (0.015, 0.73, 0.165, 0.975)  # left, top, right, bottom, as fractions of the window
ROUTE_COLORS = [(170, 90, 220), (240, 200, 40)]  # the GPS line: a waypoint (purple), a mission (yellow)
CLOSE = 90  # how far (sum of R, G, B differences) a pixel may be from a route color


def route_angle(frame) -> float | None:
    """Which way the GPS route leaves the player, in degrees clockwise from the minimap's up (the
    way the camera faces), or None when no route is drawn near the player."""
    left, top, right, bottom = (int(f * size) for f, size in zip(MINIMAP, (frame.width, frame.height) * 2))
    cx, cy, radius = (left + right) / 2, (top + bottom) / 2, min(right - left, bottom - top) / 2
    xs = ys = found = 0
    for y in range(top, bottom, 3):  # every third pixel is plenty, and fast
        for x in range(left, right, 3):
            dx, dy = x - cx, y - cy
            distance = math.hypot(dx, dy)
            if 0.15 * radius < distance < 0.6 * radius:  # near the player's arrow, not on it
                r, g, b = frame.rgb(x, y)
                if any(abs(r - R) + abs(g - G) + abs(b - B) < CLOSE for R, G, B in ROUTE_COLORS):
                    xs, ys, found = xs + dx / distance, ys + dy / distance, found + 1
    return math.degrees(math.atan2(xs, -ys)) % 360 if found >= 5 else None


def state(game) -> str:
    """The minimap reading, for the planner."""
    frame = game.frame()
    if frame is None:
        return "No picture of the game: is the Xbox app's window visible?"
    angle = route_angle(frame)
    if angle is None:
        return "No GPS route near the player on the minimap."
    return f"The GPS route leaves the player toward {angle:.0f} degrees (0 ahead, 90 right, 270 left)."


def _follow(game, driving: bool) -> str:
    lost = 0
    while True:
        frame = game.frame()
        angle = route_angle(frame) if frame is not None else None
        if angle is None:
            lost += 1
            if lost > 2 * FPS:  # no route for 2 s: arrived, or it's off the minimap
                return "the route ended or isn't on the minimap"
            game.hold()  # coast while it's out of sight
        elif driving:
            lost, turn = 0, max(-1.0, min(1.0, ((angle + 180) % 360 - 180) / 60))
            game.hold(buttons={"RT": 1.0 - 0.5 * abs(turn)}, sticks={"left": (turn, 0.0)})  # slower in turns
        else:
            lost, a = 0, math.radians(angle)
            game.hold(buttons={"LS": 1.0}, sticks={"left": (math.sin(a), math.cos(a))})  # run that way
        game.tick()


@skill("drive along the GPS route on the minimap, steering and accelerating, until it ends", seconds=20)
def drive_route(game):
    return _follow(game, driving=True)


@skill("run along the GPS route on the minimap on foot until it ends", seconds=20)
def run_route(game):
    return _follow(game, driving=False)


@skill("aim at the nearest enemy (the game locks on) and fire a burst of 5 shots", seconds=6)
def shoot_nearest(game):
    game.hold(buttons={"LT": 1.0})  # aiming locks on to the nearest target
    game.wait(0.6)
    for _ in range(5):
        game.hold(buttons={"LT": 1.0, "RT": 1.0})
        game.wait(0.15)
        game.hold(buttons={"LT": 1.0})
        game.wait(0.25)
    return "fired 5 shots"


@skill("the lock minigame after slim-jimming a car: sweeps the right stick around, holding each angle briefly", seconds=16)
def pick_lock(game):
    for degrees in range(0, 360, 10):
        a = math.radians(degrees)
        game.hold(sticks={"right": (math.sin(a), math.cos(a))})
        game.wait(0.4)
    return "swept the stick all the way around"
