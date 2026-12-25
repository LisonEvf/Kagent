#include "api.hpp"

#include "extra_codecs.hpp"
#include "log.hpp"
#include "protocol.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <set>
#include <stdexcept>
#include <sstream>
#include <thread>

namespace tdx {
namespace {

constexpr int kMaxKlineCount = 800;
constexpr int kMaxTickCount = 1000;

std::string lower_ascii(std::string s) {
    for (char& c : s) {
        if (c >= 'A' && c <= 'Z') c = static_cast<char>(c - 'A' + 'a');
    }
    return s;
}

std::string trim(const std::string& s) {
    std::size_t a = 0, b = s.size();
    while (a < b && (s[a] == ' ' || s[a] == '\t' || s[a] == '\r' || s[a] == '\n')) ++a;
    while (b > a && (s[b - 1] == ' ' || s[b - 1] == '\t' || s[b - 1] == '\r' || s[b - 1] == '\n')) --b;
    return s.substr(a, b - a);
}

std::vector<std::string> split_char(const std::string& s, char sep) {
    std::vector<std::string> out;
    std::size_t start = 0;
    while (start <= s.size()) {
        std::size_t p = s.find(sep, start);
        if (p == std::string::npos) p = s.size();
        out.push_back(s.substr(start, p - start));
        if (p == s.size()) break;
        start = p + 1;
    }
    return out;
}

std::vector<std::string> path_segments(const std::string& path) {
    std::vector<std::string> out;
    std::size_t i = 0;
    while (i < path.size()) {
        while (i < path.size() && path[i] == '/') ++i;
        if (i >= path.size()) break;
        std::size_t j = path.find('/', i);
        if (j == std::string::npos) j = path.size();
        out.push_back(path.substr(i, j - i));
        i = j;
    }
    return out;
}

bool parse_integer(const std::string& text, long long& value) {
    if (text.empty()) return false;
    std::size_t used = 0;
    try {
        value = std::stoll(text, &used, 10);
    } catch (...) {
        return false;
    }
    return used == text.size();
}

bool int_param(const HttpRequest& req, const std::string& name, long long fallback,
               long long minimum, long long maximum, long long& out, std::string& error) {
    if (!req.has_param(name)) {
        out = fallback;
        return true;
    }
    const std::string raw = req.param(name);
    long long parsed = 0;
    if (!parse_integer(raw, parsed)) {
        error = "query parameter '" + name + "' must be an integer";
        return false;
    }
    if (parsed < minimum || parsed > maximum) {
        error = "query parameter '" + name + "' must be between " +
                std::to_string(minimum) + " and " + std::to_string(maximum);
        return false;
    }
    out = parsed;
    return true;
}

int market_code(const std::string& market_key) {
    if (market_key == "CN.SZ") return 0;
    if (market_key == "CN.SH") return 1;
    if (market_key == "CN.BJ") return 2;
    return -1;
}

const char* period_name_for(int code) {
    switch (code) {
        case 0: return "5m";
        case 1: return "15m";
        case 2: return "30m";
        case 3: return "60m";
        case 4: return "1d";
        case 5: return "1w";
        case 6: return "1mo";
        case 7: return "1m";
        case 8: return "3m";
        case 9: return "1y";
        case 10: return "1q";
        case 13: return "5s";
        default: return "";
    }
}

bool parse_period(const std::string& raw, int& code, std::string& name) {
    const std::string s = lower_ascii(trim(raw));
    if (s.empty()) return false;
    if (s == "1m" || s == "1min") { code = 7; name = "1m"; return true; }
    if (s == "3m" || s == "3min") { code = 8; name = "3m"; return true; }
    if (s == "5m" || s == "5min") { code = 0; name = "5m"; return true; }
    if (s == "15m" || s == "15min") { code = 1; name = "15m"; return true; }
    if (s == "30m" || s == "30min") { code = 2; name = "30m"; return true; }
    if (s == "60m" || s == "1h" || s == "60min") { code = 3; name = "60m"; return true; }
    if (s == "1d" || s == "day" || s == "1day") { code = 4; name = "1d"; return true; }
    if (s == "1w" || s == "week" || s == "1week") { code = 5; name = "1w"; return true; }
    if (s == "1mo" || s == "month" || s == "1month") { code = 6; name = "1mo"; return true; }
    if (s == "1q" || s == "quarter" || s == "1quarter") { code = 10; name = "1q"; return true; }
    if (s == "1y" || s == "year" || s == "1year") { code = 9; name = "1y"; return true; }
    if (s == "seconds") { code = 13; name = "5s"; return true; }
    // TDX period 13 is the multi-second K-line family: `times` is the sampling
    // interval in seconds (legacy audit: times=5 -> 5s, times=15 -> 15s;
    // times=1 is only ~3s, the upstream minimum).  Accept `Ns` as a readable
    // alias here; the handlers seed the default times from this alias.
    if (s.size() >= 2 && s.back() == 's') {
        long long seconds = 0;
        if (parse_integer(s.substr(0, s.size() - 1), seconds) &&
            seconds >= 1 && seconds <= 1000) {
            code = 13;
            name = std::to_string(seconds) + "s";
            return true;
        }
    }
    long long numeric = 0;
    if (parse_integer(s, numeric) && numeric >= 0 && numeric <= 65535) {
        code = static_cast<int>(numeric);
        const char* known = period_name_for(code);
        name = *known ? known : std::to_string(code);
        return true;
    }
    return false;
}

int period_seconds_alias(const std::string& raw) {
    const std::string s = lower_ascii(trim(raw));
    if (s.size() < 2 || s.back() != 's' || s == "seconds") return 0;
    long long seconds = 0;
    if (!parse_integer(s.substr(0, s.size() - 1), seconds) ||
        seconds < 1 || seconds > 1000) return 0;
    return static_cast<int>(seconds);
}

bool parse_date(const std::string& raw, int& date_int) {
    if (raw.size() != 10 || raw[4] != '-' || raw[7] != '-') return false;
    for (std::size_t i = 0; i < raw.size(); ++i) {
        if (i == 4 || i == 7) continue;
        if (raw[i] < '0' || raw[i] > '9') return false;
    }
    const int y = std::stoi(raw.substr(0, 4));
    const int m = std::stoi(raw.substr(5, 2));
    const int d = std::stoi(raw.substr(8, 2));
    if (y < 1990 || y > 2200 || m < 1 || m > 12 || d < 1 || d > 31) return false;
    date_int = y * 10000 + m * 100 + d;
    return true;
}

std::string minute_label(int index) {
    if (index < 0 || index >= 240) return "";
    int minutes_of_day = index < 120 ? (9 * 60 + 30 + index) : (13 * 60 + (index - 120));
    char b[8];
    std::snprintf(b, sizeof(b), "%02d:%02d", minutes_of_day / 60, minutes_of_day % 60);
    return b;
}

double divisor_as_double(int divisor) {
    return divisor <= 0 ? 100.0 : static_cast<double>(divisor);
}

Json string_array(const std::vector<std::string>& values) {
    Json a = Json::array_value();
    for (const auto& v : values) a.array.push_back(Json::string_value(v));
    return a;
}

bool json_equal(const Json& a, const Json& b) {
    if (a.type != b.type) return false;
    switch (a.type) {
        case Json::Type::Null: return true;
        case Json::Type::Bool: return a.boolean == b.boolean;
        case Json::Type::Int: return a.integer == b.integer;
        case Json::Type::Double: return a.number == b.number;
        case Json::Type::String: return a.string == b.string;
        case Json::Type::Array: {
            if (a.array.size() != b.array.size()) return false;
            for (std::size_t i = 0; i < a.array.size(); ++i) {
                if (!json_equal(a.array[i], b.array[i])) return false;
            }
            return true;
        }
        case Json::Type::Object: {
            if (a.object.size() != b.object.size()) return false;
            for (const auto& kv : a.object) {
                const Json* other = b.get(kv.first);
                if (!other || !json_equal(kv.second, *other)) return false;
            }
            return true;
        }
    }
    return false;
}

bool hex_decode_strict(const std::string& text, Bytes& out) {
    out.clear();
    std::string s;
    s.reserve(text.size());
    for (char c : text) {
        if (c == ' ' || c == '\t' || c == '\r' || c == '\n') continue;
        s.push_back(c);
    }
    if (s.empty() || (s.size() % 2) != 0) return false;
    auto val = [](char c) -> int {
        if (c >= '0' && c <= '9') return c - '0';
        if (c >= 'a' && c <= 'f') return c - 'a' + 10;
        if (c >= 'A' && c <= 'F') return c - 'A' + 10;
        return -1;
    };
    out.reserve(s.size() / 2);
    for (std::size_t i = 0; i < s.size(); i += 2) {
        const int hi = val(s[i]), lo = val(s[i + 1]);
        if (hi < 0 || lo < 0) return false;
        out.push_back(static_cast<std::uint8_t>((hi << 4) | lo));
    }
    return true;
}

void put_code_six(Bytes& body, const std::string& code) {
    for (std::size_t i = 0; i < 6; ++i) {
        body.push_back(i < code.size() ? static_cast<std::uint8_t>(code[i]) : 0);
    }
}

Bytes frame_request(const Bytes& body) {
    Bytes raw;
    raw.reserve(10 + body.size());
    raw.push_back(0x0c);
    put_u32(raw, 0);
    raw.push_back(1);  // request version byte, not a u16: <BIBHH>
    put_u16(raw, static_cast<std::uint16_t>(body.size()));
    put_u16(raw, static_cast<std::uint16_t>(body.size()));
    raw.insert(raw.end(), body.begin(), body.end());
    return raw;
}

Bytes make_kline_request(int market, const std::string& code, int period, int times,
                         int start, int count, int adjust) {
    Bytes body;
    put_u16(body, 0x0523);
    put_u16(body, static_cast<std::uint16_t>(market));
    put_code_six(body, code);
    put_u16(body, static_cast<std::uint16_t>(period));
    put_u16(body, static_cast<std::uint16_t>(times));
    put_u16(body, static_cast<std::uint16_t>(start));
    put_u16(body, static_cast<std::uint16_t>(count));
    put_u16(body, static_cast<std::uint16_t>(adjust));
    for (int i = 0; i < 8; ++i) body.push_back(0);
    return frame_request(body);
}

Bytes make_tick_request(int market, const std::string& code, int start, int count) {
    Bytes body;
    put_u16(body, 0x0537);
    put_u16(body, static_cast<std::uint16_t>(market));
    put_code_six(body, code);
    put_u16(body, static_cast<std::uint16_t>(start));
    put_u16(body, static_cast<std::uint16_t>(count));
    return frame_request(body);
}

Bytes make_history_tick_request(int market, const std::string& code, int date_int) {
    Bytes body;
    put_u16(body, 0x0feb);
    put_i32(body, -date_int);
    body.push_back(static_cast<std::uint8_t>(market));
    put_code_six(body, code);
    return frame_request(body);
}

Bytes make_history_orders_request(int market, const std::string& code, int date_int) {
    Bytes body;
    put_u16(body, 0x0fb4);
    put_u32(body, static_cast<std::uint32_t>(date_int));
    body.push_back(static_cast<std::uint8_t>(market));
    put_code_six(body, code);
    return frame_request(body);
}

std::string msg_id_string(std::uint16_t id) {
    char b[16];
    std::snprintf(b, sizeof(b), "0x%04x", id);
    return b;
}

const ExtraCodec* resolve_codec(const std::string& key, std::string& error) {
    for (std::uint16_t id : extra_codec_ids()) {
        const ExtraCodec* c = find_extra_codec(id);
        if (c && key == c->name) return c;
    }
    std::string s = trim(key);
    int base = 10;
    if (s.size() > 2 && (s[0] == '0') && (s[1] == 'x' || s[1] == 'X')) {
        s = s.substr(2);
        base = 16;
    } else if (s.find_first_of("abcdefABCDEF") != std::string::npos) {
        base = 16;
    }
    if (s.empty()) {
        error = "empty protocol key";
        return nullptr;
    }
    unsigned long value = 0;
    try {
        std::size_t used = 0;
        value = std::stoul(s, &used, base);
        if (used != s.size()) {
            error = "protocol key is neither a registered codec name nor a message id";
            return nullptr;
        }
    } catch (...) {
        error = "protocol key is neither a registered codec name nor a message id";
        return nullptr;
    }
    if (value > 0xffffu) {
        error = "message id is outside the 16-bit protocol range";
        return nullptr;
    }
    const ExtraCodec* codec = find_extra_codec(static_cast<std::uint16_t>(value));
    if (!codec) error = "no semantic document codec is registered for this message id";
    return codec;
}

struct SseSymbolState {
    Api::Symbol symbol;
    bool has_data = false;
    Json prev_data = Json::null();
    bool in_error = false;
    std::string last_error;
};

}  // namespace

Api::Api(SemanticStore& store, SemanticService& service, UpstreamGateway& gateway,
         ApiConfig config, std::int64_t started_ms)
    : store_(store),
      service_(service),
      gateway_(gateway),
      config_(std::move(config)),
      started_ms_(started_ms) {}

std::string Api::next_request_id() {
    char b[32];
    std::snprintf(b, sizeof(b), "req-%06llu",
                  static_cast<unsigned long long>(request_seq_.fetch_add(1) + 1));
    return b;
}

Json Api::base_meta(const std::string& request_id) const {
    Json m = Json::object_value();
    m.set("request_id", Json::string_value(request_id));
    m.set("server_time", Json::string_value(iso8601_shanghai(static_cast<std::int64_t>(unix_ms()))));
    return m;
}

Json Api::series_meta(const ServiceReply& reply, const std::string& request_id) const {
    Json m = base_meta(request_id);
    m.set("from_store", Json::boolean_value(reply.from_store));
    m.set("refreshed", Json::boolean_value(reply.refreshed));
    m.set("finalized", Json::boolean_value(reply.meta.finalized));
    if (reply.meta.observed_ms > 0) {
        m.set("observed_ms", Json::int_value(reply.meta.observed_ms));
        m.set("observed_at", Json::string_value(iso8601_shanghai(reply.meta.observed_ms)));
    } else {
        m.set("observed_ms", Json::null());
        m.set("observed_at", Json::null());
    }
    if (!reply.meta.finalized && reply.meta.expires_ms > 0) {
        m.set("expires_ms", Json::int_value(reply.meta.expires_ms));
        m.set("expires_at", Json::string_value(iso8601_shanghai(reply.meta.expires_ms)));
    } else {
        m.set("expires_ms", Json::null());
        m.set("expires_at", Json::null());
    }
    std::string source = "store";
    if (reply.note.find("canonical") != std::string::npos) source = "canonical";
    else if (reply.refreshed) source = "upstream";
    m.set("source", Json::string_value(source));
    m.set("note", Json::string_value(reply.note));
    return m;
}

int Api::price_divisor(const std::string& instrument_id) {
    {
        std::lock_guard<std::mutex> lk(divisor_mu_);
        auto it = divisor_cache_.find(instrument_id);
        if (it != divisor_cache_.end()) return it->second;
    }
    int divisor = 100;
    InstrumentInfo info;
    std::string error;
    if (store_.lookup_instrument(instrument_id, info, error)) {
        divisor = 1;
        for (int i = 0; i < info.decimal_point && i < 8; ++i) divisor *= 10;
    }
    std::lock_guard<std::mutex> lk(divisor_mu_);
    divisor_cache_[instrument_id] = divisor;
    return divisor;
}

bool Api::parse_symbol(const std::string& raw, Symbol& out, std::string& message) const {
    std::string s = trim(raw);
    for (char& c : s) {
        if (c >= 'a' && c <= 'z') c = static_cast<char>(c - 'a' + 'A');
    }
    std::string market, code;
    std::vector<std::string> parts = split_char(s, '.');
    if (parts.size() == 3 && parts[0] == "CN" &&
        (parts[1] == "SH" || parts[1] == "SZ" || parts[1] == "BJ")) {
        market = parts[1];
        code = parts[2];
    } else if (parts.size() == 2 &&
               (parts[1] == "SH" || parts[1] == "SZ" || parts[1] == "BJ")) {
        code = parts[0];
        market = parts[1];
    } else if (s.size() > 2 && (s[0] == 'S' || s[0] == 'B') &&
               (s[1] == 'H' || s[1] == 'Z' || s[1] == 'J')) {
        market = s.substr(0, 2);
        code = s.substr(2);
        if (!code.empty() && code[0] == '.') code.erase(0, 1);
    } else {
        message = "symbol must be canonical or market-qualified, e.g. CN.SH.600000, "
                  "SH600000 or 600000.SH";
        return false;
    }
    if (market != "SH" && market != "SZ" && market != "BJ") {
        message = "unsupported exchange in symbol (expected SH, SZ or BJ)";
        return false;
    }
    if (code.empty() || code.size() > 6) {
        message = "symbol code must contain 1..6 characters";
        return false;
    }
    for (char c : code) {
        const bool ok = (c >= '0' && c <= '9') || (c >= 'A' && c <= 'Z');
        if (!ok) {
            message = "symbol code may only contain digits and letters";
            return false;
        }
    }
    out.market_key = "CN." + market;
    out.code = code;
    out.id = out.market_key + "." + code;
    return true;
}

Api::FetchResult Api::fetch_failure(const ServiceReply& reply) const {
    FetchResult out;
    out.ok = false;
    out.message = reply.error.empty() ? "semantic service could not produce the data" : reply.error;
    if (reply.error.find("upstream is disabled") != std::string::npos) {
        out.status = 503;
        out.code = "upstream_disabled";
    } else {
        out.status = 502;
        out.code = "data_unavailable";
    }
    return out;
}

Api::FetchResult Api::fetch_klines(const Symbol& sym, int period_code,
                                   const std::string& period_name, int times, int start,
                                   int count, int adjust, const std::string& request_id) {
    FetchResult out;
    const int market = market_code(sym.market_key);
    if (market < 0) {
        out.status = 400;
        out.code = "invalid_symbol";
        out.message = "unsupported market";
        return out;
    }
    const Bytes raw = make_kline_request(market, sym.code, period_code, times, start, count, adjust);
    QuerySpec spec;
    std::string error;
    if (!decode_query(raw, now_ms(), spec, error)) {
        out.status = 400;
        out.code = "invalid_argument";
        out.message = error;
        return out;
    }
    ServiceReply reply = service_.handle(spec, raw);
    if (!reply.ok) return fetch_failure(reply);
    KlineBody body;
    if (!parse_kline(reply.body, spec.period, body, error)) {
        out.status = 502;
        out.code = "invalid_upstream_payload";
        out.message = "upstream K-line body could not be parsed: " + error;
        return out;
    }
    // TDX K-line prices are encoded in milli-yuan (x1000) for every market;
    // this is confirmed by all 3,899,555 md.bar rows whose extra.price_divisor
    // is 1000.0 (and by the 3-year backfill's original /1000 conversion).
    // Unlike TickChart, the K-line scale is not the display decimal_point of
    // the instrument.
    const int divisor = 1000;
    const double d = divisor_as_double(divisor);
    Json data = Json::object_value();
    data.set("symbol", Json::string_value(sym.id));
    data.set("market", Json::string_value(sym.market_key));
    data.set("code", Json::string_value(sym.code));
    data.set("period", Json::string_value(period_name));
    data.set("period_code", Json::int_value(period_code));
    data.set("times", Json::int_value(times));
    data.set("start", Json::int_value(start));
    data.set("adjust", Json::int_value(adjust));
    data.set("price_divisor", Json::int_value(divisor));
    data.set("count", Json::int_value(static_cast<std::int64_t>(body.bars.size())));
    Json bars = Json::array_value();
    for (const auto& bar : body.bars) {
        Json b = Json::object_value();
        std::string label;
        if (kline_time_label(bar.date_num, spec.period, label)) {
            b.set("time", Json::string_value(label));
        } else {
            b.set("time", Json::null());
        }
        b.set("date_num", Json::int_value(bar.date_num));
        b.set("open", Json::double_value(static_cast<double>(bar.open_raw) / d));
        b.set("high", Json::double_value(static_cast<double>(bar.high_raw) / d));
        b.set("low", Json::double_value(static_cast<double>(bar.low_raw) / d));
        b.set("close", Json::double_value(static_cast<double>(bar.close_raw) / d));
        b.set("volume", Json::double_value(bar.volume));
        b.set("amount", Json::double_value(bar.amount));
        if (bar.has_counts) {
            b.set("up_count", Json::int_value(bar.up_count));
            b.set("down_count", Json::int_value(bar.down_count));
        } else {
            b.set("up_count", Json::null());
            b.set("down_count", Json::null());
        }
        bars.array.push_back(std::move(b));
    }
    data.set("bars", std::move(bars));
    out.ok = true;
    out.data = std::move(data);
    out.meta = series_meta(reply, request_id);
    return out;
}

Api::FetchResult Api::fetch_tick(const Symbol& sym, bool historical, const std::string& date,
                                 int start, int count, const std::string& request_id) {
    FetchResult out;
    const int market = market_code(sym.market_key);
    if (market < 0) {
        out.status = 400;
        out.code = "invalid_symbol";
        out.message = "unsupported market";
        return out;
    }
    Bytes raw;
    if (historical) {
        int date_int = 0;
        if (!parse_date(date, date_int)) {
            out.status = 400;
            out.code = "invalid_date";
            out.message = "query parameter 'date' must be a valid YYYY-MM-DD date";
            return out;
        }
        raw = make_history_tick_request(market, sym.code, date_int);
    } else {
        raw = make_tick_request(market, sym.code, start, count);
    }
    QuerySpec spec;
    std::string error;
    if (!decode_query(raw, now_ms(), spec, error)) {
        out.status = 400;
        out.code = "invalid_argument";
        out.message = error;
        return out;
    }
    ServiceReply reply = service_.handle(spec, raw);
    if (!reply.ok) return fetch_failure(reply);
    std::vector<TickPoint> points;
    if (historical) {
        HistoryTickBody body;
        if (!parse_history_tick_chart(reply.body, body, error)) {
            out.status = 502;
            out.code = "invalid_upstream_payload";
            out.message = "upstream history intraday body could not be parsed: " + error;
            return out;
        }
        points = std::move(body.points);
    } else {
        TickBody body;
        if (!parse_tick_chart(reply.body, body, error)) {
            out.status = 502;
            out.code = "invalid_upstream_payload";
            out.message = "upstream intraday body could not be parsed: " + error;
            return out;
        }
        points = std::move(body.points);
    }
    const int divisor = price_divisor(sym.id);
    const double d = divisor_as_double(divisor);
    const double avg_d = d * 100.0;
    const int base_index = historical ? 0 : start;
    Json data = Json::object_value();
    data.set("symbol", Json::string_value(sym.id));
    data.set("market", Json::string_value(sym.market_key));
    data.set("code", Json::string_value(sym.code));
    data.set("trade_date", Json::string_value(spec.trade_date));
    data.set("time_inferred", Json::boolean_value(true));
    data.set("price_divisor", Json::int_value(divisor));
    data.set("count", Json::int_value(static_cast<std::int64_t>(points.size())));
    if (!historical) data.set("start", Json::int_value(start));
    Json arr = Json::array_value();
    for (std::size_t i = 0; i < points.size(); ++i) {
        const TickPoint& p = points[i];
        Json q = Json::object_value();
        const int index = base_index + static_cast<int>(i);
        q.set("index", Json::int_value(index));
        const std::string label = minute_label(index);
        q.set("time", label.empty() ? Json::null() : Json::string_value(label));
        q.set("price", Json::double_value(static_cast<double>(p.price) / d));
        q.set("avg_price", Json::double_value(static_cast<double>(p.avg_price) / avg_d));
        q.set("volume", Json::int_value(p.volume));
        q.set("price_delta", Json::int_value(p.price_delta));
        q.set("avg_delta", Json::int_value(p.avg_delta));
        q.set("volume_delta", Json::int_value(p.volume_delta));
        arr.array.push_back(std::move(q));
    }
    data.set("points", std::move(arr));
    out.ok = true;
    out.data = std::move(data);
    out.meta = series_meta(reply, request_id);
    return out;
}

Api::FetchResult Api::fetch_history_orders(const Symbol& sym, const std::string& date,
                                           const std::string& request_id) {
    FetchResult out;
    const int market = market_code(sym.market_key);
    if (market < 0) {
        out.status = 400;
        out.code = "invalid_symbol";
        out.message = "unsupported market";
        return out;
    }
    int date_int = 0;
    if (!parse_date(date, date_int)) {
        out.status = 400;
        out.code = "invalid_date";
        out.message = "query parameter 'date' must be a valid YYYY-MM-DD date";
        return out;
    }
    const Bytes raw = make_history_orders_request(market, sym.code, date_int);
    QuerySpec spec;
    std::string error;
    if (!decode_query(raw, now_ms(), spec, error)) {
        out.status = 400;
        out.code = "invalid_argument";
        out.message = error;
        return out;
    }
    ServiceReply reply = service_.handle(spec, raw);
    if (!reply.ok) return fetch_failure(reply);
    HistoryOrdersBody body;
    if (!parse_history_orders(reply.body, body, error)) {
        out.status = 502;
        out.code = "invalid_upstream_payload";
        out.message = "upstream history minutes body could not be parsed: " + error;
        return out;
    }
    const int divisor = price_divisor(sym.id);
    const double d = divisor_as_double(divisor);
    Json data = Json::object_value();
    data.set("symbol", Json::string_value(sym.id));
    data.set("market", Json::string_value(sym.market_key));
    data.set("code", Json::string_value(sym.code));
    data.set("trade_date", Json::string_value(spec.trade_date));
    data.set("pre_close", Json::double_value(static_cast<double>(body.pre_close)));
    data.set("time_inferred", Json::boolean_value(true));
    data.set("price_divisor", Json::int_value(divisor));
    data.set("count", Json::int_value(static_cast<std::int64_t>(body.points.size())));
    Json arr = Json::array_value();
    for (std::size_t i = 0; i < body.points.size(); ++i) {
        const HistoryOrderPoint& p = body.points[i];
        Json q = Json::object_value();
        q.set("index", Json::int_value(static_cast<std::int64_t>(i)));
        const std::string label = minute_label(static_cast<int>(i));
        q.set("time", label.empty() ? Json::null() : Json::string_value(label));
        q.set("price", Json::double_value(static_cast<double>(p.last_raw) / d));
        q.set("avg_price", Json::double_value(static_cast<double>(p.avg_scaled) / (d * 100.0)));
        q.set("volume", Json::int_value(p.volume_delta));
        q.set("price_delta", Json::int_value(p.price_delta));
        q.set("avg_delta", Json::int_value(p.avg_delta));
        q.set("volume_delta", Json::int_value(p.volume_delta));
        arr.array.push_back(std::move(q));
    }
    data.set("points", std::move(arr));
    out.ok = true;
    out.data = std::move(data);
    out.meta = series_meta(reply, request_id);
    return out;
}

void Api::send_json(HttpResponse& resp, int status, const Json& body) {
    resp.status = status;
    resp.content_type = "application/json; charset=utf-8";
    resp.body = json_dump(body);
}

void Api::send_error(HttpResponse& resp, int status, const std::string& code,
                     const std::string& message, const std::string& request_id,
                     const std::string& field) {
    Json error = Json::object_value();
    error.set("code", Json::string_value(code));
    error.set("message", Json::string_value(message));
    if (!field.empty()) error.set("field", Json::string_value(field));
    Json out = Json::object_value();
    out.set("error", std::move(error));
    out.set("meta", base_meta(request_id));
    send_json(resp, status, out);
}

void Api::handle_klines(const HttpRequest& req, HttpResponse& resp, const Symbol& sym,
                        const std::string& request_id) {
    std::string error;
    int period_code = 0;
    long long times = 5, start = 0, count = 100, adjust = 0;
    std::string period_name;
    const std::string period_raw = req.param("period", "1d");
    if (!parse_period(period_raw, period_code, period_name)) {
        send_error(resp, 400, "invalid_parameter",
                   "query parameter 'period' must be one of 1m,3m,5m,15m,30m,60m,1d,1w,1mo,1q,1y,"
                   "Ns (seconds) or a numeric TDX period code", request_id, "period");
        return;
    }
    const int seconds_alias = period_seconds_alias(period_raw);
    const long long default_times = period_code == 13
                                        ? (seconds_alias > 0 ? seconds_alias : 5)
                                        : 1;
    if (!int_param(req, "times", default_times, 1, 1000, times, error) ||
        !int_param(req, "start", 0, 0, 65535, start, error) ||
        !int_param(req, "count", 100, 1, kMaxKlineCount, count, error) ||
        !int_param(req, "adjust", 0, 0, 2, adjust, error)) {
        send_error(resp, 400, "invalid_parameter", error, request_id);
        return;
    }
    if (period_code == 13) period_name = std::to_string(times) + "s";
    FetchResult r = fetch_klines(sym, static_cast<int>(period_code), period_name,
                                 static_cast<int>(times), static_cast<int>(start),
                                 static_cast<int>(count), static_cast<int>(adjust), request_id);
    if (!r.ok) {
        send_error(resp, r.status, r.code, r.message, request_id);
        return;
    }
    Json out = Json::object_value();
    out.set("data", std::move(r.data));
    out.set("meta", std::move(r.meta));
    send_json(resp, 200, out);
}

void Api::handle_intraday(const HttpRequest& req, HttpResponse& resp, const Symbol& sym,
                          bool historical, const std::string& request_id) {
    std::string error;
    long long start = 0, count = 0;
    if (!int_param(req, "start", 0, 0, 65535, start, error) ||
        !int_param(req, "count", 0, 0, kMaxTickCount, count, error)) {
        send_error(resp, 400, "invalid_parameter", error, request_id);
        return;
    }
    const std::string date = historical ? req.param("date") : std::string();
    if (historical && date.empty()) {
        send_error(resp, 400, "missing_parameter",
                   "history intraday requires query parameter 'date=YYYY-MM-DD'",
                   request_id, "date");
        return;
    }
    FetchResult r = fetch_tick(sym, historical, date, static_cast<int>(start),
                               static_cast<int>(count), request_id);
    if (!r.ok) {
        send_error(resp, r.status, r.code, r.message, request_id);
        return;
    }
    Json out = Json::object_value();
    out.set("data", std::move(r.data));
    out.set("meta", std::move(r.meta));
    send_json(resp, 200, out);
}

void Api::handle_history_orders(const HttpRequest& req, HttpResponse& resp, const Symbol& sym,
                                const std::string& request_id) {
    const std::string date = req.param("date");
    if (date.empty()) {
        send_error(resp, 400, "missing_parameter",
                   "history minutes requires query parameter 'date=YYYY-MM-DD'",
                   request_id, "date");
        return;
    }
    FetchResult r = fetch_history_orders(sym, date, request_id);
    if (!r.ok) {
        send_error(resp, r.status, r.code, r.message, request_id);
        return;
    }
    Json out = Json::object_value();
    out.set("data", std::move(r.data));
    out.set("meta", std::move(r.meta));
    send_json(resp, 200, out);
}

void Api::handle_instruments(const HttpRequest& req, HttpResponse& resp,
                             const std::string& request_id) {
    std::string error;
    long long limit = 20, offset = 0;
    if (!int_param(req, "limit", 20, 1, 200, limit, error) ||
        !int_param(req, "offset", 0, 0, 1000000, offset, error)) {
        send_error(resp, 400, "invalid_parameter", error, request_id);
        return;
    }
    std::string query = req.param("q");
    if (query.empty()) query = req.param("query");
    std::string market = trim(req.param("market"));
    if (!market.empty()) {
        std::string upper = market;
        for (char& c : upper) {
            if (c >= 'a' && c <= 'z') c = static_cast<char>(c - 'a' + 'A');
        }
        if (upper == "SH" || upper == "SZ" || upper == "BJ") market = "CN." + upper;
        else if (upper == "CN.SH" || upper == "CN.SZ" || upper == "CN.BJ") market = upper;
        else {
            send_error(resp, 400, "invalid_parameter",
                       "query parameter 'market' must be SH, SZ, BJ, CN.SH, CN.SZ or CN.BJ",
                       request_id, "market");
            return;
        }
    }
    std::vector<InstrumentInfo> rows;
    int total = 0;
    if (!store_.search_instruments(query, market, static_cast<int>(limit),
                                   static_cast<int>(offset), rows, total, error)) {
        send_error(resp, 503, "instrument_catalog_unavailable",
                   "canonical ref.instrument catalog is not available: " + error,
                   request_id);
        return;
    }
    Json data = Json::array_value();
    for (const auto& info : rows) {
        Json item = Json::object_value();
        item.set("instrument_id", Json::string_value(info.instrument_id));
        item.set("market", Json::string_value(info.market_key));
        item.set("code", Json::string_value(info.code));
        item.set("name", Json::string_value(info.name));
        item.set("kind", Json::string_value(info.instrument_kind));
        item.set("status", Json::string_value(info.status));
        item.set("currency", Json::string_value(info.currency));
        item.set("volume_unit", Json::string_value(info.volume_unit));
        item.set("decimal_point", Json::int_value(info.decimal_point));
        int divisor = 1;
        for (int i = 0; i < info.decimal_point; ++i) divisor *= 10;
        item.set("price_divisor", Json::int_value(divisor));
        item.set("kline_price_divisor", Json::int_value(1000));
        data.array.push_back(std::move(item));
    }
    Json meta = base_meta(request_id);
    meta.set("total", Json::int_value(total));
    meta.set("limit", Json::int_value(limit));
    meta.set("offset", Json::int_value(offset));
    meta.set("returned", Json::int_value(static_cast<std::int64_t>(rows.size())));
    Json out = Json::object_value();
    out.set("data", std::move(data));
    out.set("meta", std::move(meta));
    send_json(resp, 200, out);
}

void Api::handle_instrument(const HttpRequest& req, HttpResponse& resp, const Symbol& sym,
                            const std::string& request_id) {
    (void)req;
    InstrumentInfo info;
    std::string error;
    if (!store_.lookup_instrument(sym.id, info, error)) {
        if (error.find("catalog not found") != std::string::npos) {
            send_error(resp, 503, "instrument_catalog_unavailable", error, request_id);
        } else {
            send_error(resp, 404, "instrument_not_found",
                       "instrument is not present in ref.instrument: " + sym.id, request_id);
        }
        return;
    }
    Json item = Json::object_value();
    item.set("instrument_id", Json::string_value(info.instrument_id));
    item.set("market", Json::string_value(info.market_key));
    item.set("code", Json::string_value(info.code));
    item.set("name", Json::string_value(info.name));
    item.set("kind", Json::string_value(info.instrument_kind));
    item.set("status", Json::string_value(info.status));
    item.set("currency", Json::string_value(info.currency));
    item.set("volume_unit", Json::string_value(info.volume_unit));
    item.set("decimal_point", Json::int_value(info.decimal_point));
    int divisor = 1;
    for (int i = 0; i < info.decimal_point; ++i) divisor *= 10;
    item.set("price_divisor", Json::int_value(divisor));
    item.set("kline_price_divisor", Json::int_value(1000));
    Json out = Json::object_value();
    out.set("data", std::move(item));
    out.set("meta", base_meta(request_id));
    send_json(resp, 200, out);
}

void Api::handle_documents(const HttpRequest& req, HttpResponse& resp,
                           const std::string& key, const std::string& request_id) {
    std::string error;
    const ExtraCodec* codec = resolve_codec(key, error);
    if (!codec) {
        send_error(resp, 404, "codec_not_found", error, request_id);
        return;
    }
    if (req.body.empty()) {
        send_error(resp, 400, "missing_request_body",
                   "POST a JSON object with request_body_hex, payload_hex or request_hex",
                   request_id);
        return;
    }
    Json input;
    if (!json_parse(req.body, input, error) || input.type != Json::Type::Object) {
        send_error(resp, 400, "invalid_json",
                   "request body must be a JSON object: " + error, request_id);
        return;
    }
    Bytes raw;
    const Json* body_hex = input.get("request_body_hex");
    const Json* payload_hex = input.get("payload_hex");
    const Json* request_hex = input.get("request_hex");
    if (body_hex && body_hex->type == Json::Type::String) {
        Bytes body;
        if (!hex_decode_strict(body_hex->string, body) || body.size() < 2 || body.size() > 0xffffu) {
            send_error(resp, 400, "invalid_hex",
                       "request_body_hex must be even-length hex for a 2..65535 byte TDX business body",
                       request_id);
            return;
        }
        if (read_u16(body.data()) != codec->msg_id) {
            send_error(resp, 400, "codec_mismatch",
                       "request_body_hex starts with a different msg_id", request_id);
            return;
        }
        raw = frame_request(body);
    } else if (payload_hex && payload_hex->type == Json::Type::String) {
        Bytes payload;
        if (!hex_decode_strict(payload_hex->string, payload) || payload.size() + 2 > 0xffffu) {
            send_error(resp, 400, "invalid_hex",
                       "payload_hex must be even-length hex for the bytes after msg_id",
                       request_id);
            return;
        }
        Bytes body;
        put_u16(body, codec->msg_id);
        body.insert(body.end(), payload.begin(), payload.end());
        raw = frame_request(body);
    } else if (request_hex && request_hex->type == Json::Type::String) {
        if (!hex_decode_strict(request_hex->string, raw) || raw.size() < 12) {
            send_error(resp, 400, "invalid_hex",
                       "request_hex must be a complete even-length hex TDX request frame",
                       request_id);
            return;
        }
        const std::uint16_t b1 = read_u16(raw.data() + 6);
        const std::uint16_t b2 = read_u16(raw.data() + 8);
        const std::size_t body_len = b1 ? b1 : b2;
        if (raw.size() < 10 + body_len || body_len < 2) {
            send_error(resp, 400, "invalid_request_frame",
                       "request_hex does not contain its declared body length", request_id);
            return;
        }
        if (read_u16(raw.data() + 10) != codec->msg_id) {
            send_error(resp, 400, "codec_mismatch",
                       "request_hex starts with a different msg_id", request_id);
            return;
        }
    } else {
        send_error(resp, 400, "missing_request_body",
                   "provide one of request_body_hex, payload_hex or request_hex", request_id);
        return;
    }

    ServiceReply reply = service_.handle_extra(*codec, raw);
    if (!reply.ok) {
        FetchResult fr = fetch_failure(reply);
        send_error(resp, fr.status, fr.code, fr.message, request_id);
        return;
    }
    Json document;
    if (!json_parse(reply.document_json, document, error)) {
        send_error(resp, 500, "invalid_document",
                   "stored protocol document is not valid JSON: " + error, request_id);
        return;
    }
    Json data = Json::object_value();
    data.set("protocol", Json::string_value(codec->name));
    data.set("msg_id", Json::string_value(msg_id_string(codec->msg_id)));
    data.set("msg_id_numeric", Json::int_value(codec->msg_id));
    data.set("document", std::move(document));
    Json meta = base_meta(request_id);
    meta.set("from_store", Json::boolean_value(reply.from_store));
    meta.set("refreshed", Json::boolean_value(reply.refreshed));
    meta.set("finalized", Json::boolean_value(reply.document_finalized));
    if (reply.document_observed_ms > 0) {
        meta.set("observed_ms", Json::int_value(reply.document_observed_ms));
        meta.set("observed_at", Json::string_value(iso8601_shanghai(reply.document_observed_ms)));
    } else {
        meta.set("observed_ms", Json::null());
        meta.set("observed_at", Json::null());
    }
    if (!reply.document_finalized && reply.document_expires_ms > 0) {
        meta.set("expires_ms", Json::int_value(reply.document_expires_ms));
        meta.set("expires_at", Json::string_value(iso8601_shanghai(reply.document_expires_ms)));
    } else {
        meta.set("expires_ms", Json::null());
        meta.set("expires_at", Json::null());
    }
    meta.set("source", Json::string_value(reply.refreshed ? "upstream" : "store"));
    meta.set("note", Json::string_value(reply.note));
    Json out = Json::object_value();
    out.set("data", std::move(data));
    out.set("meta", std::move(meta));
    send_json(resp, 200, out);
}

void Api::handle_feedback(const HttpRequest& req, HttpResponse& resp,
                          const std::string& request_id) {
    Json input;
    std::string error;
    if (!json_parse(req.body, input, error) || input.type != Json::Type::Object) {
        send_error(resp, 400, "invalid_json",
                   "feedback body must be a JSON object: " + error, request_id);
        return;
    }
    const Json* use_case_val = input.get("use_case");
    if (!use_case_val || use_case_val->type != Json::Type::String ||
        trim(use_case_val->string).empty()) {
        send_error(resp, 400, "missing_field",
                   "feedback requires a non-empty string field 'use_case'", request_id, "use_case");
        return;
    }
    if (use_case_val->string.size() > 4000) {
        send_error(resp, 400, "invalid_field",
                   "'use_case' is limited to 4000 characters", request_id, "use_case");
        return;
    }
    std::string role = "unspecified";
    if (const Json* v = input.get("role")) {
        if (v->type != Json::Type::String || v->string.size() > 64) {
            send_error(resp, 400, "invalid_field", "'role' must be a string of at most 64 characters",
                       request_id, "role");
            return;
        }
        if (!trim(v->string).empty()) role = trim(v->string);
    }
    std::string pain_points;
    if (const Json* v = input.get("pain_points")) {
        if (v->type != Json::Type::String || v->string.size() > 4000) {
            send_error(resp, 400, "invalid_field",
                       "'pain_points' must be a string of at most 4000 characters",
                       request_id, "pain_points");
            return;
        }
        pain_points = v->string;
    }
    std::string contact;
    if (const Json* v = input.get("contact")) {
        if (v->type != Json::Type::String || v->string.size() > 200) {
            send_error(resp, 400, "invalid_field",
                       "'contact' must be a string of at most 200 characters", request_id, "contact");
            return;
        }
        contact = v->string;
    }
    bool consent = false;
    if (const Json* v = input.get("consent_to_contact")) {
        if (v->type != Json::Type::Bool) {
            send_error(resp, 400, "invalid_field", "'consent_to_contact' must be a boolean",
                       request_id, "consent_to_contact");
            return;
        }
        consent = v->boolean;
    }
    std::vector<std::string> must_have;
    if (const Json* v = input.get("must_have")) {
        if (v->type != Json::Type::Array || v->array.size() > 20) {
            send_error(resp, 400, "invalid_field",
                       "'must_have' must be an array of at most 20 strings", request_id, "must_have");
            return;
        }
        for (const Json& item : v->array) {
            if (item.type != Json::Type::String || item.string.size() > 200) {
                send_error(resp, 400, "invalid_field",
                           "each 'must_have' entry must be a string of at most 200 characters",
                           request_id, "must_have");
                return;
            }
            must_have.push_back(item.string);
        }
    }
    const std::uint64_t seq = feedback_seq_.fetch_add(1) + 1;
    char idbuf[32];
    std::snprintf(idbuf, sizeof(idbuf), "fb-%06llu", static_cast<unsigned long long>(seq));
    const std::string received_at = iso8601_shanghai(static_cast<std::int64_t>(unix_ms()));
    Json record = Json::object_value();
    record.set("id", Json::string_value(idbuf));
    record.set("received_at", Json::string_value(received_at));
    record.set("remote_addr", Json::string_value(req.remote_addr));
    record.set("role", Json::string_value(role));
    record.set("use_case", Json::string_value(trim(use_case_val->string)));
    record.set("must_have", string_array(must_have));
    record.set("pain_points", Json::string_value(pain_points));
    record.set("contact", Json::string_value(contact));
    record.set("consent_to_contact", Json::boolean_value(consent));
    {
        std::lock_guard<std::mutex> lk(feedback_mu_);
        try {
            const std::filesystem::path path =
                std::filesystem::absolute(std::filesystem::path(config_.feedback_file));
            if (!path.parent_path().empty()) {
                std::filesystem::create_directories(path.parent_path());
            }
            std::ofstream os(path, std::ios::binary | std::ios::app);
            if (!os) throw std::runtime_error("cannot open feedback file for append");
            os << json_dump(record) << "\n";
            os.flush();
            if (!os) throw std::runtime_error("cannot write feedback file");
        } catch (const std::exception& e) {
            send_error(resp, 500, "feedback_storage_error",
                       std::string("feedback was not stored: ") + e.what(), request_id);
            return;
        }
    }
    feedback_total.fetch_add(1);
    Json data = Json::object_value();
    data.set("id", Json::string_value(idbuf));
    data.set("received_at", Json::string_value(received_at));
    Json out = Json::object_value();
    out.set("data", std::move(data));
    out.set("meta", base_meta(request_id));
    send_json(resp, 201, out);
}

void Api::handle_meta(const HttpRequest& req, HttpResponse& resp,
                      const std::string& request_id) {
    (void)req;
    Json data = Json::object_value();
    data.set("service", Json::string_value("streamTDX"));
    data.set("description",
             Json::string_value("Semantic A-share market data over HTTP JSON with Server-Sent Events"));
    data.set("api_version", Json::string_value("v1"));
    data.set("timezone", Json::string_value("Asia/Shanghai"));
    data.set("upstream_enabled", Json::boolean_value(config_.upstream_enabled));
    Json ttl = Json::object_value();
    ttl.set("live_ms", Json::int_value(config_.realtime_ttl_ms));
    ttl.set("reference_ms", Json::int_value(config_.reference_ttl_ms));
    ttl.set("reference_long_ms", Json::int_value(config_.reference_long_ttl_ms));
    data.set("ttl_ms", std::move(ttl));

    Json symbol = Json::object_value();
    symbol.set("canonical_format", Json::string_value("CN.SH.600000"));
    symbol.set("aliases", string_array({"SH600000", "600000.SH", "sh600000", "CN.SH.600000"}));
    symbol.set("markets", string_array({"CN.SH", "CN.SZ", "CN.BJ"}));
    symbol.set("note", Json::string_value(
        "A bare six-digit code is rejected because SZ/SH namespaces overlap."));
    data.set("symbol", std::move(symbol));

    Json eps = Json::array_value();
    auto endpoint = [&eps](const char* method, const char* path, const char* summary) {
        Json e = Json::object_value();
        e.set("method", Json::string_value(method));
        e.set("path", Json::string_value(path));
        e.set("summary", Json::string_value(summary));
        eps.array.push_back(std::move(e));
    };
    endpoint("GET", "/healthz", "liveness probe");
    endpoint("GET", "/api/v1/meta", "this capability document");
    endpoint("GET", "/api/v1/status", "runtime counters and SSE/upstream state");
    endpoint("GET", "/api/v1/instruments?q=&market=&limit=&offset=",
             "search canonical ref.instrument (name/code)");
    endpoint("GET", "/api/v1/instruments/{symbol}", "instrument metadata and price divisor");
    endpoint("GET", "/api/v1/klines/{symbol}?period=1d&count=100&start=0&adjust=0",
             "JSON OHLCV bars with human-readable times and normalized prices");
    endpoint("GET", "/api/v1/intraday/{symbol}?start=0&count=0",
             "today's intraday price/avg/volume series");
    endpoint("GET", "/api/v1/history/intraday/{symbol}?date=YYYY-MM-DD",
             "finalized historical intraday series");
    endpoint("GET", "/api/v1/history/minutes/{symbol}?date=YYYY-MM-DD",
             "240-minute historical series with pre_close");
    endpoint("POST", "/api/v1/documents/{codec-or-msg-id}",
             "semantic JSON for any of the 54 generic TDX document codecs");
    endpoint("GET", "/api/v1/stream?topic=intraday&symbols=A,B&interval_ms=1000",
             "multiplexed Server-Sent Events stream (topic=intraday|klines)");
    endpoint("POST", "/api/v1/feedback", "submit a market-data requirement or pain point");
    data.set("endpoints", std::move(eps));

    Json periods = Json::object_value();
    periods.set("1m", Json::int_value(7));
    periods.set("3m", Json::int_value(8));
    periods.set("5m", Json::int_value(0));
    periods.set("15m", Json::int_value(1));
    periods.set("30m", Json::int_value(2));
    periods.set("60m", Json::int_value(3));
    periods.set("1d", Json::int_value(4));
    periods.set("1w", Json::int_value(5));
    periods.set("1mo", Json::int_value(6));
    periods.set("1q", Json::int_value(10));
    periods.set("1y", Json::int_value(9));
    periods.set("5s", Json::int_value(13));
    Json kl = Json::object_value();
    kl.set("periods", std::move(periods));
    kl.set("default_period", Json::string_value("1d"));
    kl.set("default_count", Json::int_value(100));
    kl.set("max_count", Json::int_value(kMaxKlineCount));
    kl.set("adjust", Json::string_value("0=none, 1=forward, 2=backward (passed to upstream)"));
    kl.set("seconds_period_note", Json::string_value(
        "TDX period=13 is the multi-second series: times is the interval in seconds. "
        "period=5s implies times=5; period=15s/30s/60s imply their N. Numeric period=13 "
        "defaults to times=5; pass times explicitly to request another interval "
        "(legacy audit: times=1 is about 3 seconds, the upstream minimum)."));
    data.set("klines", std::move(kl));

    Json intraday = Json::object_value();
    intraday.set("points_per_day", Json::int_value(240));
    intraday.set("minute_template", Json::string_value("09:30..11:29, 13:00..14:59 (inferred)"));
    intraday.set("time_inferred", Json::boolean_value(true));
    intraday.set("max_count", Json::int_value(kMaxTickCount));
    intraday.set("note", Json::string_value(
        "count=0 means let upstream return its default/full series. Prices are divided by "
        "price_divisor; avg_price uses the legacy standard-protocol x100 dimension."));
    data.set("intraday", std::move(intraday));

    Json sse = Json::object_value();
    sse.set("endpoint", Json::string_value("/api/v1/stream"));
    sse.set("topics", string_array({"intraday", "klines"}));
    sse.set("interval_ms", Json::int_value(config_.sse_interval_ms));
    sse.set("min_interval_ms", Json::int_value(config_.sse_min_interval_ms));
    sse.set("max_interval_ms", Json::int_value(config_.sse_max_interval_ms));
    sse.set("heartbeat_ms", Json::int_value(config_.sse_heartbeat_ms));
    sse.set("retry_ms", Json::int_value(config_.sse_retry_ms));
    sse.set("max_symbols_per_stream", Json::int_value(config_.sse_max_symbols));
    sse.set("max_clients", Json::int_value(config_.sse_max_clients));
    sse.set("events", string_array({"stream.ready", "snapshot", "update", "stream.error"}));
    sse.set("reconnect", Json::string_value(
        "EventSource auto-reconnects using retry; every connection starts with complete "
        "snapshots, so no delta replay is required. Intraday update events are append-only "
        "point deltas; K-line changes are complete snapshot events."));
    data.set("sse", std::move(sse));

    Json docs = Json::object_value();
    docs.set("semantic_document_codecs", Json::int_value(static_cast<std::int64_t>(extra_codec_ids().size())));
    docs.set("endpoint", Json::string_value("/api/v1/documents/{codec-name-or-0xMSGID}"));
    docs.set("request", Json::string_value(
        "POST {\"request_body_hex\":\"<TDX business body including msg_id>\"} or "
        "{\"payload_hex\":\"<bytes after msg_id>\"} or {\"request_hex\":\"<full request frame>\"}"));
    docs.set("reference", Json::string_value("doc/http_api.md#generic-protocol-documents"));
    data.set("documents", std::move(docs));
    data.set("documentation", Json::string_value("doc/http_api.md"));

    Json out = Json::object_value();
    out.set("data", std::move(data));
    out.set("meta", base_meta(request_id));
    send_json(resp, 200, out);
}

void Api::handle_status(const HttpRequest& req, HttpResponse& resp,
                        const std::string& request_id) {
    (void)req;
    const std::int64_t now = static_cast<std::int64_t>(unix_ms());
    Json data = Json::object_value();
    data.set("service", Json::string_value("streamTDX"));
    data.set("started_at", Json::string_value(iso8601_shanghai(started_ms_)));
    data.set("uptime_s", Json::double_value(static_cast<double>(now - started_ms_) / 1000.0));
    data.set("upstream_enabled", Json::boolean_value(config_.upstream_enabled));

    Json http = Json::object_value();
    http.set("connections_active", Json::int_value(http_active_probe ? http_active_probe() : 0));
    http.set("requests_total", Json::int_value(static_cast<std::int64_t>(requests_total.load())));
    data.set("http", std::move(http));

    Json sem = Json::object_value();
    sem.set("hits", Json::int_value(static_cast<std::int64_t>(service_.semantic_hits.load())));
    sem.set("misses", Json::int_value(static_cast<std::int64_t>(service_.semantic_misses.load())));
    sem.set("stale_refreshes", Json::int_value(static_cast<std::int64_t>(service_.stale_refreshes.load())));
    sem.set("refresh_ok", Json::int_value(static_cast<std::int64_t>(service_.refresh_ok.load())));
    sem.set("refresh_fail", Json::int_value(static_cast<std::int64_t>(service_.refresh_fail.load())));
    sem.set("parse_fail", Json::int_value(static_cast<std::int64_t>(service_.parse_fail.load())));
    data.set("semantic", std::move(sem));

    Json up = Json::object_value();
    up.set("enabled", Json::boolean_value(config_.upstream_enabled));
    up.set("retry_count", Json::int_value(static_cast<std::int64_t>(gateway_.retry_count.load())));
    data.set("upstream", std::move(up));

    Json sse = Json::object_value();
    sse.set("connections_active", Json::int_value(sse_connections_active.load()));
    sse.set("connections_total", Json::int_value(static_cast<std::int64_t>(sse_connections_total.load())));
    sse.set("events_sent", Json::int_value(static_cast<std::int64_t>(sse_events_sent.load())));
    sse.set("bytes_sent", Json::int_value(static_cast<std::int64_t>(sse_bytes_sent.load())));
    sse.set("max_clients", Json::int_value(config_.sse_max_clients));
    sse.set("heartbeat_ms", Json::int_value(config_.sse_heartbeat_ms));
    data.set("sse", std::move(sse));

    Json store = Json::object_value();
    store.set("parquet_root", Json::string_value(config_.parquet_root));
    store.set("state_db", Json::string_value(config_.state_db));
    data.set("store", std::move(store));
    data.set("feedback_total", Json::int_value(static_cast<std::int64_t>(feedback_total.load())));

    Json out = Json::object_value();
    out.set("data", std::move(data));
    out.set("meta", base_meta(request_id));
    send_json(resp, 200, out);
}

bool Api::sse_send_raw(SOCKET sock, const std::string& text) {
    std::size_t sent = 0;
    while (sent < text.size()) {
        const int k = send(sock, text.data() + sent, static_cast<int>(text.size() - sent), 0);
        if (k <= 0) return false;
        sent += static_cast<std::size_t>(k);
    }
    sse_bytes_sent.fetch_add(text.size());
    return true;
}

bool Api::sse_emit(SOCKET sock, const std::string& event, const Json& payload) {
    const std::uint64_t id = event_seq_.fetch_add(1) + 1;
    const std::string block = "event: " + event + "\nid: " + std::to_string(id) +
                              "\ndata: " + json_dump(payload) + "\n\n";
    if (!sse_send_raw(sock, block)) return false;
    sse_events_sent.fetch_add(1);
    return true;
}

void Api::handle_stream(const HttpRequest& req, HttpResponse& resp,
                        const std::string& request_id) {
    std::string error;
    const std::string topic = req.param("topic");
    if (topic != "intraday" && topic != "klines") {
        send_error(resp, 400, "invalid_parameter",
                   "query parameter 'topic' is required and must be 'intraday' or 'klines'",
                   request_id, "topic");
        return;
    }
    std::vector<std::string> raw_symbols;
    for (const auto& v : req.params("symbols")) {
        for (const auto& piece : split_char(v, ',')) raw_symbols.push_back(piece);
    }
    for (const auto& v : req.params("symbol")) raw_symbols.push_back(v);
    if (raw_symbols.empty()) {
        send_error(resp, 400, "missing_parameter",
                   "query parameter 'symbols' is required (comma-separated, up to " +
                       std::to_string(config_.sse_max_symbols) + " symbols)",
                   request_id, "symbols");
        return;
    }
    std::vector<Symbol> symbols;
    std::set<std::string> seen;
    for (const auto& raw : raw_symbols) {
        if (trim(raw).empty()) continue;
        Symbol s;
        std::string why;
        if (!parse_symbol(raw, s, why)) {
            send_error(resp, 400, "invalid_symbol",
                       why + " (symbol '" + trim(raw) + "')", request_id, "symbols");
            return;
        }
        if (seen.insert(s.id).second) symbols.push_back(s);
    }
    if (symbols.empty()) {
        send_error(resp, 400, "missing_parameter", "no non-empty symbols were supplied",
                   request_id, "symbols");
        return;
    }
    if (static_cast<int>(symbols.size()) > config_.sse_max_symbols) {
        send_error(resp, 400, "too_many_symbols",
                   "a single SSE connection may watch at most " +
                       std::to_string(config_.sse_max_symbols) +
                       " symbols; open more connections for larger universes",
                   request_id, "symbols");
        return;
    }
    long long interval_ms = config_.sse_interval_ms;
    if (!int_param(req, "interval_ms", config_.sse_interval_ms,
                   config_.sse_min_interval_ms, config_.sse_max_interval_ms,
                   interval_ms, error)) {
        send_error(resp, 400, "invalid_parameter", error, request_id, "interval_ms");
        return;
    }
    const bool kline = topic == "klines";
    int period_code = 4;
    std::string period_name = "1d";
    long long times = 1, start = 0, count = 60, adjust = 0;
    if (kline) {
        const std::string period_raw = req.param("period", "1d");
        if (!parse_period(period_raw, period_code, period_name)) {
            send_error(resp, 400, "invalid_parameter", "unsupported 'period'", request_id, "period");
            return;
        }
        const int seconds_alias = period_seconds_alias(period_raw);
        const long long default_times = period_code == 13
                                            ? (seconds_alias > 0 ? seconds_alias : 5)
                                            : 1;
        if (!int_param(req, "times", default_times, 1, 1000, times, error) ||
            !int_param(req, "start", 0, 0, 65535, start, error) ||
            !int_param(req, "count", 60, 1, kMaxKlineCount, count, error) ||
            !int_param(req, "adjust", 0, 0, 2, adjust, error)) {
            send_error(resp, 400, "invalid_parameter", error, request_id);
            return;
        }
        if (period_code == 13) period_name = std::to_string(times) + "s";
    } else {
        if (!int_param(req, "start", 0, 0, 65535, start, error) ||
            !int_param(req, "count", 0, 0, kMaxTickCount, count, error)) {
            send_error(resp, 400, "invalid_parameter", error, request_id);
            return;
        }
    }

    const int current_active = sse_connections_active.fetch_add(1);
    if (current_active >= config_.sse_max_clients) {
        sse_connections_active.fetch_sub(1);
        resp.set_header("Retry-After", "5");
        send_error(resp, 503, "sse_capacity_exhausted",
                   "SSE client capacity (" + std::to_string(config_.sse_max_clients) +
                       ") is exhausted; retry later",
                   request_id);
        return;
    }
    sse_connections_total.fetch_add(1);

    char stream_buf[32];
    std::snprintf(stream_buf, sizeof(stream_buf), "st-%06llu",
                  static_cast<unsigned long long>(stream_seq_.fetch_add(1) + 1));
    const std::string stream_id = stream_buf;
    const std::string last_event_id_header = req.header("last-event-id");
    const std::string last_event_id_param = req.param("last_event_id");
    const std::string last_event_id = !last_event_id_header.empty()
                                          ? last_event_id_header
                                          : last_event_id_param;
    const int heartbeat_ms = static_cast<int>(config_.sse_heartbeat_ms);
    const int retry_ms = config_.sse_retry_ms;

    resp.is_stream = true;
    resp.status = 200;
    resp.content_type = "text/event-stream; charset=utf-8";
    resp.set_header("Cache-Control", "no-cache, no-transform");
    resp.set_header("X-Stream-Id", stream_id);
    resp.stream_body =
        [this, stream_id, topic, kline, symbols, period_code, period_name, times, start,
         count, adjust, interval_ms, heartbeat_ms, retry_ms, last_event_id](SOCKET sock) {
            struct ActiveGuard {
                std::atomic<int>* counter;
                ~ActiveGuard() { counter->fetch_sub(1); }
            } guard{&sse_connections_active};
            try {
                bool conn_ok = true;
                std::string retry_line = "retry: " + std::to_string(retry_ms) + "\n\n";
                conn_ok = sse_send_raw(sock, retry_line);
                Json ready = Json::object_value();
                ready.set("type", Json::string_value("stream.ready"));
                ready.set("stream_id", Json::string_value(stream_id));
                ready.set("topic", Json::string_value(topic));
                if (kline) {
                    ready.set("period", Json::string_value(period_name));
                    ready.set("period_code", Json::int_value(period_code));
                    ready.set("adjust", Json::int_value(adjust));
                    ready.set("count", Json::int_value(count));
                    ready.set("start", Json::int_value(start));
                }
                std::vector<std::string> ids;
                for (const auto& s : symbols) ids.push_back(s.id);
                ready.set("symbols", string_array(ids));
                ready.set("interval_ms", Json::int_value(interval_ms));
                ready.set("heartbeat_ms", Json::int_value(heartbeat_ms));
                ready.set("retry_ms", Json::int_value(retry_ms));
                ready.set("initial_state", Json::string_value("snapshot"));
                ready.set("reconnect_policy", Json::string_value(
                    "full-snapshot on every reconnect; intraday update events are append-only "
                    "point deltas; klines sends snapshots when the bar window changes"));
                if (!last_event_id.empty()) {
                    ready.set("last_event_id_received", Json::string_value(last_event_id));
                } else {
                    ready.set("last_event_id_received", Json::null());
                }
                ready.set("server_time", Json::string_value(iso8601_shanghai(static_cast<std::int64_t>(unix_ms()))));
                if (conn_ok) conn_ok = sse_emit(sock, "stream.ready", ready);

                std::vector<SseSymbolState> states(symbols.size());
                for (std::size_t i = 0; i < symbols.size(); ++i) states[i].symbol = symbols[i];

                auto emit_error = [&](const SseSymbolState& st, const FetchResult& r) -> bool {
                    Json p = Json::object_value();
                    p.set("type", Json::string_value("stream.error"));
                    p.set("topic", Json::string_value(topic));
                    p.set("symbol", Json::string_value(st.symbol.id));
                    p.set("code", Json::string_value(r.code));
                    p.set("message", Json::string_value(r.message));
                    p.set("retryable", Json::boolean_value(true));
                    p.set("server_time", Json::string_value(iso8601_shanghai(static_cast<std::int64_t>(unix_ms()))));
                    return sse_emit(sock, "stream.error", p);
                };

                auto fetch_for = [&](const SseSymbolState& st, const std::string& rid) -> FetchResult {
                    if (kline) {
                        return fetch_klines(st.symbol, period_code, period_name, static_cast<int>(times),
                                            static_cast<int>(start), static_cast<int>(count),
                                            static_cast<int>(adjust), rid);
                    }
                    return fetch_tick(st.symbol, false, "", static_cast<int>(start),
                                      static_cast<int>(count), rid);
                };

                auto emit_snapshot = [&](const SseSymbolState& st, const FetchResult& r) -> bool {
                    Json p = Json::object_value();
                    p.set("type", Json::string_value("snapshot"));
                    p.set("topic", Json::string_value(topic));
                    p.set("symbol", Json::string_value(st.symbol.id));
                    p.set("data", r.data);
                    p.set("freshness", r.meta);
                    return sse_emit(sock, "snapshot", p);
                };

                // Initial snapshots make every (re)connection self-contained.
                for (auto& st : states) {
                    if (!conn_ok) break;
                    FetchResult r = fetch_for(st, stream_id);
                    if (!r.ok) {
                        st.in_error = true;
                        st.last_error = r.message;
                        conn_ok = emit_error(st, r);
                        continue;
                    }
                    conn_ok = emit_snapshot(st, r);
                    st.prev_data = std::move(r.data);
                    st.has_data = true;
                }

                using Clock = std::chrono::steady_clock;
                auto next_poll = Clock::now() + std::chrono::milliseconds(interval_ms);
                auto next_beat = Clock::now() + std::chrono::milliseconds(heartbeat_ms);
                while (conn_ok) {
                    auto now = Clock::now();
                    if (now >= next_beat) {
                        std::string hb = ": heartbeat " +
                            iso8601_shanghai(static_cast<std::int64_t>(unix_ms()), false) + "\n\n";
                        conn_ok = sse_send_raw(sock, hb);
                        if (!conn_ok) break;
                        next_beat = now + std::chrono::milliseconds(heartbeat_ms);
                    }
                    if (now >= next_poll) {
                        for (auto& st : states) {
                            if (!conn_ok) break;
                            FetchResult r = fetch_for(st, stream_id);
                            if (!r.ok) {
                                if (!st.in_error || st.last_error != r.message) {
                                    conn_ok = emit_error(st, r);
                                }
                                st.in_error = true;
                                st.last_error = r.message;
                                continue;
                            }
                            const bool recovered = st.in_error;
                            st.in_error = false;
                            st.last_error.clear();
                            if (!st.has_data) {
                                conn_ok = emit_snapshot(st, r);
                                st.prev_data = std::move(r.data);
                                st.has_data = true;
                                continue;
                            }
                            if (!recovered && json_equal(st.prev_data, r.data)) continue;
                            bool appended = false;
                            // K-line windows are relative to the newest bar and are
                            // returned oldest-first: a newly completed bar shifts the
                            // window at the front, not the tail.  Only intraday
                            // point prefixes are stable enough for append-only deltas.
                            if (!recovered && !kline) {
                                const char* key = kline ? "bars" : "points";
                                const Json* old_arr = st.prev_data.get(key);
                                const Json* new_arr = r.data.get(key);
                                if (old_arr && new_arr && old_arr->type == Json::Type::Array &&
                                    new_arr->type == Json::Type::Array &&
                                    new_arr->array.size() > old_arr->array.size()) {
                                    bool same_prefix = true;
                                    for (std::size_t i = 0; i < old_arr->array.size(); ++i) {
                                        if (!json_equal(old_arr->array[i], new_arr->array[i])) {
                                            same_prefix = false;
                                            break;
                                        }
                                    }
                                    if (same_prefix) {
                                        Json p = Json::object_value();
                                        p.set("type", Json::string_value("update"));
                                        p.set("topic", Json::string_value(topic));
                                        p.set("symbol", Json::string_value(st.symbol.id));
                                        p.set("mode", Json::string_value("append"));
                                        Json d = Json::object_value();
                                        d.set("count", Json::int_value(
                                            static_cast<std::int64_t>(new_arr->array.size())));
                                        Json fresh = Json::array_value();
                                        for (std::size_t i = old_arr->array.size();
                                             i < new_arr->array.size(); ++i) {
                                            fresh.array.push_back(new_arr->array[i]);
                                        }
                                        d.set(key, std::move(fresh));
                                        p.set("data", std::move(d));
                                        p.set("freshness", r.meta);
                                        conn_ok = sse_emit(sock, "update", p);
                                        appended = true;
                                    }
                                }
                            }
                            if (!appended) conn_ok = emit_snapshot(st, r);
                            st.prev_data = std::move(r.data);
                        }
                        next_poll = Clock::now() + std::chrono::milliseconds(interval_ms);
                    }
                    auto wake = std::min(next_poll, next_beat);
                    now = Clock::now();
                    if (wake > now) std::this_thread::sleep_until(wake);
                }
            } catch (...) {
                // A disconnect or a callback failure ends this stream only.
            }
        };
}

void Api::handle(const HttpRequest& req, HttpResponse& resp) {
    requests_total.fetch_add(1);
    const std::string request_id = next_request_id();
    if (req.method == "OPTIONS") {
        resp.status = 204;
        resp.content_type = "text/plain";
        return;
    }
    const bool is_get = req.method == "GET" || req.method == "HEAD";
    const std::vector<std::string> segs = path_segments(req.path);

    auto method_not_allowed = [&](const char* allow) {
        resp.set_header("Allow", allow);
        send_error(resp, 405, "method_not_allowed",
                   "method " + req.method + " is not allowed for " + req.path,
                   request_id);
    };

    if (req.path == "/healthz") {
        if (!is_get) return method_not_allowed("GET, HEAD");
        Json d = Json::object_value();
        d.set("status", Json::string_value("ok"));
        d.set("service", Json::string_value("streamTDX"));
        d.set("time", Json::string_value(iso8601_shanghai(static_cast<std::int64_t>(unix_ms()))));
        send_json(resp, 200, d);
        return;
    }

    if (segs.empty()) {
        if (!is_get) return method_not_allowed("GET, HEAD");
        handle_meta(req, resp, request_id);
        return;
    }
    if (segs.size() == 2 && segs[0] == "api" && segs[1] == "v1") {
        if (!is_get) return method_not_allowed("GET, HEAD");
        handle_meta(req, resp, request_id);
        return;
    }
    if (segs.size() < 3 || segs[0] != "api" || segs[1] != "v1") {
        send_error(resp, 404, "not_found", "no such route: " + req.path, request_id);
        return;
    }

    const std::string& resource = segs[2];
    if (resource == "meta" && segs.size() == 3) {
        if (!is_get) return method_not_allowed("GET, HEAD");
        handle_meta(req, resp, request_id);
        return;
    }
    if (resource == "status" && segs.size() == 3) {
        if (!is_get) return method_not_allowed("GET, HEAD");
        handle_status(req, resp, request_id);
        return;
    }
    if (resource == "instruments") {
        if (!is_get) return method_not_allowed("GET, HEAD");
        if (segs.size() == 3) {
            handle_instruments(req, resp, request_id);
            return;
        }
        if (segs.size() == 4) {
            Symbol sym;
            std::string why;
            if (!parse_symbol(segs[3], sym, why)) {
                send_error(resp, 400, "invalid_symbol", why, request_id, "symbol");
                return;
            }
            handle_instrument(req, resp, sym, request_id);
            return;
        }
    }
    if (resource == "klines" && segs.size() == 4) {
        if (!is_get) return method_not_allowed("GET, HEAD");
        Symbol sym;
        std::string why;
        if (!parse_symbol(segs[3], sym, why)) {
            send_error(resp, 400, "invalid_symbol", why, request_id, "symbol");
            return;
        }
        handle_klines(req, resp, sym, request_id);
        return;
    }
    if (resource == "intraday" && segs.size() == 4) {
        if (!is_get) return method_not_allowed("GET, HEAD");
        Symbol sym;
        std::string why;
        if (!parse_symbol(segs[3], sym, why)) {
            send_error(resp, 400, "invalid_symbol", why, request_id, "symbol");
            return;
        }
        handle_intraday(req, resp, sym, false, request_id);
        return;
    }
    if (resource == "history" && segs.size() == 5) {
        if (!is_get) return method_not_allowed("GET, HEAD");
        const std::string& leaf = segs[3];
        if (leaf != "intraday" && leaf != "minutes") {
            send_error(resp, 404, "not_found", "no such route: " + req.path, request_id);
            return;
        }
        Symbol sym;
        std::string why;
        if (!parse_symbol(segs[4], sym, why)) {
            send_error(resp, 400, "invalid_symbol", why, request_id, "symbol");
            return;
        }
        if (leaf == "intraday") handle_intraday(req, resp, sym, true, request_id);
        else handle_history_orders(req, resp, sym, request_id);
        return;
    }
    if (resource == "documents" && segs.size() == 4) {
        if (req.method != "POST") return method_not_allowed("POST");
        handle_documents(req, resp, segs[3], request_id);
        return;
    }
    if (resource == "stream" && segs.size() == 3) {
        if (req.method != "GET") return method_not_allowed("GET");
        handle_stream(req, resp, request_id);
        return;
    }
    if (resource == "feedback" && segs.size() == 3) {
        if (req.method != "POST") return method_not_allowed("POST");
        handle_feedback(req, resp, request_id);
        return;
    }
    send_error(resp, 404, "not_found", "no such route: " + req.path, request_id);
}

}  // namespace tdx
