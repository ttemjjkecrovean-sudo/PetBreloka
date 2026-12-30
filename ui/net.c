/* Wi-Fi status, a scan list, and a password keyboard on the round screen. */
#include "net.h"
#include "pip.h"
#include "prefs.h"
#include "theme.h"
#include <stdint.h>
#include <stdio.h>
#include <string.h>

enum { WF_STATUS, WF_LIST, WF_PASS };

static struct {
    void (*query)(wifi_page_t *);
    void (*act)(int);
    void (*join)(const char *, const char *);
    lv_obj_t *scr, *rows[3][2], *info, *forget, *list, *pass_lbl, *hint;
    lv_timer_t *timer;
    uint32_t forget_at;
    int mode, page, n, pick;
    bool lock;
    char ssid[33], pass[65];
    wifi_ap_t ap[WIFI_SCAN_MAX];
} wf;

void wifi_on_page(void (*query)(wifi_page_t *), void (*act)(int), void (*join)(const char *, const char *))
{
    wf.query = query, wf.act = act, wf.join = join;
}

static void raw_label(lv_obj_t *l, const char *text) { lv_label_set_text(l, text); }

static void wifi_show_status(void);
static void wifi_show_list(void);
static void wifi_show_pass(void);

static void wifi_update(lv_timer_t *t)
{
    (void)t;
    wifi_page_t s = {0};
    if (wf.query) wf.query(&s);
    if (wf.mode == WF_LIST) {
        wf.n = s.n;
        memcpy(wf.ap, s.ap, sizeof wf.ap);
        if (wf.hint) {
            if (!s.on) raw_label(wf.hint, "включите Wi-Fi в настройках");
            else if (s.failed) raw_label(wf.hint, "радио не запустилось");
            else if (s.scanning) raw_label(wf.hint, "ищу сети...");
            else if (s.note[0]) raw_label(wf.hint, s.note);
            else if (!s.n) raw_label(wf.hint, "сетей не видно");
            else raw_label(wf.hint, "нажмите сеть");
        }
        if (wf.list) {
            int kids = (int)lv_obj_get_child_count(wf.list);
            if (kids != s.n) wifi_show_list();
        }
        return;
    }
    if (wf.mode != WF_STATUS) return;
    static const char *const who[3] = {"радио", "станция", "сеть"};
    char a[48], d[64];
    for (int r = 0; r < 3; r++) {
        snprintf(a, sizeof a, "%s", who[r]);
        if (r == 0) snprintf(d, sizeof d, "%s", !s.on ? "выкл" : s.failed ? "ошибка" : "вкл");
        else if (r == 1) snprintf(d, sizeof d, "%s", s.started ? "запущена" : "остановлена");
        else if (s.connected) snprintf(d, sizeof d, "%s%s%s", s.ssid[0] ? s.ssid : "подключена", s.ip[0] ? " · " : "", s.ip);
        else if (s.connecting) snprintf(d, sizeof d, "подключается");
        else snprintf(d, sizeof d, "%s", s.started ? "не подключена" : "нет");
        bool good = r == 0 ? s.on && !s.failed : r == 1 ? s.started : s.connected;
        lv_label_set_text(wf.rows[r][0], th_label(a));
        lv_obj_set_style_text_color(wf.rows[r][0], lv_color_hex(good ? th->text : s.on && r < 2 ? th->accent : th->dim), 0);
        if (r == 2 && s.connected) raw_label(wf.rows[r][1], d);
        else lv_label_set_text(wf.rows[r][1], th_label(d));
    }
    char i[96];
    if (!prefs_wifi()) snprintf(i, sizeof i, "выключен в настройках");
    else if (s.failed) snprintf(i, sizeof i, "радио не запустилось");
    else if (s.note[0]) snprintf(i, sizeof i, "%s", s.note);
    else if (s.connected) snprintf(i, sizeof i, "сеть есть%s%s", s.rssi ? " · " : "", "");
    else snprintf(i, sizeof i, "станция %s · сети нет", s.started ? "включена" : "выключена");
    if (s.connected && s.rssi) snprintf(i, sizeof i, "сеть есть · %d дБм", s.rssi);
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

static void wifi_open_list(lv_event_t *e)
{
    (void)e;
    if (wf.act) wf.act(WIFI_SCAN);
    wifi_show_list();
}

static void wifi_pick(lv_event_t *e)
{
    int i = (int)(intptr_t)lv_event_get_user_data(e);
    if (i < 0 || i >= wf.n) return;
    wf.pick = i, wf.lock = wf.ap[i].lock;
    snprintf(wf.ssid, sizeof wf.ssid, "%s", wf.ap[i].ssid);
    wf.pass[0] = 0;
    if (!wf.lock) {
        if (wf.join) wf.join(wf.ssid, "");
        wifi_show_status();
        return;
    }
    wifi_show_pass();
}

static void pass_refresh(void)
{
    char dots[65];
    int n = (int)strlen(wf.pass);
    if (n > 16) n = 16;
    for (int i = 0; i < n; i++) dots[i] = '*';
    dots[n] = 0;
    if (wf.pass_lbl) raw_label(wf.pass_lbl, n ? dots : "пароль");
}

static void key_tap(lv_event_t *e)
{
    const char *k = lv_event_get_user_data(e);
    int n = (int)strlen(wf.pass);
    if (!strcmp(k, "del")) { if (n) wf.pass[n - 1] = 0; }
    else if (!strcmp(k, "ok")) {
        if (wf.join) wf.join(wf.ssid, wf.pass);
        wifi_show_status();
        return;
    } else if (!strcmp(k, "abc") || !strcmp(k, "ABC") || !strcmp(k, "123")) {
        wf.page = k[0] == '1' ? 2 : k[1] == 'b' ? 0 : 1;
        wifi_show_pass();
        return;
    } else if (n < 64) {
        wf.pass[n] = k[0], wf.pass[n + 1] = 0;
    }
    pass_refresh();
}

static lv_obj_t *key_btn(lv_obj_t *scr, int x, int y, int w, const char *text, const char *val)
{
    lv_obj_t *b = lv_button_create(scr);
    lv_obj_set_size(b, w, 36);
    lv_obj_set_pos(b, x, y);
    lv_obj_set_style_radius(b, th->radius, 0);
    lv_obj_set_style_shadow_width(b, 0, 0);
    lv_obj_set_style_bg_color(b, lv_color_hex(th->panel), 0);
    lv_obj_t *l = lv_label_create(b);
    lv_obj_set_style_text_font(l, th->tiny, 0);
    lv_obj_set_style_text_color(l, lv_color_hex(th->text), 0);
    lv_label_set_text(l, text);
    lv_obj_center(l);
    lv_obj_add_event_cb(b, key_tap, LV_EVENT_CLICKED, (void *)val);
    return b;
}

static void wifi_show_status(void)
{
    wf.mode = WF_STATUS, wf.forget_at = 0;
    lv_obj_clean(wf.scr);
    wf.list = wf.pass_lbl = wf.hint = NULL;
    th_header(wf.scr, "пип-01 // wi-fi", 40);
    static const int top[3] = {78, 138, 198};
    for (int r = 0; r < 3; r++) {
        wf.rows[r][0] = th_text_at(wf.scr, th->small, th->text, "", 66, top[r]);
        lv_obj_t *l = wf.rows[r][1] = th_text_at(wf.scr, th->tiny, th->dim, "", 66, top[r] + 24);
        lv_obj_set_size(l, 340, lv_font_get_line_height(th->tiny)), lv_label_set_long_mode(l, LV_LABEL_LONG_DOT);
    }
    wf.info = th_text_at(wf.scr, th->tiny, th_mute(), "", -1, 244);
    th_button_at(wf.scr, 88, 266, 290, "сети", true, wifi_open_list);
    th_button_at(wf.scr, 88, 312, 290, "переподключить", true, wifi_reconnect);
    wf.forget = th_button_at(wf.scr, 88, 358, 290, "забыть сеть", false, wifi_forget);
    wifi_update(NULL);
}

static void wifi_show_list(void)
{
    wf.mode = WF_LIST;
    lv_obj_clean(wf.scr);
    wf.pass_lbl = NULL;
    th_header(wf.scr, "пип-01 // сети", 36);
    wf.hint = th_text_at(wf.scr, th->tiny, th_mute(), "", -1, 68);
    wf.list = lv_obj_create(wf.scr);
    lv_obj_set_size(wf.list, 310, 280);
    lv_obj_set_pos(wf.list, 78, 96);
    lv_obj_set_style_bg_opa(wf.list, LV_OPA_TRANSP, 0);
    lv_obj_set_style_border_width(wf.list, 0, 0);
    lv_obj_set_style_pad_all(wf.list, 0, 0);
    lv_obj_set_scroll_dir(wf.list, LV_DIR_VER);
    wifi_page_t s = {0};
    if (wf.query) wf.query(&s);
    wf.n = s.n;
    memcpy(wf.ap, s.ap, sizeof wf.ap);
    for (int i = 0; i < s.n; i++) {
        lv_obj_t *row = lv_button_create(wf.list);
        lv_obj_set_size(row, 300, 48);
        lv_obj_set_pos(row, 0, i * 52);
        lv_obj_set_style_radius(row, th->radius, 0);
        lv_obj_set_style_shadow_width(row, 0, 0);
        lv_obj_set_style_bg_color(row, lv_color_hex(th->panel), 0);
        lv_obj_t *name = lv_label_create(row);
        lv_obj_set_style_text_font(name, th->small, 0);
        lv_obj_set_style_text_color(name, lv_color_hex(th->text), 0);
        lv_label_set_text(name, s.ap[i].ssid[0] ? s.ap[i].ssid : "скрытая сеть");
        lv_obj_align(name, LV_ALIGN_LEFT_MID, 12, -8);
        char d[40];
        snprintf(d, sizeof d, "%s · %d дБм", s.ap[i].lock ? "пароль" : "открытая", s.ap[i].rssi);
        lv_obj_t *sub = lv_label_create(row);
        lv_obj_set_style_text_font(sub, th->tiny, 0);
        lv_obj_set_style_text_color(sub, lv_color_hex(th->dim), 0);
        lv_label_set_text(sub, d);
        lv_obj_align(sub, LV_ALIGN_LEFT_MID, 12, 12);
        lv_obj_add_event_cb(row, wifi_pick, LV_EVENT_CLICKED, (void *)(intptr_t)i);
    }
    wifi_update(NULL);
}

static void wifi_show_pass(void)
{
    wf.mode = WF_PASS;
    lv_obj_clean(wf.scr);
    wf.list = wf.hint = NULL;
    th_header(wf.scr, "пип-01 // пароль", 28);
    lv_obj_t *ssid = lv_label_create(wf.scr);
    lv_obj_set_style_text_font(ssid, th->tiny, 0);
    lv_obj_set_style_text_color(ssid, lv_color_hex(th->dim), 0);
    lv_label_set_text(ssid, wf.ssid);
    lv_obj_align(ssid, LV_ALIGN_TOP_MID, 0, 58);
    wf.pass_lbl = lv_label_create(wf.scr);
    lv_obj_set_style_text_font(wf.pass_lbl, th->small, 0);
    lv_obj_set_style_text_color(wf.pass_lbl, lv_color_hex(th->text), 0);
    lv_obj_align(wf.pass_lbl, LV_ALIGN_TOP_MID, 0, 82);
    pass_refresh();
    static const char *const abc[] = {"qwertyuiop", "asdfghjkl", "zxcvbnm"};
    static const char *const ABC[] = {"QWERTYUIOP", "ASDFGHJKL", "ZXCVBNM"};
    static const char *const num[] = {"1234567890", "-_.@!?#*$", "+/=&%"};
    const char *const *rows = wf.page == 2 ? num : wf.page == 1 ? ABC : abc;
    for (int r = 0; r < 3; r++) {
        int n = (int)strlen(rows[r]), w = 34, gap = 4;
        int total = n * w + (n - 1) * gap, x0 = (466 - total) / 2, y = 118 + r * 42;
        for (int i = 0; i < n; i++) {
            char t[2] = {rows[r][i], 0};
            static char hold[3][12][2];
            hold[r][i][0] = rows[r][i], hold[r][i][1] = 0;
            key_btn(wf.scr, x0 + i * (w + gap), y, w, t, hold[r][i]);
        }
    }
    key_btn(wf.scr, 48, 250, 70, wf.page == 2 ? "abc" : "123", wf.page == 2 ? "abc" : "123");
    key_btn(wf.scr, 124, 250, 70, wf.page == 1 ? "abc" : "ABC", wf.page == 1 ? "abc" : "ABC");
    key_btn(wf.scr, 200, 250, 90, "пробел", " ");
    key_btn(wf.scr, 296, 250, 54, "del", "del");
    key_btn(wf.scr, 356, 250, 62, "ok", "ok");
}

void wifi_page_open(lv_obj_t *scr)
{
    wf.scr = scr, wf.page = 0, wf.pass[0] = 0;
    wifi_show_status();
    wf.timer = lv_timer_create(wifi_update, 500, NULL);
}

void wifi_page_close(void)
{
    if (wf.timer) lv_timer_delete(wf.timer), wf.timer = NULL;
    wf.scr = NULL, wf.mode = WF_STATUS;
}

bool wifi_page_button(int id)
{
    if (id != PIP_BTN_BOOT) return false;
    if (wf.mode == WF_PASS) { wifi_show_list(); return true; }
    if (wf.mode == WF_LIST) { wifi_show_status(); return true; }
    return false;
}
