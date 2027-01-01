"""Light controller: a down/up button pair driving a bound lamp on its own.

The switch keeps a tracked copy of the lamp state and turns each gesture
into plain On/Off, Move-to-Level and Color Control commands sent from
endpoint 1.
"""

import pytest

from conftest import Device
from zcl_consts import (
    ZCL_CLUSTER_LEVEL_CONTROL,
    ZCL_CLUSTER_ON_OFF,
    ZCL_CLUSTER_ON_OFF_SWITCH_CONFIG,
    ZCL_CMD_LEVEL_MOVE_TO_LEVEL_WITH_ON_OFF,
    ZCL_CMD_ONOFF_OFF,
    ZCL_CMD_ONOFF_ON,
    ZCL_ONOFF_CONFIGURATION_RELAY_MODE_DETACHED,
    ZCL_ONOFF_CONFIGURATION_SWITCH_TYPE_MOMENTARY,
)

ZCL_CLUSTER_COLOR_CONTROL = 0x0300
ZCL_CMD_COLOR_MOVE_TO_COLOR = 0x07
ZCL_CMD_COLOR_MOVE_TO_COLOR_TEMPERATURE = 0x0A

ATTR_ROLE = 0xFF06
ATTR_PROFILE = 0xFF07
ATTR_STATE = 0xFF08

ROLE_DOWN = 1
ROLE_UP = 2
PROFILE_WHITE_FIRST = 0
PROFILE_SYMMETRIC = 1

DOWN = "A0"  # endpoint 1
UP = "A1"  # endpoint 2

OFF = ("off",)
ON = ("on",)

COLOURS = [(25631, 36798), (25264, 10132), (45914, 19615)]


def level(value: int, transition_ds: int) -> tuple:
    return ("level", value, transition_ds)


def white(mireds: int) -> tuple:
    return ("white", mireds)


def colour(idx: int) -> tuple:
    return ("colour",) + COLOURS[idx]


def state(on: bool, lvl: int, is_colour: bool = False, hue: int = 0) -> int:
    return (lvl << 8) | (hue << 2) | (2 if is_colour else 0) | (1 if on else 0)


@pytest.fixture
def device_config() -> str:
    return "StubManufacturer;StubDevice;SA0u;SA1u;RB5;"


