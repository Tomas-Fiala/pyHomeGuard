#!/usr/bin/env python3
"""HomeGuard desktop client for Linux."""

import asyncio
import ipaddress
import json
import math
import os
import re
import sys
import tempfile
import threading

from translations import LANGUAGES, set_language, tr

try:
    import gi

    gi.require_version("Gdk", "4.0")
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gdk, Gio, GLib, Gtk, Pango

    from live_video import VideoFeed, av
    from swann.exceptions import SwannError
    from swann.http import SwannHttpClient
except (ImportError, ValueError):
    sys.exit(
        "The desktop client requires GTK 4 (python3-gi, gir1.2-gtk-4.0), "
        "a virtual environment with --system-site-packages, and the packages in requirements.txt."
    )

from homeguard import LOGIN_FILE, PREFERENCES, load_credentials
from settings_window import SettingsWindow


DEFAULT_CHANNELS = tuple((channel, "") for channel in range(1, 5))
ASPECT_MODES = {
    "original": "Original aspect ratio",
    "16:9": "16:9",
    "4:3": "4:3",
    "fill": "Fill preview",
}
CSS = b"""
window.homeguard, window.connection { background: #101419; color: #e9f0f3; }
.topbar { background: #171e25; padding: 14px 20px; border-bottom: 1px solid #29343e; }
.brand { color: #e9f0f3; font-weight: 800; font-size: 19px; }
.heading { font-size: 16px; font-weight: 700; }
.muted { color: #a7b5bf; }
.topbar button, .fullscreen-tools button { background: #25333c; color: #f2f6f7; border-radius: 8px; }
.topbar button:hover, .fullscreen-tools button:hover { background: #344750; }
.tile { background: #171f26; border: 1px solid #2b3943; border-radius: 9px; }
.tile:hover { border-color: #547a81; }
.tile-info { padding: 8px 13px; }
.channel { font-weight: 700; }
.video { background: #080c10; }
.placeholder { color: #b4c0c8; }
.live { color: #8fe1bf; }
.footer { padding: 0 16px 12px; }
.fullscreen { background: black; }
.fullscreen-tools { background: rgba(15, 23, 30, 0.94); padding: 9px 12px; border-radius: 9px; }
.error-text { color: #ffad9e; }
"""


def styled(widget, *classes):
    for css_class in classes:
        widget.add_css_class(css_class)
    return widget


def label(text="", *classes):
    return styled(Gtk.Label(label=text, xalign=0), *classes)


def atomic_write(path, text):
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, delete=False
    ) as file:
        temporary = file.name
        try:
            file.write(text)
            file.close()
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)


async def fetch_channels(host, username, password):
    address = f"[{host}]" if ":" in host else host
    client = SwannHttpClient(address, 80, username=username, password=password, timeout=4)
    try:
        data, _ = await client._post("/API/SystemInfo/Channel/Get")
        channels = []
        for key, info in data["channel_info"].items():
            match = re.fullmatch(r"CH([1-9][0-9]?)", key)
            if match:
                alias = info.get("alias")
                channels.append((int(match[1]), alias if isinstance(alias, str) else ""))
        return tuple(sorted(channels)) or DEFAULT_CHANNELS
    finally:
        await client.close()


