"""Headless rendering tests for the application window."""

import os
from datetime import date, timedelta
from unittest.mock import Mock, patch

import pytest

from weather_display import config
from weather_display.gui.app_window import AppWindow
from weather_display.utils.localization import get_translation


class _Widget:
    def __init__(self) -> None:
        self.values: dict[str, object] = {}
        self.visible = True

    def grid_remove(self) -> None:
        self.visible = False

    def grid(self) -> None:
        self.visible = True

    def configure(self, **kwargs: object) -> None:
        self.values.update(kwargs)


def _forecast_day_frames() -> list[dict[str, _Widget]]:
    return [
        {
            "frame": _Widget(),
            "day": _Widget(),
            "icon": _Widget(),
            "condition": _Widget(),
            "high": _Widget(),
            "slash": _Widget(),
            "low": _Widget(),
        }
        for _ in range(3)
    ]


def _window_with_labels() -> AppWindow:
    window = object.__new__(AppWindow)
    window.time_label = _Widget()
    window.date_label = _Widget()
    window.temp_title = _Widget()
    window.humidity_title = _Widget()
    window.temp_value = _Widget()
    window.humidity_value = _Widget()
    window.forecast_day_frames = _forecast_day_frames()
    window._forecast_icon_size = config.FORECAST_ICON_SIZE
    window.icon_handler = Mock()
    window.status_label = _Widget()
    window._get_color = Mock(side_effect=lambda key: f"{key}-color")
    return window


def test_update_time_and_single_line_date_on_headless_window() -> None:
    window = _window_with_labels()
    window.update_time("08:09:10")
    with patch.object(config, "LANGUAGE", "en"):
        window.update_date("Friday, 04 July 2026")
    assert window.time_label.values["text"] == "08:09"
    assert window.date_label.values["text"] == "Friday 4 July 2026"
    with patch.object(config, "LANGUAGE", "ru"):
        window.update_date("Четверг, 19 Ноября 2026")
    assert window.date_label.values["text"] == "Четверг 19 ноября 2026"


def test_update_time_and_date_fall_back_to_raw_values_on_malformed_input() -> None:
    window = _window_with_labels()

    window.update_time("not-a-time")
    window.update_date("not a date")

    assert window.time_label.values["text"] == "not-a-time"
    assert window.date_label.values["text"] == "not a date"


def test_update_current_weather_keeps_existing_values_when_data_is_empty() -> None:
    window = _window_with_labels()
    window.temp_value.configure(text="24°C")
    window.humidity_value.configure(text="60%")

    window.update_current_weather({"data": {}})

    assert window.temp_value.values["text"] == "24°C"
    assert window.humidity_value.values["text"] == "60%"


def test_update_forecast_displays_loaded_icon() -> None:
    window = _window_with_labels()
    icon = object()
    window.icon_handler.load_icon.return_value = icon

    with patch("weather_display.gui.app_window.get_day_name", return_value="Saturday"):
        window.update_forecast(
            {
                "data": [
                    {
                        "date": (date.today() + timedelta(days=2)).isoformat(),
                        "max_temp": 28.2,
                        "min_temp": 19.6,
                        "condition": "Clear",
                        "icon_code": 1,
                    }
                ]
            }
        )

    first_day = window.forecast_day_frames[0]
    assert first_day["day"].values["text"] == "Saturday"
    assert first_day["icon"].values == {"image": icon, "text": ""}
    assert first_day["high"].values["text"] == "28°"
    assert first_day["low"].values["text"] == "20°"
    window.icon_handler.load_icon.assert_called_once_with(1, config.FORECAST_ICON_SIZE)


def test_forecast_labels_follow_dates_even_when_today_is_missing() -> None:
    window = _window_with_labels()
    today = date.today()
    days = [{"date": (today + timedelta(days=i)).isoformat()} for i in range(2)]
    with patch.object(config, "LANGUAGE", "ru"):
        window.update_forecast({"data": days})
        first, second, _ = window.forecast_day_frames
        assert first["day"].values["text"] == "Сегодня"
        assert second["day"].values["text"] == "Завтра"
    with patch.object(config, "LANGUAGE", "en"):
        window.update_forecast({"data": days[1:]})
        assert first["day"].values["text"] == "Tomorrow"


def test_update_forecast_hides_missing_icon_and_restores_valid_icon() -> None:
    window = _window_with_labels()
    window.icon_handler.load_icon.return_value = None

    window.update_forecast({"data": [{"icon_code": 99}]})

    assert not window.forecast_day_frames[0]["icon"].visible
    window.icon_handler.load_icon.return_value = object()
    window.update_forecast({"data": [{"icon_code": 1}]})
    assert window.forecast_day_frames[0]["icon"].visible


