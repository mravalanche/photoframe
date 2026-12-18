"""Optional, single-consumer GPIO input for Raspberry Pi Inky Impression boards."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from importlib import import_module
from threading import Event, Thread
from time import monotonic_ns
from typing import Any


def _request_buttons(pins: tuple[int, ...]) -> tuple[Any, dict[int, str]]:
    gpiod = import_module("gpiod")
    line = import_module("gpiod.line")
    device = import_module("gpiodevice")
    # BCM offsets are specific to the Pi. Other platforms may expose unrelated
    # devices on these lines even if an Inky is connected.
    if not device.platform.get_name().startswith("Raspberry Pi"):
        raise RuntimeError("Inky buttons require Raspberry Pi GPIO")
    chip = device.find_chip_by_label(device.platform.get_gpiochip_labels(), fatal=False)
    if chip is None:
        raise RuntimeError("Raspberry Pi GPIO chip unavailable")
    with chip:
        offsets = [chip.line_offset_from_id(pin) for pin in pins]
        buttons = dict(zip(offsets, "abcd", strict=True))
        # Kernel debounce applies to both transitions. A held switch generates
        # only one falling edge and releasing it never dispatches an action.
        settings = gpiod.LineSettings(
            direction=line.Direction.INPUT,
            bias=line.Bias.PULL_UP,
            edge_detection=line.Edge.FALLING,
            debounce_period=timedelta(milliseconds=40),
        )
        request = chip.request_lines(
            consumer="photoframe-buttons", config=dict.fromkeys(offsets, settings)
        )
        return request, buttons


class ButtonListener:
    """Own one GPIO line request for the duration of the application's lifespan."""

    def __init__(
        self,
        pins: tuple[int, ...],
        on_press: Callable[[str], None],
        on_error: Callable[[Exception], None],
    ) -> None:
        self._pins = pins
        self._on_press = on_press
        self._on_error = on_error
        self._stop = Event()
        self._thread: Thread | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running or not self._pins:
            return
        self._stop.clear()
        try:
            request, buttons = _request_buttons(self._pins)
            try:
                self._thread = Thread(
                    target=self._listen,
                    args=(request, buttons),
                    name="photoframe-buttons",
                    daemon=True,
                )
                self._thread.start()
            except Exception:
                request.release()
                raise
        except Exception as exc:
            self._on_error(exc)

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2)

    def _listen(self, request: Any, buttons: dict[int, str]) -> None:
        # gpiod uses the monotonic clock for event timestamps by default.
        # Drop presses that accumulated while the previous action was running.
        ready_after = 0
        try:
            with request:
                while not self._stop.is_set():
                    if not request.wait_edge_events(timeout=0.25):
                        continue
                    for event in request.read_edge_events():
                        if self._stop.is_set():
                            return
                        if event.timestamp_ns <= ready_after:
                            continue
                        try:
                            self._on_press(buttons[event.line_offset])
                        except Exception as exc:
                            self._on_error(exc)
                        ready_after = monotonic_ns()
        except Exception as exc:
            self._on_error(exc)
