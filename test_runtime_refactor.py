"""Regression tests for runtime lifecycle and IMS forecast caching."""

import json
import logging
import os
import socket
import subprocess
import sys
import threading
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import Mock, patch

import pytest

from weather_display import config, main as main_module
from weather_display.main import WeatherDisplayApp
from weather_display.services.ims_forecast import IMSCityForecast
from weather_display.services.time_service import TimeService
from weather_display.utils.helpers import check_internet_connection


class _FakeWindow:
    def __init__(self) -> None:
        self.cancelled: list[str] = []
        self.destroyed = False
        self.status_updates: list[tuple[bool, str | None, float | None]] = []
        self.time_updates: list[str] = []
        self.date_updates: list[str] = []
        self.scheduled_callbacks: dict[str, Any] = {}
        self._next_job_id = 0
        self.mainloop_calls = 0

    def after_cancel(self, job_id: str) -> None:
        self.cancelled.append(job_id)
        self.scheduled_callbacks.pop(job_id, None)

    def after(self, _delay: int, callback: Any) -> str:
        self._next_job_id += 1
        job_id = f"job-{self._next_job_id}"
        if _delay == 0:
            callback()
        else:
            self.scheduled_callbacks[job_id] = callback
        return job_id

    def run_scheduled_callbacks(self) -> None:
        for job_id in list(self.scheduled_callbacks):
            callback = self.scheduled_callbacks.pop(job_id)
            callback()

    def update_time(self, value: str) -> None:
        self.time_updates.append(value)

    def update_date(self, value: str) -> None:
        self.date_updates.append(value)

    def mainloop(self) -> None:
        self.mainloop_calls += 1

    def winfo_exists(self) -> bool:
        return True

    def destroy(self) -> None:
        self.destroyed = True

    def update_status_indicators(
        self,
        connection_status: bool,
        api_status: str | None,
        last_success_time: float | None,
    ) -> None:
        self.status_updates.append((connection_status, api_status, last_success_time))


class _DeferredWindow(_FakeWindow):
    def __init__(self) -> None:
        super().__init__()
        self.callbacks: list[Any] = []
        self.first_callback_waiting = threading.Event()
        self.release_first_callback = threading.Event()
        self._after_calls = 0

    def after(self, _delay: int, callback: Any) -> str:
        self._after_calls += 1
        if self._after_calls == 1:
            self.first_callback_waiting.set()
            self.release_first_callback.wait(timeout=1)
        self.callbacks.append(callback)
        return "job-id"

    def run_scheduled_callbacks(self) -> None:
        for callback in self.callbacks:
            callback()


def _controller_for_status_tests() -> WeatherDisplayApp:
    app = object.__new__(WeatherDisplayApp)
    app.app_window = cast(Any, _FakeWindow())
    app.last_connection_status = True
    app.last_forecast_success_time = 123.0
    app._current_api_status = None
    app._forecast_api_status = None
    app._status_lock = threading.Lock()
    app._stop_event = threading.Event()
    app._current_update_lock = threading.Lock()
    app._forecast_update_lock = threading.Lock()
    app._connection_status_initialized = True
    app.time_service = TimeService()
    return app


def test_time_update_publishes_values_and_reschedules_when_running() -> None:
    app = _controller_for_status_tests()
    app.running = True
    app._time_update_job_id = None
    app.app_window.update_time = Mock()
    app.app_window.update_date = Mock()
    with patch(
        "weather_display.main.TimeService.get_current_datetime",
        return_value=("08:09:10", "Friday, 4 July 2026"),
    ):
        app._update_time_and_date()
    app.app_window.update_time.assert_called_once_with("08:09:10")
    app.app_window.update_date.assert_called_once_with("Friday, 4 July 2026")
    assert app._time_update_job_id == "job-1"


