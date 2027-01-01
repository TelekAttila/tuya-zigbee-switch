#include "light_ctrl.h"
#include "consts.h"
#include "device_config/nvm_items.h"
#include "hal/nvm.h"
#include "hal/timer.h"
#include "hal/zigbee.h"
#include <stddef.h>

// ---------------------------------------------------------------------------
// Persistent configuration (own NV item, so the layout of the per-switch
// config items stays untouched across OTA updates)
// ---------------------------------------------------------------------------

typedef struct {
    uint8_t profile;
    uint8_t roles[MAX_SWITCHES];
} light_ctrl_nv_config;

static light_ctrl_nv_config nv_config;
static bool nv_config_loaded = false;

uint8_t  light_ctrl_profile = LIGHT_CTRL_PROFILE_WHITE_FIRST;
uint16_t light_ctrl_state   =
    (uint16_t)(LIGHT_CTRL_LEVEL_MAX << LIGHT_CTRL_STATE_LEVEL_SHIFT);

static void ensure_nv_config_loaded(void) {
    if (nv_config_loaded) {
        return;
    }
    nv_config_loaded = true;
    hal_nvm_status_t st = hal_nvm_read(NV_ITEM_LIGHT_CTRL_CONFIG,
                                       sizeof(nv_config), (uint8_t *)&nv_config);
    if (st != HAL_NVM_SUCCESS) {
        nv_config.profile = LIGHT_CTRL_PROFILE_WHITE_FIRST;
        for (int i = 0; i < MAX_SWITCHES; i++) {
            nv_config.roles[i] = LIGHT_CTRL_ROLE_NONE;
        }
    }
    if (nv_config.profile > LIGHT_CTRL_PROFILE_SYMMETRIC) {
        nv_config.profile = LIGHT_CTRL_PROFILE_WHITE_FIRST;
    }
    light_ctrl_profile = nv_config.profile;
}

void light_ctrl_load_from_nv(uint8_t switch_idx, uint8_t *role) {
    ensure_nv_config_loaded();
    if (switch_idx >= MAX_SWITCHES) {
        *role = LIGHT_CTRL_ROLE_NONE;
        return;
    }
    *role = nv_config.roles[switch_idx];
    if (*role > LIGHT_CTRL_ROLE_UP) {
        *role = LIGHT_CTRL_ROLE_NONE;
    }
}

void light_ctrl_store_to_nv(uint8_t switch_idx, uint8_t role) {
    ensure_nv_config_loaded();
    if (light_ctrl_profile > LIGHT_CTRL_PROFILE_SYMMETRIC) {
        light_ctrl_profile = LIGHT_CTRL_PROFILE_WHITE_FIRST;
    }
    nv_config.profile = light_ctrl_profile;
    if (switch_idx < MAX_SWITCHES) {
        nv_config.roles[switch_idx] = role;
    }
    hal_nvm_write(NV_ITEM_LIGHT_CTRL_CONFIG, sizeof(nv_config),
                  (uint8_t *)&nv_config);
}

// ---------------------------------------------------------------------------
// Tracked lamp state
// ---------------------------------------------------------------------------

static bool    lamp_on     = false;
static bool    lamp_colour = false;
static uint8_t lamp_hue    = 0;
static uint8_t lamp_level  = LIGHT_CTRL_LEVEL_MAX;

static void publish_state(void) {
    uint16_t packed = (uint16_t)(lamp_level << LIGHT_CTRL_STATE_LEVEL_SHIFT);

    packed |= (uint16_t)(lamp_hue << LIGHT_CTRL_STATE_HUE_SHIFT) &
              LIGHT_CTRL_STATE_HUE_MASK;
    if (lamp_on) {
        packed |= LIGHT_CTRL_STATE_ON;
    }
    if (lamp_colour) {
        packed |= LIGHT_CTRL_STATE_COLOUR;
    }
    if (packed != light_ctrl_state) {
        light_ctrl_state = packed;
        hal_zigbee_notify_attribute_changed(
            LIGHT_CTRL_ENDPOINT, ZCL_CLUSTER_ON_OFF_SWITCH_CONFIG,
            ZCL_ATTR_ONOFF_CONFIGURATION_LIGHT_CTRL_STATE);
    }
}

