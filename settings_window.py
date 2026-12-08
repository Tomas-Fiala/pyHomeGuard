"""Recorder settings window."""

import asyncio
import re
import threading

from gi.repository import GLib, Gtk
from swann.exceptions import SwannError
from swann.http import SwannHttpClient

from motion_region import MotionRegion
from recorder_settings import (
    CHANNEL_SECTIONS, EDITABLE_FIELDS, SettingsError, channel_settings, display_value,
    read_settings, setting_spec, setting_value, update_settings,
)
from translations import tr


SECTION_NAMES = {
    "general": "General settings",
    "datetime": "Date and time",
    "ntp": "Time synchronization (NTP)",
    "dst": "Daylight saving time",
    "osd": "On-screen display (OSD)",
    "motion": "Motion detection",
}
FIELD_NAMES = {
    "device_name": "Recorder name",
    "menu_timeouts": "Menu timeout",
    "session_timeout": "Web session timeout (min)",
    "preview_session_timeout": "Live view timeout",
}
CHOICE_LABELS = {
    "UserDefined": "Custom server", "Week": "By week", "Date": "By date",
    "AUTO": "Automatic", "Last": "Last",
    **dict(zip(("1st", "2nd", "3rd", "4th"), ("First", "Second", "Third", "Fourth"), strict=True)),
    **dict(zip(
        ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"),
        ("January", "February", "March", "April", "May", "June", "July", "August",
         "September", "October", "November", "December"),
        strict=True,
    )),
    **dict(zip(
        ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"),
        ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"),
        strict=True,
    )),
}