class Lamp:
    """Test-side view of what the switch sent and what it believes."""

    def __init__(self, device: Device) -> None:
        self.device = device

    def sent(self) -> list[tuple]:
        """Commands sent since the last call, decoded, in order."""
        # The stub handles a button edge in its main loop after answering
        # the step_time command; one more round trip makes sure that loop
        # iteration has run and its events have been read.
        self.device.status()
        res = []
        for e in self.device.zcl_list_cmds():
            assert e.ep == 1, "lamp commands must come from endpoint 1"
            d = e.data
            if e.cluster == ZCL_CLUSTER_ON_OFF and e.cmd == ZCL_CMD_ONOFF_OFF:
                res.append(OFF)
            elif e.cluster == ZCL_CLUSTER_ON_OFF and e.cmd == ZCL_CMD_ONOFF_ON:
                res.append(ON)
            elif (
                e.cluster == ZCL_CLUSTER_LEVEL_CONTROL
                and e.cmd == ZCL_CMD_LEVEL_MOVE_TO_LEVEL_WITH_ON_OFF
            ):
                assert len(d) == 5
                res.append(level(d[0], d[1] | (d[2] << 8)))
            elif (
                e.cluster == ZCL_CLUSTER_COLOR_CONTROL
                and e.cmd == ZCL_CMD_COLOR_MOVE_TO_COLOR_TEMPERATURE
            ):
                assert len(d) == 6
                res.append(white(d[0] | (d[1] << 8)))
            elif (
                e.cluster == ZCL_CLUSTER_COLOR_CONTROL
                and e.cmd == ZCL_CMD_COLOR_MOVE_TO_COLOR
            ):
                assert len(d) == 8
                res.append(("colour", d[0] | (d[1] << 8), d[2] | (d[3] << 8)))
            else:
                res.append(("other", e.cluster, e.cmd, d.hex()))
        self.device.clear_events()
        return res

    def state(self) -> int:
        return int(
            self.device.read_zigbee_attr(1, ZCL_CLUSTER_ON_OFF_SWITCH_CONFIG, ATTR_STATE)
        )

    def assume(self, on: bool, lvl: int, is_colour: bool = False, hue: int = 0) -> None:
        """Coordinator resync: tell the switch what the lamp is doing."""
        self.device.write_zigbee_attr(
            1, ZCL_CLUSTER_ON_OFF_SWITCH_CONFIG, ATTR_STATE, state(on, lvl, is_colour, hue)
        )
        self.device.clear_events()

    def click(self, pin: str) -> list[tuple]:
        self.device.click_button(pin)
        return self.sent()

    def hold(self, pin: str, ms_after_long_press: int) -> list[tuple]:
        """Press, wait for long press (800 ms) plus the given time, release."""
        self.device.press_button(pin)
        self.device.step_time(800 - 60)  # press_button already stepped 60 ms
        for _ in range(ms_after_long_press // 50):
            self.device.step_time(50)
        self.device.step_time(ms_after_long_press % 50)
        self.device.release_button(pin)
        return self.sent()


def make_lamp(device: Device, profile: int) -> Lamp:
    device.freeze_time()
    for ep, role in ((1, ROLE_DOWN), (2, ROLE_UP)):
        device.zcl_switch_mode_set(ep, ZCL_ONOFF_CONFIGURATION_SWITCH_TYPE_MOMENTARY)
        device.zcl_switch_relay_mode_set(ep, ZCL_ONOFF_CONFIGURATION_RELAY_MODE_DETACHED)
        device.write_zigbee_attr(ep, ZCL_CLUSTER_ON_OFF_SWITCH_CONFIG, ATTR_ROLE, role)
    device.write_zigbee_attr(1, ZCL_CLUSTER_ON_OFF_SWITCH_CONFIG, ATTR_PROFILE, profile)
    device.set_network(1)
    device.clear_events()
    return Lamp(device)


@pytest.fixture
def white_first(device: Device) -> Lamp:
    return make_lamp(device, PROFILE_WHITE_FIRST)


@pytest.fixture
def symmetric(device: Device) -> Lamp:
    return make_lamp(device, PROFILE_SYMMETRIC)


# --- short presses, white-first profile -----------------------------------


def test_down_sends_off_even_when_lamp_is_believed_off(white_first: Lamp):
    """A lamp switched on behind the switch's back can always be turned off."""
    assert white_first.state() == state(False, 254)
    assert white_first.click(DOWN) == [OFF]
    assert white_first.click(DOWN) == [OFF]


def test_white_first_up_steps_off_minimum_full(white_first: Lamp):
    assert white_first.click(UP) == [level(1, 1)]
    assert white_first.state() == state(True, 1)
    assert white_first.click(UP) == [level(254, 1)]
    assert white_first.state() == state(True, 254)
    assert white_first.click(UP) == [level(254, 1)]


def test_white_first_down_steps_full_minimum_off(white_first: Lamp):
    white_first.assume(True, 200)
    assert white_first.click(DOWN) == [level(1, 1)]
    assert white_first.state() == state(True, 1)
    assert white_first.click(DOWN) == [OFF]
    assert white_first.state() == state(False, 1)


def test_white_first_down_from_colour_turns_off(white_first: Lamp):
    white_first.assume(True, 120, is_colour=True)
    assert white_first.click(DOWN) == [OFF]


def test_white_first_up_from_colour_goes_to_white_minimum(white_first: Lamp):
    white_first.assume(True, 1, is_colour=True)
    assert white_first.click(UP) == [white(153), level(1, 1)]
    assert white_first.state() == state(True, 1)
    assert white_first.click(UP) == [level(254, 1)]


def test_up_from_off_keeps_the_mode_it_was_switched_off_in(white_first: Lamp):
    white_first.assume(False, 1, is_colour=True)
    assert white_first.click(UP) == [level(1, 1)]
    assert white_first.state() == state(True, 1, is_colour=True)


# --- short presses, symmetric profile ---------------------------------------


def test_symmetric_down_dims_colour_to_minimum_before_off(symmetric: Lamp):
    symmetric.assume(True, 150, is_colour=True, hue=1)
    assert symmetric.click(DOWN) == [level(1, 1)]
    assert symmetric.click(DOWN) == [OFF]


def test_symmetric_up_from_night_light_goes_to_white_minimum(symmetric: Lamp):
    symmetric.assume(True, 1, is_colour=True, hue=0)
    assert symmetric.click(UP) == [white(159), level(1, 1)]
    assert symmetric.state() == state(True, 1)


def test_symmetric_up_in_other_colour_goes_to_full_brightness(symmetric: Lamp):
    symmetric.assume(True, 1, is_colour=True, hue=2)
    assert symmetric.click(UP) == [level(254, 1)]
    assert symmetric.state() == state(True, 254, is_colour=True, hue=2)


# --- holding a button --------------------------------------------------------


def test_hold_up_from_off_fades_up_and_freezes_on_release(white_first: Lamp):
    sent = white_first.hold(UP, 1000)
    # on at minimum, white, then one timed move across the full range
    assert sent[:3] == [level(1, 0), white(153), level(254, 25)]
    assert len(sent) == 4
    kind, lvl, transition = sent[3]
    assert (kind, transition) == ("level", 0)
    assert 95 <= lvl <= 115  # 1 + ~1.0 s * 102 levels/s
    assert white_first.state() == state(True, lvl)


def test_hold_up_to_the_end_sends_no_stop(white_first: Lamp):
    white_first.assume(True, 200)
    assert white_first.hold(UP, 1500) == [level(254, 5)]
    assert white_first.state() == state(True, 254)


def test_hold_down_freezes_on_release(white_first: Lamp):
    white_first.assume(True, 254)
    sent = white_first.hold(DOWN, 1000)
    assert sent[0] == level(1, 25)
    assert len(sent) == 2
    kind, lvl, transition = sent[1]
    assert (kind, transition) == ("level", 0)
    assert 140 <= lvl <= 160  # 254 - ~1.0 s * 102 levels/s
    assert white_first.state() == state(True, lvl)


def test_hold_down_past_white_minimum_drops_to_night_light(white_first: Lamp):
    white_first.assume(True, 103)  # 1.0 s to minimum
    assert white_first.hold(DOWN, 1000 + 600 + 200) == [level(1, 10), colour(0)]
    assert white_first.state() == state(True, 1, is_colour=True, hue=0)


def test_hold_down_released_at_minimum_stays_white(white_first: Lamp):
    white_first.assume(True, 103)
    assert white_first.hold(DOWN, 1000 + 300) == [level(1, 10)]
    assert white_first.state() == state(True, 1)


def test_hold_down_does_nothing_when_off(white_first: Lamp):
    assert white_first.hold(DOWN, 1000) == []


def test_white_first_hold_down_does_nothing_in_colour(white_first: Lamp):
    white_first.assume(True, 1, is_colour=True)
    assert white_first.hold(DOWN, 1000) == []


def test_symmetric_hold_down_in_colour_stops_at_minimum(symmetric: Lamp):
    symmetric.assume(True, 103, is_colour=True, hue=1)
    assert symmetric.hold(DOWN, 1000 + 600 + 400) == [level(1, 10)]
    assert symmetric.state() == state(True, 1, is_colour=True, hue=1)


def test_symmetric_hold_up_from_off_keeps_mode(symmetric: Lamp):
    symmetric.assume(False, 200, is_colour=True, hue=1)
    sent = symmetric.hold(UP, 3000)
    assert sent == [level(1, 0), level(254, 25)]
    assert symmetric.state() == state(True, 254, is_colour=True, hue=1)


def test_hold_never_sends_level_move_or_stop(white_first: Lamp):
    """This lamp freezes on Move/Stop; only Move-to-Level may be used."""
    white_first.assume(True, 100)
    for pin in (UP, DOWN):
        for cmd in white_first.hold(pin, 500):
            assert cmd[0] == "level"


# --- combo -------------------------------------------------------------------


def combo(lamp: Lamp) -> list[tuple]:
    lamp.device.press_button(DOWN)
    lamp.device.press_button(UP)
    lamp.device.release_button(DOWN)
    lamp.device.release_button(UP)
    return lamp.sent()


def test_symmetric_combo_cycles_colours(symmetric: Lamp):
    symmetric.assume(True, 77)
    assert combo(symmetric) == [colour(0)]
    assert combo(symmetric) == [colour(1)]
    assert combo(symmetric) == [colour(2)]
    assert combo(symmetric) == [white(159)]
    assert symmetric.state() == state(True, 77)


def test_symmetric_combo_turns_lamp_on_first(symmetric: Lamp):
    assert combo(symmetric) == [ON, colour(0)]


def test_white_first_combo_does_nothing(white_first: Lamp):
    white_first.assume(True, 77)
    assert combo(white_first) == []


def test_button_still_held_after_combo_is_not_a_gesture(symmetric: Lamp):
    symmetric.assume(True, 77)
    symmetric.device.press_button(DOWN)
    symmetric.device.press_button(UP)
    symmetric.device.release_button(DOWN)
    assert symmetric.sent() == [colour(0)]
    symmetric.device.step_time(2000)  # UP stays held well past long press
    symmetric.device.release_button(UP)
    assert symmetric.sent() == []
    # and the next plain click works again
    assert symmetric.click(UP) == [level(254, 1)]


# --- coexistence with the stock behaviour ------------------------------------


def test_nothing_is_sent_when_not_joined(white_first: Lamp):
    white_first.device.set_network(0)
    assert white_first.click(UP) == []
    assert white_first.hold(UP, 500) == []


def test_role_none_keeps_stock_binding_commands(device: Device):
    device.zcl_switch_mode_set(1, ZCL_ONOFF_CONFIGURATION_SWITCH_TYPE_MOMENTARY)
    device.set_network(1)
    device.clear_events()
    device.click_button(DOWN)
    device.status()
    cmds = device.zcl_list_cmds()
    assert [(c.cluster, c.cmd) for c in cmds] == [(ZCL_CLUSTER_ON_OFF, 0x02)]  # toggle


def test_relay_is_untouched_in_detached_mode(white_first: Lamp):
    before = white_first.device.get_gpio("B5", refresh=True)
    white_first.click(UP)
    white_first.click(DOWN)
    white_first.hold(UP, 500)
    assert white_first.device.get_gpio("B5", refresh=True) == before


def test_role_and_profile_survive_reboot(device: Device, stub_proc, device_config: str):
    from client import StubProc

    make_lamp(device, PROFILE_SYMMETRIC)
    stub_proc.stop()
    with StubProc(device_config=device_config) as proc:
        rebooted = Device(proc)
        read = lambda ep, attr: int(
            rebooted.read_zigbee_attr(ep, ZCL_CLUSTER_ON_OFF_SWITCH_CONFIG, attr)
        )
        assert read(1, ATTR_ROLE) == ROLE_DOWN
        assert read(2, ATTR_ROLE) == ROLE_UP
        assert read(1, ATTR_PROFILE) == PROFILE_SYMMETRIC
        assert read(2, ATTR_PROFILE) == PROFILE_SYMMETRIC
