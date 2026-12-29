"""What the window shows, kept in the project: the tab, the level and the files picked in the trees."""


def tree_path(tree):
    """[[row, text], ...] from the top down to the picked row, None without one."""
    index = tree.currentIndex() if tree.model() is not None else None
    path = []
    while index is not None and index.isValid():
        index = index.siblingAtColumn(0)
        path.insert(0, [index.row(), index.data()])
        index = index.parent()
    return path or None


def pick(tree, path):
    """Pick the row tree_path() named, if it is still there."""
    model = tree.model()
    if model is None or not path:
        return False
    at = tree.rootIndex()
    for row, text in path:
        rows = [model.index(n, 0, at) for n in (row, *range(model.rowCount(at)))]
        at = next((i for i in rows if i.isValid() and i.data() == text), None)
        if at is None:
            return False
    tree.setCurrentIndex(at)
    tree.scrollTo(at)
    return True


class LastViewMixin:
    TABS = (
        "level_panel",
        "main_character",
        "splitter",
        "dat_panel",
        "img_browser",
        "mainexe_viewer",
        "bins_viewer",
        "voice_panel",
        "music_panel",
        "sfx_panel",
        "movie_panel",
        "translation_tab",
    )

    def _trees(self):
        return {"files": self.tree_view, "main_exe": self.mainexe_viewer.tree, "bins": self.bins_viewer.tree}

    def _window_state(self):
        shown = self.main_tabs.currentWidget()
        return {
            "tab": next((name for name in self.TABS if getattr(self, name) is shown), None),
            "level": self.level_panel.place(),
            "trees": {name: tree_path(tree) for name, tree in self._trees().items()},
        }

    def _restore_window_state(self, state):
        self._restore_trees(state.get("trees"))
        if state.get("tab") in self.TABS:
            self.main_tabs.setCurrentWidget(getattr(self, state["tab"]))

    def _restore_trees(self, paths):
        for name, tree in self._trees().items():
            try:
                pick(tree, (paths or {}).get(name))
            except (AttributeError, TypeError, ValueError):
                pass  # a project file edited by hand
