"""Between the game's coordinates and those of the 3D view."""

import math

import numpy as np


def plane_heading(entry):
    """The heading of objects on a plane, in degrees."""
    across = entry.xxx2 - entry.xxx1
    along = entry.yyy2 - entry.yyy1
    if not across and not along:
        return 0.0
    return -math.degrees(math.atan2(along, across)) % 360.0


def view_offset(offset):
    """A displacement in the game's axes, in the viewers'.

    The same swap view_position() does, without the move: X and Z change
    places and Y flips."""
    x, y, z = offset
    return (z, -y, x)


def door_offset(door):
    """How far a door's model is from the place the door stands at."""
    return view_offset((door.hinge[0], -door.lift, door.hinge[1]))


# Game axes to view axes and back - its own inverse.
VIEW_AXES = np.array([[0.0, 0.0, 1.0], [0.0, -1.0, 0.0], [1.0, 0.0, 0.0]])


def view_point(point):
    """A world point in the game's axes, in the viewers'."""
    return float(point[2]), float(-point[1]), float(point[0])


def view_position(record):
    """A placement record's (x, y, z) in the space the viewers draw in.

    formats/level_geometry/mdat.py reads a packet's coordinates back to front with Y negated, so a
    model's X is the game's Z and its Z the game's X. Records are in the game's order.
    """
    return float(record.z), float(-record.y), float(record.x)