// ---------------------------------------------------------------------------
// Lamp commands
// ---------------------------------------------------------------------------

// CIE xy (scaled to 0..65535) of the three colour steps: hue 80, 300 and 0
// at full saturation. Index 0 doubles as the "darkest colour" night light.
static const uint16_t colour_xy[3][2] = {
    { 25631, 36798 },
    { 25264, 10132 },
    { 45914, 19615 },
};

static bool can_send(void) {
    return hal_zigbee_get_network_status() == HAL_ZIGBEE_NETWORK_JOINED;
}

static void send(uint16_t cluster_id, uint8_t command_id,
                 const uint8_t *payload, uint8_t payload_len) {
    hal_zigbee_cmd c = {
        .endpoint            = LIGHT_CTRL_ENDPOINT,
        .profile_id          = ZCL_HA_PROFILE,
        .cluster_id          = cluster_id,
        .command_id          = command_id,
        .cluster_specific    =                               1,
        .direction           = HAL_ZIGBEE_DIR_CLIENT_TO_SERVER,
        .disable_default_rsp =                               1,
        .manufacturer_code   =                               0,
        .payload             = payload,
        .payload_len         = payload_len,
    };

    hal_zigbee_send_cmd_to_bindings(&c);
}

static void send_off(void) {
    send(ZCL_CLUSTER_ON_OFF, ZCL_CMD_ONOFF_OFF, NULL, 0);
}

static void send_on(void) {
    send(ZCL_CLUSTER_ON_OFF, ZCL_CMD_ONOFF_ON, NULL, 0);
}

// Move to `level` over `transition_ds` tenths of a second; turns the lamp
// on if it was off. This lamp cannot cope with Move/Stop, so every dimming
// gesture is expressed as one of these timed moves.
static void send_level(uint8_t level, uint16_t transition_ds) {
    uint8_t buf[5];

    buf[0] = level;
    buf[1] = (uint8_t)(transition_ds & 0xff);
    buf[2] = (uint8_t)(transition_ds >> 8);
    buf[3] = 0; // options mask
    buf[4] = 0; // options override
    send(ZCL_CLUSTER_LEVEL_CONTROL, ZCL_CMD_LEVEL_MOVE_TO_LEVEL_WITH_ON_OFF,
         buf, sizeof(buf));
}

static void send_white(void) {
    uint16_t mireds =
        (light_ctrl_profile == LIGHT_CTRL_PROFILE_SYMMETRIC) ? 159 : 153;
    uint8_t buf[6];

    buf[0] = (uint8_t)(mireds & 0xff);
    buf[1] = (uint8_t)(mireds >> 8);
    buf[2] = 0; // transition time
    buf[3] = 0;
    buf[4] = 0; // options mask
    buf[5] = 0; // options override
    send(ZCL_CLUSTER_COLOR_CONTROL, ZCL_CMD_COLOR_MOVE_TO_COLOR_TEMPERATURE,
         buf, sizeof(buf));
}

static void send_colour(uint8_t hue_idx) {
    uint16_t x = colour_xy[hue_idx][0];
    uint16_t y = colour_xy[hue_idx][1];
    uint8_t  buf[8];

    buf[0] = (uint8_t)(x & 0xff);
    buf[1] = (uint8_t)(x >> 8);
    buf[2] = (uint8_t)(y & 0xff);
    buf[3] = (uint8_t)(y >> 8);
    buf[4] = 0; // transition time
    buf[5] = 0;
    buf[6] = 0; // options mask
    buf[7] = 0; // options override
    send(ZCL_CLUSTER_COLOR_CONTROL, ZCL_CMD_COLOR_MOVE_TO_COLOR, buf,
         sizeof(buf));
}

// ---------------------------------------------------------------------------
// Timed dimming while a button is held
// ---------------------------------------------------------------------------

static struct {
    bool     active;          // a hold gesture is in progress
    bool     up;              // direction
    bool     reached_end;     // the lamp has arrived at the target level
    bool     was_white;       // lamp mode when the gesture started
    bool     colour_switched; // "down" already dropped to the night light
    uint8_t  start_level;
    uint32_t started_at_ms;
    uint32_t duration_ms;
} fade;

