#include "prefs.h"
#include "voice.h"

static prefs_t p = {.ver = PREFS_VER, .vol = 80, .bright = 80, .bt = 1, .wifi = 0};
static void (*save_cb)(void);
static void (*bright_cb)(int);
static void (*wifi_cb)(bool);
static int wifi_radio; /* 0 off, 1 on, 2 failed; the host reports the real radio */
static bool quiet; /* restoring: apply, do not write NVS again */

static int clampi(int v, int lo, int hi) { return v < lo ? lo : v > hi ? hi : v; }

static void apply_vol(void) { voice_set_volume(p.vol / 100.0f); }

static void apply_wifi(void)
{
    if (wifi_cb) wifi_cb(p.wifi != 0);
    else wifi_radio = p.wifi ? 1 : 0; /* the simulator has no radio: the flag is the status */
}

static void changed(void)
{
    if (!quiet && save_cb) save_cb();
}

void prefs_init(void) { apply_vol(); }

const prefs_t *prefs_state(void) { return &p; }

void prefs_restore(const void *buf, size_t n)
{
    if (!buf) return;
    const uint8_t *b = buf;
    uint8_t vol, bright, bt, wifi = 0;
    if (n == 4 && b[0] == 1) { /* first settings blob: volume, brightness, Bluetooth */
        vol = b[1], bright = b[2], bt = b[3];
    } else if (n == sizeof p) {
        const prefs_t *in = buf;
        if (in->ver != PREFS_VER && in->ver != 1) return;
        vol = in->vol, bright = in->bright, bt = in->bt, wifi = in->wifi;
    } else return;
    quiet = true;
    p.ver = PREFS_VER;
    p.vol = (uint8_t)clampi(vol, 0, 100);
    p.bright = (uint8_t)clampi(bright, 10, 100);
    p.bt = bt ? 1 : 0;
    p.wifi = wifi ? 1 : 0;
    apply_vol();
    if (bright_cb) bright_cb(p.bright);
    apply_wifi();
    quiet = false;
}

void prefs_set_vol(int pct)
{
    p.vol = (uint8_t)clampi(pct, 0, 100);
    apply_vol();
    changed();
}

void prefs_set_bright(int pct)
{
    p.bright = (uint8_t)clampi(pct, 10, 100);
    if (bright_cb) bright_cb(p.bright);
    changed();
}

void prefs_set_bt(bool on)
{
    p.bt = on ? 1 : 0;
    changed();
}

void prefs_set_wifi(bool on)
{
    p.wifi = on ? 1 : 0;
    apply_wifi();
    changed();
}

void prefs_adopt_vol(int pct)
{
    p.vol = (uint8_t)clampi(pct, 0, 100);
    apply_vol();
}

void prefs_adopt_bright(int pct) { p.bright = (uint8_t)clampi(pct, 10, 100); }

int prefs_vol(void) { return p.vol; }
int prefs_bright(void) { return p.bright; }
bool prefs_bt(void) { return p.bt != 0; }
bool prefs_wifi(void) { return p.wifi != 0; }

void prefs_wifi_report(int state) { wifi_radio = state; }

const char *prefs_wifi_status(void)
{
    if (!p.wifi) return "выкл";
    if (wifi_radio == 2) return "ошибка";
    if (wifi_radio == 1) return wifi_cb ? "вкл, нет сети" : "вкл";
    return "включается";
}

void prefs_on_change(void (*cb)(void)) { save_cb = cb; }
void prefs_on_bright(void (*cb)(int pct)) { bright_cb = cb; }
void prefs_on_wifi(void (*cb)(bool on)) { wifi_cb = cb; }
