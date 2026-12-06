import pytest

from client import StubProc
from conftest import Device
from zcl_consts import (
    ZCL_ATTR_MULTISTATE_INPUT_PRESENT_VALUE,
    ZCL_CLUSTER_LEVEL_CONTROL,
    ZCL_CLUSTER_MULTISTATE_INPUT_BASIC,
    ZCL_ONOFF_CONFIGURATION_SWITCH_TYPE_MOMENTARY,
)

MULTISTATE_NOT_PRESSED = 0
MULTISTATE_PRESS = 1
MULTISTATE_LONG_PRESS = 2
MULTISTATE_COMBO_PRESS = 5


@pytest.fixture
def device_config() -> str:
    return "StubManufacturer;StubDevice;SA0u;SA1u;"


@pytest.fixture
def button_pins() -> list[str]:
    return ["A0", "A1"]


@pytest.fixture
def momentary_device(device: Device) -> Device:
    device.zcl_switch_mode_set(1, ZCL_ONOFF_CONFIGURATION_SWITCH_TYPE_MOMENTARY)
    device.zcl_switch_mode_set(2, ZCL_ONOFF_CONFIGURATION_SWITCH_TYPE_MOMENTARY)
    return device


def multistate(device: Device, endpoint: int) -> int:
    return int(device.zcl_switch_get_multistate_value(endpoint))


def test_simultaneous_tap_reports_combo_on_both_endpoints(
    momentary_device: Device, button_pins: list[str]
):
    """Pressing both buttons together reports combo_press on both switch endpoints."""
    momentary_device.press_button(button_pins[0])
    assert multistate(momentary_device, 1) == MULTISTATE_PRESS

    momentary_device.press_button(button_pins[1])
    assert multistate(momentary_device, 1) == MULTISTATE_COMBO_PRESS
    assert multistate(momentary_device, 2) == MULTISTATE_COMBO_PRESS

    momentary_device.release_button(button_pins[0])
    momentary_device.release_button(button_pins[1])
    assert multistate(momentary_device, 1) == MULTISTATE_NOT_PRESSED
    assert multistate(momentary_device, 2) == MULTISTATE_NOT_PRESSED


def test_combo_forms_while_already_long_pressed(
    momentary_device: Device, button_pins: list[str]
):
    """Pressing the second button while the first is already long-pressed still forms a combo."""
    momentary_device.press_button(button_pins[0])
    momentary_device.step_time(1000)  # past long_press_duration_ms (800)
    assert multistate(momentary_device, 1) == MULTISTATE_LONG_PRESS

    momentary_device.press_button(button_pins[1])
    assert multistate(momentary_device, 1) == MULTISTATE_COMBO_PRESS
    assert multistate(momentary_device, 2) == MULTISTATE_COMBO_PRESS

    momentary_device.release_button(button_pins[0])
    momentary_device.release_button(button_pins[1])


def test_releasing_one_button_resumes_sibling_reporting(
    momentary_device: Device, button_pins: list[str]
):
    """Releasing one half of a combo while the other stays held resumes its own reporting."""
    momentary_device.press_button(button_pins[0])
    momentary_device.press_button(button_pins[1])
    assert multistate(momentary_device, 1) == MULTISTATE_COMBO_PRESS
    assert multistate(momentary_device, 2) == MULTISTATE_COMBO_PRESS

    # Release button 0 only; button 1 stays physically held.
    momentary_device.release_button(button_pins[0])
    assert multistate(momentary_device, 1) == MULTISTATE_NOT_PRESSED
    # Button 1 has no release edge of its own, but must resume reporting its
    # real (still-pressed) state rather than being stuck on combo_press.
    assert multistate(momentary_device, 2) == MULTISTATE_PRESS

    momentary_device.release_button(button_pins[1])
    assert multistate(momentary_device, 2) == MULTISTATE_NOT_PRESSED


