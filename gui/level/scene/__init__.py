"""The parts of a level scene, which gui/level/level_scene.py puts together.

addresses.py       the ids and addresses that differ between releases of the game
constants.py       distances, limits and the names of the different runs
files.py           which files make up an area
axes.py            game coordinates to view coordinates
instance.py        one thing on screen: its data, name and colour
shapes.py          sorting and joining models
simulate.py        running the area's own code
models.py          which model belongs to an object
build_objects.py   from the results of the run to instances
ways_out.py        doors, passages and exits that lead to another level
areas.py           rooms and parts of an area
field.py           the mouse field and the trolley track
pickups.py         pickups and chests
planes.py          floors and walls
"""
