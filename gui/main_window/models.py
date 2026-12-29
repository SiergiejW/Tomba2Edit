"""Which model and which skeleton go with an animation or a model.

The files do not say, so it is worked out from the handlers' code, then from the approved pairings,
and last from which files are closest on the disc.
"""

from gui.i18n import tr as _tr
import re
import struct

from PyQt6.QtCore import Qt
from formats.animation import game_rest, pairings
from formats.archive.idx_parser import row_label_data
from game.simulation import handler_models
from gui.i18n import in_english


class ModelsMixin:
    """Finds the models and skeletons for a row.

    Mixed into MainWindow and uses its attributes through self.
    """

    def _approved_pairings(self):
        """The judged pairings, resolved to the bone tables they name.

        Built once - it reads every area an approval was made in, which
        needs the overlays, and they do not change while a disc is."""
        if getattr(self, "_approvals", None) is None:
            self._approvals = pairings.resolve(pairings.load(), self._skeleton_sources)
            print(f"[ANMP] approved pairings on file: {len(self._approvals)}")
        return self._approvals

    def _skeleton_types(self):
        """The disc-wide shape catalogue, built once - see game_rest.catalogue. It takes about a
        second, so it is built when the first animation is opened.
        """
        if getattr(self, "_type_names", None) is None:
            everywhere = []
            exe = getattr(self.mainexe_viewer, "exe_path", None)
            if exe:
                everywhere.append(exe)
            for area in range(48):
                path = self.overlay_for_area(area)
                if path and path not in everywhere:
                    everywhere.append(path)
            if getattr(self, "_overlay_bytes", None) is None:
                self._overlay_bytes = {}
            sources = game_rest.load_sources(exe, None, everywhere, self._overlay_bytes)
            self._type_names = game_rest.catalogue(sources)
            print(f"[ANMP] skeleton shapes on this disc: " f"{len(self._type_names)}")
        return self._type_names

    def _pending_smst_blob(self, address):
        """An SMST edit that is not on the disc yet. formats/models/smst_parser.py asks for it, so
        every view shows the edited model. It is read from pending_file_edits, so undoing the
        edit there is enough.
        """
        for info in self.pending_file_edits.values():
            if info.get("address") == address:
                return info.get("data")
        return None

    def _push_clut_choices(self, model, vram_bytes, name=None, chunk_index=None):
        """Pass the palettes used by this model to the VRAM view. VRAM does not mark its palettes,
        but every face has the address of its own. Each is listed with the texture pages that use
        it.
        """
        if not model:
            return
        pages = {}
        for page, clut, *_rest in model.get("texture_info") or ():
            pages.setdefault(clut, set()).add(page)
        choices = [
            (_tr('page {0}').format(', '.join(str(p) for p in sorted(used))), clut)
            for clut, used in sorted(pages.items())
        ]
        self.vram_viewer.set_clut_choices(choices)
        if vram_bytes is not None:
            self.vram_viewer.set_vram_bytes(vram_bytes, name or self.vram_viewer.source_name)

    def _bones_for_model(self, model, chunk_index, address=None):
        """The skeleton of this model, or None.

        Bone tables used together with this SDAT model file in the game's actor initializer have
        priority. Without one, every plausible size is tried and the best geometric fit is used.
        """
        if not model or not model.get("groups"):
            return None
        bindings = self._model_skeletons(chunk_index).get(address, ())
        if bindings:
            choices = []
            blocks = game_rest.mesh_blocks(model)
            for binding in bindings:
                if binding.limb_count > len(model["groups"]):
                    continue
                bones = [tuple(row) for row in binding.bones]
                grade = game_rest.fit(bones, model, blocks)
                choices.append(
                    (grade if grade is not None else float("inf"), binding.offset, binding.source, bones)
                )
            if choices:
                grade, offset, source, bones = min(choices)
                print(
                    f"[SMST] export skeleton: exact actor-code binding "
                    f"{source} 0x{offset:X}, fit {grade:.2f}"
                )
                return bones
        counts = list(range(min(len(model["groups"]), 32), 1, -1))
        try:
            found = game_rest.best_for(self._skeleton_sources(chunk_index), model, counts)
        except Exception as e:
            print(f"[SMST] no skeleton for export: {e}")
            return None
        if found:
            print(
                f"[SMST] export skeleton: {found[0]} 0x{found[1]:X} "
                f"at {found[3]} bones, fit {found[4]:.2f}"
            )
        return found[2] if found else None

    def _skeleton_sources(self, chunk_index):
        """Where to look for bone trees when posing an area's animation: that area's overlay, and
        MAIN.EXE for the player.

        Not the other areas' overlays. A character's skeleton is always in the overlay of the area
        it appears in, and another area's can fit better by chance. The files are cached, because
        this is asked for every animation.
        """
        if getattr(self, "_overlay_bytes", None) is None:
            self._overlay_bytes = {}
        return game_rest.load_sources(
            getattr(self.mainexe_viewer, "exe_path", None),
            self.overlay_for_area(chunk_index),
            cache=self._overlay_bytes,
        )

    @staticmethod
    def _row_subject(text):
        """A row's name without the stem and the word Model/Animation. "23-474F0 Pig Enemy ...
        Animation.ALFP" and "22-432EC Pig Enemy ... Model.SMST" give the same result, which is
        used to pair them.
        """
        body = text.rsplit(".", 1)[0]
        body = re.sub(r"^\S+\s*", "", body)
        body = re.sub(r"\b(anmiation|animations?|models?)\b\??", "", body, flags=re.I)
        return " ".join(body.lower().split())

    def _approved_models(self):
        """{animation: {model, ...}} of all approved pairs, so that a shared animation such as "NPC
        Animation", whose name matches no model, can be offered them first.
        """
        if getattr(self, "_approved_by_animation", None) is None:
            out = {}
            for animation, model in pairings.load():
                out.setdefault(animation, set()).add(model)
            self._approved_by_animation = out
        return self._approved_by_animation

    def _nearness(self, item):
        """Sort key that puts models loaded by this area first. The folder in the tree is not
        enough, because a character can be in the TRAIL. The IDX lists the areas that load a
        file, and a model from another area would have the wrong textures.
        """
        here = self._area_chunk_index(item)
        parent = item.parent()
        membership = getattr(self, "area_membership", None) or {}

        def key(row_item):
            data = row_label_data(row_item)
            address = data[2] if data else 0
            areas = membership.get(address) or ()
            return (0 if here in areas else 1, 0 if row_item.parent() is parent else 1, address)

        return key

    def _preferred_models(self, item):
        """The SMSTs to try first for the animation on `item`, best guess first: [(label, address,
        size, trusted), ...]. `trusted` marks a pair that came from the names.

        An animation has no reference to its model. Two sources are used:

            names      from the labels file, if there is one. They also find models in the
                       TRAIL, such as Tomba's
            position   a model and its animation lie next to each other, model first: the
                       Town of the Fishermen pig is SDAT id 22 and its animation 23

        Names have priority. Together the two sources gave the correct result for all 92 pairs that
        could be checked.
        """
        out = []
        seen_addresses = set()
        seen_contents = set()

        def add(row_item, trusted):
            data = row_label_data(row_item)
            if not data or data[1] != "SMST":
                return
            entry = row_item.data(Qt.ItemDataRole.UserRole) or ()
            if not entry:
                return
            size = entry[2] if isinstance(entry[0], str) else (entry[3] if len(entry) > 3 else 0)
            content = data[4]
            if not size or data[2] in seen_addresses or content in seen_contents:
                return
            # Leave out copies that the same model has in other areas.
            seen_addresses.add(data[2])
            seen_contents.add(content)
            out.append((row_item.text(), data[2], size, trusted))

        subject = self._row_subject(in_english(item.text()))
        parent = item.parent()

        # 0. Anything already judged right for this animation. A
        # judgement beats every guess below it, and one made in another
        # area still applies - see formats/animation/pairings.py on why a name
        # is what travels.
        approved = self._approved_models().get(pairings.subject(in_english(item.text())))
        if approved:
            model = self.tree_view.model()
            wanted = []
            if model is not None:
                stack = [model.invisibleRootItem()]
                while stack:
                    node = stack.pop()
                    for row in range(node.rowCount()):
                        child = node.child(row, 0)
                        stack.append(child)
                        found = row_label_data(child)
                        if (
                            found
                            and found[1] == "SMST"
                            and pairings.subject(in_english(child.text())) in approved
                        ):
                            wanted.append(child)
            for row_item in sorted(wanted, key=self._nearness(item)):
                add(row_item, True)

        # 1. The same name, in this area first and then anywhere.
        #
        # Then with words dropped from the end, one at a time: "Tomba Trolley Animation" is for the
        # plain "Tomba Model". It stops at the first name that exists.
        if subject and subject != "?":
            words = subject.split()
            models = []
            model = self.tree_view.model()
            if model is not None:
                stack = [model.invisibleRootItem()]
                while stack:
                    node = stack.pop()
                    for row in range(node.rowCount()):
                        child = node.child(row, 0)
                        stack.append(child)
                        found = row_label_data(child)
                        if found and found[1] == "SMST":
                            models.append((self._row_subject(in_english(child.text())), child))
            matched = False
            for length in range(len(words), 0, -1):
                wanted = " ".join(words[:length])
                named = [c for s, c in models if s == wanted]
                if named:
                    for row_item in sorted(named, key=self._nearness(item)):
                        add(row_item, True)
                    matched = True
                    break

            # Tomba's one TANP drives every costume archive. Keep the plain
            # model first, but expose the suits in the model chooser too.
            if subject == "tomba":
                tomba_models = [c for s, c in models if "tomba" in s.split()]
                near = self._nearness(item)
                for row_item in sorted(
                    tomba_models,
                    key=lambda c: (0 if self._row_subject(in_english(c.text())) == "tomba" else 1, near(c)),
                ):
                    add(row_item, True)

            # Then a model whose name CONTAINS the animation's: "Sea Anemone Animation" fits "Pink
            # Sea Anemone segments (mouth closed)". Shortest names first. The name must be two words
            # or a long one, because "pig" would match a dozen models.
            if not matched and (len(words) >= 2 or len(subject) >= 5):
                inside = [c for s, c in models if subject in s]
                near = self._nearness(item)
                for row_item in sorted(
                    inside, key=lambda c: (near(c)[0], len(in_english(c.text())), near(c))
                ):
                    add(row_item, True)

        # 2. The model just before it in this area, then the one just after it.
        if parent is not None:
            start = item.row()
            for step, stop in ((-1, -1), (1, parent.rowCount())):
                for row in range(start + step, stop, step):
                    sibling = parent.child(row, 0)
                    found = row_label_data(sibling)
                    if found and found[1] == "SMST":
                        add(sibling, False)
                        break
        return out

    def _animation_sources(self):
        """Use the same labels, pending edits and overlay as opening each IDX row."""

        def source(item, area):
            data = item.data(Qt.ItemDataRole.UserRole)
            return (
                self._entry_bytes(item),
                self._skeleton_sources(area),
                self.overlay_for_area(area),
                data[0],
            )

        def walk(parent):
            for row in range(parent.rowCount()):
                item = parent.child(row)
                if item.hasChildren():
                    yield from walk(item)
                elif item.text().upper().endswith(".ANMP"):
                    entry = self._entry_of(item)
                    area = self._area_chunk_index(item)
                    if entry and area is not None:
                        yield (
                            f"AREA_{area:02X} · {item.text()}",
                            entry["address"],
                            lambda item=item, area=area: source(item, area),
                        )

        yield from walk(self.tree_view.model().invisibleRootItem())

    def _smst_candidates(self, current_area=None, limit=400):
        """Every SMST on the disc, as (label, address, size), for the animation viewer's model list.
        Taken from the tree, one per distinct content, because areas have their own copies of
        shared models.
        """
        model = self.tree_view.model()
        if model is None:
            return []
        rows = []
        found = []
        seen = set()

        def walk(item):
            for row in range(item.rowCount()):
                child = item.child(row)
                if child.hasChildren():
                    walk(child)
                    continue
                data = row_label_data(child)
                if not data or data[1] != "SMST":
                    continue
                address, content = data[2], data[4]
                entry = child.data(Qt.ItemDataRole.UserRole) or ()
                size = entry[3] if len(entry) > 3 else 0
                if isinstance(entry[0], str):  # a trail row
                    size = entry[2]
                if not size:
                    continue
                rows.append(
                    (
                        0 if self._area_chunk_index(child) == current_area else 1,
                        address,
                        content,
                        child.text(),
                        size,
                    )
                )

        walk(model.invisibleRootItem())
        for _near, address, content, label, size in sorted(rows):
            if content in seen:
                continue
            seen.add(content)
            found.append((label, address, size))
        return found[:limit]

    def _model_skeletons(self, chunk_index):
        """Exact code-derived skeleton choices keyed by SMST DAT address.

        An area's actor initialization calls put the model file id and bone
        table pointer in the same instruction sequence. Unlike geometric
        fitting, this only associates combinations the game itself uses.
        """
        overlay = self.overlay_for_area(chunk_index)
        exe = getattr(self.mainexe_viewer, "exe_path", None)
        if chunk_index is None or not overlay or not exe:
            return {}
        cache = getattr(self, "_model_skeleton_cache", None)
        if cache is None:
            cache = self._model_skeleton_cache = {}
        key = (exe, overlay)
        if key not in cache:
            try:
                cache[key] = handler_models.model_skeleton_bindings(exe, overlay)
            except (OSError, ValueError, struct.error) as error:
                print(f"[ANMP] could not read code model/skeleton pairs: {error}")
                cache[key] = {}
        by_id = cache[key]
        if not by_id:
            return {}

        out = {}
        model = self.tree_view.model()
        if model is None:
            return out

        def walk(node):
            for row in range(node.rowCount()):
                child = node.child(row)
                if child.hasChildren():
                    walk(child)
                    continue
                data = row_label_data(child)
                entry = child.data(Qt.ItemDataRole.UserRole) or ()
                if (
                    not data
                    or data[1] != "SMST"
                    or self._area_chunk_index(child) != chunk_index
                    or not entry
                    or not isinstance(entry[0], int)
                ):
                    continue
                bindings = by_id.get(entry[0])
                if bindings:
                    out[data[2]] = bindings

        walk(model.invisibleRootItem())
        return out