static uint32_t fade_duration_ms(uint8_t from, uint8_t to) {
    uint32_t span = (from > to) ? (uint32_t)(from - to) : (uint32_t)(to - from);
    uint32_t ms   = span * 1000 / LIGHT_CTRL_DIM_RATE;

    return (ms < 50) ? 50 : ms;
}

static void fade_start(bool up) {
    uint8_t target = up ? LIGHT_CTRL_LEVEL_MAX : LIGHT_CTRL_LEVEL_MIN;

    fade.active          = true;
    fade.up              = up;
    fade.reached_end     = false;
    fade.was_white       = !lamp_colour;
    fade.colour_switched = false;
    fade.start_level     = lamp_level;
    fade.started_at_ms   = hal_millis();
    fade.duration_ms     = fade_duration_ms(lamp_level, target);

    uint16_t transition_ds = (uint16_t)((fade.duration_ms + 50) / 100);
    if (transition_ds == 0) {
        transition_ds = 1;
    }
    send_level(target, transition_ds);
}

// Level the lamp should be at right now, from the time elapsed.
static uint8_t fade_current_level(uint32_t elapsed_ms) {
    uint32_t travelled = elapsed_ms * LIGHT_CTRL_DIM_RATE / 1000;

    if (fade.up) {
        uint32_t level = (uint32_t)fade.start_level + travelled;
        return (level > LIGHT_CTRL_LEVEL_MAX) ? LIGHT_CTRL_LEVEL_MAX
                                              : (uint8_t)level;
    }
    if (travelled + LIGHT_CTRL_LEVEL_MIN >= fade.start_level) {
        return LIGHT_CTRL_LEVEL_MIN;
    }
    return (uint8_t)(fade.start_level - travelled);
}

// ---------------------------------------------------------------------------
// Gestures
// ---------------------------------------------------------------------------

static bool at_night_light(void) {
    return lamp_on && lamp_colour && lamp_hue == 0 &&
           lamp_level <= LIGHT_CTRL_LEVEL_MIN_THRESHOLD;
}

void light_ctrl_on_state_written(void) {
    uint8_t level = (uint8_t)(light_ctrl_state >> LIGHT_CTRL_STATE_LEVEL_SHIFT);
    uint8_t hue   = (uint8_t)((light_ctrl_state & LIGHT_CTRL_STATE_HUE_MASK) >>
                              LIGHT_CTRL_STATE_HUE_SHIFT);

    if (level < LIGHT_CTRL_LEVEL_MIN) {
        level = LIGHT_CTRL_LEVEL_MIN;
    }
    if (level > LIGHT_CTRL_LEVEL_MAX) {
        level = LIGHT_CTRL_LEVEL_MAX;
    }
    lamp_on     = (light_ctrl_state & LIGHT_CTRL_STATE_ON) != 0;
    lamp_colour = (light_ctrl_state & LIGHT_CTRL_STATE_COLOUR) != 0;
    lamp_hue    = (hue > 2) ? 0 : hue;
    lamp_level  = level;
    publish_state();
}

void light_ctrl_short_press(uint8_t role) {
    if (!can_send()) {
        return;
    }

    if (role == LIGHT_CTRL_ROLE_DOWN) {
        // One step darker: above minimum -> minimum, otherwise off. In the
        // white-first profile colour only exists as the night light, so
        // from colour the next step down is always off.
        bool to_minimum = lamp_on &&
                          lamp_level > LIGHT_CTRL_LEVEL_MIN_THRESHOLD &&
                          !(light_ctrl_profile == LIGHT_CTRL_PROFILE_WHITE_FIRST &&
                            lamp_colour);
        if (to_minimum) {
            send_level(LIGHT_CTRL_LEVEL_MIN, 1);
            lamp_level = LIGHT_CTRL_LEVEL_MIN;
        } else {
            // Sent even when the lamp is believed to be off already, so a
            // lamp that got switched on behind our back can always be
            // turned off from the wall.
            send_off();
            lamp_on = false;
        }
    } else if (role == LIGHT_CTRL_ROLE_UP) {
        bool leave_colour =
            (light_ctrl_profile == LIGHT_CTRL_PROFILE_WHITE_FIRST)
            ? (lamp_on && lamp_colour)
            : at_night_light();

        if (!lamp_on) {
            // Back on at minimum, in whatever mode it was switched off in.
            send_level(LIGHT_CTRL_LEVEL_MIN, 1);
            lamp_on    = true;
            lamp_level = LIGHT_CTRL_LEVEL_MIN;
        } else if (leave_colour) {
            send_white();
            send_level(LIGHT_CTRL_LEVEL_MIN, 1);
            lamp_colour = false;
            lamp_level  = LIGHT_CTRL_LEVEL_MIN;
        } else {
            send_level(LIGHT_CTRL_LEVEL_MAX, 1);
            lamp_level = LIGHT_CTRL_LEVEL_MAX;
        }
    }
    publish_state();
}

