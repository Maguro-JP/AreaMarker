"""Real-time motion model for the bubble / jelly wallpaper effects.

Pure Python: no drawing and no Windows calls, so it runs and is tested on
any platform. The model is advanced by the real time that passed since the
previous frame (``step(dt)``); nothing is pre-rendered or looped.

Coordinates are pixels of the surface the model was created for, with the
origin at the top-left corner and y growing downwards.

Bodies never overlap: every body owns a circle of ``reach(body)`` pixels
around its centre (its largest possible outline) and the solver keeps those
circles apart. Colours of two bodies therefore never have to be blended.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

MODES = ("bubble", "jelly")

# One colour per body, reused in order.
PALETTE = (
    (97, 213, 250), (173, 130, 249), (92, 249, 204),
    (255, 157, 171), (120, 176, 255), (246, 202, 141),
)

# A frame that arrives late is not caught up: the motion simply continues
# from where it was, at most this many seconds further.
MAX_STEP = 0.1
_SUBSTEP = 1 / 120

# Places tried for each new body; the one with the most free room wins.
_PLACE_TRIES = 40

# Largest relative growth of an outline beyond the body radius.
_BUBBLE_STRETCH = 0.06
_JELLY_STRETCH = 0.16

_JELLY_IDLE = 0.03          # always-on wobble, per component of mode 2
_JELLY_MODE2_LIMIT = 0.08   # collision-driven part of mode 2
_JELLY_MODE3_LIMIT = 0.035
_MODE_OMEGA = (10.0, 10.0, 15.5, 15.5)   # rad/s for a2c, a2s, a3c, a3s
_MODE_DAMPING = 0.10

_TAU = 2 * math.pi


@dataclass(slots=True)
class Body:
    """One bubble or one jelly blob."""

    x: float
    y: float
    radius: float
    color: tuple
    vx: float = 0.0
    vy: float = 0.0
    phase: float = 0.0
    pace: float = 1.0       # personal speed factor
    heading: float = 0.0    # jelly: direction it wanders towards (radians)
    squash: float = 0.0     # bubble: + is wider than tall, - is taller
    # jelly: outline harmonics a2c, a2s, a3c, a3s and their velocities
    modes: list = field(default_factory=lambda: [0.0, 0.0, 0.0, 0.0])
    mode_vel: list = field(default_factory=lambda: [0.0, 0.0, 0.0, 0.0])


_TRIG_CACHE: dict = {}


def _trig_table(segments: int):
    table = _TRIG_CACHE.get(segments)
    if table is None:
        table = []
        for index in range(segments):
            angle = index * _TAU / segments
            table.append((
                math.cos(angle), math.sin(angle),
                math.cos(2 * angle), math.sin(2 * angle),
                math.cos(3 * angle), math.sin(3 * angle),
            ))
        table = tuple(table)
        _TRIG_CACHE[segments] = table
    return table


class EffectSim:
    """Bodies that drift, collide and deform, advanced in real time.

    Without a ``seed`` every instance starts differently; a seed makes the
    whole motion repeatable (for tests).
    """

    def __init__(self, mode, size, seed=None):
        if mode not in MODES:
            raise ValueError(f"Unknown animated effect: {mode!r}")
        try:
            width, height = size
        except (TypeError, ValueError):
            raise ValueError("Effect size must contain two positive integers") from None
        if not all(isinstance(v, int) and not isinstance(v, bool) and v > 0
                   for v in (width, height)):
            raise ValueError("Effect size must contain two positive integers")
        self.mode = mode
        self.width = float(width)
        self.height = float(height)
        self.span = float(min(width, height))
        self.time = 0.0
        self._rng = random.Random(seed)
        self._stretch = _BUBBLE_STRETCH if mode == "bubble" else _JELLY_STRETCH
        self._gap = max(1.0, 0.006 * self.span)
        self.bodies: list[Body] = []
        self._populate()

    # -- geometry ---------------------------------------------------------

    def reach(self, body: Body) -> float:
        """Radius of the circle the body's outline can never leave."""
        return body.radius * (1 + self._stretch)

    def bounds(self, body: Body, pad: float = 0.0):
        """Axis-aligned box (left, top, right, bottom) around the outline."""
        reach = self.reach(body) + pad
        return (body.x - reach, body.y - reach, body.x + reach, body.y + reach)

    def axes(self, body: Body):
        """Bubble only: horizontal and vertical radius of its ellipse."""
        return (body.radius * (1 + body.squash), body.radius * (1 - body.squash))

    def harmonics(self, body: Body):
        """Jelly only: the outline harmonics including the idle wobble."""
        a2c, a2s, a3c, a3s = body.modes
        t = self.time
        a2c += _JELLY_IDLE * math.cos(1.3 * t + body.phase)
        a2s += _JELLY_IDLE * math.sin(0.8 * t + 2 * body.phase)
        return (a2c, a2s, a3c, a3s)

    def outline(self, body: Body, segments: int = 32):
        """Closed outline of the body as ``segments`` (x, y) points."""
        table = _trig_table(segments)
        if self.mode == "bubble":
            rx, ry = self.axes(body)
            return [(body.x + rx * c, body.y + ry * s) for c, s, *_ in table]
        a2c, a2s, a3c, a3s = self.harmonics(body)
        radius = body.radius
        points = []
        for c, s, c2, s2, c3, s3 in table:
            r = radius * (1 + a2c * c2 + a2s * s2 + a3c * c3 + a3s * s3)
            points.append((body.x + r * c, body.y + r * s))
        return points

    # -- set-up -----------------------------------------------------------

    def _count(self) -> int:
        aspect = max(self.width, self.height) / self.span
        if self.mode == "bubble":
            return max(6, min(22, round(7 + 4.5 * aspect)))
        return max(4, min(12, round(3 + 2.2 * aspect)))

    def _new_radius(self) -> float:
        rng = self._rng
        if self.mode == "bubble":
            return self.span * (0.022 + 0.050 * rng.random() ** 1.6)
        return self.span * rng.uniform(0.055, 0.090)

    def _clear_of_others(self, x, y, reach, skip=None) -> float:
        """Smallest free distance to any other body (negative = overlap)."""
        free = math.inf
        for other in self.bodies:
            if other is skip:
                continue
            distance = math.hypot(other.x - x, other.y - y)
            free = min(free, distance - reach - self.reach(other) - self._gap)
        return free

    def _roomiest(self, reach, place, skip=None):
        """The one of several random places that is farthest from the others.

        Taking the first free place would leave clusters and empty corners.
        """
        tries = [place() for _ in range(_PLACE_TRIES)]
        return max(tries, key=lambda at: self._clear_of_others(*at, reach, skip))

    def _populate(self) -> None:
        rng = self._rng
        for index in range(self._count()):
            radius = self._new_radius()
            reach = radius * (1 + self._stretch)
            x, y = self._roomiest(reach, lambda reach=reach: (
                rng.uniform(reach, max(reach, self.width - reach)),
                rng.uniform(reach, max(reach, self.height - reach))))
            body = Body(
                x=x, y=y, radius=radius,
                color=PALETTE[index % len(PALETTE)],
                phase=rng.uniform(0, _TAU),
                pace=rng.uniform(0.75, 1.25),
                heading=rng.uniform(0, _TAU),
            )
            self.bodies.append(body)
        # Start already moving, so the first frames are not a standstill.
        for body in self.bodies:
            body.vx, body.vy = self._target_velocity(body)

    # -- motion -----------------------------------------------------------

    def step(self, dt: float) -> None:
        """Advance the model by ``dt`` seconds of real time."""
        if not isinstance(dt, (int, float)) or not math.isfinite(dt) or dt <= 0:
            return
        dt = min(float(dt), MAX_STEP)
        steps = max(1, math.ceil(dt / _SUBSTEP - 1e-9))
        h = dt / steps
        for _ in range(steps):
            self.time += h
            if self.mode == "bubble":
                self._advance_bubbles(h)
            else:
                self._advance_jelly(h)
            self._separate()

    def _target_velocity(self, body: Body):
        span = self.span
        if self.mode == "bubble":
            size = body.radius / (0.072 * span)
            rise = -(0.030 + 0.045 * size) * span * body.pace
            sway = 0.022 * span * math.sin(
                (0.5 + 0.4 * body.pace) * self.time + body.phase)
            return (sway, rise)
        speed = 0.040 * span * body.pace
        return (math.cos(body.heading) * speed, math.sin(body.heading) * speed)

    def _advance_bubbles(self, h: float) -> None:
        follow = 1 - math.exp(-h / 0.6)
        t = self.time
        for body in self.bodies:
            tx, ty = self._target_velocity(body)
            body.vx += (tx - body.vx) * follow
            body.vy += (ty - body.vy) * follow
            body.x += body.vx * h
            body.y += body.vy * h
            body.squash = 0.045 * math.sin(1.9 * t + 1.7 * body.phase)
            reach = self.reach(body)
            if body.x < reach:
                body.x = reach
                body.vx = abs(body.vx)
            elif body.x > self.width - reach:
                body.x = max(reach, self.width - reach)
                body.vx = -abs(body.vx)
            if body.y < -reach - 2:
                self._respawn(body)

    def _respawn(self, body: Body) -> None:
        """Bring a bubble that left through the top back in from below."""
        rng = self._rng
        body.radius = self._new_radius()
        body.phase = rng.uniform(0, _TAU)
        body.pace = rng.uniform(0.75, 1.25)
        reach = self.reach(body)
        body.x, body.y = self._roomiest(reach, lambda: (
            rng.uniform(reach, max(reach, self.width - reach)),
            self.height + reach + 2 + rng.uniform(0, 0.2) * self.height,
        ), skip=body)
        body.vx, body.vy = self._target_velocity(body)

    def _advance_jelly(self, h: float) -> None:
        rng = self._rng
        follow = 1 - math.exp(-h / 1.2)
        turn = 0.9 * math.sqrt(h)
        for body in self.bodies:
            body.heading += turn * rng.gauss(0, 1)
            tx, ty = self._target_velocity(body)
            body.vx += (tx - body.vx) * follow
            body.vy += (ty - body.vy) * follow
            body.x += body.vx * h
            body.y += body.vy * h
            reach = self.reach(body)
            right = max(reach, self.width - reach)
            bottom = max(reach, self.height - reach)
            if body.x < reach:
                self._hit_wall(body, 1.0, 0.0, -body.vx)
                body.x = reach
            elif body.x > right:
                self._hit_wall(body, -1.0, 0.0, body.vx)
                body.x = right
            if body.y < reach:
                self._hit_wall(body, 0.0, 1.0, -body.vy)
                body.y = reach
            elif body.y > bottom:
                self._hit_wall(body, 0.0, -1.0, body.vy)
                body.y = bottom
            self._ring(body, h)

    def _hit_wall(self, body: Body, nx: float, ny: float, speed: float) -> None:
        """Bounce off a wall whose inward normal is (nx, ny)."""
        if speed <= 0:
            return
        if nx:
            body.vx = -body.vx * 0.6
            body.heading = math.pi - body.heading
        else:
            body.vy = -body.vy * 0.6
            body.heading = -body.heading
        # The side that touched the wall is the one opposite to the normal.
        self._dent(body, -nx, -ny, speed)

    def _dent(self, body: Body, nx: float, ny: float, speed: float) -> None:
        """Push the outline in on the side facing (nx, ny)."""
        strength = min(1.2, speed / (0.05 * self.span))
        angle = math.atan2(ny, nx)
        velocity = body.mode_vel
        velocity[0] -= 0.9 * strength * math.cos(2 * angle)
        velocity[1] -= 0.9 * strength * math.sin(2 * angle)
        velocity[2] -= 0.45 * strength * math.cos(3 * angle)
        velocity[3] -= 0.45 * strength * math.sin(3 * angle)

    def _ring(self, body: Body, h: float) -> None:
        """Let the outline harmonics swing back like a damped spring."""
        modes, velocity = body.modes, body.mode_vel
        for index, omega in enumerate(_MODE_OMEGA):
            velocity[index] += (-omega * omega * modes[index]
                                - 2 * _MODE_DAMPING * omega * velocity[index]) * h
            modes[index] += velocity[index] * h
        for first, limit in ((0, _JELLY_MODE2_LIMIT), (2, _JELLY_MODE3_LIMIT)):
            size = math.hypot(modes[first], modes[first + 1])
            if size > limit:
                scale = limit / size
                modes[first] *= scale
                modes[first + 1] *= scale
                # Do not keep pushing against the limit.
                velocity[first] *= 0.5
                velocity[first + 1] *= 0.5

    def _separate(self) -> None:
        """Keep the reach circles of all bodies apart."""
        bodies = self.bodies
        count = len(bodies)
        jelly = self.mode == "jelly"
        restitution = 0.5 if jelly else 0.2
        for sweep in range(3):
            moved = False
            for i in range(count - 1):
                a = bodies[i]
                reach_a = self.reach(a)
                for j in range(i + 1, count):
                    b = bodies[j]
                    dx, dy = b.x - a.x, b.y - a.y
                    need = reach_a + self.reach(b) + self._gap
                    if abs(dx) >= need or abs(dy) >= need:
                        continue
                    distance = math.hypot(dx, dy)
                    if distance >= need:
                        continue
                    if distance < 1e-9:
                        nx, ny = math.cos(a.phase), math.sin(a.phase)
                    else:
                        nx, ny = dx / distance, dy / distance
                    mass_a, mass_b = a.radius * a.radius, b.radius * b.radius
                    share_a = mass_b / (mass_a + mass_b)
                    push = need - distance
                    a.x -= nx * push * share_a
                    a.y -= ny * push * share_a
                    b.x += nx * push * (1 - share_a)
                    b.y += ny * push * (1 - share_a)
                    moved = True
                    if sweep:
                        continue
                    closing = (a.vx - b.vx) * nx + (a.vy - b.vy) * ny
                    if closing <= 0:
                        continue
                    impulse = (1 + restitution) * closing / (1 / mass_a + 1 / mass_b)
                    a.vx -= impulse / mass_a * nx
                    a.vy -= impulse / mass_a * ny
                    b.vx += impulse / mass_b * nx
                    b.vy += impulse / mass_b * ny
                    if jelly:
                        self._dent(a, nx, ny, closing)
                        self._dent(b, -nx, -ny, closing)
                        a.heading = math.atan2(a.vy, a.vx)
                        b.heading = math.atan2(b.vy, b.vx)
            if not moved:
                break
        if jelly:
            # Pushing bodies apart must not move them out of the surface.
            for body in bodies:
                reach = self.reach(body)
                body.x = min(max(body.x, reach), max(reach, self.width - reach))
                body.y = min(max(body.y, reach), max(reach, self.height - reach))
        else:
            for body in bodies:
                reach = self.reach(body)
                body.x = min(max(body.x, reach), max(reach, self.width - reach))
