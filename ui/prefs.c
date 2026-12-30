#include "prefs.h"
#include "voice.h"

static prefs_t p = {.ver = PREFS_VER, .vol = 80, .bright = 80, .bt = 1};
static void (*save_cb)(void);
static void (*bright_cb)(int);
static bool quiet; /* restoring: apply, do not write NVS again */

static int clampi(int v, int lo, int hi) { return v < lo ? lo : v > hi ? hi : v; }

static void apply_vol(void) { voice_set_volume(p.vol / 100.0f); }

static void changed(void)
{
    if (!quiet && save_cb) save_cb();
}

void prefs_init(void) { apply_vol(); }

const prefs_t *prefs_state(void) { return &p; }

void prefs_restore(const void *buf, size_t n)
{
    if (!buf || n != sizeof p) return;
    const prefs_t *in = buf;
    if (in->ver != PREFS_VER) return;
    quiet = true;
    p.ver = PREFS_VER;
    p.vol = (uint8_t)clampi(in->vol, 0, 100);
    p.bright = (uint8_t)clampi(in->bright, 10, 100);
    p.bt = in->bt ? 1 : 0;
    apply_vol();
    if (bright_cb) bright_cb(p.bright);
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

void prefs_adopt_vol(int pct)
{
    p.vol = (uint8_t)clampi(pct, 0, 100);
    apply_vol();
}

void prefs_adopt_bright(int pct) { p.bright = (uint8_t)clampi(pct, 10, 100); }

int prefs_vol(void) { return p.vol; }
int prefs_bright(void) { return p.bright; }
bool prefs_bt(void) { return p.bt != 0; }
void prefs_on_change(void (*cb)(void)) { save_cb = cb; }
void prefs_on_bright(void (*cb)(int pct)) { bright_cb = cb; }
