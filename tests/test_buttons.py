from datetime import timedelta
from threading import Event
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

from photoframe.buttons import ButtonListener
from photoframe.display import InkyDisplay, discover_inky
from photoframe.models import DeviceSettings, DisplayDriver

PINS = (5, 6, 16, 24)


@pytest.mark.parametrize(
    ("driver", "pins"),
    [
        ("inky.inky_uc8159", PINS),
        ("inky.inky_ac073tc1a", PINS),
        ("inky.inky_e640", PINS),
        ("inky.inky_e673", PINS),
        ("inky.inky_el133uf1", (5, 6, 25, 24)),
        ("inky.phat", ()),
        ("inky.what", ()),
        ("inky.inky_jd79668", ()),
        ("inky.unknown", ()),
    ],
)
def test_button_wiring_uses_detected_driver_only(monkeypatch, driver, pins):
    panel = type(
        "Inky", (), {"__module__": driver, "resolution": (800, 480), "name": "Inky Impression"}
    )()
    monkeypatch.setattr(
        "photoframe.display.import_module", lambda _: SimpleNamespace(auto=lambda **_: panel)
    )
    profile = InkyDisplay.autodetect().profile
    assert profile.button_pins == pins
    assert profile.supports_buttons == bool(pins)


@pytest.mark.parametrize("driver", [DisplayDriver.MOCK, DisplayDriver.INKY])
def test_manual_and_mock_profiles_never_claim_pins(monkeypatch, driver):
    settings = DeviceSettings(
        display_driver=driver,
        display_width_px=800,
        display_height_px=480,
        display_model="Inky Impression",
        display_detected=True,
    )
    monkeypatch.setattr("photoframe.display.import_module", Mock(side_effect=ImportError))
    gpio_import = Mock()
    monkeypatch.setattr("photoframe.buttons.import_module", gpio_import)
    _, profile = discover_inky(settings)
    assert not profile.supports_buttons
    listener = ButtonListener(profile.button_pins, Mock(), Mock())
    listener.start()
    listener.stop()
    gpio_import.assert_not_called()


@pytest.fixture
def gpio(monkeypatch):
    device = MagicMock()
    device.platform.get_name.return_value = "Raspberry Pi Zero 2 W"
    chip = device.find_chip_by_label.return_value
    chip.line_offset_from_id.side_effect = lambda pin: pin + 100
    request = chip.request_lines.return_value
    gpiod = Mock()
    line = Mock()
    modules = {"gpiod": gpiod, "gpiod.line": line, "gpiodevice": device}
    monkeypatch.setattr("photoframe.buttons.import_module", modules.__getitem__)
    return SimpleNamespace(device=device, chip=chip, request=request, gpiod=gpiod, line=line)


def test_debounced_presses_drop_backlog_and_continue_after_action_failure(monkeypatch, gpio):
    pressed = []
    errors = []
    done = Event()

    def press(button):
        pressed.append(button)
        if button == "a":
            raise RuntimeError("render busy")
        if button == "d":
            done.set()

    events = [
        SimpleNamespace(line_offset=105, timestamp_ns=1),
        SimpleNamespace(line_offset=106, timestamp_ns=2),  # queued during A
        SimpleNamespace(line_offset=106, timestamp_ns=11),
        SimpleNamespace(line_offset=125, timestamp_ns=21),
        SimpleNamespace(line_offset=124, timestamp_ns=31),
    ]
    monkeypatch.setattr("photoframe.buttons.monotonic_ns", Mock(side_effect=[10, 20, 30, 40]))
    gpio.request.read_edge_events.return_value = events
    idle = Event()
    gpio.request.wait_edge_events.side_effect = lambda timeout: (
        not done.is_set() or idle.wait(timeout)
    )
    listener = ButtonListener((5, 6, 25, 24), press, errors.append)
    listener.start()
    try:
        assert done.wait(timeout=2)
        assert listener.running
        listener.start()
        gpio.gpiod.LineSettings.assert_called_once_with(
            direction=gpio.line.Direction.INPUT,
            bias=gpio.line.Bias.PULL_UP,
            edge_detection=gpio.line.Edge.FALLING,
            debounce_period=timedelta(milliseconds=40),
        )
        gpio.chip.request_lines.assert_called_once_with(
            consumer="photoframe-buttons",
            config=dict.fromkeys((105, 106, 125, 124), gpio.gpiod.LineSettings.return_value),
        )
        assert pressed == list("abcd")
        assert len(errors) == 1 and isinstance(errors[0], RuntimeError)
    finally:
        listener.stop()
    listener.stop()
    assert not listener.running
    gpio.chip.__exit__.assert_called_once()
    gpio.request.__exit__.assert_called_once()


@pytest.mark.parametrize("failure", ["missing", "unsupported", "unavailable", "busy"])
def test_gpio_start_failure_is_nonfatal(monkeypatch, gpio, failure):
    if failure == "missing":
        monkeypatch.setattr("photoframe.buttons.import_module", Mock(side_effect=ImportError))
    elif failure == "unsupported":
        gpio.device.platform.get_name.return_value = "Other board"
    elif failure == "unavailable":
        gpio.device.find_chip_by_label.return_value = None
    else:
        gpio.chip.request_lines.side_effect = OSError("busy")
    errors = []
    listener = ButtonListener(PINS, Mock(), errors.append)
    listener.start()
    listener.stop()
    assert not listener.running
    assert len(errors) == 1
    if failure == "busy":
        gpio.chip.__exit__.assert_called_once()
    else:
        gpio.chip.request_lines.assert_not_called()


def test_gpio_read_error_releases_inputs(gpio):
    gpio.request.wait_edge_events.side_effect = OSError("device gone")
    failed = Event()
    listener = ButtonListener(PINS, Mock(), lambda _: failed.set())
    listener.start()
    assert failed.wait(timeout=2)
    listener.stop()
    assert not listener.running
    gpio.request.__exit__.assert_called_once()
