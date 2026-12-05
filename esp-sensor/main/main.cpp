// ParkSmart fake lot sensor for ESP32-S3 (ESP-IDF, C++).
//
// Joins Wi-Fi and serves GET /status on port 80 in exactly the JSON that
// sensors.py on the Pi expects (same behaviour as fake_sensor.py):
//   {"seq","occupied","capacity","entries_total","exits_total",
//    "last_entry_ago_s","last_exit_ago_s","uptime_s","status"}
#include <algorithm>
#include <cinttypes>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <mutex>

#include "esp_event.h"
#include "esp_http_server.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "esp_random.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/event_groups.h"
#include "nvs_flash.h"
#include "sdkconfig.h"

static const char *TAG = "fake_sensor";

// ---------------------------------------------------------------------------
// The fake lot: noisy sine-wave occupancy every tick, counters stay consistent
// (entries_total - exits_total == occupied - start_occupied).
// ---------------------------------------------------------------------------
class FakeLot {
public:
    FakeLot(int capacity, int start_occupied)
        : capacity_(capacity),
          start_occupied_(std::min(start_occupied, capacity)),
          occupied_(start_occupied_) {}

    void tick() {
        std::lock_guard<std::mutex> g(m_);
        const int64_t now = esp_timer_get_time();
        const float elapsed_s = static_cast<float>(now) / 1000000.0f;

        // Sine wave oscillating between 15% and 85% of capacity over a 120s period
        constexpr float kPeriodS = 120.0f;
        constexpr float kNoiseFrac = 0.04f;  // +/- 4% capacity noise
        constexpr float kTwoPi = 6.28318530718f;

        // Start phase at start_occupied_ so there isn't a huge jump on tick 1
        const float start_frac = capacity_ > 0
            ? static_cast<float>(start_occupied_) / static_cast<float>(capacity_)
            : 0.5f;
        const float clamped_norm = std::clamp((start_frac - 0.50f) / 0.35f, -1.0f, 1.0f);
        const float phase0 = std::asin(clamped_norm);

        const float wave = 0.50f + 0.35f * std::sin(phase0 + kTwoPi * (elapsed_s / kPeriodS));
        const float noise = rand_signed() * kNoiseFrac;
        const int target = std::clamp(
            static_cast<int>(std::lround(capacity_ * (wave + noise))),
            0, capacity_);

        const int delta = target - occupied_;
        // Occasional small background swap (1 car enters + 1 car exits)
        const int max_turnover = std::min(occupied_, capacity_ - occupied_);
        const int turnover = (max_turnover > 0 && (esp_random() % 4 == 0)) ? 1 : 0;

        const int arrivals = (delta > 0 ? delta : 0) + turnover;
        const int departures = (delta < 0 ? -delta : 0) + turnover;

        if (arrivals > 0) {
            occupied_ += arrivals;
            entries_total_ += arrivals;
            last_entry_us_ = now;
        }
        if (departures > 0) {
            occupied_ -= departures;
            exits_total_ += departures;
            last_exit_us_ = now;
        }
    }

    // Writes the /status JSON into buf, returns its length.
    int payload(char *buf, size_t len) {
        std::lock_guard<std::mutex> g(m_);
        ++seq_;
        const int64_t now = esp_timer_get_time();
        char entry_ago[24], exit_ago[24];
        ago(last_entry_us_, now, entry_ago, sizeof entry_ago);
        ago(last_exit_us_, now, exit_ago, sizeof exit_ago);
        return snprintf(buf, len,
                        "{\"seq\":%" PRIu32 ",\"occupied\":%d,\"capacity\":%d,"
                        "\"entries_total\":%d,\"exits_total\":%d,"
                        "\"last_entry_ago_s\":%s,\"last_exit_ago_s\":%s,"
                        "\"uptime_s\":%" PRId64 ",\"status\":\"ok\"}",
                        seq_, occupied_, capacity_, entries_total_, exits_total_,
                        entry_ago, exit_ago, now / 1000000);
    }

private:
    // Uniform float in [-1.0, 1.0]
    static float rand_signed() {
        return (static_cast<float>(esp_random()) / static_cast<float>(UINT32_MAX)) * 2.0f - 1.0f;
    }

    // -1 = never happened -> JSON null
    static void ago(int64_t t_us, int64_t now_us, char *out, size_t n) {
        if (t_us < 0) snprintf(out, n, "null");
        else snprintf(out, n, "%" PRId64, (now_us - t_us) / 1000000);
    }

    std::mutex m_;
    int capacity_;
    int start_occupied_;
    int occupied_;
    int entries_total_ = 0;
    int exits_total_ = 0;
    uint32_t seq_ = 0;
    int64_t last_entry_us_ = -1;
    int64_t last_exit_us_ = -1;
};

