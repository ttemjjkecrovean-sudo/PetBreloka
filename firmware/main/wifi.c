/* Wi-Fi station: settings toggle, scan, join, and the saved network in NVS key "wifi". */
#include "board.h"
#include "net.h"
#include "prefs.h"
#include "esp_event.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "esp_wifi.h"
#include "nvs.h"
#include <string.h>

static const char *TAG = "wifi";
static bool stack_ready, wifi_inited, handlers_on, radio_on, radio_failed, scanning, scan_pending, connecting, connected;
static char cur_ssid[33], cur_ip[16], note[48], want_ssid[33], want_pass[65];
static int cur_rssi;
static wifi_ap_t found[WIFI_SCAN_MAX];
static int found_n;
static esp_netif_t *sta;

typedef struct {
    uint8_t ver;
    char ssid[33], pass[65];
} wifi_cred_t;

static wifi_cred_t cred;

static void cred_load(void)
{
    nvs_handle_t h;
    size_t n = sizeof cred;
    memset(&cred, 0, sizeof cred);
    if (nvs_open("keypet", NVS_READONLY, &h) != ESP_OK) return;
    if (nvs_get_blob(h, "wifi", &cred, &n) != ESP_OK || n != sizeof cred || cred.ver != 1) memset(&cred, 0, sizeof cred);
    nvs_close(h);
}

static void cred_save(void)
{
    nvs_handle_t h;
    if (nvs_open("keypet", NVS_READWRITE, &h) != ESP_OK) return;
    cred.ver = 1;
    nvs_set_blob(h, "wifi", &cred, sizeof cred);
    nvs_commit(h);
    nvs_close(h);
}

static void cred_clear(void)
{
    memset(&cred, 0, sizeof cred);
    nvs_handle_t h;
    if (nvs_open("keypet", NVS_READWRITE, &h) == ESP_OK) nvs_erase_key(h, "wifi"), nvs_commit(h), nvs_close(h);
}

static void set_note(const char *s) { snprintf(note, sizeof note, "%s", s ? s : ""); }

static void copy32(char *dst, const char *src)
{
    memcpy(dst, src, 32);
    dst[32] = 0;
}

static void join_now(const char *ssid, const char *pass)
{
    if (!radio_on || !ssid || !ssid[0]) return;
    wifi_config_t cfg = {0};
    memcpy(cfg.sta.ssid, ssid, strnlen(ssid, sizeof cfg.sta.ssid - 1));
    if (pass) memcpy(cfg.sta.password, pass, strnlen(pass, sizeof cfg.sta.password - 1));
    cfg.sta.threshold.authmode = pass && pass[0] ? WIFI_AUTH_WPA2_PSK : WIFI_AUTH_OPEN;
    connecting = true, connected = false, scan_pending = false, cur_ip[0] = 0;
    snprintf(cur_ssid, sizeof cur_ssid, "%s", ssid);
    snprintf(want_ssid, sizeof want_ssid, "%s", ssid);
    snprintf(want_pass, sizeof want_pass, "%s", pass ? pass : "");
    set_note("подключается");
    if (scanning) esp_wifi_scan_stop(), scanning = false;
    esp_wifi_disconnect();
    if (esp_wifi_set_config(WIFI_IF_STA, &cfg) != ESP_OK || esp_wifi_connect() != ESP_OK) {
        connecting = false;
        set_note("не удалось подключиться");
    }
}

static void scan_collect(void)
{
    uint16_t n = 0;
    found_n = 0;
    if (esp_wifi_scan_get_ap_num(&n) != ESP_OK) {
        esp_wifi_clear_ap_list();
        return;
    }
    if (n > WIFI_SCAN_MAX) n = WIFI_SCAN_MAX;
    wifi_ap_record_t rec[WIFI_SCAN_MAX];
    if (esp_wifi_scan_get_ap_records(&n, rec) != ESP_OK) return;
    for (int i = 0; i < n && found_n < WIFI_SCAN_MAX; i++) {
        if (!rec[i].ssid[0]) continue;
        wifi_ap_t *a = &found[found_n++];
        memset(a, 0, sizeof *a);
        copy32(a->ssid, (char *)rec[i].ssid);
        a->rssi = rec[i].rssi;
        a->lock = rec[i].authmode != WIFI_AUTH_OPEN;
    }
}

