"""Shows the actions of an event in the level view."""

from pathlib import Path

from PyQt6.QtCore import QObject, QPointF, QRectF, QTimer, Qt
from PyQt6.QtGui import QColor, QPainter, QPen, QPolygonF
from PyQt6.QtWidgets import QWidget
import numpy as np

from game.events import event_script as script
from game.simulation import actor_sim
from gui.i18n import tr as _tr


class PathPreview(QWidget):
    """Top-down sketch of where the actions move the entity and camera."""

    COLORS = {
        'move': '#f08c4a',
        'set': '#f0d04a',
        'camera': '#c08cff',
        'camera-tomba': '#c08cff',
        'wait': '#a0a0a0',
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        self.steps = []
        self.selected = None
        self.start = None
        self.others = []
        self.note = ''
        self.setMinimumHeight(240)

    def set(self, steps, selected, start, others, note):
        self.steps, self.selected, self.start, self.others, self.note = steps, selected, start, others, note
        self.update()

    def paintEvent(self, event):
        import math

        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor('#1d1f23'))
        if self.start is None:
            p.setPen(QColor('#bbb'))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, _tr('No position for this entity.'))
            return
        points = [self.start] + [s[2] for s in self.steps] + [s[3] for s in self.steps]
        xs = [q[0] for q in points]
        ds = [q[2] for q in points]
        near = [
            o
            for o in self.others
            if min(xs) - 1500 <= o[0] <= max(xs) + 1500 and min(ds) - 1500 <= o[2] <= max(ds) + 1500
        ]
        xs += [o[0] for o in near]
        ds += [o[2] for o in near]
        span = max(max(xs) - min(xs), max(ds) - min(ds), 400) * 1.15
        cx, cd = (max(xs) + min(xs)) / 2, (max(ds) + min(ds)) / 2
        w, h = self.width(), self.height() - 34
        scale = min(w, h) / span

        def at(q):
            return QPointF(w / 2 + (q[0] - cx) * scale, 34 + h / 2 + (q[2] - cd) * scale)

        p.setPen(QPen(QColor('#2c3036'), 1))
        grid = 10 ** max(1, len(str(int(span / 8))) - 1)
        g = int((cx - span / 2) // grid) * grid
        while g < cx + span / 2:
            x = at((g, 0, cd)).x()
            p.drawLine(QPointF(x, 34), QPointF(x, self.height()))
            g += grid
        g = int((cd - span / 2) // grid) * grid
        while g < cd + span / 2:
            y = at((cx, 0, g)).y()
            p.drawLine(QPointF(0, y), QPointF(w, y))
            g += grid
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor('#555b66'))
        for o in near:
            p.drawEllipse(at(o), 3, 3)
        total = 0
        for row, kind, a, b, ticks in self.steps:
            chosen = row == self.selected
            color = QColor(self.COLORS.get(kind, '#ddd'))
            if not chosen and self.selected is not None:
                color.setAlpha(150)
            p.setPen(
                QPen(
                    color,
                    4 if chosen else 2,
                    Qt.PenStyle.DashLine if kind.startswith('camera') else Qt.PenStyle.SolidLine,
                )
            )
            if kind in ('move', 'set'):
                p.drawLine(at(a), at(b))
                d = at(b) - at(a)
                length = math.hypot(d.x(), d.y())
                if length > 8:
                    u = QPointF(d.x() / length, d.y() / length)
                    n = QPointF(-u.y(), u.x())
                    tip = at(b)
                    p.setBrush(color)
                    p.drawPolygon(QPolygonF([tip, tip - u * 10 + n * 5, tip - u * 10 - n * 5]))
            elif kind == 'camera':
                p.drawLine(at(a), at(b))
                p.setBrush(Qt.BrushStyle.NoBrush)
                q = at(b)
                p.drawRect(QRectF(q.x() - 5, q.y() - 5, 10, 10))
            if ticks:
                total += ticks
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor('#6fcf78'))
        p.drawEllipse(at(self.start), 6, 6)
        p.setPen(QColor('#ddd'))
        p.drawText(
            QRectF(6, 4, w - 12, 28),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            _tr('{0}   ● start  ▲ move  ▢ camera focus   known time so far ≈ {1:.2f} s ({2} ticks)').format(
                self.note, total / 30, total
            ),
        )


