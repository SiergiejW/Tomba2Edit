"""Playing an event: where Tomba, the NPC and the camera are at each action."""

from PyQt6.QtCore import Qt

from game.events import event_script as script
from gui.i18n import tr as _tr
from gui.level.events.action_groups import ANIMATION_OPS, CAMERA_OPS, TOMBA_OPS, TOMBA_PLACE_OPS
from gui.level.events.decoders import AnimationDecode, CameraDecode, FramesDecode, TombaDecode
from gui.level.events.viewport_preview import baked_facing, yaw_toward


class PlaybackMixin:
    """The previews and the timeline of the EventEditor."""

    # --- simulation: where the events so far leave things ---

    def start_yaw(self):
        """The entity's own facing before any preview, in game units."""
        from game.simulation.actor_assembly import degrees_to_units

        saved = getattr(getattr(self, 'viewport', None), 'entity', None)
        found = baked_facing(saved['assembly'] if saved else getattr(self.instance, 'assembly', None))
        base = getattr(getattr(self, 'viewport', None), 'base', None)
        angle = base[0][3] if base is not None else getattr(self.instance, 'angle', 0)
        if found is not None:
            pose_yaw, facing = found
            return (facing + degrees_to_units(angle or 0) - pose_yaw) & 0xFFF
        return degrees_to_units(angle or 0)

    TOMBA_DISTANCE = 380  # assumed stand-off when a page gives no position: Zippo stands 190 from Tomba, so any less puts him inside the NPC

    def tomba_state(self, nodes, row, yaw_row=None):
        """(position, yaw, animation ID, how found) of Tomba after rows
        0..row: placed by the page's own commands, facing the entity, in
        the last Tomba animation the page started (else idle, 0x02)."""
        position, how = self.tomba_position(nodes, row)
        if position is None:
            return None, 0, 2, how
        animation = 2
        for c in nodes[: row + 1]:
            o = c.operands
            if c.opcode == 55 and o[1] >= 0:
                animation = o[1]
            elif c.opcode in (57, 58) and o[2] >= 0 and not (c.opcode == 58 and o[0] & 0x7FFF == 2):
                animation = o[2]
        entity = self.state_at(nodes, row)[0] or position
        yaw = yaw_toward(position, entity)
        if self.state_at(nodes, row)[0] is not None:
            yaw = self.yaws_at(nodes, row if yaw_row is None else yaw_row)[0]['tomba']
        return position, yaw, animation, how

    def tomba_result(self, animation):
        """tomba_frames for `animation`, cached; None if it cannot be posed."""
        if animation not in self._tomba_cache:
            try:
                from game.events.event_preview import tomba_frames

                self._tomba_cache[animation] = tomba_frames(self.panel.scene, animation)
            except Exception as exc:
                self._tomba_cache[animation] = None
                self._tomba_error = str(exc)
        return self._tomba_cache[animation]

    def show_tomba(self, nodes, row, yaw_row=None):
        position, yaw, animation, how = self.tomba_state(nodes, row, yaw_row)
        result = self.tomba_result(animation)
        if result is None:
            return ''
        idle = self.tomba_result(2) or result
        self.viewport.show_tomba(position, yaw, result, -idle['feet'])
        return how

    def tomba_position(self, nodes, row):
        """Where Tomba is taken to stand by row `row`: Set Tomba location
        if the page has run one, else the entity plus the page's interaction
        offset (f_UpdateScriptedInteractionApproach keeps the actor at Tomba
        minus that offset). (position, how it was found)."""
        start = self.start_position()
        if start is None:
            # Area scripts have no position, so Tomba's position on the page is used, or the first
            # point of its camera.
            for c in nodes[: row + 1]:
                o = c.operands
                if c.opcode == 54:
                    return (float(o[1]), float(o[2]), float(o[3] if c.extended else 0)), _tr(
                        'Tomba placed by Set Tomba location.'
                    )
            for c in nodes:
                o = c.operands
                if c.opcode == 22 and o[2] == 0 and c.extended:
                    return (float(o[3]), float(o[4]), float(o[5])), _tr(
                        'Tomba assumed at the camera’s focus.'
                    )
            return None, ''
        found = None
        offset = None
        for c in nodes[: row + 1]:
            o = c.operands
            if c.opcode == 54:
                found = [o[1], o[2], o[3] if c.extended else start[2]]
            elif c.opcode == 49:  # Move Tomba along X or depth
                found = list(found or self._tomba_default(start)[0])
                found[0 if o[1] == 0 else 2] = o[2]
        for c in nodes:
            o = c.operands
            if c.opcode == 16:
                offset = o[:3]
                break
            if c.opcode == 13 and o[2] & 4 and c.extended:
                offset = o[3:6]
                break
        if found:
            return self._settled(tuple(float(v) for v in found)), _tr('Tomba placed by Set Tomba location.')
        if offset:
            return self._settled(tuple(s + o for s, o in zip(start, offset))), _tr(
                "Tomba at the entity’s position plus the page’s interaction / conversation "
                "offset."
            )
        spot, grounded = self._tomba_default(start)
        return spot, (
            _tr('No Tomba position on this page: Tomba is assumed about {0} units from the entity, ').format(
                self.TOMBA_DISTANCE
            )
            + (
                _tr('standing on the nearest collision floor.')
                if grounded
                else _tr("on the side of the viewport camera (no collision floor found near it).")
            )
        )

    def _ground(self, point, reach=400, rise=320):
        """`point` (game axes) moved onto the nearest collision cell and down
        (or up) to its floor - LevelScene.pickup_position, as a dropped
        chest is - or None when no floor is within `reach` / `rise`."""
        import math
        from gui.level.scene.axes import view_point

        scene = self.panel.scene
        if not hasattr(scene, 'pickup_position'):
            return None
        try:
            view, _plane = scene.pickup_position(
                view_point(point), snap_ground=True, view=getattr(self.instance, 'scene', None)
            )
        except Exception:
            return None
        ground = (view[2], -view[1], view[0])  # view -> game axes
        if math.hypot(ground[0] - point[0], ground[2] - point[2]) > reach or abs(ground[1] - point[1]) > rise:
            return None
        return ground

    def _settled(self, point):
        """A position the page gives: kept, its height put on a floor right there."""
        # An entity can stand well above the floor (a man on a chest, 300 up): Tomba beside it is on the floor.
        ground = self._ground(point, reach=96, rise=640)
        return (point[0], ground[1], point[2]) if ground else point

    def _tomba_default(self, start):
        """No position on the page: Tomba stands TOMBA_DISTANCE from the
        entity, on the first spot round it - starting in front of it - that
        lands on a collision floor near the entity's height.
        (position, grounded). Fixed once found, so it does not jump."""
        import math

        if getattr(self, '_tomba_spot', None) is not None:
            return self._tomba_spot
        # In front of the NPC, the way it faces at rest: it was turned to whoever walked up to it. The
        # viewport camera used to decide this, so the same page faced a different way from every angle.
        side = -self.start_yaw() * 2 * math.pi / 4096  # inverse of yaw_toward
        for turn in (0, 30, -30, 60, -60, 90, -90, 120, -120, 150, -150, 180):
            a = side + math.radians(turn)
            for distance in (self.TOMBA_DISTANCE, self.TOMBA_DISTANCE * 0.6, self.TOMBA_DISTANCE * 1.4):
                ground = self._ground(
                    (start[0] + distance * math.cos(a), start[1], start[2] + distance * math.sin(a)),
                    reach=96,
                    rise=640,
                )
                if ground is not None:
                    self._tomba_spot = (ground, True)
                    return self._tomba_spot
        self._tomba_spot = (
            (
                start[0] + self.TOMBA_DISTANCE * math.cos(side),
                start[1],
                start[2] + self.TOMBA_DISTANCE * math.sin(side),
            ),
            False,
        )
        return self._tomba_spot

    def state_at(self, nodes, row):
        """(position, yaw or None) of the entity after rows 0..row."""
        from game.events.event_preview import trace

        start = self.start_position()
        if start is None or row < 0:
            return start, None
        position = start
        yaw = None
        turns = False
        steps = {}
        for s in trace(nodes, row, start):
            if s[1] in ('move', 'set'):
                steps[s[0]] = s[3]
        for n, c in enumerate(nodes[: row + 1]):
            if n in steps:
                position = tuple(float(v) for v in steps[n])
            o = c.operands
            if c.opcode in (31, 58, 59):
                turns = True
        if turns:
            tomba = self.tomba_position(nodes, row)[0]
            yaw = self._yaws(nodes, row, {'self': position, 'tomba': tomba, 'zippo': None})['self']
        return position, yaw

    def _yaws(self, nodes, row, positions):
        """Where the entity, Zippo and Tomba face after rows 0..row (game
        units): from their usual defaults, turned by the page's own turn rows."""
        entity, tomba, zippo = positions.get('self'), positions.get('tomba'), positions.get('zippo')
        yaws = {
            'self': self.start_yaw(),
            'tomba': yaw_toward(tomba, entity) if tomba and entity else 0,
            'zippo': yaw_toward(zippo, tomba) if zippo and tomba else 0,
        }
        for c in nodes[: row + 1]:
            o = c.operands
            if c.opcode in (31, 58, 59):
                for who, target, _step in script.turn_plan(c, positions):
                    yaws[who] = target
            elif c.opcode in (52, 56) and entity and tomba:
                mode = o[0] & 0xF if c.opcode == 52 else 1
                if mode == 0:
                    yaws['tomba'] = o[1] & 0xFFF
                elif mode in (1, 2):
                    yaws['tomba'] = (yaw_toward(tomba, entity) - (0x800 if mode == 2 else 0)) & 0xFFF
        return yaws

    def yaws_at(self, nodes, row):
        """(yaws, positions) of the entity, Zippo and Tomba after rows 0..row."""
        position = self.state_at(nodes, row)[0]
        tomba = self.tomba_position(nodes, row)[0]
        positions = {'self': position, 'tomba': tomba, 'zippo': None}
        if position is not None and tomba is not None:
            first = self._yaws(nodes, row, positions)
            flags = 0
            offset = None
            for c in nodes[: row + 1]:
                if c.opcode == 13:
                    flags = c.operands[2]
                    if flags & 4 and c.extended:
                        offset = tuple(c.operands[3:6])
            from game.events.event_preview import zippo_position

            positions['zippo'] = zippo_position(tomba, first['tomba'], flags, offset)
        return self._yaws(nodes, row, positions), positions

    def turn_entries(self, nodes, row):
        """[(who, yaw before, yaw after, step, position)] for a turn row."""
        c = nodes[row]
        if c.opcode not in (31, 58, 59):
            return []
        after, positions = self.yaws_at(nodes, row)
        before, _ = self.yaws_at(nodes, row - 1)
        return [
            (who, before[who], after[who], step, positions.get(who))
            for who, _target, step in script.turn_plan(c, positions)
            if positions.get(who) is not None
        ]

    def timeline_toggled(self, on):
        self.viewport.set_timeline(on)
        if on and self.selected is not None:
            self.apply_timeline(self.selected)
        elif not on:
            self.status.setText(
                _tr("Simulation preview off. The entity and camera are at their original "
                    "positions.")
            )

    def apply_timeline(self, row):
        """Stand everything as of the row before, then play this row."""
        nodes = self.drafts.get(self.active, ())
        if not 0 <= row < len(nodes):
            return
        self.block_player.stop()
        self.store_operands()
        position, yaw = self.state_at(nodes, row - 1)
        self.viewport.show_state(position, self.start_yaw() if yaw is None else yaw)
        tomba, _ = self.tomba_position(nodes, row)
        if not self.viewport.play(nodes, row, tomba):
            position, yaw = self.state_at(nodes, row)
            self.viewport.show_state(position, self.start_yaw() if yaw is None else yaw)
        turning = nodes[row].opcode in (31, 58, 59)  # these animate from where the row before left them
        how = self.show_tomba(nodes, row, row - 1 if turning else None)
        key = tuple(x.raw for x in nodes[: row + 1] if x.opcode in CAMERA_OPS or x.opcode == 54)
        if nodes[row].opcode in CAMERA_OPS or (key and key != self._camera_key):
            self._camera_key = key
            self.run_camera(row)
        self.simulate_actors(nodes, row, row - 1 if turning else None)
        c = nodes[row]
        if c.opcode == 62:
            self.run_block(row)
            return
        if self.autoplay.isChecked():
            if c.opcode in TOMBA_OPS and c.opcode != 57 and c.opcode != 58:
                self.preview_tomba_animation()
            elif c.opcode in ANIMATION_OPS:
                self.preview_model_action()
        previews = (
            _tr('Previewing: '),
            _tr('Previewing: setting up the area to run this block…'),
            _tr('Previewing in the viewport: {0} over {1:.2f} s'),
            _tr('Previewing {0:.1f} s of this block: {1}.'),
            _tr('Previewing the camera: '),
        )
        if not self.status.text().startswith(tuple(p.split('{')[0] or p for p in previews)):
            self.status.setText(
                _tr(
                    "Simulation: state of the page after row {0:02d}. {1} Closing the editor "
                    "restores everything."
                ).format(row + 1, how)
            )

    # --- who animates what at this point of the page ---

    def is_conversation(self):
        b = self.bindings[self.active] if self.active is not None else None
        return bool(b is not None and b.table)

    def animations_at(self, nodes, row):
        """(entity animation or None for its rest pose, Zippo animation or
        None, Zippo shown?) after rows 0..row. Bit 0x8000 / bit 1 commands
        animate Zippo (src_CurrentScriptActor); on a conversation page the
        script runs on Zippo, so every animation is his."""
        entity = None
        zippo = None
        talking = self.is_conversation()
        self._blend = {'zippo': 4, 'self': 4}
        for n, c in enumerate(nodes[: row + 1]):
            o = c.operands
            op = c.opcode
            if op in (9, 13):
                talking = True  # a conversation is under way
            if op in (31, 59) and o[0] & 0x8000:
                talking = True
            target = None
            anim = None
            if op == 30:
                target, anim = ('zippo' if o[0] & 1 else 'self'), o[1]
            elif op == 1:
                target = 'zippo' if o[0] & 0x8000 else 'self'
                # The gesture shows while its line is up, then rest (unless 0x4000).
                anim = o[2] if n == row or o[0] & 0x4000 else -1
            elif op in (57, 58) and not (op == 58 and o[0] & 0x7FFF == 2):
                target, anim = ('zippo' if o[0] & 0x8000 else 'self'), o[1]
            if target is None:
                continue
            if self.is_conversation():
                target = 'zippo'
            if target == 'zippo':
                talking = True  # a row that moves Zippo or shows his text makes him appear
            value = None if anim is None or anim < 0 else anim
            self._blend[target] = o[2] if op == 30 else 4  # ticks it eases in (op 30 gives them)
            if target == 'zippo':
                zippo = value
            else:
                entity = value
        return entity, zippo, talking

    def simulate_actors(self, nodes, row, yaw_row=None):
        """Loop the entity's animation of the moment in the viewport, and
        stand Zippo by Tomba while a conversation runs."""
        before = self.animations_at(nodes, row - 1) if row > 0 else (None, None, False)
        entity, zippo, talking = self.animations_at(nodes, row)
        blend = dict(self._blend)
        # Ease out of the animation on screen - whichever way the timeline was stepped.
        shown = getattr(self, '_on_screen', None) or {}
        came_from = {'self': shown.get('self', before[0]), 'zippo': shown.get('zippo', before[1])}
        if self.is_conversation():
            entity = None
        self._on_screen = {'self': entity, 'zippo': zippo}
        # Same animation as the row before: let it keep playing, not restart.
        playing = lambda who: 'frames' in (getattr(self.viewport, who, None) or {})
        if entity is None:
            self.viewport.stop_entity_animation()
        elif entity == shown.get('self') and playing('entity'):
            pass
        else:
            self._with_frames(
                'self',
                entity,
                lambda r: self.viewport.show_entity_animation(r[0], r[1]),
                previous=came_from['self'],
                blend=blend['self'],
            )
        if not talking:
            self.viewport.hide_zippo()
            return
        tomba, tomba_yaw, _anim, _how = self.tomba_state(nodes, row)
        if tomba is None:
            self.viewport.hide_zippo()
            return
        flags = 0
        offset = None
        for c in nodes[: row + 1]:
            if c.opcode == 13:
                flags = c.operands[2]
                if flags & 4 and c.extended:
                    offset = tuple(c.operands[3:6])
        from game.events.event_preview import zippo_position

        place = zippo_position(tomba, tomba_yaw, flags, offset)
        facing = yaw_toward(place, tomba)
        if self.state_at(nodes, row)[0] is not None:
            # The same Zippo position the turns were worked out against, so "face each other" lines up.
            yaws, positions = self.yaws_at(nodes, row if yaw_row is None else yaw_row)
            facing = yaws['zippo']
            if positions.get('zippo') is not None:
                place = positions['zippo']
        spot = (tuple(place), facing)
        kept = getattr(self, '_zippo_at', None) == spot and zippo == shown.get('zippo')
        self._zippo_at = spot
        if kept and playing('zippo'):
            return
        self._with_frames(
            'zippo',
            zippo or 0,
            lambda r: self.viewport.show_zippo(place, facing, r[0], r[1], r[2], r[3]),
            previous=came_from['zippo'],
            blend=blend['zippo'],
        )

    def zippo_animation_of(self, c):
        """The animation a command plays on Zippo, or None if it plays on
        the entity (or none). Conversation pages run on Zippo."""
        o = c.operands
        talking = self.is_conversation()
        if c.opcode == 30 and (o[0] & 1 or talking):
            return o[1] if o[1] >= 0 else None
        if c.opcode == 1 and (o[0] & 0x8000 or talking):
            return o[2] if o[2] >= 0 else None
        if (
            c.opcode in (57, 58)
            and (o[0] & 0x8000 or talking)
            and not (c.opcode == 58 and o[0] & 0x7FFF == 2)
        ):
            return o[1] if o[1] >= 0 else None
        return None

    def _with_frames(self, who, animation, show, viewport=True, previous=None, blend=4):
        """Run `show((frames, loop))` with the frames, decoding them first in the background, once
        per animation and previous animation.
        """
        cache = self._zippo_frames if who == 'zippo' else self._entity_frames
        key = (animation, previous if previous != animation else None, blend)
        if key[1] is None:
            key = (animation, None, 0)
        if key in cache:
            if cache[key][0]:
                show(cache[key])
            return
        animations = self.bindings[self.active].animations if self.active is not None else None
        job = FramesDecode(
            self.panel.scene, self.instance, animation, who, animations, self, previous=key[1], blend=key[2]
        )
        job.who, job.animation, job.key, job.show, job.row = (
            who,
            animation,
            key,
            show,
            (self.active, self.selected),
        )
        job.viewport = viewport
        self.frames_jobs.append(job)
        job.decoded.connect(self._frames_decoded)
        job.start()

    def _frames_decoded(self, result):
        job = self.sender()
        if job in self.frames_jobs:
            self.frames_jobs.remove(job)
        if job is None:
            return
        frames, loop, error, origin, yaw = result
        entry = (frames, loop, origin if origin is not None else (0.0, 0.0, 0.0), yaw or 0)
        (self._zippo_frames if job.who == 'zippo' else self._entity_frames)[job.key] = entry
        if error:
            self.status.setText(
                _tr('{0} not simulated: {1}').format(
                    _tr("Zippo") if job.who == "zippo" else _tr("Animation"), error
                )
            )
        if (
            frames
            and job.row == (self.active, self.selected)
            and (self.timeline_box.isChecked() or not job.viewport)
        ):
            job.show(entry)

    def run_camera(self, row):
        """The game's own camera code over rows 0..row (background)."""
        nodes = self.drafts.get(self.active, ())
        tomba, _ = self.tomba_position(nodes, row)
        if tomba is None or getattr(self.viewport.viewer(), 'camera_controls', None) is None:
            return
        scene = self.panel.scene
        if not hasattr(scene, 'chunk_index'):
            return
        job = CameraDecode(scene, nodes, row, tomba, self)
        job.key = (self.active, row, tuple(c.raw for c in nodes[: row + 1]))
        job.animate = nodes[row].opcode in CAMERA_OPS
        self.camera_job = job
        job.decoded.connect(self._camera_decoded)
        job.start()

    def _camera_decoded(self, result):
        job = self.camera_job
        if job is None or not self.isVisible():
            return
        nodes = self.drafts.get(self.active, ())
        if job.key != (self.active, self.selected, tuple(c.raw for c in nodes[: (self.selected or 0) + 1])):
            return
        path, note = result
        if not path:
            self.status.setText(_tr('Camera simulation failed: {0}').format(note))
            return
        self.viewport.show_camera(path, job.animate)
        if job.animate:
            self.status.setText(
                _tr('Previewing the camera: ') + note + ' ' + self.tomba_position(nodes, self.selected)[1]
            )

    def play_selected(self, manual=False):
        """Preview the selected action - once."""
        if self.selected is None:
            return
        self.store_operands()
        nodes = self.drafts[self.active]
        c = nodes[self.selected]
        if self.timeline_box.isChecked():
            self.apply_timeline(self.selected)
            return
        if c.opcode == 62:
            self.viewport.reset()
            self.run_block(self.selected)
            if manual and self._code_calls:
                self.play_call(self._code_calls[0])
            return
        self.block_player.stop()
        tomba, _ = self.tomba_position(nodes, self.selected)
        if c.opcode in CAMERA_OPS:
            self.run_camera(self.selected)
            return
        if self.viewport.play(nodes, self.selected, tomba):
            if c.opcode == 58:
                self.show_tomba(nodes, self.selected)
                self.preview_model_action()
            return
        if c.opcode in TOMBA_OPS | TOMBA_PLACE_OPS:
            how = self.show_tomba(nodes, self.selected)
            if how:
                self.status.setText(_tr('Tomba in the viewport (pink): ') + how)
        if c.opcode == 55:
            self.preview_tomba_animation()
            return
        if c.opcode == 11:
            if c.operands[0]:
                self.play_music()
            else:
                self.player.stop()
                self.status.setText(_tr('Conversation music ends here; the area track resumes.'))
        elif c.opcode in ANIMATION_OPS:
            self.preview_model_action()
        elif c.opcode == 46:
            self.play_sound()
        elif c.opcode == 47 or (c.opcode in (0, 1) and self.play_voice.isEnabled()):
            if getattr(self.panel.window(), 'current_iso_path', None) or manual:
                self.decode_voice()

    def _animation_key_of(self, command):
        return (command.opcode, tuple(command.operands), self.bindings[self.active].animations)

    def preview_model_action(self):
        if self.selected is None:
            self.preview_tabs.setCurrentWidget(self.both_tab)
            self.show_model_parts(None)
            return
        self.store_operands()
        command = self.drafts[self.active][self.selected]
        self.preview_tabs.setCurrentWidget(self.both_tab)
        if command.opcode not in ANIMATION_OPS:
            self.show_model_parts(None)
            return
        zippo = self.zippo_animation_of(command)
        if zippo is not None:
            # Zippo's animation, on Zippo's own model (area file 16).
            self.model_note.setText(_tr('Initialising Zippo’s animation {0}…').format(zippo))
            note = _tr('Zippo animation {0} (area file 16, conversation table 0x8001B860)').format(zippo)
            self._with_frames(
                'zippo',
                zippo,
                lambda r: self.animation_ready(
                    (r[0], _tr('{0}: {1} ticks at 30 Hz').format(note, len(r[0])), r[1])
                ),
                viewport=False,
            )
            return
        key = self._animation_key_of(command)
        cached = getattr(self, '_animation_cache', {}).get(key)
        if cached is not None:
            self.animation_ready(cached)
            return
        if self.animation_job and self.animation_job.isRunning():
            # Starts when it is ready, if this action is still selected.
            self.model_note.setText(
                _tr("Still loading the entity’s native animation. It will play when it is ready.")
            )
            return
        self.preview_model_button.setEnabled(False)
        self.model_note.setText(_tr('Initialising the selected entity’s native animation…'))
        job = AnimationDecode(
            self.panel.scene, self.instance, command, self.panel, self.bindings[self.active].animations
        )
        job.key = key
        self.animation_job = job
        job.decoded.connect(self._animation_decoded)
        job.start()

    def _animation_decoded(self, result):
        """Cache every result; play it if its action is (still) selected."""
        job = self.animation_job
        key = getattr(job, 'key', None)
        self.preview_model_button.setEnabled(True)
        frames, note = result[:2]
        if frames and key is not None:
            self._animation_cache = getattr(self, '_animation_cache', {})
            self._animation_cache[key] = result
        nodes = self.drafts.get(self.active, ())
        current = nodes[self.selected] if self.selected is not None and self.selected < len(nodes) else None
        if current is not None and current.opcode in ANIMATION_OPS and self._animation_key_of(current) == key:
            self.animation_ready(result)

    def animation_ready(self, result, generation=None):
        self.preview_model_button.setEnabled(True)
        if not self.isVisible():
            return
        frames, note, loop = (tuple(result) + (None,))[:3]
        self.model_note.setText(note)
        if not frames:
            return
        self.animation_frames = frames
        self.animation_tick = 0
        self.animation_loop = loop
        self.animation_kind = 'actor'
        self.show_model_parts(frames[0], frame=True)
        self.animation_timer.start()

    def preview_tomba_animation(self):
        """The command's Tomba animation, on Tomba's model."""
        if self.selected is None:
            return
        self.store_operands()
        c = self.drafts[self.active][self.selected]
        if c.opcode not in TOMBA_OPS:
            return
        self.preview_tabs.setCurrentWidget(self.both_tab)
        animation = c.operands[1] if c.opcode == 55 else c.operands[2]
        if animation < 0:
            self.model_note.setText(_tr('Tomba animation is chosen at runtime.'))
            return
        cached = self._tomba_cache.get(animation)
        if cached is not None:
            self.tomba_ready(cached)
            return
        if self.tomba_job and self.tomba_job.isRunning():
            return
        self.tomba_button.setEnabled(False)
        self.model_note.setText(_tr('Posing Tomba…'))
        job = TombaDecode(self.panel.scene, animation, self)
        job.animation = animation
        self.tomba_job = job
        job.decoded.connect(self._tomba_decoded)
        job.start()

    def _tomba_decoded(self, result):
        job = self.tomba_job
        self.tomba_button.setEnabled(True)
        if not self.isVisible():
            return
        if isinstance(result, str):
            self.model_note.setText(result)
            return
        self._tomba_cache[job.animation] = result
        c = self.drafts[self.active][self.selected] if self.selected is not None else None
        if (
            c is not None
            and c.opcode in TOMBA_OPS
            and job.animation == (c.operands[1] if c.opcode == 55 else c.operands[2])
        ):
            self.tomba_ready(result)

    def tomba_ready(self, result):
        self.animation_timer.stop()
        viewer = self._model_view()
        viewer.model_data = result['model']
        viewer.hidden_groups = set(result['hidden'])
        viewer.pose_first_group = 0
        viewer.pose_spares = dict(result['spares'])
        viewer.pose = None
        viewer.prepare_buffers()
        viewer.set_pose(result['frames'][0], result['pivots'])
        viewer.frame_model()
        self.sprite_preview.clear()
        self.model_note.setText(result['note'])
        self.animation_frames = result['frames']
        self.animation_tick = 0
        self.animation_loop = result['loop']
        self.animation_kind = 'tomba'
        self._tomba_pivots = result['pivots']
        self.animation_timer.start()

    def _model_view(self):
        if not self._vram_set:
            self.model_viewer.set_vram(self.panel.viewer.vram_raw_bytes, self.panel.viewer.vram_qimage)
            self._vram_set = True
        return self.model_viewer

    def advance_animation(self):
        if not self.animation_frames:
            return
        # Once, like every other preview - unless Autoplay is on and the
        # clip loops, when it plays on from its loop point as in game.
        if self.animation_tick + 1 >= len(self.animation_frames):
            if self.autoplay.isChecked() and self.animation_loop is not None:
                self.animation_tick = self.animation_loop
            else:
                self.animation_timer.stop()
                return
        else:
            self.animation_tick += 1
        frame = self.animation_frames[self.animation_tick]
        if self.animation_kind == 'tomba':
            self.model_viewer.set_pose(frame, self._tomba_pivots)
        else:
            self.show_model_parts(frame, frame=False)

    def _entity_model(self, parts, face_front=False, origin=None, yaw=None, angle=None):
        """The entity alone as a model (posed by `parts` if given), or None.
        `face_front` turns it to game yaw 0 whatever way it was facing.
        `origin` / `yaw` pose it about another actor's spot (Zippo's), `angle`
        turns the instance by a fixed number of degrees."""
        from gui.level.level_scene import LevelScene
        from game.simulation.actor_sim import Posed
        from copy import copy
        import numpy as np

        selected = copy(self.instance)
        selected.follow = None
        selected.flip = None
        selected.flip_frames = ()
        if parts is not None:
            from game.simulation.actor_assembly import degrees_to_units

            posed = Posed(
                self.instance.label,
                _tr('Native animation preview'),
                parts,
                [],
                np.array(self.instance.game_position if origin is None else origin, dtype=float),
                degrees_to_units(self.instance.angle) if yaw is None else yaw,
            )
            selected.assembly = posed
            selected.sources = posed.sources
        if face_front:
            found = baked_facing(getattr(selected, 'assembly', None))
            if found is not None:
                selected.angle = ((found[0] - found[1]) & 0xFFF) * 360 / 4096
        if angle is not None:
            selected.angle = angle
        selected.index = 0
        try:
            scene = LevelScene()
            scene.__dict__.update(self.panel.scene.__dict__)
            scene.instances = [selected]
            scene.__dict__.pop('_built_model', None)
            model = scene.build()
            model['vertices'] = scene.positions(model).tolist()
        except Exception:
            return None
        return model if len(model['vertices']) else None

    def show_model_parts(self, parts, frame=True):
        from gui.level.level_scene import LevelScene
        from game.simulation.actor_sim import Posed
        from copy import copy
        import numpy as np

        selected = copy(self.instance)
        selected.follow = None
        selected.flip = None
        selected.flip_frames = ()
        if parts is not None:
            from game.simulation.actor_assembly import degrees_to_units

            posed = Posed(
                self.instance.label,
                _tr('Native animation preview'),
                parts,
                [],
                np.array(self.instance.game_position),
                degrees_to_units(self.instance.angle),
            )
            selected.assembly = posed
            selected.sources = posed.sources
        # Seen from the front: the facing the game baked in is undone, once
        # per clip (from its first frame) so a turning root does not jitter.
        found = baked_facing(getattr(selected, 'assembly', None))
        if frame or getattr(self, '_model_face', None) is None:
            self._model_face = None if found is None else (found[0] - found[1]) & 0xFFF
        if self._model_face is not None and found is not None:
            selected.angle = self._model_face * 360 / 4096
        selected.index = 0
        scene = LevelScene()
        scene.__dict__.update(self.panel.scene.__dict__)
        scene.instances = [selected]
        scene.__dict__.pop('_built_model', None)
        model = scene.build()
        model['vertices'] = scene.positions(model).tolist()
        if not len(model['vertices']):
            art = getattr(self.instance, 'art', None)
            if art is not None and art.frames:
                from gui.level.drawing.pickup_sprites import SpriteBank, RESIDENT_SPRT_ID, AREA_SPRT_ID
                from PyQt6.QtGui import QImage, QPixmap

                owner = self.panel.scene
                where = (
                    owner.resident.get(RESIDENT_SPRT_ID)
                    if art.resident
                    else (owner.dat_start, owner.by_id.get(AREA_SPRT_ID))
                )
                if where and where[1]:
                    start, (offset, size) = where
                    bank = SpriteBank(owner.dat_path, start, offset, size, self.panel.viewer.vram_raw_bytes)
                    made = bank.image(art.frames[0].frame, art.clut if art.recolored else None)
                    if made:
                        image = made[0].convert('RGBA')
                        raw = image.tobytes()
                        qt = QImage(raw, image.width, image.height, QImage.Format.Format_RGBA8888).copy()
                        self.sprite_preview.setPixmap(
                            QPixmap.fromImage(qt).scaled(
                                256,
                                256,
                                Qt.AspectRatioMode.KeepAspectRatio,
                                Qt.TransformationMode.FastTransformation,
                            )
                        )
                        self.model_note.setText(
                            _tr('This entity uses native sprite artwork. The first authored frame is shown.')
                        )
                        return
            self.model_note.setText(
                _tr('This entity has no resolved model geometry. Its native code remains available.')
            )
            return
        self.sprite_preview.clear()
        self._model_view()
        if frame:
            self.animation_kind = 'actor'
        self.model_viewer.pose = None
        self.model_viewer.pose_spares = {}
        self.model_viewer.model_data = model
        self.model_viewer.hidden_groups = set()
        self.model_viewer.prepare_buffers()
        if frame:
            self.model_viewer.frame_model(heading=self.AVATAR_HEADING)
        self.model_viewer.update()
