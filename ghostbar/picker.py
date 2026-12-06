# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Sean Duffy

"""Searchable country/city picker window.

GNOME's top-bar menus can't open a submenu inside a submenu, so city-level
choices live here instead of in the tray menu.
"""

from __future__ import annotations

from gi.repository import Gdk, Gtk, Pango

from .store import Location, flag

# TreeStore columns
COL_STAR, COL_NAME, COL_LOAD, COL_CODE, COL_CITY, COL_COUNTRY, COL_SORT = range(7)


class LocationPicker(Gtk.Window):
    def __init__(self, app) -> None:
        super().__init__(title="Choose a location — ghostbar")
        self.app = app
        self.set_default_size(440, 600)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.set_icon_from_file(str(app.icon_path("connected")))
        self.connect("delete-event", lambda *_: self.hide() or True)
        self.connect("key-press-event", self._on_key)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_border_width(10)
        self.add(box)

        self.search = Gtk.SearchEntry(placeholder_text="Search country or city…")
        self.search.connect("search-changed", self._on_search)
        self.search.connect("activate", self._on_search_activate)
        box.pack_start(self.search, False, False, 0)

        self.store = Gtk.TreeStore(str, str, str, str, str, str, int)
        self.filter = self.store.filter_new()
        self.filter.set_visible_func(self._visible)
        self.sorted = Gtk.TreeModelSort(model=self.filter)

        self.view = Gtk.TreeView(model=self.sorted)
        self.view.set_headers_visible(True)
        self.view.set_activate_on_single_click(False)
        self.view.connect("row-activated", self._on_row_activated)
        self.view.connect("button-press-event", self._on_button_press)
        self.view.get_selection().connect("changed", self._on_selection)

        star = Gtk.CellRendererText(xalign=0.5)
        self.star_col = Gtk.TreeViewColumn("★", star, text=COL_STAR)
        self.star_col.set_min_width(32)
        self.view.append_column(self.star_col)

        name = Gtk.CellRendererText(ellipsize=Pango.EllipsizeMode.END)
        col = Gtk.TreeViewColumn("Location", name, text=COL_NAME)
        col.set_expand(True)
        col.set_sort_column_id(COL_NAME)
        self.view.append_column(col)
        # Keep the expand arrow next to the name, away from the ★ column.
        self.view.set_expander_column(col)

        load = Gtk.CellRendererText(xalign=1.0)
        col = Gtk.TreeViewColumn("Load", load, text=COL_LOAD)
        col.set_sort_column_id(COL_SORT)
        self.view.append_column(col)

        self.sorted.set_sort_column_id(COL_NAME, Gtk.SortType.ASCENDING)

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_shadow_type(Gtk.ShadowType.IN)
        scroll.add(self.view)
        box.pack_start(scroll, True, True, 0)

        hint = Gtk.Label(xalign=0)
        hint.set_markup("<small>Double-click a country to connect to its least-busy city, "
                        "or expand it (▸) to pick a city. Click ☆ to favorite.</small>")
        hint.get_style_context().add_class("dim-label")
        hint.set_line_wrap(True)
        box.pack_start(hint, False, False, 0)

        buttons = Gtk.Box(spacing=8)
        self.fav_btn = Gtk.Button(label="☆ Favorite")
        self.fav_btn.connect("clicked", lambda *_: self._toggle_selected_favorite())
        self.connect_btn = Gtk.Button(label="Connect")
        self.connect_btn.get_style_context().add_class("suggested-action")
        self.connect_btn.connect("clicked", lambda *_: self._connect_selected())
        buttons.pack_start(self.fav_btn, False, False, 0)
        buttons.pack_end(self.connect_btn, False, False, 0)
        box.pack_start(buttons, False, False, 0)

        self.reload()
        self._on_selection()

    # -------------------------------------------------------------- data --

    def reload(self) -> None:
        """Rebuild the tree from the app's server list, keeping expansion."""
        expanded = set()
        self.view.map_expanded_rows(
            lambda v, path, _: expanded.add(self.sorted[path][COL_CODE]), None)
        stype = self.app.state.server_type
        self.store.clear()
        for c in self.app.countries:
            code, name = c["code"], c["name"]
            cities = self.app.cities.get(code) or []
            loads = [x["load"] for x in cities if x["load"] is not None]
            best = min(loads) if loads else None
            country_loc = Location(code, name, None, stype)
            label = f"{flag(code)}  {name}"
            if len(cities) == 1:
                label += f" · {cities[0]['name']}"
                load_text = f"{best}%" if best is not None else ""
            else:
                load_text = f"best {best}%" if best is not None else ""
            parent = self.store.append(None, [
                self._star(country_loc), label, load_text,
                code, "", name, best if best is not None else 999])
            if len(cities) < 2:
                continue  # nothing to expand; the country row is the city
            for city in cities:
                loc = Location(code, name, city["name"], stype)
                self.store.append(parent, [
                    self._star(loc), city["name"],
                    f"{city['load']}%" if city["load"] is not None else "",
                    code, city["name"], name,
                    city["load"] if city["load"] is not None else 999])
        if self.search.get_text():
            self.view.expand_all()
        else:
            for path_code in expanded:
                self._expand_code(path_code)
        loading = " (loading…)" if self.app.servers_loading else ""
        kind = "P2P " if stype == "torrent" else ""
        self.set_title(f"Choose a {kind}location — ghostbar{loading}")

    def _expand_code(self, code: str) -> None:
        it = self.sorted.get_iter_first()
        while it:
            if self.sorted[it][COL_CODE] == code:
                self.view.expand_row(self.sorted.get_path(it), False)
                return
            it = self.sorted.iter_next(it)

    def _star(self, loc: Location) -> str:
        return "★" if self.app.state.is_favorite(loc) else "☆"

    def _location_for(self, model, it) -> Location:
        row = model[it]
        return Location(row[COL_CODE], row[COL_COUNTRY], row[COL_CITY] or None,
                        self.app.state.server_type)

    def _selected(self):
        model, it = self.view.get_selection().get_selected()
        return (model, it) if it else (None, None)

    # --------------------------------------------------------- filtering --

    def _visible(self, model, it, _data) -> bool:
        q = self.search.get_text().strip().lower()
        if not q:
            return True
        row = model[it]
        if q in row[COL_NAME].lower() or q == row[COL_CODE].lower():
            return True
        parent = model.iter_parent(it)
        if parent is not None:
            # a city: show it if its country matches
            prow = model[parent]
            return q in prow[COL_NAME].lower() or q == prow[COL_CODE].lower()
        # a country: show it if any of its cities match
        child = model.iter_children(it)
        while child:
            if q in model[child][COL_NAME].lower():
                return True
            child = model.iter_next(child)
        return False

    def _on_search(self, *_):
        self.filter.refilter()
        if self.search.get_text():
            self.view.expand_all()
        else:
            self.view.collapse_all()
        first = self.sorted.get_iter_first()
        if first:
            self.view.get_selection().select_iter(first)

    def _on_search_activate(self, *_):
        self._connect_selected()

    # ----------------------------------------------------------- actions --

    def _on_selection(self, *_):
        model, it = self._selected()
        ok = it is not None
        self.connect_btn.set_sensitive(ok)
        self.fav_btn.set_sensitive(ok)
        if ok:
            fav = self.app.state.is_favorite(self._location_for(model, it))
            self.fav_btn.set_label("★ Unfavorite" if fav else "☆ Favorite")

    def _on_row_activated(self, view, path, _col):
        self._connect(self._location_for(self.sorted, self.sorted.get_iter(path)))

    def _on_button_press(self, view, event):
        if event.button != 1 or event.type != Gdk.EventType.BUTTON_PRESS:
            return False
        hit = view.get_path_at_pos(int(event.x), int(event.y))
        if hit and hit[1] is self.star_col and view.get_expander_column() is not self.star_col:
            loc = self._location_for(self.sorted, self.sorted.get_iter(hit[0]))
            self.app.toggle_favorite(loc)
            return True
        return False

    def _toggle_selected_favorite(self):
        model, it = self._selected()
        if it:
            self.app.toggle_favorite(self._location_for(model, it))

    def _connect_selected(self):
        model, it = self._selected()
        if it:
            self._connect(self._location_for(model, it))

    def _connect(self, loc: Location):
        self.hide()
        self.app.connect(loc)

    def refresh_stars(self) -> None:
        def update(model, path, it):
            row = model[it]
            loc = Location(row[COL_CODE], row[COL_COUNTRY], row[COL_CITY] or None,
                           self.app.state.server_type)
            row[COL_STAR] = self._star(loc)
        self.store.foreach(update)
        self._on_selection()

    def _on_key(self, _w, event):
        if event.keyval == Gdk.KEY_Escape:
            self.hide()
            return True
        return False

    def show_picker(self) -> None:
        self.search.set_text("")
        self.show_all()
        self.present()
        self.search.grab_focus()