def baked_facing(assembly):
    """(pose yaw, facing) in game units for a simulated actor's pose, or None.
    Its parts were read turned the way the game turned it: the root part's
    matrix angle is the actor's +0x56 yaw (checked on A00/A01/A06 actors),
    while the pose itself is anchored at `yaw` (0 for scene-spawned NPCs)."""
    import math

    pieces = getattr(assembly, 'pieces', None)
    if not pieces:
        return None
    m = pieces[0].matrix
    facing = int(round(math.degrees(math.atan2(m[0][2], m[0][0])) * 4096 / 360)) & 0xFFF
    return getattr(assembly, 'yaw', 0), facing


def yaw_toward(source, target):
    """Game yaw (4096 = 360°) from `source` to `target`, both (x, height,
    depth): ratan2(source depth - target depth, target x - source x), as
    f_RunScriptedActorFaceTombaSequence turns an actor."""
    import math

    return int(round(math.atan2(source[2] - target[2], target[0] - source[0]) * 4096 / (2 * math.pi))) & 0xFFF


# The stand-in Tomba's model id in the level scene: past any real trail id.
TOMBA_MODEL = actor_sim.TRAIL_ID + 0xFFF0


def _register_tomba(scene):
    """Tomba's own SMST (System chunk trail resource 0, as tomba_frames
    poses it) under TOMBA_MODEL - not the area's trail 0, which in most
    areas is some NPC or nothing."""
    if scene.models.get(TOMBA_MODEL) is not None:
        return
    from formats.models.smst_parser import parse_smst

    idx = getattr(scene, 'idx_path', str(Path(scene.dat_path).with_name('TOMBA2.IDX')))
    trail = actor_sim.World._trail(idx, 1)
    with open(scene.dat_path, 'rb') as source:
        source.seek(trail[0])
        raw = source.read(trail[1] - trail[0])
    scene.models[TOMBA_MODEL] = parse_smst(raw, address=trail[0])


class StandIn:
    """The assembly of a Tomba that is only shown: whoever shows him sets pieces_now."""

    blends = ()
    riders = ()
    owners = ()

    def __init__(self, name):
        self.name = name
        self.note = _tr('Event editor stand-in')
        self.pieces_now = []

    def pose(self, _state):
        return self.pieces_now


def add_stand_in(scene, result, like, label):
    """A Tomba in the pose of `result` (event_preview.tomba_frames), put in the scene as a copy of the
    instance `like`. rebuild_geometry() then gives him geometry."""
    from copy import copy

    tomba = copy(like)
    _register_tomba(scene)
    tomba.assembly = StandIn(label)
    tomba.sources = tuple((TOMBA_MODEL, g) for g in result['by_bone'])
    tomba.offsets = ()
    tomba.parts = []
    tomba.spans = []
    tomba.label = label
    tomba.placement = None
    tomba.pickup = None
    tomba.flip = None
    tomba.flip_frames = ()
    tomba.follow = None
    tomba.index = len(scene.instances)
    scene.instances.append(tomba)
    return tomba


def rebuild_geometry(viewer):
    """New geometry, same view: selection, hidden rows and camera stay."""
    viewer.scene.__dict__.pop('_built_model', None)
    viewer.model_data = viewer.scene.build()
    viewer.prepare_buffers()
    viewer.rebuild_markers()
    viewer._build_selection()
    viewer.update()