def test_windowed_start_schedules_initial_updates_before_the_main_loop() -> None:
    app = _controller_for_status_tests()
    app.running = False
    app.headless = False
    app.ims_weather = cast(Any, object())
    app.ims_forecast = cast(Any, object())
    app._update_threads = []
    events: list[str] = []
    window = cast(_FakeWindow, app.app_window)
    window.mainloop = Mock(side_effect=lambda: events.append("mainloop"))

    with (
        patch.object(app, "_start_update_threads", side_effect=lambda: events.append("threads")),
        patch.object(app, "_update_time_and_date", side_effect=lambda: events.append("time")),
        patch.object(app, "_start_one_off_update", side_effect=lambda _target, name: events.append(name)),
        patch("weather_display.main.signal.signal") as register_signal,
        patch.object(app, "stop") as stop,
    ):
        app.start()

    assert events == [
        "time",
        "threads",
        "IMSInitialUpdate",
        "IMSForecastInitialUpdate",
        "mainloop",
    ]
    assert register_signal.call_count == 2
    window.mainloop.assert_called_once_with()
    stop.assert_called_once_with()


def test_time_service_failure_reschedules_the_next_update() -> None:
    app = _controller_for_status_tests()
    app.running = True
    app._time_update_job_id = None
    app.time_service = SimpleNamespace(
        get_current_datetime=Mock(side_effect=RuntimeError("clock unavailable"))
    )

    app._update_time_and_date()

    window = cast(_FakeWindow, app.app_window)
    assert len(window.scheduled_callbacks) == 1
    assert app._time_update_job_id == "job-1"


def test_cancel_time_update_cancels_the_registered_callback() -> None:
    app = _controller_for_status_tests()
    app.running = True
    app._time_update_job_id = None
    app.time_service = SimpleNamespace(
        get_current_datetime=Mock(return_value=("08:09:10", "Friday, 4 July 2026"))
    )

    app._update_time_and_date()
    window = cast(_FakeWindow, app.app_window)

    app._cancel_time_update()
    window.run_scheduled_callbacks()

    assert window.cancelled == ["job-1"]
    assert app._time_update_job_id is None
    assert window.time_updates == ["08:09:10"]


def test_thread_creation_failure_does_not_start_a_one_off_update() -> None:
    app = _controller_for_status_tests()
    app._update_threads = []

    with (
        patch("weather_display.main.threading.Thread", side_effect=RuntimeError("no thread")),
        pytest.raises(RuntimeError, match="no thread"),
    ):
        app._start_one_off_update(lambda: None, "TestUpdate")

    assert app._update_threads == []


def test_status_priority_reports_error_over_offline_and_ok() -> None:
    app = _controller_for_status_tests()
    app._record_api_status("current", "ok")
    app._record_api_status("forecast", "offline")
    assert app._combined_api_status() == "offline"

    app._record_api_status("current", "error")
    assert app._combined_api_status() == "error"


def test_default_log_file_is_outside_project_tree() -> None:
    assert not config.LOG_FILE_PATH.is_relative_to(config.PROJECT_ROOT)
    assert config.LOG_FILE_PATH.name == "weather_display.log"
    assert config.LOG_FILE_PATH.parent.name == "weather_display"


def test_log_file_respects_xdg_state_home(tmp_path: Path) -> None:
    script = "from weather_display import config; print(config.LOG_FILE_PATH)"

    result = subprocess.run(
        [sys.executable, "-c", script],
        check=True,
        capture_output=True,
        env={"XDG_STATE_HOME": str(tmp_path)},
        text=True,
    )

    assert Path(result.stdout.strip()) == tmp_path / "weather_display" / "weather_display.log"


def test_importing_main_preserves_root_logging_configuration(tmp_path: Path) -> None:
    script = """
import logging
marker = logging.NullHandler()
root = logging.getLogger()
root.handlers = [marker]
import weather_display.main
print(marker in root.handlers)
"""
    env = os.environ.copy()
    env["XDG_STATE_HOME"] = str(tmp_path)

    result = subprocess.run(
        [sys.executable, "-c", script],
        check=True,
        capture_output=True,
        env=env,
        text=True,
    )

    assert result.stdout.splitlines()[-1] == "True"
    assert not (tmp_path / "weather_display" / "weather_display.log").exists()


def test_connection_check_does_not_change_default_socket_timeout() -> None:
    original_timeout = socket.getdefaulttimeout()

    with patch("weather_display.utils.helpers.socket.create_connection") as connect:
        assert check_internet_connection("example.test", 443, timeout=7)

    connect.assert_called_once_with(("example.test", 443), timeout=7)
    assert socket.getdefaulttimeout() == original_timeout