class SettingsWindow(Gtk.Window):
    def __init__(self, parent, host, username, password):
        super().__init__(
            title=tr("Recorder settings"), transient_for=parent, modal=True,
            destroy_with_parent=True, default_width=690, default_height=460,
        )
        self.add_css_class("connection")
        self.address = f"[{host}]" if ":" in host else host
        self.username = username
        self.password = password
        self.closed = False
        self.busy = False
        self.values = {}
        self.limits = {}
        self.editors = {}
        self.widgets = {}
        self.baseline = {}
        self.channel_keys = []
        self.channel = None

        content = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=14, margin_top=18,
            margin_bottom=18, margin_start=20, margin_end=20,
        )
        toolbar = Gtk.Box(spacing=10)
        self.sections = Gtk.DropDown.new_from_strings([tr(name) for name in SECTION_NAMES.values()])
        self.sections.set_hexpand(True)
        self.reload = Gtk.Button(label=tr("Reload"))
        toolbar.append(self.sections)
        toolbar.append(self.reload)
        content.append(toolbar)

        self.channel_picker = Gtk.DropDown()
        self.channel_picker.set_visible(False)
        self.channel_handler = self.channel_picker.connect("notify::selected", self.change_channel)
        content.append(self.channel_picker)

        self.body = Gtk.ScrolledWindow(vexpand=True)
        self.body.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        content.append(self.body)
        actions = Gtk.Box(spacing=10)
        self.status = Gtk.Label(xalign=0, hexpand=True, wrap=True)
        self.status.add_css_class("muted")
        actions.append(self.status)
        self.save = Gtk.Button(label=tr("Save changes"), valign=Gtk.Align.CENTER)
        self.save.add_css_class("suggested-action")
        self.save.set_sensitive(False)
        actions.append(self.save)
        content.append(actions)
        self.set_child(content)
        self.sections.connect("notify::selected", self.load)
        self.reload.connect("clicked", self.load)
        self.save.connect("clicked", self.apply_changes)
        self.connect("close-request", self.on_close)
        self.load()

    @property
    def section(self):
        return tuple(SECTION_NAMES)[self.sections.get_selected()]

    def on_close(self, *_):
        self.closed = True
        return False

    def load(self, *_):
        if self.busy:
            return
        section = self.section
        self.body.set_child(None)
        self.editors.clear()
        self.channel_picker.set_visible(False)

        async def fetch(client):
            values = await read_settings(client, section)
            limits = await read_settings(client, section, limits=True)
            return values, limits

        self.run_request(fetch, self.show_values, tr("Loading settings…"))

    def show_values(self, result):
        self.values, self.limits = result
        if self.section in CHANNEL_SECTIONS:
            channels = self.values.get("channel_info", {})
            self.channel_keys = [key for key in channels if re.fullmatch(r"(?:IP_)?CH\d+", key)]
            labels = []
            aliases = {tile.number: tile.name for tile in getattr(self.get_transient_for(), "tiles", ())}
            for key in self.channel_keys:
                number = int(key.split("CH")[1])
                title = tr("IP channel {number}" if key.startswith("IP_") else "Channel {number}", number=number)
                alias = aliases.get(number) if key.startswith("CH") else None
                if alias:
                    title += f" · {alias}"
                if channels[key].get("status") == "Offline":
                    title += " · offline"
                labels.append(title)
            self.channel_picker.handler_block(self.channel_handler)
            self.channel_picker.set_model(Gtk.StringList.new(labels))
            if self.channel not in self.channel_keys:
                self.channel = next(
                    (key for key in self.channel_keys if channels[key].get("status") != "Offline"),
                    self.channel_keys[0] if self.channel_keys else None,
                )
            if self.channel is not None:
                self.channel_picker.set_selected(self.channel_keys.index(self.channel))
            self.channel_picker.handler_unblock(self.channel_handler)
            self.channel_picker.set_visible(bool(self.channel_keys))
        self.build_form()

    def change_channel(self, *_):
        index = self.channel_picker.get_selected()
        if not self.busy and index < len(self.channel_keys):
            self.channel = self.channel_keys[index]
            self.build_form()
            self.save.set_sensitive(False)

    def build_form(self):
        section = self.section
        self.editors.clear()
        self.widgets.clear()
        self.baseline.clear()
        values, limits = self.values, self.limits
        if section in CHANNEL_SECTIONS:
            try:
                values, limits = channel_settings(values, limits, self.channel)
            except SettingsError as error:
                self.body.set_child(None)
                self.set_status(str(error))
                return
        form = Gtk.Grid(row_spacing=14, column_spacing=18, margin_top=10, margin_end=4)
        fields = FIELD_NAMES if section == "general" else EDITABLE_FIELDS[section]
        for field, name in fields.items():
            spec = setting_spec(limits, field)
            value = setting_value(values, field)
            if value is None or spec is None:
                continue
            value = display_value(field, value, values)
            if field == "region_setting":
                rows, columns = values.get("mbrow"), values.get("mbcol")
                if (
                    type(rows) is not int or type(columns) is not int or not isinstance(value, list)
                    or not 1 <= rows * columns <= len(value) <= 4096
                ):
                    continue
                preview = next((
                    tile.picture for tile in getattr(self.get_transient_for(), "tiles", ())
                    if self.channel == f"CH{tile.number}"
                ), None)
                widget = MotionRegion(rows, columns, value, self.edited, preview)
                get_value = widget.value
            else:
                widget, get_value = self.make_editor(field, value, spec)
                if widget is None:
                    continue
            row = len(self.editors)
            caption = Gtk.Label(label=tr(name), xalign=0, valign=Gtk.Align.START, wrap=True)
            form.attach(caption, 0, row, 1, 1)
            form.attach(widget, 1, row, 1, 1)
            self.editors[field] = get_value
            self.widgets[field] = (caption, widget)
            self.baseline[field] = value
        self.body.set_child(form)
        self.update_visible_fields()
        self.set_status(tr("Loaded from the recorder.") if self.editors else tr("The recorder provides no editable settings in this section."))

    def make_editor(self, field, value, limits):
        if isinstance(limits.get("items"), list):
            choices = list(dict.fromkeys([*limits["items"], value]))
            if field == "menu_timeouts":
                labels = [f"{seconds} s" if seconds else tr("No timeout") for seconds in choices]
            else:
                labels = [tr(CHOICE_LABELS.get(choice, str(choice))) for choice in choices]
            editor = Gtk.DropDown.new_from_strings(labels)
            editor.set_selected(choices.index(value))
            editor.connect("notify::selected", self.edited)
            return editor, lambda: choices[editor.get_selected()]
        if limits.get("type") == "int32" and "min" in limits and "max" in limits:
            editor = Gtk.SpinButton.new_with_range(limits["min"], limits["max"], 1)
            editor.set_numeric(True)
            editor.set_value(value)
            editor.connect("changed", self.edited)

            def read_number():
                text = editor.get_text()
                return int(text) if text.isdecimal() else editor.get_value_as_int()

            return editor, read_number
        if limits.get("type") == "bool":
            editor = Gtk.Switch(active=value, halign=Gtk.Align.START)
            editor.connect("notify::active", self.edited)
            return editor, editor.get_active
        if limits.get("type") == "string" and isinstance(value, str):
            editor = Gtk.Entry(text=value, max_length=limits.get("max_len", limits.get("len", 0)), hexpand=True)
            editor.connect("changed", self.edited)
            return editor, editor.get_text
        return None, None

    def update_visible_fields(self):
        section = self.section
        if section == "ntp" and "custom_server" in self.widgets and "server" in self.editors:
            visible = self.editors["server"]() == "UserDefined"
            for widget in self.widgets["custom_server"]:
                widget.set_visible(visible)
        if section == "dst" and "dst_mode" in self.editors:
            date_mode = self.editors["dst_mode"]() == "Date"
            for field, widgets in self.widgets.items():
                if field.endswith(("_month", "_week", "_weekday", "_date")):
                    for widget in widgets:
                        widget.set_visible(field.endswith("_date") == date_mode)

    def changes(self):
        changes = {}
        for field, read in self.editors.items():
            if not self.widgets[field][1].get_visible():
                continue
            value = read()
            if value != self.baseline[field]:
                changes[field] = value
        return changes

    def edited(self, *_):
        if not self.busy:
            self.update_visible_fields()
            changed = bool(self.changes())
            self.save.set_sensitive(changed)
            self.set_status(tr("Changes are not saved yet.") if changed else tr("Loaded from the recorder."))

    def apply_changes(self, *_):
        changes = self.changes()
        if changes and not self.busy:
            section, channel = self.section, self.channel
            self.run_request(
                lambda client: update_settings(client, section, changes, channel=channel),
                self.saved, tr("Saving changes…"),
            )

    def saved(self, result):
        self.show_values((result["values"], self.limits))
        self.set_status(tr("Saved and verified on the recorder.") if result["changed"] else tr("The recorder already has these values."))

    def set_status(self, message, *, error=False):
        self.status.remove_css_class("error-text")
        if error:
            self.status.add_css_class("error-text")
        self.status.set_label(message)

    def run_request(self, operation, done, status):
        self.busy = True
        self.set_status(status)
        self.sections.set_sensitive(False)
        self.channel_picker.set_sensitive(False)
        self.reload.set_sensitive(False)
        self.body.set_sensitive(False)
        self.save.set_sensitive(False)
        threading.Thread(target=self.worker, args=(operation, done), daemon=True).start()

    def worker(self, operation, done):
        async def run():
            client = SwannHttpClient(
                self.address, 80, username=self.username, password=self.password, timeout=5
            )
            try:
                return await operation(client)
            finally:
                await client.close()

        try:
            value = asyncio.run(run())
        except SettingsError as error:
            GLib.idle_add(self.finish, done, None, str(error))
        except (SwannError, OSError, ValueError):
            GLib.idle_add(self.finish, done, None, tr("The recorder did not complete the request. Reload the settings."))
        else:
            GLib.idle_add(self.finish, done, value, None)

    def finish(self, done, value, error):
        if self.closed:
            return GLib.SOURCE_REMOVE
        self.busy = False
        self.sections.set_sensitive(True)
        self.channel_picker.set_sensitive(True)
        self.reload.set_sensitive(True)
        self.body.set_sensitive(True)
        if error:
            self.set_status(error, error=True)
        else:
            done(value)
        self.save.set_sensitive(bool(self.changes()))
        return GLib.SOURCE_REMOVE
