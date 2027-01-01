"""Groups for the routine list: by the subject in the name of a routine, or by Sony library."""
import re

from game.native_code import code_index, game_names, matching_sources
from gui.i18n import N_

# The first group with a word of the name has the routine: "DrawPauseMenuItem" is in Menus and saving.
SUBJECTS = (
    (N_('Sound and music'), 'Audio Sound Music Sequence Sequencer Spu Voice Sfx Song Cue Reverb Mute'),
    (N_('Menus and saving'), 'Menu Pause Tab Save Options Option Cursor Card Quit Title Popup'),
    (N_('Text and dialogue'), 'Dialogue Text Glyph Glyphs Message Conversation Hint Font Letter String Kanji Digits'),
    (N_('Status display'), 'Hud Gauge Meter'),
    (N_('Camera'), 'Camera Orbit'),
    (N_('Weapons and attacks'), 'Weapon Attack Attacks Boomerang Grapple Blackjack Hammer Projectile Charge'),
    (N_('Items and rewards'), 'Inventory Item Items Equipment Pickup Pickups Chest Reward Rewards Persistent Robe Pants Crystal Apple'),
    (N_('Contacts'), 'Contact Contacts Collider Colliders Collision Cylinder Overlap Overlaps Impact Hit Damage Blocking'),
    (N_('Ground and terrain'), 'Terrain Plane Planes Ground Surface Probe Wall Floor Slope Ledge Grid Water'),
    (N_('Scripts and events'), 'Script Scripted Scripts Command Commands Event Events Quest Cutscene'),
    (N_('Effects'), 'Effect Effects Transient Particle Particles Splash Spark Smoke Dust'),
    (N_('Levels and doors'), 'Area Areas Warp Interior Interiors Door Doors Transition Travel Section Level Scene Room Entrance'),
    (N_('Tomba'), 'Tomba Player Health'),
    (N_('Drawing'), 'Draw Render Sprite Sprites Quad Gpu Primitive Primitives Model Models Palette Color Fade Background '
                    'Texture Vram Ordering Packet Framebuffer Display Project Projected Transform Transforms Matrix Screen Light'),
    (N_('Controller'), 'Pad Input Button Buttons Vibration'),
    (N_('Loading and the disc'), 'Load Cd Disc Read File Files Resource Resources Stream Streamed Movie Decompress'),
    (N_('Tasks and frames'), 'Worker Workers Cooperative Frame Sync Interrupt Callback Tick Thread Main'),
    (N_('Actors'), 'Actor Actors Npc Enemy Pig Pool Animation Motion Movement Lifecycle Object'),
    (N_('Calculations'), 'Angle Yaw Distance Random Sine Cosine Interpolate Range Position Vector Direction Point'),
)
OTHER, LIBRARY = N_('Other'), N_('Sony library')
_GROUP = {word: n for n, (_name, words) in enumerate(SUBJECTS) for word in words.split()}


def group(name, image):
    """The path to a routine's group: (subject,) or (LIBRARY, library)."""
    shown = game_names.shown(name, image)
    if image == 'MAIN':
        libraries = matching_sources.libraries()
        piece = game_names.library_owners().get(name)
        library = libraries.get(name) or piece and libraries.get(piece[1])
        if library or not shown.startswith(('f_', 'FUN_')):
            return LIBRARY, library or OTHER
    words = re.findall(r'[A-Z][a-z]+', shown[2:]) if shown.startswith('f_') else ()
    found = [_GROUP[word] for word in words if word in _GROUP]
    return (SUBJECTS[min(found)][0] if found else OTHER,)
