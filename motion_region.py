"""Grid editor for motion detection regions."""

import gi
from gi.repository import GObject, Gtk
from translations import tr

gi.require_foreign("cairo")


class MotionRegion(Gtk.Box):
    def __init__(self, rows, columns, cells, edited, preview=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8, hexpand=True)
        self.rows, self.columns = rows, columns
        size = rows * columns
        self.cells = list(cells[:size])
        self.padding = list(cells[size:])
        self.edited = edited
        self.start = None
        self.original = None
        self.area = Gtk.DrawingArea(content_height=240, hexpand=True)
        self.area.set_draw_func(self.draw)
        self.area.set_cursor_from_name("crosshair")
        drag = Gtk.GestureDrag(button=1)
        drag.connect("drag-begin", self.begin)
        drag.connect("drag-update", self.update)
        drag.connect("drag-end", self.end)
        self.area.add_controller(drag)

        canvas = Gtk.Overlay()
        canvas.add_css_class("video")
        picture = Gtk.Picture(content_fit=Gtk.ContentFit.FILL, can_shrink=True)
        canvas.set_child(picture)
        canvas.add_overlay(self.area)
        canvas.set_measure_overlay(self.area, True)
        if preview is not None:
            preview.bind_property("paintable", picture, "paintable", GObject.BindingFlags.SYNC_CREATE)
        self.append(canvas)
        tools = Gtk.Box(spacing=8)
        for caption, value in ((tr("Select all"), 1), (tr("Clear selection"), 0)):
            button = Gtk.Button(label=caption)
            button.connect("clicked", self.fill, value)
            tools.append(button)
        self.append(tools)

    def value(self):
        return self.cells + self.padding

    def fill(self, button, value):
        self.cells = [value] * len(self.cells)
        self.area.queue_draw()
        self.edited()

    def cell(self, x, y):
        column = int(x * self.columns / max(1, self.area.get_width()))
        row = int(y * self.rows / max(1, self.area.get_height()))
        return min(self.rows - 1, max(0, row)), min(self.columns - 1, max(0, column))

    def begin(self, gesture, x, y):
        self.start = x, y
        self.original = self.cells.copy()
        row, column = self.cell(x, y)
        self.paint = 1 - int(bool(self.original[row * self.columns + column]))
        self.update(gesture, 0, 0)

    def update(self, gesture, dx, dy):
        if self.start is None:
            return
        x, y = self.start
        row, column = self.cell(x, y)
        end_row, end_column = self.cell(x + dx, y + dy)
        left, right = sorted((column, end_column))
        top, bottom = sorted((row, end_row))
        self.cells = self.original.copy()
        for r in range(top, bottom + 1):
            begin = r * self.columns + left
            self.cells[begin:begin + right - left + 1] = [self.paint] * (right - left + 1)
        self.area.queue_draw()
        self.edited()

    def end(self, gesture, dx, dy):
        self.update(gesture, dx, dy)
        self.start = self.original = None

    def draw(self, area, context, width, height):
        w, h = width / self.columns, height / self.rows
        context.set_source_rgba(0.18, 0.86, 0.55, 0.38)
        for index, cell in enumerate(self.cells):
            if cell:
                row, column = divmod(index, self.columns)
                context.rectangle(column * w, row * h, w, h)
        context.fill()
        context.set_source_rgba(0.85, 0.92, 0.93, 0.4)
        context.set_line_width(0.7)
        for column in range(1, self.columns):
            context.move_to(column * w, 0)
            context.line_to(column * w, height)
        for row in range(1, self.rows):
            context.move_to(0, row * h)
            context.line_to(width, row * h)
        context.stroke()
