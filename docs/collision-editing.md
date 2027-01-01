# Collision editing

The collision editor opens in its own window from the Level Editor:
Level settings > Edit collision..., the menu of the collision button, or a
right-click in the view. It edits the level's SCLD file. The two towns with
free walking open the town editor instead (below). The ending keeps its
collision in code and can't be edited.

## Drawing

- **New path**: click where it starts, click where the segment ends, go on.
  "Parts per segment" sets the points in between; Auto uses as many as the
  mesh needs. The first path of a new level can also set where Tomba starts.
- **Floor, Ceiling, Wall, Water / pits** draw on the picked path, in the 3D
  view or in the side view under it.
- **Handles** on the picked path: the arrows at each end stretch, tilt and
  turn it, + goes on with the next segment or a fork, the white dot moves all
  of it (Shift: up and down). Paths linked to an end come along.
- **Join paths** connects end to end, an end to a path, or two paths that
  cross. Drawing from an end or a path joins by itself.
- **Crossroad from active** adds a path on each side of the selected point, surface,
  wall or path end, or of the middle of the path: Up leads to one, Down to the other,
  and walking off them leads back. It needs a place without another switch.
- **Add segment before / after** continues the path at its left or right end. Between two
  connected paths, the nearest part of the neighbour becomes the new segment, with
  everything on it left in place. That part gets a new path number, so check objects
  placed there: they refer to paths by number.
- **Active to geometry** places only what is selected on the level's mesh, where
  **Floors to geometry** places every floor of the path.
- **Select**: click a path, an end, or a surface or point on it, and move it
  with the Level Editor's gizmo: X runs along the path, Z crosses it, a square
  moves along two of them. Drag points and ends, double-click a line for a new point,
  Delete, change what a surface is. Ctrl+Z and Ctrl+Y work on every step.

"Apply to level" puts the file in the level, Save Project keeps it. If the
cursed or purified twin has the same collision, the editor offers to change
both.

The Collider IDs box here, and View > Collision > Collider IDs in the Level
Editor write the path's number and
what it is on every surface: floor, ceiling, wall, slide, water, pit.

## What the game does with it

- A path is seen from its right side: walking right goes from its start to
  its end. Up leads to paths on its left, Down to paths on its right.
- Water, snow and pits are floors Tomba goes through; their height is the
  water line. Deep water and pits only work when he falls into them, so the
  editor takes the floor there away.
- The effects are part of each level's own code, so the list only contains the ones available in the
  open level. Swimming needs the Water Pig Suit, and in Donglin Forest a
  purified level.
- On Slippery slope and Steep slide Tomba sits down and slides; a jump ends the slide. On the first he slides only when he goes left, so its left end is the
  lower one; the second works both ways from 21 degrees up. At the end he
  slows down and stands up; only the Tower of Wisdom, which keeps its own code,
  throws him up there. The game has the code for it in
  two levels only: "Apply to level" adds it to MAIN.EXE for all the others
  (`game/objects/slide.py`). Snow slide stays in its own level.
- Walls can be climbed, held at the top edge, grappled or slid down. Ladders
  and poles are objects, not collision.
- Both map coordinates have to be from 0 to 32767, and a level has a fixed
  amount of memory for its file, shown at the top right.

## Towns

Coal Mining Town and Circus Village, and new levels made from them, have flat
areas instead of paths. The streets and the rooms are separate sets, picked at
the top.

- **Walkable path** and **Walkable area** draw floors, **Wall** and **Blocked
  area** what he can't walk into. Floors get walls at their open edges, which
  follow the floor and open where another one meets it.
- **Select** gives arrows, corner dots and side squares; + on a side adds the
  next floor, stairs or a wall. The panel on the right changes the kind, the
  position and which sides a wall puts him out through.
- **Remove all collision** empties the set. In a new level, "Level starts
  here..." sets where Tomba stands.
- An orange edge is open: he falls there and never lands.

A wall works only from its own height up to 128 units above it, and Tomba
walks 34 units a frame, so a wall thinner than that can be stepped over. The
collision may grow past its own place by what is free over the level's code,
which moved object tables share: about 350 more areas in the US version, about
150 in the European ones. The counter shows it.

`formats/level_collision/town_edit.py` has these rules.

`formats/level_collision/scld_edit.py` has the file rules,
`formats/level_collision/surfaces.py` the surfaces per area.
