/* Wi-Fi status page, laid out like Bluetooth: radio, station, network, then reconnect and forget. */
#include "net.h"
#include "prefs.h"
#include "theme.h"
#include <stdio.h>
#include <string.h>

static struct {
    void (*query)(wifi_page_t *);
    void (*act)(int);
    lv_obj_t *scr, *rows[3][2], *info, *forget;
    lv_timer_t *timer;
    uint32_t forget_at;
} wf;

void wifi_on_page(void (*query)(wifi_page_t *), void (*act)(int)) { wf.query = query, wf.act = act; }

static void wifi_update(lv_timer_t *t)
{
    (void)t;
    wifi_page_t s = {0};
    if (wf.query) wf.query(&s);
    static const char *const who[3] = {"радио", "станция", "сеть"};
    char a[48], d[64];
    for (int r = 0; r < 3; r++) {
        snprintf(a, sizeof a, "%s", who[r]);
        if (r == 0) snprintf(d, sizeof d, "%s", !s.on ? "выкл" : s.failed ? "ошибка" : "вкл");
        else if (r == 1) snprintf(d, sizeof d, "%s", s.started ? "запущена" : "остановлена");
        else snprintf(d, sizeof d, "%s", s.started ? "не подключена" : "нет");
        bool good = r == 0 ? s.on && !s.failed : r == 1 ? s.started : false;
        lv_label_set_text(wf.rows[r][0], th_label(a));
        lv_obj_set_style_text_color(wf.rows[r][0], lv_color_hex(good ? th->text : s.on && r < 2 ? th->accent : th->dim), 0);
        lv_label_set_text(wf.rows[r][1], th_label(d));
    }
    char i[96];
    if (!prefs_wifi()) snprintf(i, sizeof i, "выключен в настройках");
    else if (s.failed) snprintf(i, sizeof i, "радио не запустилось");
    else snprintf(i, sizeof i, "станция %s · сети нет", s.started ? "включена" : "выключена");
    lv_label_set_text(wf.info, th_label(i));
    if (wf.forget_at && lv_tick_elaps(wf.forget_at) > 3000)
        wf.forget_at = 0, lv_label_set_text(lv_obj_get_child(wf.forget, 0), th_label("забыть сеть"));
}

static void wifi_reconnect(lv_event_t *e) { (void)e; if (wf.act) wf.act(WIFI_RECONNECT); }

static void wifi_forget(lv_event_t *e)
{
    (void)e;
    if (!wf.forget_at) { wf.forget_at = lv_tick_get() | 1; lv_label_set_text(lv_obj_get_child(wf.forget, 0), th_label("точно?")); return; }
    wf.forget_at = 0;
    lv_label_set_text(lv_obj_get_child(wf.forget, 0), th_label("забыть сеть"));
    if (wf.act) wf.act(WIFI_FORGET);
}

void wifi_page_open(lv_obj_t *scr)
{
    wf.scr = scr, wf.forget_at = 0;
    th_header(scr, "пип-01 // wi-fi", 40);
    static const int top[3] = {78, 148, 218};
    for (int r = 0; r < 3; r++) {
        wf.rows[r][0] = th_text_at(scr, th->small, th->text, "", 66, top[r]);
        lv_obj_t *l = wf.rows[r][1] = th_text_at(scr, th->tiny, th->dim, "", 66, top[r] + 26);
        lv_obj_set_size(l, 340, lv_font_get_line_height(th->tiny)), lv_label_set_long_mode(l, LV_LABEL_LONG_DOT);
    }
    wf.info = th_text_at(scr, th->tiny, th_mute(), "", -1, 278);
    th_button_at(scr, 40, 312, 212, "переподключить", true, wifi_reconnect);
    wf.forget = th_button_at(scr, 262, 312, 160, "забыть сеть", false, wifi_forget);
    wifi_update(NULL);
    wf.timer = lv_timer_create(wifi_update, 1000, NULL);
}

void wifi_page_close(void)
{
    if (wf.timer) lv_timer_delete(wf.timer), wf.timer = NULL;
}