def test_held_combo_does_not_emit_level_move(
    momentary_device: Device, button_pins: list[str]
):
    """A combo held well past long_press_duration must not trigger level-move binding commands."""
    momentary_device.set_network(1)
    momentary_device.clear_events()

    momentary_device.press_button(button_pins[0])
    momentary_device.press_button(button_pins[1])
    assert multistate(momentary_device, 1) == MULTISTATE_COMBO_PRESS

    momentary_device.step_time(2000)  # well past long_press_duration_ms

    assert momentary_device.zcl_list_cmds(cluster=ZCL_CLUSTER_LEVEL_CONTROL) == []
    # combo_press must still be the reported state, not overwritten by a
    # delayed long_press firing on either button's own timer.
    assert multistate(momentary_device, 1) == MULTISTATE_COMBO_PRESS
    assert multistate(momentary_device, 2) == MULTISTATE_COMBO_PRESS

    momentary_device.release_button(button_pins[0])
    momentary_device.release_button(button_pins[1])


def test_single_button_press_unaffected_by_combo_logic(
    momentary_device: Device, button_pins: list[str]
):
    """A lone button press/long-press still behaves exactly as before (no sibling pressed)."""
    momentary_device.press_button(button_pins[0])
    assert multistate(momentary_device, 1) == MULTISTATE_PRESS

    momentary_device.step_time(1000)
    assert multistate(momentary_device, 1) == MULTISTATE_LONG_PRESS

    momentary_device.release_button(button_pins[0])
    assert multistate(momentary_device, 1) == MULTISTATE_NOT_PRESSED
    # Sibling was never touched, must stay idle throughout.
    assert multistate(momentary_device, 2) == MULTISTATE_NOT_PRESSED


def test_heartbeat_repeats_attribute_report_while_held(
    momentary_device: Device, button_pins: list[str]
):
    """While a button is held past long_press, the present-value attribute keeps
    being re-reported roughly every held_tick_interval_ms (150ms), not just once."""
    momentary_device.clear_events()
    momentary_device.press_button(button_pins[0])
    momentary_device.step_time(1000)  # enters long_press partway through

    def attr_change_count() -> int:
        return sum(
            1
            for e in momentary_device._events
            if e.kind == "zcl_attr_change"
            and int(e.payload["ep"]) == 1
            and int(e.payload["cluster"], 16) == ZCL_CLUSTER_MULTISTATE_INPUT_BASIC
            and int(e.payload["attr"], 16) == ZCL_ATTR_MULTISTATE_INPUT_PRESENT_VALUE
        )

    count_at_1s = attr_change_count()
    assert count_at_1s >= 1  # at least the long_press transition itself

    momentary_device.step_time(1000)  # hold for another second
    count_at_2s = attr_change_count()
    # Heartbeat must have produced additional reports beyond the single
    # press/long_press transition events.
    assert count_at_2s > count_at_1s

    momentary_device.release_button(button_pins[0])


def test_three_switch_combo_joins_and_unwinds_pairwise(button_pins: list[str]):
    """With 3 switches, a third button pressed while two are already combo'd joins
    the combo too; releasing any one member ends the combo for all remaining
    held buttons, each resuming its own solo press/long_press reporting."""
    proc = StubProc(device_config="StubManufacturer;StubDevice;SA0u;SA1u;SA2u;").start()
    try:
        device = Device(proc)
        for ep in (1, 2, 3):
            device.zcl_switch_mode_set(ep, ZCL_ONOFF_CONFIGURATION_SWITCH_TYPE_MOMENTARY)

        device.press_button("A0")
        device.press_button("A1")
        assert multistate(device, 1) == MULTISTATE_COMBO_PRESS
        assert multistate(device, 2) == MULTISTATE_COMBO_PRESS
        assert multistate(device, 3) == MULTISTATE_NOT_PRESSED

        device.press_button("A2")
        # A2 finds A0 still physically pressed, so it joins the same combo.
        assert multistate(device, 1) == MULTISTATE_COMBO_PRESS
        assert multistate(device, 2) == MULTISTATE_COMBO_PRESS
        assert multistate(device, 3) == MULTISTATE_COMBO_PRESS

        # Releasing any one member ends the combo for everyone still held;
        # A1/A2 have no release edge of their own, so they must resume their
        # real (still-pressed) solo state instead of staying on combo_press.
        device.release_button("A0")
        assert multistate(device, 1) == MULTISTATE_NOT_PRESSED
        assert multistate(device, 2) == MULTISTATE_PRESS
        assert multistate(device, 3) == MULTISTATE_PRESS

        device.release_button("A1")
        device.release_button("A2")
        assert multistate(device, 2) == MULTISTATE_NOT_PRESSED
        assert multistate(device, 3) == MULTISTATE_NOT_PRESSED
    finally:
        proc.stop()
