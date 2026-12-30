/* On-device settings: speaker volume, panel brightness, Bluetooth and Wi-Fi radios. Pure C, kept by the host. */
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define PREFS_VER 2
typedef struct {
    uint8_t ver, vol, bright, bt, wifi; /* vol 0..100, bright 10..100, bt 0/1, wifi 0/1 */
} prefs_t;

void prefs_init(void);                              /* apply the defaults to the voice */
const prefs_t *prefs_state(void);
void prefs_restore(const void *buf, size_t n);      /* from NVS; a wrong size or version leaves the defaults */
void prefs_set_vol(int pct);                        /* 0 = mute .. 100 */
void prefs_set_bright(int pct);                     /* 10..100 */
void prefs_set_bt(bool on);
void prefs_set_wifi(bool on);
void prefs_adopt_vol(int pct);                      /* the panel wrote it: keep the copy, no save */
void prefs_adopt_bright(int pct);
int prefs_vol(void);
int prefs_bright(void);
bool prefs_bt(void);
bool prefs_wifi(void);
const char *prefs_wifi_status(void);               /* выкл / вкл / вкл, нет сети / ошибка */
void prefs_wifi_report(int state);                  /* host: 0 off, 1 radio on, 2 start failed */
void prefs_on_change(void (*cb)(void));             /* the host writes NVS */
void prefs_on_bright(void (*cb)(int pct));          /* the host sets the panel */
void prefs_on_wifi(void (*cb)(bool on));            /* the host starts or stops the radio */
