/* The Wi-Fi page: radio status, a scan list, a password, and the join. */
#pragma once
#include "lvgl.h"
#include <stdbool.h>

#define WIFI_SCAN_MAX 16

typedef struct {
    char ssid[33];
    int rssi;
    bool lock;
} wifi_ap_t;

typedef struct {
    bool on, started, failed, scanning, connecting, connected;
    char ssid[33], ip[16], note[48];
    int rssi;
    int n;
    wifi_ap_t ap[WIFI_SCAN_MAX];
} wifi_page_t;

enum { WIFI_RECONNECT, WIFI_FORGET, WIFI_SCAN };

void wifi_on_page(void (*query)(wifi_page_t *out), void (*act)(int what), void (*join)(const char *ssid, const char *pass));
void wifi_page_open(lv_obj_t *scr);
void wifi_page_close(void);
bool wifi_page_button(int id);