static FakeLot g_lot(CONFIG_PS_CAPACITY, CONFIG_PS_START_OCCUPIED);

// ---------------------------------------------------------------------------
// HTTP: GET /status
// ---------------------------------------------------------------------------
static esp_err_t status_get(httpd_req_t *req) {
    char body[256];
    const int n = g_lot.payload(body, sizeof body);
    httpd_resp_set_type(req, "application/json");
    httpd_resp_set_hdr(req, "Access-Control-Allow-Origin", "*");
    return httpd_resp_send(req, body, n);
}

static void start_http() {
    httpd_config_t config = HTTPD_DEFAULT_CONFIG();
    config.server_port = 80;  // sensors.py defaults to port 80
    httpd_handle_t server = nullptr;
    ESP_ERROR_CHECK(httpd_start(&server, &config));

    httpd_uri_t status_uri = {};
    status_uri.uri = "/status";
    status_uri.method = HTTP_GET;
    status_uri.handler = status_get;
    ESP_ERROR_CHECK(httpd_register_uri_handler(server, &status_uri));
    ESP_LOGI(TAG, "serving GET /status on port 80");
}

// ---------------------------------------------------------------------------
// Wi-Fi station
// ---------------------------------------------------------------------------
static EventGroupHandle_t s_wifi_events;
static constexpr EventBits_t GOT_IP_BIT = BIT0;

static void on_net_event(void *, esp_event_base_t base, int32_t id, void *data) {
    if (base == WIFI_EVENT && id == WIFI_EVENT_STA_START) {
        esp_wifi_connect();
    } else if (base == WIFI_EVENT && id == WIFI_EVENT_STA_DISCONNECTED) {
        xEventGroupClearBits(s_wifi_events, GOT_IP_BIT);
        ESP_LOGW(TAG, "Wi-Fi disconnected, retrying");
        esp_wifi_connect();
    } else if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) {
        auto *e = static_cast<ip_event_got_ip_t *>(data);
        ESP_LOGI(TAG, "got IP " IPSTR "  ->  http://" IPSTR "/status",
                 IP2STR(&e->ip_info.ip), IP2STR(&e->ip_info.ip));
        xEventGroupSetBits(s_wifi_events, GOT_IP_BIT);
    }
}

static void wifi_start() {
    s_wifi_events = xEventGroupCreate();
    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());
    esp_netif_create_default_wifi_sta();

    wifi_init_config_t cfg = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&cfg));
    ESP_ERROR_CHECK(esp_event_handler_register(WIFI_EVENT, ESP_EVENT_ANY_ID, &on_net_event, nullptr));
    ESP_ERROR_CHECK(esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP, &on_net_event, nullptr));

    wifi_config_t wc = {};
    strlcpy(reinterpret_cast<char *>(wc.sta.ssid), CONFIG_PS_WIFI_SSID, sizeof wc.sta.ssid);
    strlcpy(reinterpret_cast<char *>(wc.sta.password), CONFIG_PS_WIFI_PASSWORD, sizeof wc.sta.password);
    wc.sta.threshold.authmode = strlen(CONFIG_PS_WIFI_PASSWORD) ? WIFI_AUTH_WPA2_PSK : WIFI_AUTH_OPEN;

    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
    ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_STA, &wc));
    ESP_ERROR_CHECK(esp_wifi_start());
    // The Pi's request timeout is 1.5 s; modem sleep can add latency, so keep the radio awake.
    ESP_ERROR_CHECK(esp_wifi_set_ps(WIFI_PS_NONE));
}

// ---------------------------------------------------------------------------
extern "C" void app_main(void) {
    esp_err_t r = nvs_flash_init();
    if (r == ESP_ERR_NVS_NO_FREE_PAGES || r == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_ERROR_CHECK(nvs_flash_erase());
        r = nvs_flash_init();
    }
    ESP_ERROR_CHECK(r);

    wifi_start();
    xEventGroupWaitBits(s_wifi_events, GOT_IP_BIT, pdFALSE, pdTRUE, portMAX_DELAY);

    esp_timer_create_args_t targs = {};
    targs.callback = [](void *) { g_lot.tick(); };
    targs.name = "lot_tick";
    esp_timer_handle_t timer = nullptr;
    ESP_ERROR_CHECK(esp_timer_create(&targs, &timer));
    ESP_ERROR_CHECK(esp_timer_start_periodic(timer, static_cast<uint64_t>(CONFIG_PS_TICK_S) * 1000000ULL));

    start_http();
}
