"""The file formats of Tomba! 2, one folder per type.

Each folder contains the parser, the renderer and the panel of the main window. File names contain the
game's four-letter codes, such as "scld".

    archive/           TOMBA2.DAT and its index TOMBA2.IDX, and repacking them
    level_geometry/    MDAT: the terrain and buildings of a level
    level_collision/   SCLD: the paths, floors and walls
    level_background/  BGMP: level backgrounds
    level_drawmaps/    DRWA, DRWB: which parts of a level are drawn from which position
    models/            SMST: characters, enemies, items and other separate models
    animation/         ANMP: the animations of these models
    textures/          IMG: texture chunks and their compression
    sprites/           SPRT: sprites such as pickups and effects
    text/              TXTD, TXT2: dialogue, the font and translation files
    audio/             music, sound effects and voices
    movies/            STR movies
    executable/        MAIN.EXE, the area overlays and the intro text
    blender/           import and export of models: Blender, glTF/GLB and OBJ
"""