@pytest.mark.parametrize(
    ("max_temp", "min_temp", "expected"),
    [
        (28.2, 19.6, "28° / 20°"),
        (28.2, None, "28° / --°"),
        (None, 19.6, "--° / 20°"),
        (None, None, None),
    ],
)
def test_update_forecast_displays_each_temperature_range(
    max_temp: float | None, min_temp: float | None, expected: str | None
) -> None:
    window = _window_with_labels()
    window.icon_handler.load_icon.return_value = object()

    window.update_forecast({"data": [{"max_temp": max_temp, "min_temp": min_temp}]})

    not_available = get_translation("not_available", config.LANGUAGE)
    expected_text = expected if expected is not None else not_available
    card = window.forecast_day_frames[0]
    assert "".join(card[key].values["text"] for key in ("high", "slash", "low")) == expected_text


def test_update_forecast_clears_frames_without_forecast_data() -> None:
    window = _window_with_labels()

    window.update_forecast({"data": []})

    not_available = get_translation("not_available", config.LANGUAGE)
    for forecast_day in window.forecast_day_frames:
        assert forecast_day["day"].values["text"] == not_available
        assert not forecast_day["icon"].visible
        assert forecast_day["condition"].values["text"] == ""
        assert all(forecast_day[k].values["text"] == "" for k in ("high", "slash", "low"))


@pytest.mark.parametrize(
    ("language", "connected", "status", "timestamp", "expected"),
    [
        ("en", True, "ok", 1.0, "Updated at 08:09"),
        ("ru", True, "ok", 1.0, "Обновлено в 08:09"),
        ("en", False, "error", 1.0, "Offline · 08:09"),
        ("ru", False, "offline", None, "Офлайн"),
        ("en", True, "mock", None, "Mock"),
        ("en", True, "offline", 1.0, "Forecast offline"),
        ("en", True, "error", 1.0, "Data unavailable"),
        ("en", True, "ok", None, "Pending"),
        ("en", True, None, None, "Pending"),
    ],
)
def test_masthead_status(language, connected, status, timestamp, expected) -> None:
    window = _window_with_labels()
    with (
        patch.object(config, "LANGUAGE", language),
        patch("weather_display.gui.app_window.datetime") as mock_datetime,
    ):
        mock_datetime.fromtimestamp.return_value.strftime.return_value = "08:09"
        window.update_status_indicators(connected, status, timestamp)

    assert window.status_label.values["text"] == expected


def test_update_status_indicators_skips_disabled_status() -> None:
    window = _window_with_labels()
    window.status_label = None
    window.update_status_indicators(True, "ok", 1.0)
    window._get_color.assert_not_called()


def test_apply_fullscreen_falls_back_to_screen_geometry() -> None:
    window = object.__new__(AppWindow)
    window.attributes = Mock(side_effect=RuntimeError("unsupported"))
    window.state = Mock()
    window.geometry = Mock()
    window.winfo_screenwidth = Mock(return_value=1920)
    window.winfo_screenheight = Mock(return_value=1080)

    window._apply_fullscreen()

    window.state.assert_called_once_with("normal")
    window.geometry.assert_called_once_with("1920x1080+0+0")


def test_apply_fullscreen_uses_configured_size_when_fallback_fails() -> None:
    window = object.__new__(AppWindow)
    window.attributes = Mock(side_effect=RuntimeError("unsupported"))
    window.state = Mock(side_effect=RuntimeError("unsupported"))
    window.geometry = Mock()
    window.winfo_screenwidth = Mock(return_value=1920)
    window.winfo_screenheight = Mock(return_value=1080)

    window._apply_fullscreen()

    window.geometry.assert_called_once_with(f"{config.APP_WIDTH}x{config.APP_HEIGHT}")