class Tile:
    def __init__(
        self, number, name, on_open, *, fullscreen=False, aspect="original", on_aspect=None,
    ):
        self.number = number
        self.name = name
        self.feed = None
        self.status = ""
        self.box = styled(Gtk.Box(orientation=Gtk.Orientation.VERTICAL), "fullscreen" if fullscreen else "tile")
        self.picture = Gtk.Picture(content_fit=Gtk.ContentFit.CONTAIN, can_shrink=True)
        self.picture.set_can_target(False)
        self.placeholder = label(tr("Connecting…"), "placeholder")
        self.placeholder.set_halign(Gtk.Align.CENTER)
        self.placeholder.set_valign(Gtk.Align.CENTER)
        self.placeholder.set_can_target(False)
        self.video = styled(Gtk.Overlay(vexpand=True, hexpand=True), "video")
        self.aspect_frame = Gtk.AspectFrame(obey_child=False)
        self.aspect = None
        self.menu = None
        self.set_aspect(aspect)
        self.video.add_overlay(self.placeholder)
        self.box.append(self.video)
        self.badge = label("", "muted")
        row = styled(Gtk.Box(spacing=10), "tile-info")
        self.name_label = label(self.title, "channel")
        self.name_label.set_hexpand(True)
        self.name_label.set_ellipsize(Pango.EllipsizeMode.END)
        row.append(self.name_label)
        row.append(self.badge)
        if not fullscreen:
            self.box.append(row)
        self.gesture = Gtk.GestureClick(button=1)
        self.gesture.connect("pressed", self._pressed, on_open)
        self.box.add_controller(self.gesture)
        self.box.set_cursor_from_name("pointer")
        if on_aspect is not None:
            context = Gtk.GestureClick(button=3)
            context.connect("pressed", self.show_aspect_menu, on_aspect)
            self.video.add_controller(context)

    @property
    def title(self):
        channel = tr("Channel {number}", number=f"{self.number:02d}")
        return f"{channel} · {self.name}" if self.name else channel

    def refresh_language(self):
        self.name_label.set_label(self.title)
        self.badge.set_label(tr(self.status))
        self.placeholder.set_label(tr(self.status or "Connecting…"))
        self.close_menu()

    def _pressed(self, gesture, presses, x, y, on_open):
        if presses == 2:
            on_open(self)

    def set_aspect(self, aspect):
        if self.aspect == aspect:
            return
        self.aspect = aspect
        self.video.set_child(None)
        self.aspect_frame.set_child(None)
        fit = Gtk.ContentFit.CONTAIN if aspect == "original" else Gtk.ContentFit.FILL
        self.picture.set_content_fit(fit)
        if aspect in ("16:9", "4:3"):
            self.aspect_frame.set_ratio(16 / 9 if aspect == "16:9" else 4 / 3)
            self.aspect_frame.set_child(self.picture)
            self.video.set_child(self.aspect_frame)
        else:
            self.video.set_child(self.picture)

    def show_aspect_menu(self, gesture, presses, x, y, on_aspect):
        if self.menu is None:
            self.menu = Gtk.Popover()
            self.menu.set_parent(self.video)
            items = Gtk.Box(
                orientation=Gtk.Orientation.VERTICAL, spacing=4, margin_top=5,
                margin_bottom=5, margin_start=6, margin_end=6,
            )
            group = None
            for mode, caption in ASPECT_MODES.items():
                item = Gtk.CheckButton(label=tr(caption), active=self.aspect == mode)
                if group is not None:
                    item.set_group(group)
                else:
                    group = item
                item.connect("toggled", self.choose_aspect, mode, on_aspect)
                items.append(item)
            self.menu.set_child(items)
        anchor = Gdk.Rectangle()
        anchor.x, anchor.y, anchor.width, anchor.height = int(x), int(y), 1, 1
        self.menu.set_pointing_to(anchor)
        self.menu.popup()

    def choose_aspect(self, item, aspect, on_aspect):
        if item.get_active():
            self.set_aspect(aspect)
            on_aspect(self.number, aspect)
            self.menu.popdown()

    def render(self):
        status, frame = self.feed.take()
        if status != self.status:
            self.status = status
            self.badge.set_label(tr(status))
            self.badge.remove_css_class("live")
            self.placeholder.set_visible(status != "Live")
            if status == "Live":
                self.badge.add_css_class("live")
            else:
                self.placeholder.set_label(tr(status))
                self.picture.set_paintable(None)
        if frame is not None:
            width, height, stride, pixels = frame
            self.picture.set_paintable(Gdk.MemoryTexture.new(
                width, height, Gdk.MemoryFormat.R8G8B8, GLib.Bytes.new(pixels), stride
            ))
        return status == "Live"

    def stop(self):
        if self.feed:
            self.feed.close()
            self.feed = None
        self.close_menu()

    def close_menu(self):
        if self.menu:
            self.menu.popdown()
            self.menu.unparent()
            self.menu = None


