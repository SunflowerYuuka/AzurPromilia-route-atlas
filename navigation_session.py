"""Transient HUD navigation, independent of persisted exploration progress."""
import math

from routes import ROUTE_FOLLOWING, TARGET_NAVIGATION


class NavigationSession:
    def __init__(self, points, mode, arrival_radius, start_index=0):
        self.points = points
        self.mode = mode
        self.arrival_radius = arrival_radius
        self.index = min(len(points), max(0, start_index))
        self.generation = 0
        self._last_capture = None
        self._position = None
        self._await_exit = False
        self.reset_arrival()

    def reset_arrival(self):
        self._first_inside = None
        self._inside_samples = 0

    def is_fresh(self, captured_at):
        return (captured_at is not None and math.isfinite(captured_at) and
                (self._last_capture is None or captured_at > self._last_capture))

    def _inside(self, position):
        target = self.points[self.index]
        return math.dist(position, (target['x'], target['y'])) <= self.arrival_radius

    def observe(self, position, trusted, captured_at, *, independent=True):
        if not trusted or position is None:
            self._position = None
            self.reset_arrival()
        if not self.is_fresh(captured_at):
            return False
        self._last_capture = captured_at
        if not trusted or position is None:
            return False
        if not independent:
            # A repeat is neither a fresh arrival vote nor proof of an exit.
            self.reset_arrival()
            return False
        self._position = position
        if self.index == len(self.points):
            return False
        if not self._inside(position):
            self.reset_arrival()
            self._await_exit = False
            return False
        if self._await_exit:
            return False
        if self._first_inside is None:
            self._first_inside = captured_at
        self._inside_samples += 1
        if self._inside_samples >= 3 and captured_at - self._first_inside >= .5:
            return self.skip()
        return False

    def skip(self):
        if self.index == len(self.points):
            return False
        self.index += 1
        self.generation += 1
        self._await_exit = False
        self.reset_arrival()
        return True

    def undo(self):
        if not self.index:
            return False
        self.index -= 1
        self.generation += 1
        # After a loss of trust, only a fresh outside sample can prove exit.
        self._await_exit = self._position is None or self._inside(self._position)
        self.reset_arrival()
        return True


def visible_route(points, index, mode):
    """Return HUD pins and polyline vertices, without modifying the plan."""
    if index >= len(points):
        return [], []
    if mode == TARGET_NAVIGATION:
        return points[index:index+1], []
    pins = points[index:]
    path = points[max(0, index-1):] if mode == ROUTE_FOLLOWING else []
    return pins, path if len(path) >= 2 else []