def test_stale_readings_are_marked_individually_and_recover() -> None:
    window = _window_with_labels()
    window.status_label = None
    data = {"temperature": 27, "humidity": 60}
    with patch.object(config, "LANGUAGE", "en"):
        window.update_current_weather({"data": data, "stale": True, "stale_fields": ["humidity"]})
        assert window.temp_title.values["text"] == "Temperature"
        assert "stale" in window.humidity_title.values["text"].lower()
        window.update_current_weather({"data": data, "stale": False})
        assert window.humidity_title.values["text"] == "Humidity"


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires an X display")
def test_forecast_and_readings_fit_after_window_resize(monkeypatch) -> None:
    monkeypatch.setattr(config, "FULLSCREEN", False)
    monkeypatch.setattr(config, "LANGUAGE", "ru")
    window = AppWindow()
    try:
        window.overrideredirect(True)
        window.update_time("22:08")
        window.update_date("Понедельник, 28 Сентября 2026")
        window.update_current_weather({"data": {"temperature": -12, "humidity": 100}, "stale": True})
        day = {"date": "2026-11-23", "condition": "Partly cloudy, possible rain", "icon_code": 14,
               "min_temp": -12, "max_temp": 24}
        window.update_forecast({"data": [day] * 3})
        card = window.forecast_day_frames[0]
        for size in ("1440x810", "800x480", "1920x1080"):
            window.geometry(f"{size}+8000+8000")
            window.update()
            scale = min(window.winfo_width() / 1440, window.winfo_height() / 810)
            surface = window._enamel
            clock_layers = surface.find_withtag(surface.widget_tag(window.time_label))
            assert len(clock_layers) > 1
            assert surface.itemcget(clock_layers[-1], "text") == "22:08"
            assert surface.itemcget(clock_layers[-1], "fill") == config.ACTIVE_COLORS["accent"]
            center = window.time_label.winfo_x() + window.time_label.winfo_width() / 2
            assert abs(center - window.winfo_width() / 2) <= 1
            assert window.temp_value.winfo_x() + window.temp_value.winfo_width() < window.time_label.winfo_x()
            assert window.time_label.winfo_x() + window.time_label.winfo_width() < window.humidity_value.winfo_x()
            for index, column in enumerate(window.forecast_day_frames):
                frame = column["frame"]
                assert frame.winfo_y() > window.date_label.winfo_rooty() - window.winfo_rooty()
                assert abs(frame.winfo_x() - (.02 + .32 * index) * window.winfo_width()) <= 1
                assert column["icon"].winfo_height() >= round(150 * scale)
                icon = surface.find_withtag(surface.widget_tag(column["icon"]))[-1]
                left, top, right, bottom = surface.bbox(icon)
                assert abs((left + right) / 2 - (frame.winfo_x() + frame.winfo_width() / 2)) < 8 * scale
                assert top >= frame.winfo_y() - 6 * scale
                assert bottom < frame.winfo_y() + column["day"].winfo_y() + 32 * scale
                assert column["condition"].winfo_height() <= 90 * scale + 2
                assert column["high"].cget("text_color") != column["low"].cget("text_color")
            for widget in (window.time_label, window.date_label, window.station_label, window.status_label,
                           window.temp_title, window.temp_value, window.humidity_title, window.humidity_value,
                           card["day"], card["condition"], card["icon"], card["high"], card["low"]):
                label = widget._label
                left, top = label.winfo_rootx(), label.winfo_rooty()
                right, bottom = left + label.winfo_width(), top + label.winfo_height()
                parent = widget
                while parent is not None:
                    x, y = parent.winfo_rootx(), parent.winfo_rooty()
                    left, top = max(left, x), max(top, y)
                    right = min(right, x + parent.winfo_width())
                    bottom = min(bottom, y + parent.winfo_height())
                    parent = parent.master
                assert right - left >= label.winfo_reqwidth(), (size, widget.cget("text"))
                assert bottom - top >= label.winfo_reqheight(), (size, widget.cget("text"))
        window.update_forecast({"data": []})
        window.update()
        assert not card["icon"].winfo_ismapped()
        assert not surface.find_withtag(surface.widget_tag(card["icon"]))
        window.update_forecast({"data": [day]})
        window.update()
        assert card["icon"].winfo_ismapped()
        window.update_status_indicators(False, "offline", None)
        window.update_time("23:41")
        window.update()
        status_face = surface.find_withtag(surface.widget_tag(window.status_label))[-1]
        assert surface.itemcget(status_face, "fill") == config.ACTIVE_COLORS["status_error_text"]
        assert surface.itemcget(surface.find_withtag(surface.widget_tag(window.time_label))[-1], "text") == "23:41"
    finally:
        window.destroy()


def test_status_colors_have_readable_contrast_in_light_mode() -> None:
    def luminance(color: str) -> float:
        rgb = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        linear = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in rgb]
        return sum(channel * weight for channel, weight in zip(linear, (0.2126, 0.7152, 0.0722), strict=True))

    background = luminance(config.COLOR_THEME["background"][1])
    for key in ("status_text", "status_ok_text", "status_error_text"):
        foreground = luminance(config.COLOR_THEME[key][1])
        light, dark = max(background, foreground), min(background, foreground)
        assert (light + 0.05) / (dark + 0.05) >= 4.5