def test_default_forecast_cache_is_outside_project_tree() -> None:
    assert not config.IMS_FORECAST_CACHE_PATH.is_relative_to(config.PROJECT_ROOT)
    assert config.IMS_FORECAST_CACHE_PATH.name == "forecast_cache.json"
    assert config.IMS_FORECAST_CACHE_PATH.parent.name == "weather_display"


def test_forecast_cache_respects_xdg_state_home(tmp_path: Path) -> None:
    script = "from weather_display import config; print(config.IMS_FORECAST_CACHE_PATH)"
    env = os.environ.copy()
    env["XDG_STATE_HOME"] = str(tmp_path)

    result = subprocess.run(
        [sys.executable, "-c", script],
        check=True,
        capture_output=True,
        env=env,
        text=True,
    )

    assert Path(result.stdout.strip()) == (
        tmp_path / "weather_display" / "forecast_cache.json"
    )


@pytest.mark.parametrize("xdg_state_home", ["", "relative-state"])
def test_forecast_cache_rejects_invalid_xdg_state_home(xdg_state_home: str) -> None:
    script = "from weather_display import config; print(config.IMS_FORECAST_CACHE_PATH)"
    env = os.environ.copy()
    env["XDG_STATE_HOME"] = xdg_state_home

    result = subprocess.run(
        [sys.executable, "-c", script],
        check=True,
        capture_output=True,
        env=env,
        text=True,
    )

    assert Path(result.stdout.strip()) == (
        Path.home() / ".local" / "state" / "weather_display" / "forecast_cache.json"
    )


def test_signal_shutdown_runs_cleanup_even_when_signal_flips_running() -> None:
    app = object.__new__(WeatherDisplayApp)
    app.running = True
    app.app_window = cast(Any, _FakeWindow())
    app._time_update_job_id = "clock-job"
    app._update_threads = []

    with patch("weather_display.main.time.sleep"), pytest.raises(SystemExit):
        app._handle_signal(15, None)

    assert app.running is False
    assert app._time_update_job_id is None
    assert app.app_window is None


def test_forecast_uses_persistent_cache_when_offline(tmp_path: Path) -> None:
    cache_path = tmp_path / "forecast.json"
    payload = _city_payload(date.today().isoformat())

    client = IMSCityForecast(location_id=18, cache_path=cache_path)
    with patch("weather_display.services.ims_forecast.requests.get") as get:
        get.return_value.status_code = 200
        get.return_value.json.return_value = payload
        get.return_value.raise_for_status.return_value = None

        result = client.fetch_payload(force_refresh=True)

    assert result["api_status"] == "ok"
    assert cache_path.exists()

    offline_client = IMSCityForecast(location_id=18, cache_path=cache_path)
    with patch.object(offline_client, "_request_payload", side_effect=OSError("offline")):
        offline_result = offline_client.fetch_payload(force_refresh=True)

    assert offline_result["api_status"] == "offline"
    assert offline_result["cache_hit"] is True
    assert offline_result["data"] == payload

    cached_json = json.loads(cache_path.read_text(encoding="utf-8"))
    assert cached_json["payload"]["data"]["title"] == "Hadera"


def test_valid_forecast_cache_does_not_report_fresh_startup_offline(tmp_path: Path) -> None:
    cache_path = tmp_path / "forecast.json"
    payload = _city_payload(date.today().isoformat())
    cache_data = {"timestamp": 9999999999.0, "payload": payload}
    cache_path.write_text(json.dumps(cache_data), encoding="utf-8")

    client = IMSCityForecast(location_id=18, cache_path=cache_path)
    result = client.fetch_payload(force_refresh=False)

    assert result["cache_hit"] is True
    assert result["api_status"] == "ok"
    assert result["connection_status"] is None


def test_forecast_fetch_reports_ok_when_cache_write_fails(tmp_path: Path) -> None:
    cache_path = tmp_path / "missing" / "forecast.json"
    payload = _city_payload(date.today().isoformat())

    client = IMSCityForecast(location_id=18, cache_path=cache_path)
    with (
        patch.object(client, "_request_payload", return_value=payload),
        patch.object(client.cache, "store", side_effect=OSError("read only")),
    ):
        result = client.fetch_payload(force_refresh=True)

    assert result["data"] == payload
    assert result["api_status"] == "ok"
    assert result["connection_status"] is True
    assert result["cache_hit"] is False


