/* Wi-Fi radio for the settings toggle and the Wi-Fi menu page. Starts station mode with no network join:
   SSID, password and scan stay out. Default is off, matching the saved prefs. */
#include "board.h"
#include "net.h"
#include "prefs.h"
#include "esp_event.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "esp_wifi.h"

static const char *TAG = "wifi";
static bool stack_ready, radio_on, radio_failed;

static bool wifi_stack(void)
{
    if (stack_ready) return true;
    if (esp_netif_init() != ESP_OK) return false;
    esp_err_t loop = esp_event_loop_create_default();
    if (loop != ESP_OK && loop != ESP_ERR_INVALID_STATE) return false;
    if (!esp_netif_create_default_wifi_sta()) return false;
    wifi_init_config_t cfg = WIFI_INIT_CONFIG_DEFAULT();
    if (esp_wifi_init(&cfg) != ESP_OK) return false;
    if (esp_wifi_set_storage(WIFI_STORAGE_RAM) != ESP_OK) return false;
    if (esp_wifi_set_mode(WIFI_MODE_STA) != ESP_OK) return false;
    stack_ready = true;
    return true;
}

void wifi_apply(bool on)
{
    if (on) {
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
            esp_wifi_set_ps(WIFI_PS_MIN_MODEM); /* share the radio with Bluetooth and light sleep */
            radio_on = true;
            radio_failed = false;
            ESP_LOGI(TAG, "station on, no network joined");
        }
        prefs_wifi_report(1);
    } else {
        if (radio_on) {
            esp_wifi_stop();
            radio_on = false;
            ESP_LOGI(TAG, "station off");
        }
        radio_failed = false;
        prefs_wifi_report(0);
    }
}

static void wifi_query(wifi_page_t *s)
{
    s->on = prefs_wifi();
    s->started = radio_on;
    s->failed = radio_failed;
}

static void wifi_act(int what)
{
    if (what == WIFI_RECONNECT) { /* restart the station the same way Bluetooth drops the phone so it comes back */
        if (!prefs_wifi()) return;
        if (radio_on) esp_wifi_stop(), radio_on = false;
        wifi_apply(true);
        return;
    }
    /* forget: nothing is stored yet, so this only drops a join if one is up */
    if (radio_on) esp_wifi_disconnect();
}

void wifi_page_bind(void) { wifi_on_page(wifi_query, wifi_act); }
