"""CustomTkinter split-board display for the clock, IMS readings and forecast."""

import logging
import tkinter as tk
from typing import Dict, List, Any, Optional
import os
from datetime import date, datetime, timedelta
from pathlib import Path

from PIL import Image

import customtkinter as ctk

# Local application imports
# Use 'config' directly for accessing settings
from .. import config
from .enamel import EnamelSurface
from ..utils.localization import (
    get_translation,
    translate_weather_condition,
)
from ..utils.icon_handler import WeatherIconHandler
from ..utils.helpers import get_day_name

logger = logging.getLogger(__name__)

# --- Global UI Setup (Theme and Appearance) ---
# Set appearance mode based on config *before* AppWindow instantiation
ctk.set_appearance_mode("dark" if config.DARK_MODE else "light")


class AppWindow(ctk.CTk):
    """Fullscreen weather board with a clock, local observations and three forecast columns."""

    _enamel: Optional[EnamelSurface] = None

    def __init__(self):
        """Initializes the AppWindow, setting up layout and widgets based on config."""
        super().__init__()
        logger.info("Initializing AppWindow...")

        self.title(get_translation('app_title', config.LANGUAGE))
        self.geometry(f"{config.APP_WIDTH}x{config.APP_HEIGHT}")
        self.configure(fg_color=self._get_color("background")) # Set main window background

        self._fonts: dict[str, ctk.CTkFont] = {}
        self.icon_handler = WeatherIconHandler()
        logger.debug("WeatherIconHandler initialized.")

        self._configure_fullscreen()
        self._board_labels: list = []
        self._board_rules: list = []
        self._setup_layout()
        if config.DARK_MODE:
            self._enamel = EnamelSurface(self, self._board_labels, self._board_rules)
        self._setup_bindings()

        logger.info("AppWindow initialized successfully.")

    # --- Helper Methods ---

    def _get_font(self, font_key: str) -> ctk.CTkFont:
        """
        Retrieves font settings from config and returns a CTkFont object.

        Args:
            font_key (str): The key corresponding to the desired font in config.FONTS.

        Returns:
            ctk.CTkFont: The configured font object.
        """
        if font_key in self._fonts:
            return self._fonts[font_key]
        font_config = config.FONTS.get(font_key)
        if not font_config:
            logger.warning(f"Font key '{font_key}' not found in config. Using default.")
            # Fallback to a default font if key is missing
            return ctk.CTkFont(family=config.DEFAULT_FONT_FAMILY, size=12, weight="normal")

        family, size, weight = font_config
        self._fonts[font_key] = ctk.CTkFont(
            family=family or config.DEFAULT_FONT_FAMILY, # Use default if None
            size=size,
            weight=weight
        )
        return self._fonts[font_key]

    def _get_color(self, color_key: str, default: str = "#FF00FF") -> str:
        """
        Retrieves a color hex code from the active color theme in config.

        Args:
            color_key (str): The key for the desired color in config.ACTIVE_COLORS.
            default (str): A fallback color hex code if the key is not found.

        Returns:
            str: The hex color code.
        """
        color = config.ACTIVE_COLORS.get(color_key, default)
        if color == default:
             logger.warning(f"Color key '{color_key}' not found in config.ACTIVE_COLORS. Using default '{default}'.")
        return color

    # --- Initialization Steps ---

    def _configure_fullscreen(self):
        """Configures fullscreen mode based on `config.FULLSCREEN`."""
        if config.FULLSCREEN:
            logger.info("Binding fullscreen application to <Map> event...")
            # Bind to the <Map> event, which fires when the window becomes visible
            self.bind("<Map>", self._apply_fullscreen_event, add='+')
        else:
            logger.info("Fullscreen mode is disabled in configuration.")

    def _apply_fullscreen_event(self, event=None):
        """Event handler called when the window is mapped to apply fullscreen."""
        # Unbind after first trigger to prevent multiple calls if window is hidden/shown
        self.unbind("<Map>")
        logger.info("Window mapped, attempting to apply fullscreen mode now...")
        self._apply_fullscreen() # Call the original logic

    def _apply_fullscreen(self):
        """Applies the fullscreen attribute, called after a short delay."""
        logger.info("Attempting to apply fullscreen mode now...")
        try:
            self.attributes("-fullscreen", True)
            logger.info("Fullscreen mode applied successfully.")
        except Exception as e:
            logger.error(f"Error applying fullscreen mode: {e}. Attempting fallback.")
            try:
                # Fallback to maximized state
                state = 'zoomed' if os.name == 'nt' else 'normal'
                self.state(state)
                self.geometry(f"{self.winfo_screenwidth()}x{self.winfo_screenheight()}+0+0")
                logger.info("Fallback to maximized state successful.")
            except Exception as fallback_e: # Corrected indentation
                logger.error(f"Error setting fallback maximized state: {fallback_e}")
                # Apply configured size as last resort if fallback fails
                self.geometry(f"{config.APP_WIDTH}x{config.APP_HEIGHT}")
                logger.warning("Using configured window size as last resort.")

    def _setup_layout(self):
        """Place the clock between the readings and align the forecast by day."""
        mast = ctk.CTkFrame(self, fg_color="transparent")
        mast.place(relx=.036, rely=0, relwidth=.928, relheight=.088)
        station = config.IMS_STATION_NAME
        if station == "Hadera Port" and config.LANGUAGE == "ru":
            station = "Хадера · Порт"
        self.station_label = self._label(mast, station.upper(), "station")
        self.station_label.place(relx=0, rely=.5, anchor="w")
        with Image.open(Path(__file__).resolve().parents[1] / "assets/interference_waves.png") as image:
            self.wave_image = ctk.CTkImage(light_image=Image.alpha_composite(image, image), size=(520, 66))
        wave = ctk.CTkLabel(mast, text="", image=self.wave_image)
        wave.place(relx=.5, rely=.5, anchor="center")
        self._board_labels.append((wave, "wave"))
        self.status_label = None
        if config.OPTIONAL_ELEMENTS.get("show_status_bar", True):
            self.status_label = self._label(mast, get_translation("status_pending", config.LANGUAGE),
                                            "status_indicator", "status_text", role="network")
            self.status_label.place(relx=1, rely=.5, anchor="e")
        self._rule(self).place(relx=.03, rely=.088, relwidth=.94)

        self.temp_title, self.temp_value = self._reading("temperature", "current_temp_value", "--°C", "cool", .132)
        self._rule(self).place(relx=.253, rely=.17, relheight=.205)
        self.time_label = self._label(self, "00:00", "time", "accent")
        self.time_label.place(relx=.5, rely=.264, anchor="center")
        self.humidity_title = self.humidity_value = None
        if config.OPTIONAL_ELEMENTS.get("show_current_humidity", True):
            self._rule(self).place(relx=.747, rely=.17, relheight=.205)
            self.humidity_title, self.humidity_value = self._reading(
                "humidity", "current_humidity_value", "--%", "humidity", .868)

        date_row = ctk.CTkFrame(self, fg_color="transparent")
        date_row.place(relx=.5, rely=.467, relwidth=.9, anchor="center")
        for column in (0, 2):
            date_row.grid_columnconfigure(column, weight=1)
            self._rule(date_row).grid(row=0, column=column, sticky="ew")
        self.date_label = self._label(date_row, "", "date")
        self.date_label.grid(row=0, column=1, padx=25)
        self._create_forecast_region()

    def _label(self, parent, text, font, color="text", role=None):
        widget = ctk.CTkLabel(parent, text=text, font=self._get_font(font), height=1, width=1,
                              text_color=self._get_color(color), anchor="center", justify="center")
        self._board_labels.append((widget, role or font))
        return widget

    def _rule(self, parent):
        # A native frame preserves a one-pixel rule at kiosk scaling.
        rule = tk.Frame(parent, width=1, height=1, borderwidth=0, highlightthickness=0,
                        background=self._get_color("divider"))
        self._board_rules.append(rule)
        return rule

    def _reading(self, key, font, initial_value, color, x):
        title = self._label(self, get_translation(key, config.LANGUAGE), "reading_title")
        title.place(relx=x, rely=.19, anchor="center")
        value = self._label(self, initial_value, font, color)
        value.place(relx=x, rely=.304, anchor="center")
        return title, value

    def _create_forecast_region(self):
        self._forecast_icon_size = config.FORECAST_ICON_SIZE
        self.forecast_day_frames: List[Dict[str, Any]] = []
        for index in range(3):
            left = .02 + .32 * index
            if index:
                self._rule(self).place(relx=left, rely=.57, relheight=.35)
            column = ctk.CTkFrame(self, fg_color="transparent")
            column.place(relx=left, rely=.517, relwidth=.32, relheight=.48)
            icon_slot = ctk.CTkFrame(column, fg_color="transparent")
            icon_slot.place(relx=.5, rely=.215, anchor="center")
            icon = self._label(icon_slot, "", "forecast_day")
            icon.grid(row=0, column=0)
            day = self._label(column, "", "forecast_day")
            day.place(relx=.5, rely=.466, anchor="center")
            condition = self._label(column, "", "forecast_condition", "text_secondary")
            condition.place(relx=.5, rely=.54, anchor="n")
            temps = ctk.CTkFrame(column, fg_color="transparent")
            temps.place(relx=.5, rely=.826, anchor="center")
            high = self._label(temps, "", "forecast_temp")
            slash = self._label(temps, "", "forecast_temp", "text_secondary")
            low = self._label(temps, "", "forecast_temp", "cool")
            for label in (high, slash, low):
                label.pack(side="left")
            self.forecast_day_frames.append(dict(frame=column, day=day, icon=icon,
                                                 condition=condition, high=high, slash=slash, low=low))

    def _setup_bindings(self):
        """Sets up keyboard bindings."""
        logger.debug("Setting up keyboard bindings...")
        self.bind("<Configure>", self._resize_content, add="+")
        self.bind("<Escape>", self.exit_fullscreen)
        logger.debug("'<Escape>' key bound to exit_fullscreen.")

    def _resize_content(self, event):
        self._refresh_finish()
        if event.widget is not self:
            return
        scale = min(event.width / 1440, event.height / 810)
        # Keep wide fallback fonts and three-digit readings inside their columns.
        limits = {
            "station": (self.station_label.cget("text"), .28),
            "time": ("00:00", .444),
            "current_temp_value": ("-12°C", .232),
            "current_humidity_value": ("100%", .232),
            "reading_title": (get_translation("stale_reading", config.LANGUAGE).capitalize()
                              if config.LANGUAGE == "ru" else "Temperature", .228),
            "forecast_day": (get_translation("monday", config.LANGUAGE), .30),
            "forecast_condition": (get_translation("partly_cloudy", config.LANGUAGE), .293),
            "status_indicator": (get_translation("forecast_offline", config.LANGUAGE), .25),
        }
        for key, font in self._fonts.items():
            size = max(1, round(config.FONTS[key][1] * scale))
            if key in limits:
                sample, fraction = limits[key]
                width = font.measure(sample)
                if width:
                    size = min(size, max(1, int(event.width * fraction * font.cget("size") / width)))
            if size != font.cget("size"):
                font.configure(size=size)
        wave_size = (max(1, round(520 * scale)), max(1, round(66 * scale)))
        if self.wave_image.cget("size") != wave_size:
            self.wave_image.configure(size=wave_size)
        icon_width, icon_height = config.FORECAST_ICON_SIZE
        size = (max(1, round(icon_width * scale)), max(1, round(icon_height * scale)))
        if size != self._forecast_icon_size:
            self._forecast_icon_size = size
            self.icon_handler.icon_cache.clear()
            for card in self.forecast_day_frames:
                if card.get("icon_code") is not None:
                    self._set_forecast_icon(card, card["icon_code"])
        for card in self.forecast_day_frames:
            card["condition"].configure(wraplength=max(1, int(event.width * .30)))

    # --- Public Update Methods ---

    def _refresh_finish(self):
        if self._enamel:
            self._enamel.invalidate()

    def update_time(self, time_str: str):
        """Updates the time display label (HH:MM)."""
        self._refresh_finish()
        logger.debug(f"Updating time display with: {time_str}")
        try:
            time_parts = time_str.split(':')
            formatted_time = f"{time_parts[0]}:{time_parts[1]}" if len(time_parts) >= 2 else time_str
            self.time_label.configure(text=formatted_time)
        except Exception as e:
             logger.error(f"Error updating time display: {e}")
             self.time_label.configure(text="Error")

    def update_date(self, date_str: str):
        """Show the localized date as a single centered line."""
        self._refresh_finish()
        weekday, _, rest = date_str.partition(", ")
        parts = rest.split()
        if len(parts) == 3:
            day, month, year = parts
            if config.LANGUAGE == "ru":
                month = month.lower()
            date_str = f"{weekday} {day.lstrip('0')} {month} {year}"
        self.date_label.configure(text=date_str)

    def update_current_weather(self, weather_result: Dict[str, Any]):
        """Updates the current weather display section."""
        self._refresh_finish()
        logger.debug(f"Updating current weather display. Received data keys: {list(weather_result.keys())}")

        # Status indicators are updated separately by calls from main.py
        # Do not call self.update_status_indicators from here.

        current_data = weather_result.get('data', {})
        if not current_data:
             logger.warning("Received empty 'data' dictionary in update_current_weather. Cannot update labels.")
             return

        na_text = get_translation('not_available', config.LANGUAGE)

        stale_fields = weather_result.get("stale_fields", current_data if weather_result.get("stale") else ())
        for key, title in (("temperature", self.temp_title), ("humidity", self.humidity_title)):
            if title:
                stale = key in stale_fields
                text = get_translation("stale_reading" if stale else key, config.LANGUAGE)
                color = self._get_color("status_error_text" if stale else "text")
                title.configure(text=text.capitalize(), text_color=color)

        # Update Temperature (Always shown)
        temp = current_data.get('temperature')
        temp_text = f"{int(round(temp))}°C" if temp is not None else na_text
        if self.temp_value:
            self.temp_value.configure(text=temp_text)
        logger.debug(f"Temperature updated to: {temp_text}")

        # Update Humidity (If shown)
        if self.humidity_value:
            humidity = current_data.get('humidity')
            humidity_text = f"{humidity}%" if humidity is not None else na_text
            self.humidity_value.configure(text=humidity_text)
            logger.debug(f"Humidity updated to: {humidity_text}")

    def _set_forecast_icon(self, card, code):
        card["icon_code"] = code
        image = self.icon_handler.load_icon(code, self._forecast_icon_size) if code is not None else None
        if image:
            card["icon"].configure(image=image, text="")
            card["icon"].grid()
        else:
            card["icon"].grid_remove()

    def update_forecast(self, forecast_result: Dict[str, Any]):
        """
        Updates the multi-day forecast display section.

        Note: This method does NOT update the main status indicators itself.
        The controller records each service's API status, combines the statuses,
        and centrally schedules publication through `update_status_indicators`.
        """
        self._refresh_finish()
        logger.debug(f"Updating forecast display. API Status: {forecast_result.get('api_status')}")
        # We don't update the main status bar from here, as it's handled centrally

        forecast_data: List[Dict[str, Any]] = forecast_result.get('data', [])
        na_text = get_translation('not_available', config.LANGUAGE)

        today = date.today()
        relative_days = {
            today.isoformat(): get_translation("today", config.LANGUAGE),
            (today + timedelta(days=1)).isoformat(): get_translation("tomorrow", config.LANGUAGE),
        }
        for i, day_widgets in enumerate(self.forecast_day_frames):
            if i < len(forecast_data):
                day_data = forecast_data[i]
                logger.debug(f"Updating forecast day {i+1} with data: {day_data}")

                date_str = day_data.get("date") or ""
                max_temp = day_data.get('max_temp')
                min_temp = day_data.get('min_temp')
                condition = day_data.get('condition')
                icon_code = day_data.get('icon_code')

                # Update Day Name
                day_name = relative_days.get(date_str) or (get_day_name(date_str) if date_str else na_text)
                day_widgets['day'].configure(text=day_name)

                # Update Icon
                self._set_forecast_icon(day_widgets, icon_code)

                # Update Condition Text
                translated_condition = translate_weather_condition(condition, config.LANGUAGE) if condition else na_text
                day_widgets['condition'].configure(text=translated_condition)

                if max_temp is None and min_temp is None:
                    high, slash, low = na_text, "", ""
                else:
                    high = f"{round(max_temp)}°" if max_temp is not None else "--°"
                    slash = " / "
                    low = f"{round(min_temp)}°" if min_temp is not None else "--°"
            else:
                day_widgets["day"].configure(text=na_text)
                self._set_forecast_icon(day_widgets, None)
                day_widgets["condition"].configure(text="")
                high = slash = low = ""
            day_widgets["high"].configure(text=high)
            day_widgets["slash"].configure(text=slash)
            day_widgets["low"].configure(text=low)

    def update_status_indicators(self, connection_status: bool, api_status: Optional[str],
                                 observation_time: Optional[float]):
        """Show one status in the masthead, using the station's observation time."""
        if self.status_label is None:
            return
        self._refresh_finish()
        color = "status_error_text"
        if api_status == "mock":
            key, color = "status_mock", "status_text"
        elif not connection_status:
            key = "status_offline"
        elif api_status == "offline":
            key = "forecast_offline"
        elif api_status == "error":
            key = "data_error"
        elif observation_time is None:
            key, color = "status_pending", "status_text"
        else:
            key, color = "updated_at", "status_ok_text"
        text = get_translation(key, config.LANGUAGE)
        if observation_time is not None and key in ("updated_at", "status_offline"):
            text += " · " if key == "status_offline" else " "
            text += datetime.fromtimestamp(observation_time).strftime("%H:%M")
        self.status_label.configure(text=text, text_color=self._get_color(color))

    def exit_fullscreen(self, event=None):
        """Callback to exit fullscreen mode."""
        try:
            logger.info("Attempting to exit fullscreen mode (Escape key pressed)...")
            self.attributes("-fullscreen", False)
            self.overrideredirect(False) # Restore decorations if removed
            self.state('normal')
            # Optionally restore configured size
            # self.geometry(f"{config.APP_WIDTH}x{config.APP_HEIGHT}")
            logger.info("Exited fullscreen mode successfully.")
        except Exception as e:
            logger.error(f"Error encountered while exiting fullscreen mode: {e}")