class ViewportPreview(QObject):
    """Shows actions in the level viewport. It only displays: no record is written and nothing is
    marked as changed.

    Single-row mode plays the selected row and puts everything back. Timeline mode leaves the entity
    and camera as the events up to the selected row leave them. reset() puts back how it all was
    before the editor touched anything.
    """

    FPS = 30

    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor
        self.timer = QTimer(self)
        self.timer.setInterval(16)
        self.timer.timeout.connect(self.step)
        self.track = None
        self.clock = None
        self.base = None
        self.base_game = None
        self.timeline = False
        # The stand-in Tomba: drawn as a posed wireframe with the markers.
        self.tomba = None
        self.tomba_timer = QTimer(self)
        self.tomba_timer.setInterval(33)
        self.tomba_timer.timeout.connect(self._tomba_tick)

    def viewer(self):
        return getattr(self.editor.panel, 'viewer', None)

    def _shown(self):
        viewer = self.viewer()
        instance = self.editor.instance
        return viewer is not None and any(i is instance for i in getattr(viewer, 'instances', ()))

    def _save_base(self):
        """What to put back: the entity and the camera before any preview."""
        if self.base is not None:
            return
        viewer = self.viewer()
        instance = self.editor.instance
        c = getattr(viewer, 'camera_controls', None)
        try:
            self.base_game = tuple(float(v) for v in instance.game_position)
        except (AttributeError, TypeError):
            self.base_game = None
        self.base = (
            (
                getattr(instance, 'x', None),
                getattr(instance, 'y', None),
                getattr(instance, 'z', None),
                getattr(instance, 'angle', None),
            ),
            (
                None
                if c is None
                else (
                    c.camera_x,
                    c.camera_y,
                    c.camera_z,
                    c.camera_angle_h,
                    c.camera_angle_v,
                    c.orbit_distance,
                )
            ),
        )
        try:
            self._split_scenery()
        except Exception:
            self.scenery = None

    def _split_scenery(self):
        """What other actors drew with the entity (the chest a man stands on)
        is not the entity: it stays where it is while the entity moves,
        animates or jumps off. Those pieces go to an instance of their own
        for the length of the preview; reset() joins them back."""
        if getattr(self, 'scenery', None) is not None:
            return
        instance = self.editor.instance
        viewer = self.viewer()
        scene = getattr(viewer, 'scene', None)
        a = getattr(instance, 'assembly', None)
        owners = list(getattr(a, 'owners', None) or ())
        if not owners or not hasattr(scene, 'build') or len(owners) != len(a.pieces):
            return
        mine = owners[0][0]
        own = [n for n, o in enumerate(owners) if o[0] == mine]
        rest = [n for n, o in enumerate(owners) if o[0] != mine]
        if not rest:
            return
        from copy import copy
        from game.simulation.actor_sim import Posed

        pick = lambda keep: [a.pieces[n] for n in keep]
        static = copy(instance)
        static.label = instance.label + _tr(' (stays put)')
        static.placement = None
        static.pickup = None
        static.flip = None
        static.flip_frames = ()
        static.follow = None
        static.offsets = ()
        static.parts = []
        static.spans = []
        rest_posed = Posed(
            a.name,
            a.note,
            pick(rest),
            [],
            a.origin,
            a.yaw,
            owners=[owners[n] for n in rest],
            roll=a.roll,
            turn=a.turn,
            pivot=a.pivot,
            still=tuple({rest.index(n): c for n, c in s.items() if n in rest} for s in a.still),
        )
        static.assembly = rest_posed
        static.sources = rest_posed.sources
        static.index = len(scene.instances)
        scene.instances.append(static)
        saved = dict(instance=static, assembly=a, sources=instance.sources)
        own_posed = Posed(
            a.name,
            a.note,
            pick(own),
            a.riders,
            a.origin,
            a.yaw,
            owners=[owners[n] for n in own],
            roll=a.roll,
            turn=a.turn,
            pivot=a.pivot,
            still=tuple({own.index(n): c for n, c in s.items() if n in own} for s in a.still),
        )
        instance.assembly = own_posed
        instance.sources = own_posed.sources
        self.scenery = saved
        rebuild_geometry(viewer)

    def _join_scenery(self):
        s = getattr(self, 'scenery', None)
        if s is None:
            return
        self.scenery = None
        instance = self.editor.instance
        viewer = self.viewer()
        scene = getattr(viewer, 'scene', None)
        instance.assembly, instance.sources = s['assembly'], s['sources']
        if scene is not None:
            if s['instance'] in scene.instances:
                scene.instances.remove(s['instance'])
            rebuild_geometry(viewer)

    def _refresh(self):
        viewer = self.viewer()
        instance = self.editor.instance
        try:
            viewer.refresh_instance(instance.index)
        except Exception:
            pass
        if hasattr(viewer, 'update'):
            viewer.update()

    def _place(self, point, yaw=None):
        """Place the entity at `point`, facing game yaw `yaw`. A simulated pose already includes the
        actor's facing, so the instance is turned by the difference.
        """
        instance = self.editor.instance
        instance.game_position = tuple(float(v) for v in point)
        if yaw is not None and hasattr(instance, 'angle'):
            found = baked_facing(getattr(instance, 'assembly', None))
            if found is not None:
                pose_yaw, facing = found
                yaw = pose_yaw + yaw - facing
            instance.angle = (yaw & 0xFFF) * 360 / 4096
        self._refresh()

    def _aim(self, eye, focus):
        """Camera at `eye` looking at `focus`, both in game axes."""
        import math
        from gui.level.scene.axes import view_point
        from gui.level.level_viewer import UNIT_SCALE

        e = [v / UNIT_SCALE for v in view_point(eye)]
        f = [v / UNIT_SCALE for v in view_point(focus)]
        d = [b - a for a, b in zip(e, f)]
        length = math.sqrt(sum(v * v for v in d)) or 1e-6
        d = [v / length for v in d]
        c = self.viewer().camera_controls
        c.stop_glide()
        c.camera_x, c.camera_y, c.camera_z = -e[0], -e[1], -e[2]
        c.camera_angle_v = math.degrees(math.asin(max(-1.0, min(1.0, -d[1]))))
        c.camera_angle_h = math.degrees(math.atan2(d[0], -d[2]))
        c.orbit_distance = length
        self.viewer().update()

    # --- looping animation on the entity, and Zippo ---

    def _anim_timer(self):
        if getattr(self, 'anim_timer', None) is None:
            self.anim_timer = QTimer(self)
            self.anim_timer.setInterval(33)
            self.anim_timer.timeout.connect(self._anim_tick)
        if not self.anim_timer.isActive():
            self.anim_timer.start()
        return self.anim_timer

    def show_entity_animation(self, frames, loop):
        """Loop `frames` (actor_sim Parts) on the entity at its position. stop_entity_animation()
        restores its own model and pose.
        """
        if not self._shown() or not frames:
            return False
        from game.simulation.actor_sim import Posed
        from game.simulation.actor_assembly import degrees_to_units

        self._save_base()
        instance = self.editor.instance
        viewer = self.viewer()
        if getattr(self, 'entity', None) is None:
            self.entity = dict(assembly=instance.assembly, sources=instance.sources)
        origin = np.array(
            self.base_game if self.base_game is not None else instance.game_position, dtype=float
        )
        yaw = degrees_to_units(self.base[0][3] or 0) if self.base[0][3] is not None else 0
        posed = Posed(instance.label, _tr('Event simulation'), frames[0], [], origin, yaw)
        rebuild = tuple(posed.sources) != tuple(instance.sources)
        instance.assembly = posed
        instance.sources = posed.sources
        self.entity.update(frames=frames, loop=loop, tick=0, posed=posed)
        if rebuild:
            rebuild_geometry(viewer)
        else:
            self._refresh()
        self._anim_timer()
        return True

    def stop_entity_animation(self):
        e = getattr(self, 'entity', None)
        if e is None:
            return
        self.entity = None
        instance = self.editor.instance
        viewer = self.viewer()
        rebuild = tuple(instance.sources) != tuple(e['sources'])
        instance.assembly, instance.sources = e['assembly'], e['sources']
        if viewer is not None:
            if rebuild:
                rebuild_geometry(viewer)
            else:
                self._refresh()

    def show_zippo(self, position, yaw, frames, loop, origin=(0.0, 0.0, 0.0), sim_yaw=0):
        """Zippo (area file 16) at `position`, game yaw `yaw`, looping."""
        viewer = self.viewer()
        scene = getattr(viewer, 'scene', None)
        if not self._shown() or position is None or not frames or not hasattr(scene, 'build'):
            return False
        from game.simulation.actor_sim import Posed
        from copy import copy

        self._save_base()
        z = getattr(self, 'zippo', None)
        # The frames stand Zippo where the emulator did: pose them about that.
        posed = Posed(
            _tr('Zippo'), _tr('Event simulation'), frames[0], [], np.array(origin, dtype=float), sim_yaw
        )
        if z is None:
            zippo = copy(self.editor.instance)
            zippo.label = _tr('Zippo (event simulation)')
            zippo.placement = None
            zippo.pickup = None
            zippo.flip = None
            zippo.flip_frames = ()
            zippo.follow = None
            zippo.offsets = ()
            zippo.parts = []
            zippo.spans = []
            zippo.assembly = posed
            zippo.sources = posed.sources
            zippo.index = len(scene.instances)
            scene.instances.append(zippo)
            self.zippo = z = dict(instance=zippo)
            zippo.game_position = tuple(float(v) for v in position)
            zippo.angle = yaw * 360 / 4096
            rebuild_geometry(viewer)
        zippo = z['instance']
        zippo.assembly = posed
        zippo.game_position = tuple(float(v) for v in position)
        zippo.angle = yaw * 360 / 4096
        z.update(frames=frames, loop=loop, tick=0, posed=posed)
        viewer.refresh_instance(zippo.index)
        self._anim_timer()
        return True

    def hide_zippo(self):
        z = getattr(self, 'zippo', None)
        if z is None:
            return
        self.zippo = None
        viewer = self.viewer()
        scene = getattr(viewer, 'scene', None)
        if scene is not None and z['instance'] in scene.instances:
            scene.instances.remove(z['instance'])
            rebuild_geometry(viewer)

    def _anim_tick(self):
        busy = False
        for which in ('entity', 'zippo'):
            a = getattr(self, which, None)
            if not a or 'frames' not in a:
                continue
            frames = a['frames']
            if a['tick'] + 1 < len(frames):
                a['tick'] += 1
            elif a['loop'] is not None:
                a['tick'] = a['loop']
            else:
                continue
            busy = True
            a['posed'].pieces = list(frames[a['tick']])
            index = self.editor.instance.index if which == 'entity' else a['instance'].index
            viewer = self.viewer()
            try:
                if hasattr(viewer, 'refresh_moving'):
                    viewer.refresh_moving([index])
                else:
                    viewer.refresh_instance(index)
            except Exception:
                pass
        if not busy and getattr(self, 'anim_timer', None) is not None:
            self.anim_timer.stop()

    def _restore_camera(self):
        if self.base is None or self.base[1] is None:
            return
        c = self.viewer().camera_controls
        c.stop_glide()
        c.camera_x, c.camera_y, c.camera_z, c.camera_angle_h, c.camera_angle_v, c.orbit_distance = self.base[
            1
        ]
        self.viewer().update()

    # --- timeline ---

    def set_timeline(self, on):
        self.timeline = on
        if not on:
            self.reset()

    def show_state(self, position, yaw):
        """Timeline: stand the entity where the events so far leave it."""
        if not self._shown() or position is None:
            return False
        self._save_base()
        self._place(position, yaw)
        return True

    def show_camera(self, path, animate):
        """Run a recorded camera path (or jump to its end)."""
        if getattr(self.viewer(), 'camera_controls', None) is None or not path:
            return False
        self._save_base()
        if not animate or len(path) < 2:
            self._aim(*path[-1])
            return True
        self.track = ('path', path, not self.timeline)
        self.clock = None
        self._start()
        return True

    def restore_camera(self):
        """Timeline rows before any camera command: the original camera."""
        if self.base is not None:
            self._restore_camera()

    # --- one row ---

    def play(self, nodes, row, tomba=None):
        """Start the selected row's preview; False if it has none here."""
        from game.events.event_preview import trace

        if self.timeline:
            self.stop(keep=True)
        else:
            self.reset()
        if not self._shown():
            return False
        start = self.editor.start_position()
        if start is None:
            return False
        c = nodes[row]
        if c.opcode in (31, 58, 59):
            entries = self.editor.turn_entries(nodes, row)
            if entries:
                # Whoever turns does so by the command's step each tick, as the game turns them.
                self._save_base()
                self.track = ('turns', entries)
                self.editor.status.setText(
                    _tr('Previewing: ') + script.summary(c) + _tr(" - one step per tick, as in the game.")
                )
                self._start()
                return True
        steps = [s for s in trace(nodes, row, start) if s[0] == row]
        if not steps:
            return False
        _, kind, a, b, ticks = steps[-1]
        import numpy as np

        if kind not in ('move', 'set'):
            return False
        seconds = (
            0.6
            if kind == 'set'
            else min(6.0, max(0.4, (ticks or np.linalg.norm(np.array(b) - np.array(a)) / 10) / self.FPS))
        )
        self._save_base()
        yaw = self.editor.state_at(nodes, row)[1]
        self.track = ('move', np.array(a, dtype=float), np.array(b, dtype=float), seconds, 0.8, yaw)
        self.editor.status.setText(
            _tr('Previewing in the viewport: {0} over {1:.2f} s').format(kind, seconds)
            + ('.' if self.timeline else _tr(', then back. Nothing is written.'))
        )
        self._start()
        return True

    def _start(self):
        from PyQt6.QtCore import QElapsedTimer

        self.clock = QElapsedTimer()
        self.clock.start()
        self.timer.start()

    def step(self):
        viewer = self.viewer()
        if viewer is None or self.track is None:
            self.stop()
            return
        t = self.clock.elapsed() / 1000
        kind = self.track[0]
        if kind == 'move':
            _, a, b, seconds, hold, yaw = self.track
            f = min(1.0, t / seconds) if seconds else 1.0
            self._place(a + (b - a) * f, yaw if f >= 1.0 else None)
            if t >= seconds + (0 if self.timeline else hold):
                self.stop()
        elif kind == 'turn':
            position, yaw, target = self.track[1:4]
            per_tick = self.track[4] if len(self.track) > 4 else 0x100
            turned = min(int(t * self.FPS) * per_tick, 0x1000)
            gap = (target - yaw) & 0xFFF
            if gap >= 0x800:
                gap -= 0x1000
            now = target if abs(gap) <= turned else (yaw + (turned if gap > 0 else -turned)) & 0xFFF
            self._place(position, now)
            if now == target and t >= (abs(gap) / per_tick) / self.FPS + (0 if self.timeline else 0.8):
                self.stop()
        elif kind == 'turns':
            tick = int(t * self.FPS)
            done = True
            longest = 0
            for who, start, target, step, position in self.track[1]:
                gap = (target - start) & 0xFFF
                if gap >= 0x800:
                    gap -= 0x1000
                if step < 1 or abs(gap) <= step * tick:
                    now = target
                else:
                    now = (start + (step * tick if gap > 0 else -step * tick)) & 0xFFF
                    done = False
                self._apply_yaw(who, now, position)
                longest = max(longest, 0 if step < 1 else abs(gap) / step)
            if done and t >= longest / self.FPS + (0 if self.timeline else 0.8):
                self.stop()
        elif kind == 'path':
            _, path, restore = self.track
            n = min(int(t * self.FPS), len(path) - 1)
            self._aim(*path[n])
            if n >= len(path) - 1 and t >= len(path) / self.FPS + (0.8 if restore else 0):
                self.stop()

    def _apply_yaw(self, who, yaw, position):
        """Turn the entity, Zippo or Tomba stand-in to game yaw `yaw`."""
        if who == 'self':
            if position is not None:
                self._place(position, yaw)
        elif who == 'tomba':
            if self.tomba is not None:
                self.tomba['yaw'] = yaw
                self._draw_tomba()
        elif who == 'zippo':
            z = getattr(self, 'zippo', None)
            viewer = self.viewer()
            if z is not None and viewer is not None:
                z['instance'].angle = yaw * 360 / 4096
                viewer.refresh_instance(z['instance'].index)

    def stop(self, keep=False):
        """End the running preview. Outside the timeline the entity and
        camera go back at once; in it they stay where the events put them."""
        self.timer.stop()
        self.track = None
        if not self.timeline and not keep:
            self.reset()

    def reset(self):
        """Restore the entity and camera to their state before the preview."""
        self.timer.stop()
        self.track = None
        if self.base is None:
            return
        viewer = self.viewer()
        (x, y, z, angle), _ = self.base
        instance = self.editor.instance
        if x is not None:
            instance.x, instance.y, instance.z = x, y, z
        if angle is not None:
            instance.angle = angle
        self.stop_entity_animation()
        self.hide_zippo()
        self._join_scenery()
        if getattr(self, 'anim_timer', None) is not None:
            self.anim_timer.stop()
        if viewer is not None:
            try:
                viewer.refresh_instance(instance.index)
            except Exception:
                pass
            # The camera is not restored. It stays where the events or the user moved it.
        self.base = None
        self.base_game = None
        self.hide_tomba()

    # --- stand-in Tomba ---

    def show_tomba(self, position, yaw, result, lift=0.0):
        """Tomba, textured, at `position` (game axes) facing `yaw`, playing
        `result` (event_preview.tomba_frames) and looping where it loops.
        He is a temporary instance of the level scene - the area's own
        Tomba model (IDX trail resource 0) - removed again by reset()."""
        viewer = self.viewer()
        scene = getattr(viewer, 'scene', None)
        if not self._shown() or position is None or not result or not hasattr(scene, 'build'):
            return False
        self._save_base()
        same = self.tomba is not None and self.tomba['result'] is result
        tick = self.tomba['tick'] if same else 0
        if self.tomba is None:
            label = _tr('Tomba (event simulation)')
            self.tomba = dict(instance=add_stand_in(scene, result, self.editor.instance, label))
            rebuild_geometry(viewer)
        elif self.tomba['result'] is not result and self.tomba['result']['by_bone'] != result['by_bone']:
            # Another head or hands: different geometry.
            self.tomba['instance'].sources = tuple((TOMBA_MODEL, g) for g in result['by_bone'])
            rebuild_geometry(viewer)
        self.tomba.update(position=position, yaw=yaw, result=result, tick=tick, lift=lift)
        self._draw_tomba()
        if len(result['frames']) > 1:
            self.tomba_timer.start()
        else:
            self.tomba_timer.stop()
        return True

    def hide_tomba(self):
        self.tomba_timer.stop()
        if self.tomba is None:
            return
        tomba = self.tomba['instance']
        self.tomba = None
        viewer = self.viewer()
        scene = getattr(viewer, 'scene', None)
        if scene is not None and tomba in scene.instances:
            scene.instances.remove(tomba)
            rebuild_geometry(viewer)

    def _draw_tomba(self):
        from game.events.event_preview import tomba_pieces

        t = self.tomba
        t['instance'].assembly.pieces_now = tomba_pieces(
            t['result'], t['tick'], t['position'], t['yaw'], t['lift']
        )
        viewer = self.viewer()
        if hasattr(viewer, 'refresh_moving'):
            viewer.refresh_moving([t['instance'].index])
        else:
            viewer.refresh_instance(t['instance'].index)

    def _tomba_tick(self):
        t = self.tomba
        if t is None:
            self.tomba_timer.stop()
            return
        frames = len(t['result']['frames'])
        loop = t['result']['loop']
        if t['tick'] + 1 < frames:
            t['tick'] += 1
        elif loop is not None:
            t['tick'] = loop
        else:
            self.tomba_timer.stop()
            return
        self._draw_tomba()
