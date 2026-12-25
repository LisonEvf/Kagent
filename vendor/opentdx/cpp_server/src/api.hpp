#pragma once

#include "http.hpp"
#include "mini_json.hpp"
#include "service.hpp"
#include "store.hpp"
#include "upstream.hpp"

#include <atomic>
#include <cstdint>
#include <filesystem>
#include <functional>
#include <memory>
#include <mutex>
#include <string>
#include <unordered_map>
#include <vector>

namespace tdx {

struct ApiConfig {
    bool upstream_enabled = true;
    std::int64_t realtime_ttl_ms = 3000;
    std::int64_t reference_ttl_ms = 300000;
    std::int64_t reference_long_ttl_ms = 3600000;
    std::int64_t sse_interval_ms = 1000;
    std::int64_t sse_min_interval_ms = 250;
    std::int64_t sse_max_interval_ms = 60000;
    std::int64_t sse_heartbeat_ms = 15000;
    int sse_retry_ms = 3000;
    int sse_max_symbols = 20;
    int sse_max_clients = 64;
    std::string parquet_root;
    std::string state_db;
    std::string feedback_file = "data\\feedback\\requirements.jsonl";
};

// HTTP/JSON presentation of the semantic TDX series service.  It reuses the
// same SemanticService / SemanticStore / UpstreamGateway as the old socket
// gateway; there is no downstream TDX binary protocol listener any more.
class Api {
public:
    struct Symbol {
        std::string market_key;  // CN.SH / CN.SZ / CN.BJ
        std::string code;
        std::string id;
    };

    Api(SemanticStore& store, SemanticService& service, UpstreamGateway& gateway,
        ApiConfig config, std::int64_t started_ms);

    void handle(const HttpRequest& req, HttpResponse& resp);

    std::atomic<std::uint64_t> requests_total{0};
    std::atomic<std::uint64_t> sse_connections_total{0};
    std::atomic<int> sse_connections_active{0};
    std::atomic<std::uint64_t> sse_events_sent{0};
    std::atomic<std::uint64_t> sse_bytes_sent{0};
    std::atomic<std::uint64_t> feedback_total{0};

    // Set by main after the HTTP server exists; used by /api/v1/status.
    std::function<int()> http_active_probe;

private:
    struct FetchResult {
        bool ok = false;
        int status = 200;
        std::string code;
        std::string message;
        Json data = Json::null();
        Json meta = Json::null();
    };

    SemanticStore& store_;
    SemanticService& service_;
    UpstreamGateway& gateway_;
    ApiConfig config_;
    std::int64_t started_ms_ = 0;
    std::atomic<std::uint64_t> request_seq_{0};
    std::atomic<std::uint64_t> event_seq_{0};
    std::atomic<std::uint64_t> stream_seq_{0};
    std::atomic<std::uint64_t> feedback_seq_{0};
    std::mutex feedback_mu_;
    std::mutex divisor_mu_;
    std::unordered_map<std::string, int> divisor_cache_;

    std::string next_request_id();
    int price_divisor(const std::string& instrument_id);
    Json base_meta(const std::string& request_id) const;
    Json series_meta(const ServiceReply& reply, const std::string& request_id) const;

    bool parse_symbol(const std::string& raw, Symbol& out, std::string& message) const;
    FetchResult fetch_klines(const Symbol& sym, int period_code,
                             const std::string& period_name, int times, int start,
                             int count, int adjust, const std::string& request_id);
    FetchResult fetch_tick(const Symbol& sym, bool historical, const std::string& date,
                           int start, int count, const std::string& request_id);
    FetchResult fetch_history_orders(const Symbol& sym, const std::string& date,
                                     const std::string& request_id);
    FetchResult fetch_failure(const ServiceReply& reply) const;

    void send_json(HttpResponse& resp, int status, const Json& body);
    void send_error(HttpResponse& resp, int status, const std::string& code,
                    const std::string& message, const std::string& request_id,
                    const std::string& field = "");

    void handle_klines(const HttpRequest& req, HttpResponse& resp, const Symbol& sym,
                       const std::string& request_id);
    void handle_intraday(const HttpRequest& req, HttpResponse& resp, const Symbol& sym,
                         bool historical, const std::string& request_id);
    void handle_history_orders(const HttpRequest& req, HttpResponse& resp, const Symbol& sym,
                               const std::string& request_id);
    void handle_instruments(const HttpRequest& req, HttpResponse& resp,
                            const std::string& request_id);
    void handle_instrument(const HttpRequest& req, HttpResponse& resp, const Symbol& sym,
                           const std::string& request_id);
    void handle_documents(const HttpRequest& req, HttpResponse& resp, const std::string& key,
                          const std::string& request_id);
    void handle_stream(const HttpRequest& req, HttpResponse& resp,
                       const std::string& request_id);
    void handle_feedback(const HttpRequest& req, HttpResponse& resp,
                         const std::string& request_id);
    void handle_meta(const HttpRequest& req, HttpResponse& resp,
                     const std::string& request_id);
    void handle_status(const HttpRequest& req, HttpResponse& resp,
                       const std::string& request_id);

    bool sse_send_raw(SOCKET sock, const std::string& text);
    bool sse_emit(SOCKET sock, const std::string& event, const Json& payload);
};

}  // namespace tdx