class Monitor(Gtk.ApplicationWindow):
    def __init__(self, application):
        super().__init__(application=application, title="HomeGuard", default_width=1120, default_height=760)
        self.add_css_class("homeguard")
        self.host = ""
        self.username = self.password = ""
        self.channels = DEFAULT_CHANNELS
        self.aspects = {}
        self.language = "en"
        self.preference_error = False
        self.tiles = []
        self.focus = None
        self.generation = 0
        self.closed = False
        self.dialog = None
        self.settings_dialog = None
        self._load_connection()
        set_language(self.language)

        self.stack = Gtk.Stack()
        self.set_child(self.stack)
        self.overview = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.stack.add_named(self.overview, "overview")
        toolbar = styled(Gtk.Box(spacing=16), "topbar")
        toolbar.append(label("HomeGuard", "brand"))
        self.address = label("", "muted")
        self.address.set_hexpand(True)
        toolbar.append(self.address)
        self.connection_button = Gtk.Button()
        self.connection_button.connect("clicked", self.show_connection)
        toolbar.append(self.connection_button)
        self.settings_button = Gtk.Button()
        self.settings_button.connect("clicked", self.show_settings)
        toolbar.append(self.settings_button)
        self.language_picker = Gtk.DropDown.new_from_strings(list(LANGUAGES.values()))
        self.language_picker.set_selected(tuple(LANGUAGES).index(self.language))
        self.language_picker.connect("notify::selected", self.change_language)
        toolbar.append(self.language_picker)
        self.overview.append(toolbar)
        self.notice = label("", "heading")
        self.notice.set_halign(Gtk.Align.CENTER)
        self.notice.set_valign(Gtk.Align.CENTER)
        self.body = Gtk.Overlay(vexpand=True)
        self.body.add_overlay(self.notice)
        self.overview.append(self.body)
        footer = styled(Gtk.Box(spacing=12), "footer")
        self.summary = label("", "muted")
        self.summary.set_hexpand(True)
        footer.append(self.summary)
        self.shortcuts = label("", "muted")
        footer.append(self.shortcuts)
        self.overview.append(footer)

        key_controller = Gtk.EventControllerKey()
        key_controller.connect("key-pressed", self.on_key)
        self.add_controller(key_controller)
        self.timer = GLib.timeout_add(33, self.render)
        self.connect("close-request", self.on_close)
        self.refresh_language()
        self.reconnect()

    def _load_connection(self):
        try:
            preferences = json.loads(PREFERENCES.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            preferences = {}
        if isinstance(preferences, dict):
            try:
                self.host = str(ipaddress.ip_address(preferences.get("host")))
            except ValueError:
                pass
            language = preferences.get("language")
            if isinstance(language, str) and language in LANGUAGES:
                self.language = language
            aspects = preferences.get("aspects")
            if isinstance(aspects, dict):
                self.aspects = {
                    int(channel): mode for channel, mode in aspects.items()
                    if channel.isdecimal() and isinstance(mode, str) and mode in ASPECT_MODES
                }
        try:
            self.username, self.password = load_credentials(LOGIN_FILE)
        except (OSError, ValueError):
            pass

    def write_preferences(self, address):
        preferences = {"host": address, "aspects": self.aspects, "language": self.language}
        atomic_write(PREFERENCES, json.dumps(preferences) + "\n")

    def save_preferences(self):
        try:
            self.write_preferences(self.host)
        except OSError:
            self.preference_error = True
        else:
            self.preference_error = False

    def save_aspect(self, channel, aspect):
        self.aspects[channel] = aspect
        self.save_preferences()

    def change_language(self, *_):
        self.language = tuple(LANGUAGES)[self.language_picker.get_selected()]
        set_language(self.language)
        self.save_preferences()
        self.refresh_language()

    def refresh_language(self):
        self.connection_button.set_label(tr("Connection settings"))
        self.settings_button.set_label(tr("Recorder settings"))
        self.language_picker.set_tooltip_text(tr("Interface language"))
        self.shortcuts.set_label(tr("Double-click for main stream · Right-click for aspect ratio"))
        self.update_connection_labels()
        for tile in self.tiles:
            tile.refresh_language()

    def update_connection_labels(self):
        self.address.set_label(self.host or tr("No recorder configured"))
        self.notice.set_label(
            tr("Loading channels…") if self.host and self.username and self.password
            else tr("Configure the connection to view cameras.")
        )

    def show_settings(self, *_):
        if self.settings_dialog is None or self.settings_dialog.closed:
            self.settings_dialog = SettingsWindow(self, self.host, self.username, self.password)
        self.settings_dialog.present()

    def show_connection(self, *_):
        if self.dialog:
            self.dialog.present()
            return
        dialog = self.dialog = Gtk.Window(
            title=tr("Connection settings"), transient_for=self, modal=True,
            default_width=410, resizable=False, destroy_with_parent=True,
        )
        dialog.add_css_class("connection")
        dialog.connect("close-request", self.close_connection)
        form = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=20,
            margin_bottom=20, margin_start=22, margin_end=22,
        )
        dialog.set_child(form)
        host = Gtk.Entry(text=self.host, activates_default=True)
        username = Gtk.Entry(text=self.username, activates_default=True)
        password = Gtk.PasswordEntry(text=self.password, activates_default=True)
        for caption, field in (("Recorder IP address", host), ("Username", username), ("Password", password)):
            form.append(label(tr(caption)))
            form.append(field)
        error = label("", "error-text")
        error.set_wrap(True)
        form.append(error)
        actions = Gtk.Box(spacing=8, halign=Gtk.Align.END, margin_top=6)
        cancel = Gtk.Button(label=tr("Cancel"))
        cancel.connect("clicked", lambda *_: dialog.close())
        save = styled(Gtk.Button(label=tr("Save and connect")), "suggested-action")
        save.connect("clicked", self.save_connection, host, username, password, error)
        actions.append(cancel)
        actions.append(save)
        form.append(actions)
        dialog.set_default_widget(save)
        dialog.present()

    def close_connection(self, *_):
        self.dialog = None
        return False

    def save_connection(self, button, host, username, password, error):
        try:
            address = str(ipaddress.ip_address(host.get_text().strip()))
        except ValueError:
            error.set_label(tr("Enter a valid IP address."))
            return
        user, secret = username.get_text(), password.get_text()
        if not user.strip() or not secret or any(char in user + secret for char in "\r\n"):
            error.set_label(tr("Enter a username and password."))
            return
        try:
            if (user, secret) != (self.username, self.password):
                atomic_write(LOGIN_FILE, f"{user}\n{secret}\n")
            if address != self.host:
                self.write_preferences(address)
        except OSError:
            error.set_label(tr("Could not save preferences."))
            return
        self.host, self.username, self.password = address, user, secret
        self.dialog.close()
        self.reconnect()

    def reconnect(self):
        self.generation += 1
        self.stop_tiles()
        self.body.set_child(None)
        self.notice.set_visible(True)
        self.update_connection_labels()
        self.summary.set_label("")
        self.settings_button.set_sensitive(bool(self.host and self.username and self.password))
        if not (self.host and self.username and self.password):
            return
        threading.Thread(
            target=self.discover, args=(self.generation, self.host, self.username, self.password),
            daemon=True,
        ).start()

    def discover(self, generation, host, username, password):
        try:
            channels = asyncio.run(fetch_channels(host, username, password))
        except (SwannError, OSError, ValueError, KeyError, AttributeError):
            channels = DEFAULT_CHANNELS
        GLib.idle_add(self.show_channels, generation, channels)

    def show_channels(self, generation, channels):
        if not self.closed and generation == self.generation:
            self.channels = channels
            self.make_grid()
        return GLib.SOURCE_REMOVE

    def make_grid(self):
        self.notice.set_visible(False)
        grid = Gtk.Grid(
            row_homogeneous=True, column_homogeneous=True, row_spacing=12,
            column_spacing=12, margin_start=16, margin_end=16, margin_top=16, margin_bottom=10,
        )
        columns = math.ceil(math.sqrt(len(self.channels)))
        for index, (channel, alias) in enumerate(self.channels):
            tile = Tile(
                channel, alias, self.enter_fullscreen,
                aspect=self.aspects.get(channel, "original"), on_aspect=self.save_aspect,
            )
            grid.attach(tile.box, index % columns, index // columns, 1, 1)
            self.start_feed(tile, substream=True)
            self.tiles.append(tile)
        self.body.set_child(grid)

    def start_feed(self, tile, *, substream):
        tile.feed = VideoFeed(self.host, tile.number, substream, self.username, self.password)

    def stop_tiles(self):
        for tile in self.tiles:
            tile.stop()
        self.tiles.clear()

    def enter_fullscreen(self, tile):
        self.stop_tiles()
        focus = self.focus = Tile(tile.number, tile.name, self.leave_fullscreen, fullscreen=True)
        tools = styled(Gtk.Box(spacing=12, halign=Gtk.Align.START, valign=Gtk.Align.START,
                               margin_top=16, margin_start=16), "fullscreen-tools")
        back = Gtk.Button(label=tr("← Overview"))
        back.connect("clicked", self.leave_fullscreen)
        tools.append(back)
        tools.append(label(f"{tile.title} · {tr('Main stream')}", "channel"))
        focus.video.add_overlay(tools)
        self.stack.add_named(focus.box, "fullscreen")
        self.stack.set_visible_child_name("fullscreen")
        self.fullscreen()
        self.start_feed(focus, substream=False)

    def leave_fullscreen(self, *_):
        if self.focus is None:
            return
        self.focus.stop()
        self.focus = None
        fullscreen = self.stack.get_child_by_name("fullscreen")
        self.stack.set_visible_child_name("overview")
        self.stack.remove(fullscreen)
        self.unfullscreen()
        self.make_grid()

    def on_key(self, controller, key, keycode, modifiers):
        if key == Gdk.KEY_Escape and self.focus is not None:
            self.leave_fullscreen()
            return True
        return False

    def render(self):
        if self.focus is not None:
            self.focus.render()
        else:
            live = sum(tile.render() for tile in self.tiles)
            status = tr("{live} / {total} live · Substream", live=live, total=len(self.tiles)) if self.tiles else ""
            if self.preference_error:
                error = tr("Could not save preferences.")
                status = f"{status} · {error}" if status else error
            if status != self.summary.get_label():
                self.summary.set_label(status)
        return GLib.SOURCE_CONTINUE

    def on_close(self, *_):
        self.closed = True
        GLib.source_remove(self.timer)
        self.stop_tiles()
        if self.focus:
            self.focus.stop()
        if self.settings_dialog and not self.settings_dialog.closed:
            self.settings_dialog.close()
        return False


def main():
    av.logging.set_level(av.logging.PANIC)
    app = Gtk.Application(application_id="org.homeguard.Monitor", flags=Gio.ApplicationFlags.NON_UNIQUE)

    def activate(application):
        css = Gtk.CssProvider()
        css.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        Monitor(application).present()

    app.connect("activate", activate)
    return app.run([])


if __name__ == "__main__":
    sys.exit(main())
