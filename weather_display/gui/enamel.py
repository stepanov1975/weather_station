"""Composite the kiosk's live Tk labels onto one continuous enamel surface."""

from pathlib import Path
import tkinter as tk

from PIL import Image, ImageFilter, ImageOps, ImageTk


class EnamelSurface(tk.Canvas):
    """Let Tk measure and wrap the widgets, then paint their faces and relief together."""

    def __init__(self, window, labels, rules):
        super().__init__(window, borderwidth=0, highlightthickness=0, takefocus=False)
        self.labels = labels
        self.rules = rules
        self.pending = False
        self.states: dict = {}
        self.photos: dict = {}
        with Image.open(Path(__file__).resolve().parents[1] / "assets/enamel_backing.png") as image:
            self.backing = ImageOps.colorize(
                image.convert("L"), "#082C22", "#1C5240", blackpoint=33, whitepoint=87)
        self.place(x=0, y=0, relwidth=1, relheight=1)
        self.invalidate()

    def invalidate(self):
        if not self.pending:
            self.pending = True
            self.after_idle(self._paint)

    @staticmethod
    def widget_tag(widget):
        return f"widget_{id(widget)}"

    def _changed(self, tag, state):
        if self.states.get(tag) == state:
            return False
        self.states[tag] = state
        self.delete(tag)
        return True

    def _paint(self):
        # Settle nested frames before sampling the absolute label positions.
        self.update_idletasks()
        self.pending = False
        width, height = self.winfo_width(), self.winfo_height()
        if min(width, height) <= 1:
            return
        scale = min(width / 1440, height / 810)
        if self._changed("backing", (width, height)):
            self.photos["backing"] = ImageTk.PhotoImage(
                self.backing.resize((width, height), Image.Resampling.BILINEAR), master=self)
            self.create_image(0, 0, anchor="nw", image=self.photos["backing"], tags="backing")
            self.tag_lower("backing")

        left, top = self.winfo_rootx(), self.winfo_rooty()
        for rule in self.rules:
            tag = self.widget_tag(rule)
            x, y = rule.winfo_rootx() - left, rule.winfo_rooty() - top
            w, h = rule.winfo_width(), rule.winfo_height()
            if self._changed(tag, (x, y, w, h, rule.winfo_ismapped())) and rule.winfo_ismapped():
                dx, dy = (0, 1) if w > h else (1, 0)
                for offset, color in ((0, "#0A2119"), (1, rule.cget("background"))):
                    self.create_line(x+dx*offset, y+dy*offset, x+w-1+dx*offset, y+h-1+dy*offset,
                                     fill=color, tags=tag)

        for widget, role in self.labels:
            tag = self.widget_tag(widget)
            if not widget.winfo_ismapped():
                self._changed(tag, "hidden")
                self.photos.pop(tag, None)
                continue
            # Use the actual Tk label's device-pixel font and wrap length at the current DPI.
            label = widget._label
            x = label.winfo_rootx() - left + label.winfo_width() / 2
            y = label.winfo_rooty() - top + label.winfo_height() / 2
            image = widget.cget("image")
            if image is not None:
                photo = label.cget("image")
                size = tuple(int(self.tk.call("image", dimension, photo)) for dimension in ("width", "height"))
                if self._changed(tag, (x, y, image, size, scale)):
                    self._paint_image(tag, x, y, image.cget("light_image"), size, scale)
                continue
            text, font = widget.cget("text"), str(label.cget("font"))
            color, wrap = widget.cget("text_color"), int(label.cget("wraplength"))
            if self._changed(tag, (x, y, text, font, color, wrap, scale)) and text:
                if role == "network":
                    radius = max(2, round(8 * scale))
                    dot_x = x - label.winfo_width() / 2 - 2.3 * radius
                    self.create_oval(dot_x-radius, y-radius, dot_x+radius, y+radius,
                                     fill=color, outline="", tags=tag)
                large = role in ("time", "current_temp_value", "current_humidity_value")
                layers = ((6, 9, "#081e18"), (4, 6, "#132d24"), (2, 4, "#325c4c"),
                          (1, 2, "#72a28b")) if large else ((1, 2, "#0a211b"),)
                for dx, dy, ink in (*layers, (0, 0, color)):
                    self.create_text(x+round(scale*dx), y+round(scale*dy),
                                     anchor="center", justify="center", text=text, font=font,
                                     fill=ink, width=wrap, tags=tag)

    def _paint_image(self, tag, x, y, source, size, scale):
        face = source.convert("RGBA").resize(size, Image.Resampling.LANCZOS)
        if source.width < size[0]:
            face = face.filter(ImageFilter.UnsharpMask(radius=2 * scale, percent=130, threshold=3))
        offset = max(1, round(4 * scale))
        mask = Image.new("L", (size[0]+3*offset, size[1]+3*offset))
        mask.paste(face.getchannel("A"), (2*offset, 2*offset))
        relief = Image.new("RGBA", mask.size, "#0e1c16")
        relief.putalpha(mask.filter(ImageFilter.GaussianBlur(offset / 2)))
        relief.alpha_composite(face, (offset, offset))
        self.photos[tag] = ImageTk.PhotoImage(relief, master=self)
        self.create_image(x-size[0]/2-offset, y-size[1]/2-offset, anchor="nw",
                          image=self.photos[tag], tags=tag)
