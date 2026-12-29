"""Plays a level's animated textures in a 3D view.

    palettes   a new 16-colour palette is swapped in and every face using it changes
               colour: water, fires (clut_anim.py)
    UVs        the UVs step across a strip of frames on one texture page: waterfalls,
               lava (uv_anim.py)

Shared by the MDAT and SMST viewers. Each viewer supplies which palettes its model uses and how a
change is put on screen.
"""

from PyQt6.QtCore import QTimer
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import QStyle

from formats.animation import clut_anim
from game.visuals import texture_window
from formats.animation import uv_anim
from gui.i18n import tr as _tr, N_

# How many of the game's animation ticks to play per second. The game's routine counts calls, and it
# is not known how often it is called, so this value was set by comparing with the game. The length
# of each animation step, in ticks, is read from the area's overlay.
TICK_HZ = 30

# Ticks per UV frame. A palette animation's step lengths are in the overlay, but a UV animation's
# rate only exists at runtime (the frame index is a byte in the drawing object's record). Estimated
# by eye, like TICK_HZ.
UV_TICKS_PER_FRAME = 3

ANIMATE_TOOLTIP = N_(
    "Play this room's animated textures: water, waterfalls, lava and fire.\n\nThere are two kinds. "
    "A palette animation loads a new 16-colour palette into VRAM which changes every face that "
    "uses it. A UV animation steps the UVs across a strip of frames drawn side by side on the "
    "texture page.\n\nPlayed at {0} ticks a second. A palette animation's step lengths come from "
    "the area's overlay; their base rate and the timing of UV animations were not found on the "
    "disc and are estimated by comparison with the game."
)


def prepare_animation_data(vram, model, overlay_path, uv_models=None, *, chunk_index=None):
    """Read animation tables and texture patterns without touching a widget.

    `uv_models` are the models to look for UV animations in, if not in `model` itself. A UV
    animation is a run of frames within one drawing, so each drawing of a level is checked on its
    own (see formats/animation/uv_anim.py).
    """
    cluts, uvs, rules = {}, {}, ()
    found = []
    if overlay_path:
        try:
            _base, found = clut_anim.load_animations(overlay_path, chunk_index=chunk_index)
        except OSError:
            found = []
        except Exception as e:
            print(f"Could not read palette animations from " f"{overlay_path}: {e}")
    used = {info[1] for info in (model or {}).get('texture_info', ())}
    # If two records use the same CLUT, the one written last is visible, as in the game.
    for animation in found:
        if animation.address in used:
            cluts[animation.address] = animation

    for source in (model,) if uv_models is None else uv_models:
        try:
            uvs.update(
                {
                    clut: animation
                    for clut, animation in uv_anim.find_animations(vram, source).items()
                    if clut in used
                }
            )
        except Exception as e:
            print(f"Could not look for UV animations: {e}")
    # Stepped by a draw routine, one game frame each - read off its code
    # (actor_sim._uv_frames), so it wins over the guess off the page.
    for clut, frames in ((model or {}).get("uv_frames") or {}).items():
        if clut in used:
            uvs[clut] = uv_anim.UVAnimation(clut, None, None, list(frames), ticks=1)

    flags = set((model or {}).get("face_flags") or ())
    rules = tuple(
        rule for rule in texture_window.rules_for(overlay_path) if any(value & rule.flag for value in flags)
    )
    # A palette whose faces a drawer's rule moves is the drawer's: the
    # UV guess off the page would move them a second time (A0A's lava).
    windowed = {
        info[1]
        for info, value in zip((model or {}).get("texture_info") or (), (model or {}).get("face_flags") or ())
        if any(value & rule.flag for rule in rules)
    }
    uvs = {clut: animation for clut, animation in uvs.items() if clut not in windowed}
    return cluts, uvs, rules


