/* The Wi-Fi page, modeled on the Bluetooth page: radio status and the same kind of actions. */
#pragma once
#include "lvgl.h"
#include <stdbool.h>

typedef struct {
    bool on, started, failed; /* on: the settings flag; started: station radio is up */
} wifi_page_t;

enum { WIFI_RECONNECT, WIFI_FORGET };

void wifi_on_page(void (*query)(wifi_page_t *out), void (*act)(int what));
void wifi_page_open(lv_obj_t *scr);
void wifi_page_close(void);
