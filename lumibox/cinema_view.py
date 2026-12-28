"""GTK poster shelf and its TV-remote navigation."""
from gi.repository import Gtk, GdkPixbuf, GLib, Pango

from cinema import poster_file

PAGE = 6


class Shelf(Gtk.Box):
    def __init__(self, choose, settings, display_height, low_power):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=7)
        self.choose = choose
        self.display_height = display_height
        self.low_power = low_power
        self.kind = "cinema"
        self.catalog = {}
        self.page = 0
        self.cards = []
        top = Gtk.Box(spacing=8)
        title = Gtk.Label(label="Киноновинки", xalign=0)
        title.get_style_context().add_class("tile-title")
        top.pack_start(title, True, True, 0)
        self.tabs = []
        for kind, text in (("cinema", "В кино"), ("digital", "Вышли в цифре")):
            button = Gtk.Button(label=text)
            button.get_style_context().add_class("cinema-tab")
            button.connect("clicked", lambda _, value=kind: self.show_kind(value))
            top.pack_start(button, False, False, 0)
            self.tabs.append(button)
        self.pack_start(top, False, False, 0)
        self.posters = Gtk.Box(homogeneous=True, spacing=7)
        self.pack_start(self.posters, True, True, 0)
        bottom = Gtk.Box(spacing=8)
        self.notice = Gtk.Label(xalign=0)
        self.notice.get_style_context().add_class("sub")
        self.notice.set_ellipsize(Pango.EllipsizeMode.END)
        bottom.pack_start(self.notice, True, True, 0)
        self.configure = Gtk.Button(label="Настроить")
        self.configure.get_style_context().add_class("cinema-tab")
        self.configure.connect("clicked", lambda _: settings())
        bottom.pack_end(self.configure, False, False, 0)
        self.pack_start(bottom, False, False, 0)
        self.set_catalog({}, "Загрузка списка…")

    def set_catalog(self, movies, notice):
        focused = next((index for index, button in enumerate(self.cards) if button.is_focus()), None)
        self.catalog = movies
        if self.page * PAGE >= len(movies.get(self.kind, [])):
            self.page = 0
        self.notice.set_text(notice or "← → Листать     OK Открыть в Lampa")
        self.render()
        if focused is not None:
            self.focus_card(focused)

    def show_kind(self, kind):
        self.kind = kind
        self.page = 0
        self.render()

    def render(self):
        for button in self.cards:
            self.posters.remove(button)
        self.cards.clear()
        for index, button in enumerate(self.tabs):
            css = button.get_style_context()
            css.remove_class("selected")
            if (index == 0) == (self.kind == "cinema"):
                css.add_class("selected")
        height = max(80, min(165 if self.low_power else 215, round(self.display_height * 0.19)))
        start = self.page * PAGE
        for movie in self.catalog.get(self.kind, [])[start:start + PAGE]:
            button = Gtk.Button()
            button.get_style_context().add_class("film-poster")
            button.set_tooltip_text(movie.title)
            stack = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
            art = Gtk.Image.new_from_icon_name("video-display-symbolic", Gtk.IconSize.DIALOG)
            art.set_size_request(0, height)
            poster = poster_file(movie)
            if poster and poster.is_file():
                try:
                    image = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(poster), -1, height, True)
                    art.set_from_pixbuf(image)
                except GLib.Error:
                    pass
            stack.pack_start(art, False, False, 0)
            label = Gtk.Label(label=movie.title, max_width_chars=15, ellipsize=Pango.EllipsizeMode.END)
            stack.pack_start(label, False, False, 0)
            button.add(stack)
            button.connect("clicked", lambda _, movie_id=movie.id: self.choose(movie_id))
            self.posters.pack_start(button, True, True, 0)
            self.cards.append(button)
        self.posters.show_all()

    def focus_card(self, index):
        target = self.cards[min(index, len(self.cards) - 1)] if self.cards else self.configure
        target.grab_focus()

    def navigate(self, focus, key, grid):
        if focus not in [*self.cards, *self.tabs, self.configure]:
            return False
        if key in ("Return", "KP_Enter"):
            focus.clicked()
            return True
        if focus in self.cards:
            index = self.cards.index(focus)
            if key == "Up":
                self.tabs[0 if self.kind == "cinema" else 1].grab_focus()
            elif key == "Down":
                self.configure.grab_focus()
            elif key == "Left" and index == 0 and self.page:
                self.page -= 1
                self.render()
                self.focus_card(PAGE - 1)
            elif key == "Right" and index == len(self.cards) - 1:
                if (self.page + 1) * PAGE < len(self.catalog.get(self.kind, [])):
                    self.page += 1
                    self.render()
                    self.focus_card(0)
            elif key in ("Left", "Right"):
                self.focus_card(max(0, index + (1 if key == "Right" else -1)))
        elif focus in self.tabs:
            if key == "Down":
                self.focus_card(0)
            elif key == "Up":
                grid[-2].grab_focus()
            elif key in ("Left", "Right"):
                self.tabs[0 if key == "Left" else 1].grab_focus()
        elif key == "Up":
            (self.cards[-1] if self.cards else self.tabs[0]).grab_focus()
        return True