class ClutAnimationMixin:
    """Animated palettes for a viewer that draws grouped by palette.

    Mixed in ahead of the widget class. The viewer must call
    init_clut_animation() from its __init__, add make_animate_action()
    to its toolbar, and implement the two hooks at the bottom.
    """

    def init_clut_animation(self):
        self.clut_animations = {}  # VRAM address -> ClutAnimation
        self.uv_animations = {}  # VRAM address -> UVAnimation
        self.anim_tick = 0
        self.anim_shown = {}  # VRAM address -> frame last put on screen
        self.uv_shown = {}  # VRAM address -> UV frame last put on screen
        # Texture windows (game/visuals/texture_window.py): the rules this
        # model's area draws by, and each window's state now, by mode.
        self.window_rules = ()
        self.texture_windows = {}
        # Whether animation should start on its own when a model that
        # has some is opened. Turned off by unticking the toolbar
        # button, so a deliberately still view stays still from file to
        # file.
        self.animate_wanted = True
        self.animate_action = None
        self.anim_timer = QTimer(self)
        self.anim_timer.timeout.connect(self._advance_animation)

    def make_animate_action(self):
        """The toolbar toggle - off, and disabled, until something with
        animated palettes has been opened."""
        action = QAction(self.style().standardIcon(QStyle.StandardPixmap.SP_MediaPlay), _tr("Animate"), self)
        action.setCheckable(True)
        action.setEnabled(False)
        action.setToolTip(_tr(ANIMATE_TOOLTIP).format(TICK_HZ))
        action.toggled.connect(self.toggle_animation)
        self.animate_action = action
        return action

    def load_animations(self, overlay_path, prepared=None, *, chunk_index=None):
        """Bind everything this model animates, and return how many there are.

        Call it AFTER the model is loaded and its palette groups are built. An overlay's table
        covers a whole area, and only animations of palettes this model uses are kept. UV animations
        are read from the model's own texture pages.

        Safe with None or an overlay without a table.
        """
        self.clear_clut_animations()
        if prepared is None:
            prepared = prepare_animation_data(*self.animation_source(), overlay_path, chunk_index=chunk_index)
        self.clut_animations, self.uv_animations, self.window_rules = prepared
        self._apply_windows(0)

        total = len(self.clut_animations) + len(self.uv_animations) + len(self.window_rules)
        if self.animate_action is not None:
            self.animate_action.setEnabled(bool(total))
        if total and self.animate_wanted:
            if self.animate_action is None or self.animate_action.isChecked():
                self.start_animation()
            else:
                self.animate_action.setChecked(True)  # starts it
        return total

    def clear_clut_animations(self):
        """Remove all bindings, before a viewer rebuilds its palette textures."""
        self.stop_animation()
        self.clut_animations = {}
        self.uv_animations = {}
        self.window_rules = ()
        self.texture_windows = {}
        self.anim_tick = 0
        if self.animate_action is not None:
            self.animate_action.setEnabled(False)

    def toggle_animation(self, checked):
        self.animate_wanted = checked
        if checked and (self.clut_animations or self.uv_animations or self.window_rules):
            self.start_animation()
        else:
            self.stop_animation()

    def start_animation(self):
        self._apply_animation(force=True)
        self.anim_timer.start(max(1000 // TICK_HZ, 1))

    def stop_animation(self):
        """Stop, and restore the palettes from the area's VRAM."""
        self.anim_timer.stop()
        if self.anim_shown:
            shown, self.anim_shown = self.anim_shown, {}
            self.apply_clut_palettes([(address, None) for address in shown])
        if self.uv_shown:
            shown, self.uv_shown = self.uv_shown, {}
            self.apply_uv_offsets({address: (0.0, 0.0) for address in shown})
        if self.window_rules:
            self._apply_windows(0)

    def _advance_animation(self):
        self.anim_tick += 1
        self._apply_animation()

    def _apply_animation(self, force=False):
        """Return the animations that have a new frame.

        Palette steps last between two and twenty ticks, so the current frame of each animation is
        stored and only changed ones are updated.
        """
        changed = []
        for address, animation in self.clut_animations.items():
            frame = animation.frame_at(self.anim_tick)
            if not force and self.anim_shown.get(address) == frame:
                continue
            self.anim_shown[address] = frame
            changed.append((address, animation.frames[frame]))
        if changed:
            self.apply_clut_palettes(changed)

        moved = {}
        for address, animation in self.uv_animations.items():
            frame = (self.anim_tick // (animation.ticks or UV_TICKS_PER_FRAME)) % len(animation)
            if not force and self.uv_shown.get(address) == frame:
                continue
            self.uv_shown[address] = frame
            moved[address] = animation.atlas_offset_at(frame)
        if moved:
            self.apply_uv_offsets(moved)
        if self.window_rules:
            self._apply_windows(self.anim_tick)

    def _apply_windows(self, frame):
        """Every texture window at game frame `frame`. One animation tick is one frame."""
        self.texture_windows = {
            rule.mode: texture_window.window_at(rule, frame) for rule in self.window_rules
        }
        self.update()

    # --- what each viewer supplies -----------------------------------

    def animated_clut_addresses(self):
        """Every VRAM CLUT address the loaded model draws through."""
        raise NotImplementedError

    def animation_source(self):
        """(vram bytes, model_data) to look for UV animations in."""
        raise NotImplementedError

    def apply_clut_palettes(self, palettes):
        """Put palettes on screen. `palettes` is [(address, raw), ...],
        where `raw` is 32 bytes of BGR555 straight out of the overlay,
        or None meaning "back to whatever the area's VRAM holds"."""
        raise NotImplementedError

    def apply_uv_offsets(self, offsets):
        """Shift UVs on screen. `offsets` is {CLUT address: (du, dv)} as
        a fraction of the atlas; (0, 0) is the model's own UVs."""
        raise NotImplementedError
