"""Exports of the level view: GIF pictures, sprites and glTF models."""

from PyQt6.QtWidgets import QMessageBox

from formats.blender import gltf_export
from gui.dialogs import export_dialog
from gui.i18n import tr as _tr
from gui.level.drawing.object_kinds import EXPORT_GROUPS, selection_kind
from gui.level.drawing.view_constants import UNIT_SCALE


class ViewExportMixin:
    """The exports of the LevelViewer."""

    # --- animated GIFs ----------------------------------------------------

    def _gif_tick(self, tick):
        """Every clock at game tick `tick`: palettes, UV strips and cells, and
        the sprites' and recorded effects' own."""
        from gui.widgets import view_gif

        view_gif.set_anim_tick(self, tick)
        self._sprite_tick = tick
        self._sprite_dirty = True

    def _gif_ticks(self, keep=None):
        """One loop, in ticks, of all animations in `keep` (instance indices) or in the whole view."""
        from gui.widgets import view_gif

        periods = [len(f) for f in self._flips if keep is None or f[0] in keep]
        for quad in self._sprite_quads:
            if (keep is None or quad.index in keep) and len(quad.steps) > 1:
                periods.append(sum(max(t, 1) for _p, t in quad.steps))
        if keep is None:
            periods += view_gif.animation_ticks(self)
        else:
            cluts = {r[1] for r in self.draw_ranges if r[0] in keep}
            flags = (self.model_data or {}).get("face_flags") or ()
            faces = {
                f
                for i in keep
                for f in range(
                    self.instances[i].first_face, self.instances[i].first_face + self.instances[i].face_count
                )
            }
            windowed = any(
                flags[f] & rule.flag
                for f in faces
                if f < len(flags)
                for rule in getattr(self, "window_rules", ()) or ()
            )
            periods += view_gif.animation_ticks(self, cluts, windows=windowed)
        return view_gif.lcm(periods)

    def _rip(self, index, one=False):
        """[(RGBA image, ms)] of the selected row as a sprite rip - its own
        pixels, transparent - or None when it is not a sprite: a billboard's
        steps out of the atlas, or a recorded effect's screen-facing quads
        out of VRAM (formats/sprites/sprite_rip.py)."""
        from formats.sprites import sprite_rip
        from gui.level.scene.constants import CLIP_HZ
        from formats.animation.clut_animation import TICK_HZ

        for quad in self._sprite_quads:
            if quad.index == index and quad.cards is not None:
                # Captured cards: laid out flat as the game's screen had them.
                polygons = (getattr(self.scene, "captured_billboards", {}) or {}).get(index)
                return (
                    sprite_rip.rip_polygons(polygons, getattr(self, "vram_raw_bytes", None), 1000.0 / CLIP_HZ)
                    if polygons
                    else None
                )
            if quad.index == index and quad.corners is None:
                return sprite_rip.rip_atlas(self._sprite_atlas, quad.steps, 1000.0 / TICK_HZ)
        instance = self.instances[index]
        frames = getattr(instance, "flip_frames", ()) or (index,)
        polys = getattr(self.scene, "drawn_polys", {}) or {}
        found = []
        for number in frames:
            sources = self.instances[number].sources
            found.append(polys.get(sources[0][0], ()) if sources else ())
        if not any(found):
            return None
        if one:
            found = sprite_rip.follow_one(found)
            if found is None:
                return None
        return sprite_rip.rip_polygons(
            found, getattr(self, "vram_raw_bytes", None), 1000.0 / CLIP_HZ, centred=one
        )

    def _save_rip(self, index, name):
        """Offer a sprite rip when the row is a sprite. True if that was
        chosen (and saved, or cancelled), False to record the view instead."""
        from PyQt6.QtWidgets import QFileDialog, QInputDialog
        from formats.sprites import sprite_rip

        frames = self._rip(index)
        if not frames:
            return False
        rip = _tr("Sprite rip: original pixels, transparent background")
        single = _tr("Sprite rip of one of them, centred")
        options = [rip]
        alone = self._rip(index, one=True)
        if alone:
            options.insert(0, single)
        options.append(_tr("The view: rendered in 3D, framed on the object"))
        choice, ok = QInputDialog.getItem(
            self, _tr("Save GIF"), _tr("This row is a sprite. Save it as:"), options, 0, False
        )
        if not ok:
            return True
        if choice == single:
            frames = alone
        elif choice != rip:
            return False
        label = "".join(c if c.isalnum() or c in "._-" else "_" for c in self.instances[index].label)
        path, _ = QFileDialog.getSaveFileName(
            self, _tr("Save sprite rip"), f"{name}_{index:03d}_{label}"[:80] + ".gif", "GIF image (*.gif)"
        )
        if path:
            sprite_rip.save_gif(path, frames)
            print(f"wrote {path}: {len(frames)} frame(s)")
        return True

    def save_gif(self):
        """Record one loop of the selected row alone (its effect, sprite, palettes, UVs and cells),
        or the whole view if nothing is selected.
        """
        from gui.widgets import view_gif

        name = self.export_name or "level"
        index = self.selected
        if index is not None and self._save_rip(index, name):
            return
        if index is None:
            ticks = self._gif_ticks()
            frames = view_gif.record(self, ticks, self._gif_tick) if ticks > 1 else []
            self._gif_tick(0)
            view_gif.save(self, frames, name)
            return
        instance = self.instances[index]
        keep = {index, *getattr(instance, "flip_frames", ())}
        keep |= {i.index for i in self.instances if getattr(i, "follow", None) and i.follow[0] in keep}
        ticks = self._gif_ticks(keep)
        if ticks <= 1:
            view_gif.save(self, [], name)
            return
        cc = self.camera_controls
        camera = (
            cc.camera_x,
            cc.camera_y,
            cc.camera_z,
            cc.camera_angle_h,
            cc.camera_angle_v,
            getattr(cc, "orbit_distance", None),
        )
        kept = (
            set(self.hidden_groups),
            self.show_markers,
            self.show_badges,
            self.show_background,
            self.show_collision,
        )
        try:
            self.show_markers = self.show_badges = False
            self.show_background = self.show_collision = False
            self.set_hidden_groups({i.index for i in self.instances} - keep)
            self.selected = None
            self._build_selection()
            # Framed for all frames together, because a rising bubble leaves its first frame's box.
            cc._glide = None
            self._walk_in_place = True
            self.frame_visible()
            glide = getattr(cc, "_glide", None)
            if glide:
                target = glide[1]
                cc.camera_x, cc.camera_y, cc.camera_z = target[:3]
                if len(target) == 5:
                    cc.camera_angle_h, cc.camera_angle_v = target[3:]
                cc.stop_glide()
            frames = view_gif.record(self, ticks, self._gif_tick)
        finally:
            self._walk_in_place = False
            hidden, self.show_markers, self.show_badges, self.show_background, self.show_collision = kept
            self.set_hidden_groups(hidden)
            self.selected = index
            self._build_selection()
            cc.camera_x, cc.camera_y, cc.camera_z, cc.camera_angle_h, cc.camera_angle_v, distance = camera
            if distance is not None:
                cc.orbit_distance = distance
            self._gif_tick(0)
            self.update()
        label = "".join(c if c.isalnum() or c in "._-" else "_" for c in instance.label)
        view_gif.save(self, frames, f"{name}_{index:03d}_{label}"[:80])

    def export_to_gltf(self):
        """Export the level with all objects at their positions, one object per instance: the area,
        each placed object, each character in its current pose, each chest and item, grouped as
        in the view's colours. Hidden objects are not included, so a room can be exported alone.
        """
        if not self.model_data or not self.model_data.get("vertices"):
            QMessageBox.warning(self, _tr("Nothing to export"), _tr("No level is loaded."))
            return
        path, unlit = export_dialog.ask_model_path(
            self, _tr("Save level"), self.export_name or "level", text=False
        )
        if not path:
            return
        try:
            written, groups = gltf_export.write_scene_glb(
                path,
                self.export_objects(),
                self.vram_raw_bytes,
                name=self.export_name or "level",
                unlit=unlit,
            )
        except Exception as e:
            QMessageBox.critical(self, _tr("Export failed"), _tr("Couldn't write it:\n\n{0}").format(e))
            return
        QMessageBox.information(
            self,
            _tr("Exported"),
            _tr(
                "Wrote {0} object(s) in {1} group(s), each with its own origin: models, sprites "
                "as cards, lines as edges, markers as empties."
            ).format(written, groups),
        )

    def export_objects(self):
        """Everything showing, for gltf_export.write_scene_glb: each instance
        on its own origin - split per actor and per file where its code
        built it out of several - the sprites as cards of the frame showing,
        the code-drawn lines per row, markers as empties, and the collision
        when it is on."""
        from gui.level.scene.instance import game_state
        from gui.level.scene.axes import view_point

        model = self.model_data or {}
        verts = self._positions() * UNIT_SCALE if model.get("vertices") else None
        out = []
        for instance in self.instances:
            if instance.index in self.hidden_groups:
                continue
            kind = selection_kind(instance)
            scene = getattr(instance, "scene", None)
            group = (
                _tr('Interior {0}').format(scene - 1)
                if kind == "room" and scene is not None
                else _tr(EXPORT_GROUPS.get(kind, "Objects"))
            )
            label = f"{instance.index:03d} {instance.label}"
            origin = (0.0, 0.0, 0.0) if instance.role == "room" else (instance.x, instance.y, instance.z)
            if instance.face_count and verts is not None:
                for suffix, spans, where in self._export_pieces(instance, game_state, view_point):
                    out.append(
                        {
                            "name": label + suffix,
                            "group": group,
                            "origin": where or origin,
                            "model": self._export_model(instance, verts, spans),
                        }
                    )
            elif instance.marked and not instance.drawn_as_sprite:
                out.append({"name": label, "group": _tr("Markers"), "origin": origin})
        out.extend(self._export_sprites())
        out.extend(self._export_lines())
        if self.show_collision and self.scene is not None:
            lines = self.scene.collision(
                self.view, self._room_bounds(), self.collision_options.style, self.part
            )
            for layer, points, colors in (
                ("surface", lines.surface + lines.faint, lines.surface_colors + lines.faint_colors),
                ("vertical", lines.vertical, lines.vertical_colors),
            ):
                if points:
                    out.append(
                        {
                            "name": _tr('collision {0}').format(layer),
                            "group": _tr("Collision"),
                            "origin": (0.0, 0.0, 0.0),
                            "lines": (points, colors),
                        }
                    )
        return out

    def _export_pieces(self, instance, game_state, view_point):
        """[(name suffix, [(first vertex, count)], origin or None)]: the whole instance, or one
        piece per (actor, file) if it has several, so that a creature and its ice block are
        separate.
        """
        whole = [("", [(instance.first_vertex, instance.vertex_count)], None)]
        spans, sources = instance.spans or (), instance.sources
        if not spans or len(spans) != len(sources):
            return whole
        owners = getattr(instance.assembly, "owners", None) or ()
        pieces = {}
        for number, span in enumerate(spans):
            if not span:
                continue
            owner = owners[number][0] if number < len(owners) else 0
            pieces.setdefault((owner, sources[number][0]), []).append((number, span))
        if len(pieces) < 2:
            return whole
        state = game_state(instance) if owners else None
        out = []
        for (_owner, file_id), members in pieces.items():
            number = members[0][0]
            if number < len(owners):
                suffix = f" / {owners[number][1]} id {file_id}"
                where = view_point(instance.assembly.owner_position(state, number))
            else:
                suffix, where = f" / id {file_id}", None
            out.append((suffix, [span for _n, span in members], where))
        return out

    def _export_model(self, instance, verts, spans):
        """A model dict out of the scene arrays for the vertices in `spans`."""
        model = self.model_data
        keep = [v for first, count in spans for v in range(first, first + count)]
        remap = {old: new for new, old in enumerate(keep)}
        faces, info = [], []
        for f in range(instance.first_face, instance.first_face + instance.face_count):
            face = model["faces"][f]
            if face[0] in remap:
                faces.append([remap[v] for v in face])
                info.append(model["texture_info"][f])
        return {
            "vertices": verts[keep].tolist(),
            "vertex_colors": [model["vertex_colors"][v] for v in keep],
            "texture_coords": [model["texture_coords"][v] for v in keep],
            "faces": faces,
            "texture_info": info,
        }

    def _export_sprites(self):
        """Each pickup and sprite object as a card of the frame showing now."""
        atlas = self._sprite_atlas
        if atlas is None or not self.show_sprites:
            return []
        height, width = atlas.shape[:2]
        instances, out = self.instances, []
        for quad in self._sprite_quads:
            if quad.index in self.hidden_groups or (quad.pickup and not self.show_pickups):
                continue
            placed = quad.frame_now(self._sprite_tick)
            if placed is None:
                continue
            at = instances[quad.index] if 0 <= quad.index < len(instances) else quad
            if quad.cards is not None:
                # A card each, at its own centre, sized to its corners' box.
                for n, (card, shift, offsets, _f) in enumerate(quad.cards[quad.step_now(self._sprite_tick)]):
                    x0, x1 = int(round(card.u0 * width)), int(round(card.u1 * width))
                    y0, y1 = int(round(card.v0 * height)), int(round(card.v1 * height))
                    xs, ys = [o[0] for o in offsets], [o[1] for o in offsets]
                    if x1 <= x0 or y1 <= y0:
                        continue
                    out.append(
                        {
                            "name": f"{quad.index:03d} {getattr(at, 'label', 'sprite')} {n}",
                            "group": _tr("Sprites"),
                            "origin": (at.x + shift[0], at.y + shift[1], at.z + shift[2]),
                            "sprite": (
                                atlas[y0:y1, x0:x1],
                                max(xs) - min(xs),
                                max(ys) - min(ys),
                                -min(xs),
                                max(ys),
                            ),
                        }
                    )
                continue
            x0, x1 = int(round(placed.u0 * width)), int(round(placed.u1 * width))
            y0, y1 = int(round(placed.v0 * height)), int(round(placed.v1 * height))
            if x1 <= x0 or y1 <= y0:
                continue
            units = quad.units
            out.append(
                {
                    "name": f"{quad.index:03d} {getattr(at, 'label', 'sprite')}",
                    "group": _tr("Items") if getattr(at, "pickup", None) is not None else _tr("Sprites"),
                    "origin": (at.x, at.y, at.z),
                    "sprite": (
                        atlas[y0:y1, x0:x1],
                        placed.width * units,
                        placed.height * units,
                        placed.origin_x * units,
                        placed.origin_y * units,
                    ),
                }
            )
        return out

    def _export_lines(self):
        """The code-drawn lines, one object per row that owns them."""
        owned = {}
        for line in self._visible_line_records():
            owned.setdefault(line.owner, []).append(line)
        out = []
        for owner, lines in owned.items():
            points = [p for line in lines for p in (line.a, line.b)]
            colors = [c for line in lines for c in (line.color_a, line.color_b)]
            instance = self.instances[owner] if owner is not None and owner < len(self.instances) else None
            out.append(
                {
                    "name": (
                        _tr('{0:03d} {1} lines').format(owner, instance.label)
                        if instance is not None
                        else "lines"
                    ),
                    "group": _tr("Lines"),
                    "origin": ((instance.x, instance.y, instance.z) if instance is not None else points[0]),
                    "lines": (points, colors),
                }
            )
        return out
