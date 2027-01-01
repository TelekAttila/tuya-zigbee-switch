#ifndef _SWITCH_CLUSTER_H_
#define _SWITCH_CLUSTER_H_

#include "base_components/button.h"
#include "base_components/led.h"
#include "hal/zigbee.h"
#include <stdint.h>

typedef struct {
    uint8_t  mode;
    uint8_t  action;
    uint8_t  relay_mode;
    uint8_t  relay_index;
    uint16_t button_long_press_duration;
    uint8_t  level_move_rate;
    uint8_t  binded_mode;
} zigbee_switch_cluster_config;

typedef struct {
    uint8_t              switch_idx;
    uint8_t              endpoint;
    uint8_t              mode;
    uint8_t              action;
    uint8_t              relay_mode;
    uint8_t              relay_index;
    uint8_t              binded_mode;
    button_t *           button;
    hal_zigbee_attribute attr_infos[11];
    uint16_t             multistate_state;
    hal_zigbee_attribute multistate_attr_infos[4];
    uint8_t              level_move_rate;
    uint8_t              level_move_direction;
    led_t *              indicator_led;
    // True while this switch and at least one sibling switch (another
    // zigbee_switch_cluster on the same device) are physically held down
    // together ("combo"). Set at the press that detects the combo, cleared
    // at whichever of the two buttons releases first.
    uint8_t              combo_active;
    // Light controller role of this switch (LIGHT_CTRL_ROLE_*). When not
    // NONE and the switch is momentary, gestures drive the bound lamp via
    // light_ctrl instead of the stock binding/level-move actions.
    uint8_t              light_ctrl_role;
    // Set on the switch that stays held after a combo ended, so the rest of
    // that hold (long press, release) does not count as a gesture of its own.
    uint8_t              light_ctrl_suppress;
} zigbee_switch_cluster;

void switch_cluster_add_to_endpoint(zigbee_switch_cluster *cluster,
                                    hal_zigbee_endpoint *endpoint);

void switch_cluster_callback_attr_write_trampoline(uint8_t endpoint,
                                                   uint16_t attribute_id);

void update_switch_clusters(void);

#endif