def test_forecast_accepts_string_cache_path(tmp_path: Path) -> None:
    cache_path = tmp_path / "forecast.json"

    client = IMSCityForecast(location_id=18, cache_path=str(cache_path))

    assert client.cache.path == cache_path


def test_main_starts_app_when_network_is_unavailable() -> None:
    fake_app = SimpleNamespace(running=False, start=lambda: None, stop=lambda: None)
    args = SimpleNamespace(mock=False, windowed=False, headless=True)

    with (
        patch.object(main_module, "configure_logging"),
        patch.object(main_module, "parse_arguments", return_value=args),
        patch.object(main_module.config, "USE_MOCK_DATA", False),
        patch.object(main_module, "check_internet_connection") as connection_check,
        patch.object(main_module, "WeatherDisplayApp", return_value=fake_app) as app_class,
    ):
        main_module.main()

    app_class.assert_called_once_with(headless=True)
    connection_check.assert_not_called()


def test_headless_start_launches_initial_data_workers_before_waiting() -> None:
    app = object.__new__(WeatherDisplayApp)
    app.running = False
    app.headless = True
    app.app_window = None
    app.ims_weather = cast(Any, object())
    app.ims_forecast = cast(Any, object())
    app._update_threads = []
    app._stop_event = threading.Event()

    calls: list[str] = []

    with (
        patch.object(app, "_start_update_threads", side_effect=lambda: calls.append("threads")),
        patch.object(app, "_start_one_off_update", side_effect=lambda _target, name: calls.append(name)),
        patch.object(app, "_sleep_until_stop", side_effect=lambda _seconds: False),
        patch("weather_display.main.signal.signal"),
        patch("weather_display.main.time.sleep", side_effect=lambda _seconds: setattr(app, "running", False)),
    ):
        app.start()

    assert calls == ["threads", "IMSInitialUpdate", "IMSForecastInitialUpdate"]


def test_weather_update_exception_updates_status_with_required_arguments() -> None:
    app = _controller_for_status_tests()
    app.ims_weather = cast(
        Any,
        SimpleNamespace(
            fetch_data=lambda: (_ for _ in ()).throw(RuntimeError("boom"))
        ),
    )
    fake_window = cast(_FakeWindow, app.app_window)
    app.headless = False

    app._update_weather()

    assert fake_window.status_updates == [(True, "error", 123.0)]
    assert app.last_connection_status is True


def test_current_success_does_not_hide_forecast_failure() -> None:
    app = _controller_for_status_tests()

    app._record_api_status("forecast", "offline")
    app._record_api_status("current", "ok")
    app._schedule_status_update()

    window = cast(_FakeWindow, app.app_window)
    assert window.status_updates[-1] == (True, "offline", 123.0)


def test_delayed_status_callback_reads_latest_combined_status() -> None:
    app = _controller_for_status_tests()
    window = _DeferredWindow()
    app.app_window = cast(Any, window)
    app._record_api_status("current", "ok")

    older_update = threading.Thread(target=app._schedule_status_update)
    older_update.start()
    assert window.first_callback_waiting.wait(timeout=1)

    app._record_api_status("forecast", "offline")
    app._schedule_status_update()
    window.release_first_callback.set()
    older_update.join(timeout=1)
    assert not older_update.is_alive()

    window.run_scheduled_callbacks()

    assert window.status_updates[-1] == (True, "offline", 123.0)


def test_weather_failure_does_not_overwrite_monitor_connectivity() -> None:
    app = _controller_for_status_tests()
    app.app_window = None
    app.ims_weather = cast(Any, SimpleNamespace(fetch_data=lambda: False))
    app.headless = True

    app._update_weather()

    assert app.last_connection_status is True


def test_forecast_failure_does_not_overwrite_monitor_connectivity() -> None:
    app = _controller_for_status_tests()
    app.app_window = None
    app.ims_forecast = cast(
        Any,
        SimpleNamespace(
            get_forecast=lambda force_refresh: {
                "data": [],
                "connection_status": False,
                "api_status": "offline",
                "cache_hit": True,
            }
        ),
    )
    app.headless = True

    app._update_forecast_data()

    assert app.last_connection_status is True


