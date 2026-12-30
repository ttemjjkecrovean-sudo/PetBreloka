#include "fakenet.h"
#include "net.h"
#include "prefs.h"
#include <stdio.h>
#include <string.h>

static bool scanning, connecting, connected;
static char ssid[33], ip[16], note[48], saved[33];
static wifi_ap_t ap[] = {
    {.ssid = "Cafe", .rssi = -48, .lock = false},
    {.ssid = "HomeNet", .rssi = -61, .lock = true},
    {.ssid = "Office", .rssi = -72, .lock = true},
};

static void wifi_query(wifi_page_t *s)
{
    memset(s, 0, sizeof *s);
    s->on = prefs_wifi();
    s->started = prefs_wifi();
    s->scanning = scanning && prefs_wifi();
    s->connecting = connecting;
    s->connected = connected && prefs_wifi();
    s->rssi = s->connected ? -55 : 0;
    snprintf(s->ssid, sizeof s->ssid, "%s", s->connected ? ssid : saved);
    snprintf(s->ip, sizeof s->ip, "%s", s->connected ? ip : "");
    snprintf(s->note, sizeof s->note, "%s", note);
    if (prefs_wifi()) {
        s->n = 3;
        memcpy(s->ap, ap, sizeof ap);
    }
}

static void wifi_act(int what)
{
    if (what == WIFI_SCAN) { scanning = false; note[0] = 0; return; }
    if (what == WIFI_RECONNECT) {
        if (saved[0] && prefs_wifi()) connected = true, snprintf(ssid, sizeof ssid, "%s", saved), snprintf(ip, sizeof ip, "192.168.1.20");
        return;
    }
    connected = connecting = false, ssid[0] = saved[0] = ip[0] = note[0] = 0;
}

static void wifi_join(const char *name, const char *pass)
{
    connecting = false;
    bool lock = false;
    for (int i = 0; i < 3; i++)
        if (!strcmp(ap[i].ssid, name)) lock = ap[i].lock;
    if (lock && (!pass || strlen(pass) < 8)) {
        connected = false;
        snprintf(note, sizeof note, "не удалось подключиться");
        return;
    }
    connected = true;
    snprintf(ssid, sizeof ssid, "%s", name);
    snprintf(saved, sizeof saved, "%s", name);
    snprintf(ip, sizeof ip, "192.168.1.20");
    note[0] = 0;
}

void fake_wifi_init(void) { wifi_on_page(wifi_query, wifi_act, wifi_join); }