static void on_wifi(void *arg, esp_event_base_t base, int32_t id, void *data)
{
    (void)arg;
    if (base == WIFI_EVENT && id == WIFI_EVENT_SCAN_DONE) {
        wifi_event_sta_scan_done_t *done = data;
        if (done && done->status) {
            found_n = 0;
            scanning = false;
            set_note("поиск не начался");
            esp_wifi_clear_ap_list();
            ESP_LOGE(TAG, "scan failed: %lu", (unsigned long)done->status);
            return;
        }
        scan_collect();
        scanning = false;
        if (!found_n) set_note("");
        ESP_LOGI(TAG, "scan: %d networks", found_n);
    } else if (base == WIFI_EVENT && id == WIFI_EVENT_STA_DISCONNECTED) {
        connected = false, cur_ip[0] = 0, cur_rssi = 0;
        if (scan_pending) {
            scan_pending = false;
            wifi_scan_config_t cfg = {.show_hidden = false, .scan_type = WIFI_SCAN_TYPE_ACTIVE};
            if (esp_wifi_scan_start(&cfg, false) != ESP_OK) scanning = false, set_note("поиск не начался");
            return;
        }
        if (scanning) return; /* a scan drops the join; that is not a failed password */
        if (connecting) connecting = false, set_note("не удалось подключиться");
        else if (radio_on && cred.ssid[0]) set_note("сеть пропала");
    } else if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) {
        ip_event_got_ip_t *e = data;
        connected = true, connecting = false;
        snprintf(cur_ip, sizeof cur_ip, IPSTR, IP2STR(&e->ip_info.ip));
        wifi_ap_record_t ap;
        if (esp_wifi_sta_get_ap_info(&ap) == ESP_OK) {
            cur_rssi = ap.rssi;
            copy32(cur_ssid, (char *)ap.ssid);
        }
        if (want_ssid[0]) {
            memset(&cred, 0, sizeof cred);
            snprintf(cred.ssid, sizeof cred.ssid, "%s", want_ssid);
            snprintf(cred.pass, sizeof cred.pass, "%s", want_pass);
            cred_save();
        }
        set_note("");
        ESP_LOGI(TAG, "joined %s", cur_ssid);
    }
}

static bool wifi_stack(void)
{
    if (stack_ready) return true;
    esp_err_t err = esp_netif_init();
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "esp_netif_init: %s", esp_err_to_name(err));
        return false;
    }
    esp_err_t loop = esp_event_loop_create_default();
    if (loop != ESP_OK && loop != ESP_ERR_INVALID_STATE) {
        ESP_LOGE(TAG, "event loop: %s", esp_err_to_name(loop));
        return false;
    }
    if (!sta) sta = esp_netif_create_default_wifi_sta();
    if (!sta) {
        ESP_LOGE(TAG, "no station netif");
        return false;
    }
    if (!wifi_inited) {
        wifi_init_config_t cfg = WIFI_INIT_CONFIG_DEFAULT();
        err = esp_wifi_init(&cfg);
        if (err != ESP_OK && err != ESP_ERR_INVALID_STATE) {
            ESP_LOGE(TAG, "esp_wifi_init: %s", esp_err_to_name(err));
            return false;
        }
        wifi_inited = true;
    }
    if (esp_wifi_set_storage(WIFI_STORAGE_RAM) != ESP_OK) return false;
    if (esp_wifi_set_mode(WIFI_MODE_STA) != ESP_OK) return false;
    if (!handlers_on) {
        esp_event_handler_register(WIFI_EVENT, ESP_EVENT_ANY_ID, on_wifi, NULL);
        esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP, on_wifi, NULL);
        handlers_on = true;
        cred_load();
    }
    stack_ready = true;
    return true;
}

static bool scan_launch(void)
{
    wifi_scan_config_t cfg = {.show_hidden = false, .scan_type = WIFI_SCAN_TYPE_ACTIVE};
    esp_err_t err = esp_wifi_scan_start(&cfg, false);
    if (err != ESP_OK) ESP_LOGE(TAG, "scan start: %s", esp_err_to_name(err));
    return err == ESP_OK;
}