def test_cached_forecast_logs_unknown_service_connectivity(
    caplog: pytest.LogCaptureFixture,
) -> None:
    app = _controller_for_status_tests()
    app.app_window = None
    app.ims_forecast = cast(
        Any,
        SimpleNamespace(
            get_forecast=lambda force_refresh: {
                "data": [],
                "connection_status": None,
                "api_status": "ok",
                "cache_hit": True,
            }
        ),
    )
    app.headless = True

    with caplog.at_level(logging.INFO, logger=main_module.logger.name):
        app._update_forecast_data(force_refresh=False)

    messages = [record.getMessage() for record in caplog.records]
    assert "IMS forecast update status: API=ok, Connection=None, Forecast days=0" in messages
    assert "  Overall Status: API=ok, Connection=None" in messages


def _city_payload(date: str) -> dict[str, Any]:
    return {
        "data": {
            "title": "Hadera",
            "analysis": {
                "temperature": "26",
                "relative_humidity": "70",
                "weather_code": "1230",
            },
            "weather_codes": {
                "1230": {"desc_en": "Cloudy", "desc": "Cloudy"},
            },
            "forecast_data": {
                date: {
                    "daily": {
                        "forecast_date": date,
                        "maximum_temperature": "30",
                        "minimum_temperature": "23",
                        "weather_code": "1230",
                    }
                }
            },
        }
    }


def test_forecast_retries_until_recovered_then_resumes_normal_interval(monkeypatch):
    monkeypatch.setattr(config, "IMS_FORECAST_UPDATE_INTERVAL_MINUTES", 120)
    app = _controller_for_status_tests()
    app.running = True
    app.headless = True
    app.app_window = None
    app.ims_forecast = Mock()
    elapsed = 0
    attempts = []
    statuses = iter(("error", "offline", "ok", "ok"))

    def wait(seconds):
        nonlocal elapsed
        elapsed += seconds
        return elapsed <= 140 * 60

    def fetch(force_refresh):
        attempts.append((elapsed, force_refresh))
        return {"api_status": next(statuses)}

    app.ims_forecast.get_forecast.side_effect = fetch
    with patch.object(app, "_sleep_until_stop", side_effect=wait), patch.object(
        main_module.time, "monotonic", side_effect=lambda: elapsed
    ):
        app._initial_forecast_update()
        app._forecast_update_loop()
    assert attempts == [(0, False), (600, True), (1200, True), (8400, True)]


def test_midnight_rebuilds_rows_from_cache_without_network(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "USE_MOCK_DATA", False)
    app = _controller_for_status_tests()
    app.running = True
    app.app_window = Mock()
    app.ims_forecast = IMSCityForecast(cache_path=tmp_path / "cache.json")
    dates = ["2026-12-11", "2026-12-12", "2026-12-13", "2026-12-14"]
    payload = _city_payload(dates[0])
    payload["data"]["forecast_data"] = {
        day: {"daily": {"maximum_temperature": "20"}} for day in dates
    }
    app.ims_forecast.cache.payload = payload
    app._forecast_api_status = "offline"
    app.time_service = Mock()
    app.time_service.get_current_datetime.side_effect = [
        ("23:59:59", "Friday"), ("00:00:00", "Saturday"), ("00:00:01", "Saturday")
    ]
    with patch("weather_display.services.ims_forecast.date") as clock, patch.object(
        app.ims_forecast, "_request_payload"
    ) as request:
        clock.today.return_value = date(2026, 12, 12)
        for _ in range(3):
            app._update_time_and_date()
    request.assert_not_called()
    app.app_window.update_forecast.assert_called_once()
    rows = app.app_window.update_forecast.call_args.args[0]["data"]
    assert [row["date"] for row in rows] == dates[1:]
    assert app._forecast_api_status == "offline"


def test_connection_probe_uses_ims_https_port():
    with patch.object(socket, "create_connection") as connect:
        assert check_internet_connection()
    connect.assert_called_once_with(("ims.gov.il", 443), timeout=3)
