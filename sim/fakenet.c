#include "fakenet.h"
#include "net.h"
#include "prefs.h"

static void wifi_query(wifi_page_t *s)
{
    s->on = prefs_wifi();
    s->started = prefs_wifi();
    s->failed = false;
}

static void wifi_act(int what) { (void)what; }

void fake_wifi_init(void) { wifi_on_page(wifi_query, wifi_act); }