static bool scan_start_now(void)
{
    scan_pending = false;
    wifi_scan_config_t cfg = {.show_hidden = false, .scan_type = WIFI_SCAN_TYPE_ACTIVE};
    esp_err_t err = esp_wifi_scan_start(&cfg, false);
    if (err == ESP_OK) return true;
    ESP_LOGW(TAG, "scan start: %s", esp_err_to_name(err));
    if (err != ESP_ERR_WIFI_STATE) return false;
    /* still connecting: drop that join and start the scan after the disconnect */
    connecting = false;
    scan_pending = true;
    esp_err_t disc = esp_wifi_disconnect();
    if (disc == ESP_ERR_WIFI_NOT_CONNECT) {
        scan_pending = false;
        return scan_launch();
    }
    if (disc != ESP_OK) {
        scan_pending = false;
        ESP_LOGE(TAG, "scan disconnect: %s", esp_err_to_name(disc));
        return false;
    }
    return true;
}

void wifi_apply(bool on)
{
    if (on) {
        ESP_LOGI(TAG, "before start: internal=%u dma=%u largest_dma=%u",
                 (unsigned)heap_caps_get_free_size(MALLOC_CAP_INTERNAL),
                 (unsigned)heap_caps_get_free_size(MALLOC_CAP_DMA),
                 (unsigned)heap_caps_get_largest_free_block(MALLOC_CAP_DMA));
        if (!wifi_stack()) {
            ESP_LOGE(TAG, "Wi-Fi stack did not start");
            radio_failed = true;
            prefs_wifi_report(2);
            return;
        }
        if (!radio_on) {
            esp_err_t err = esp_wifi_start();
            if (err != ESP_OK) {
                ESP_LOGE(TAG, "esp_wifi_start: %s", esp_err_to_name(err));
                radio_failed = true;
                prefs_wifi_report(2);
                return;
            }
            /* BLE is already on: keep the station awake enough to scan beside it */
            esp_wifi_set_ps(WIFI_PS_MIN_MODEM);
            radio_on = true;
            radio_failed = false;
            ESP_LOGI(TAG, "station on");
            if (cred.ssid[0]) join_now(cred.ssid, cred.pass);
        }
        prefs_wifi_report(1);
    } else {
        if (radio_on) {
            scanning = scan_pending = connecting = connected = false;
            esp_wifi_stop();
            radio_on = false;
            cur_ip[0] = 0;
            ESP_LOGI(TAG, "station off");
        }
        radio_failed = false;
        prefs_wifi_report(0);
    }
}

static void wifi_query(wifi_page_t *s)
{
    memset(s, 0, sizeof *s);
    s->on = prefs_wifi();
    s->started = radio_on;
    s->failed = radio_failed;
    s->scanning = scanning;
    s->connecting = connecting;
    s->connected = connected;
    s->rssi = cur_rssi;
    snprintf(s->ssid, sizeof s->ssid, "%s", connected || connecting ? cur_ssid : cred.ssid);
    snprintf(s->ip, sizeof s->ip, "%s", cur_ip);
    snprintf(s->note, sizeof s->note, "%s", note);
    s->n = found_n;
    memcpy(s->ap, found, sizeof found);
}

static void wifi_act(int what)
{
    if (what == WIFI_SCAN) {
        if (!radio_on) {
            if (prefs_wifi()) wifi_apply(true);
            if (!radio_on) { set_note(radio_failed ? "радио не запустилось" : "включите Wi-Fi в настройках"); return; }
        }
        scanning = true, found_n = 0;
        set_note("");
        if (!scan_start_now()) scanning = false, set_note("поиск не начался");
        return;
    }
    if (what == WIFI_RECONNECT) {
        if (!prefs_wifi()) return;
        if (cred.ssid[0] && radio_on) { join_now(cred.ssid, cred.pass); return; }
        if (radio_on) esp_wifi_stop(), radio_on = false;
        wifi_apply(true);
        return;
    }
    if (radio_on) esp_wifi_disconnect();
    connecting = connected = false, cur_ip[0] = 0, want_ssid[0] = 0;
    cred_clear();
    set_note("");
}

static void wifi_join(const char *ssid, const char *pass) { join_now(ssid, pass); }

void wifi_page_bind(void) { wifi_on_page(wifi_query, wifi_act, wifi_join); }
