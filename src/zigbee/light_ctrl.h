#ifndef _LIGHT_CTRL_H_
#define _LIGHT_CTRL_H_

// "Light controller": lets a pair of momentary buttons (one "down", one
// "up") drive a bound colour/CCT lamp directly, without a coordinator in
// the loop. The whole gesture logic (mode stepping, timed dimming, colour
// cycling on combo) runs on the switch, which keeps its own idea of the
// lamp state ("tracked state") instead of reading it from the lamp.
//
// All lamp commands are sent from LIGHT_CTRL_ENDPOINT to the bindings of
// On/Off (0x0006), Level Control (0x0008) and Color Control (0x0300).

#include <stdbool.h>
#include <stdint.h>

#define LIGHT_CTRL_ENDPOINT                 1

// Per-switch role (attribute 0xff06 of the On/Off Switch Configuration
// cluster). NONE keeps the stock behaviour of that switch.
#define LIGHT_CTRL_ROLE_NONE                0
#define LIGHT_CTRL_ROLE_DOWN                1
#define LIGHT_CTRL_ROLE_UP                  2

// Device-wide gesture profile (attribute 0xff07).
//  WHITE_FIRST: white is the main mode, the darkest colour setting is only a
//               "night light" step below white minimum. No combo action.
//  SYMMETRIC:   white and colour behave the same, combo cycles the colours.
#define LIGHT_CTRL_PROFILE_WHITE_FIRST      0
#define LIGHT_CTRL_PROFILE_SYMMETRIC        1

// Tracked lamp state, packed for attribute 0xff08 (uint16, writable so a
// coordinator can resynchronise the switch after the lamp was changed by
// something else):
//   bit 0      lamp is on
//   bit 1      lamp is in colour mode (otherwise white)
//   bits 2..3  colour index (0 = green-yellow, 1 = magenta, 2 = red)
//   bits 8..15 brightness level (1..254)
#define LIGHT_CTRL_STATE_ON                 0x0001
#define LIGHT_CTRL_STATE_COLOUR             0x0002
#define LIGHT_CTRL_STATE_HUE_SHIFT          2
#define LIGHT_CTRL_STATE_HUE_MASK           0x000C
#define LIGHT_CTRL_STATE_LEVEL_SHIFT        8

#define LIGHT_CTRL_LEVEL_MIN                1
#define LIGHT_CTRL_LEVEL_MAX                254
// At or below this level the lamp counts as "at minimum".
#define LIGHT_CTRL_LEVEL_MIN_THRESHOLD      3
// Dimming speed while a button is held, in levels per second.
#define LIGHT_CTRL_DIM_RATE                 102
// Holding "down" this long after white reached minimum switches to the
// darkest colour setting.
#define LIGHT_CTRL_COLOUR_DWELL_MS          600

extern uint8_t  light_ctrl_profile;
extern uint16_t light_ctrl_state;

void light_ctrl_load_from_nv(uint8_t switch_idx, uint8_t *role);
void light_ctrl_store_to_nv(uint8_t switch_idx, uint8_t role);

// The coordinator wrote light_ctrl_state: adopt it as the tracked state.
void light_ctrl_on_state_written(void);

void light_ctrl_short_press(uint8_t role);
void light_ctrl_long_press_start(uint8_t role);
void light_ctrl_held_tick(uint8_t role);
void light_ctrl_long_press_end(uint8_t role);
void light_ctrl_combo(void);

#endif
