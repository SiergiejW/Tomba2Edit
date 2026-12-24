# Collision editing

The collision editor opens in its own window from the Level Editor:
Level settings > Edit collision..., the menu of the collision button, or a
right-click in the view. It edits the level's SCLD file. The two towns with
free walking and the ending keep their collision in code and can't be edited.

## Drawing

- **New path**: click where it starts, click where the segment ends, go on.
  "Parts per segment" sets the points in between; Auto uses as many as the
  mesh needs. The first path of a new level can also set where Tomba starts.
- **Floor, Ceiling, Wall, Water / pits** draw on the picked path, in the 3D
  view or in the side view under it.
- **Join paths** connects end to end, an end to a path, or two paths that
  cross. Drawing from an end or a path joins by itself.
- **Select**: drag points and ends, double-click a line for a new point,
  Delete, change what a surface is. Ctrl+Z and Ctrl+Y work on every step.

"Apply to level" puts the file in the level, Save Project keeps it. If the
cursed or purified twin has the same collision, the editor offers to change
both.

## What the game does with it

- A path is seen from its right side: walking right goes from its start to
  its end. Up leads to paths on its left, Down to paths on its right.
- Water, snow and pits are floors Tomba goes through; their height is the
  water line. Deep water and pits only work when he falls into them, so the
  editor takes the floor there away.
- The effects are each level's own code. The list offers only the ones the
  level knows. A swim needs the Water Pig Suit, and in Donglin Forest a
  purified level.
- The sitting slide freezes Tomba outside the levels whose program has it,
  so it is refused elsewhere.
- Walls can be climbed, held at the top edge, grappled or slid down. Ladders
  and poles are objects, not collision.
- Both map coordinates have to be from 0 to 32767, and a level has a fixed
  amount of memory for its file, shown at the top right.

`formats/collision/scld_edit.py` has the file rules,
`formats/collision/surfaces.py` the surfaces per area.