void light_ctrl_long_press_start(uint8_t role) {
    fade.active = false;
    if (!can_send()) {
        return;
    }

    if (role == LIGHT_CTRL_ROLE_DOWN) {
        if (!lamp_on) {
            return;
        }
        if (light_ctrl_profile == LIGHT_CTRL_PROFILE_WHITE_FIRST && lamp_colour) {
            return;
        }
        fade_start(false);
    } else if (role == LIGHT_CTRL_ROLE_UP) {
        bool restart_white =
            (light_ctrl_profile == LIGHT_CTRL_PROFILE_WHITE_FIRST)
            ? (!lamp_on || lamp_colour)
            : at_night_light();

        if (!lamp_on || restart_white) {
            send_level(LIGHT_CTRL_LEVEL_MIN, 0);
            lamp_on    = true;
            lamp_level = LIGHT_CTRL_LEVEL_MIN;
        }
        if (restart_white) {
            send_white();
            lamp_colour = false;
        }
        fade_start(true);
    }
    publish_state();
}

void light_ctrl_held_tick(uint8_t role) {
    if (!fade.active) {
        return;
    }

    uint32_t elapsed_ms = hal_millis() - fade.started_at_ms;
    if (elapsed_ms < fade.duration_ms) {
        return;
    }

    if (!fade.reached_end) {
        fade.reached_end = true;
        lamp_level       = fade.up ? LIGHT_CTRL_LEVEL_MAX : LIGHT_CTRL_LEVEL_MIN;
        publish_state();
    }

    if (!fade.up && fade.was_white && !fade.colour_switched &&
        elapsed_ms >= fade.duration_ms + LIGHT_CTRL_COLOUR_DWELL_MS &&
        can_send()) {
        // Still holding "down" after white bottomed out: drop to the
        // night light (darkest colour).
        fade.colour_switched = true;
        send_colour(0);
        lamp_colour = true;
        lamp_hue    = 0;
        publish_state();
    }
}

void light_ctrl_long_press_end(uint8_t role) {
    if (!fade.active) {
        return;
    }
    fade.active = false;

    uint32_t elapsed_ms = hal_millis() - fade.started_at_ms;
    if (fade.reached_end || elapsed_ms >= fade.duration_ms) {
        lamp_level = fade.up ? LIGHT_CTRL_LEVEL_MAX : LIGHT_CTRL_LEVEL_MIN;
        publish_state();
        return;
    }

    // Released mid-fade: freeze the lamp at the level it has reached.
    lamp_level = fade_current_level(elapsed_ms);
    if (can_send()) {
        send_level(lamp_level, 0);
    }
    publish_state();
}

void light_ctrl_combo(void) {
    if (light_ctrl_profile != LIGHT_CTRL_PROFILE_SYMMETRIC || !can_send()) {
        return;
    }
    fade.active = false;

    if (!lamp_on) {
        send_on();
        lamp_on = true;
    }
    // white -> colour 0 -> colour 1 -> colour 2 -> white; brightness stays.
    if (!lamp_colour) {
        lamp_colour = true;
        lamp_hue    = 0;
        send_colour(lamp_hue);
    } else if (lamp_hue < 2) {
        lamp_hue++;
        send_colour(lamp_hue);
    } else {
        lamp_colour = false;
        lamp_hue    = 0;
        send_white();
    }
    publish_state();
}
