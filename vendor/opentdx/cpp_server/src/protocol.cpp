#include "protocol.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <ctime>
#include <limits>
#include <sstream>

namespace tdx {
namespace {

bool is_minute_period(std::uint16_t period) {
    return period < 4 || period == 7 || period == 8;
}

// PERIOD.SECONDS (13) date_num is a linear seconds counter with epoch
// 2003-12-31 00:00:00 (not the compressed YYYYMMDD/minute representation).
bool decode_seconds_ymd(std::uint32_t n, int& y, int& m, int& d) {
    if (n < 86400u) return false;
    std::uint32_t days = n / 86400u - 1u;  // days since 2004-01-01
    y = 2004;
    for (;;) {
        const bool leap = (y % 4 == 0 && y % 100 != 0) || (y % 400 == 0);
        const std::uint32_t yd = leap ? 366u : 365u;
        if (days < yd) break;
        days -= yd;
        ++y;
    }
    static const int mdays[12] = {31, 28, 31, 30, 31, 30,
                                  31, 31, 30, 31, 30, 31};
    const bool leap = (y % 4 == 0 && y % 100 != 0) || (y % 400 == 0);
    m = 1;
    for (;;) {
        const std::uint32_t md =
            static_cast<std::uint32_t>(mdays[m - 1]) + (m == 2 && leap ? 1u : 0u);
        if (days < md) break;
        days -= md;
        ++m;
    }
    d = static_cast<int>(days) + 1;
    return true;
}

bool decode_date_num(std::int64_t num, std::uint16_t period, int& y, int& m, int& d) {
    y = m = d = 0;
    if (num <= 0) return false;
    if (period == 13) {
        if (num > 0xFFFFFFFFLL) return false;
        if (!decode_seconds_ymd(static_cast<std::uint32_t>(num), y, m, d)) return false;
        return y >= 1990 && y <= 2200 && m >= 1 && m <= 12 && d >= 1 && d <= 31;
    }
    if (is_minute_period(period)) {
        std::uint32_t n = static_cast<std::uint32_t>(num);
        std::uint32_t zip = n & 0xFFFFu;
        y = static_cast<int>(zip >> 11) + 2004;
        int md = static_cast<int>(zip & 0x7FFu);
        m = md / 100;
        d = md % 100;
    } else {
        y = static_cast<int>(num / 10000);
        m = static_cast<int>((num % 10000) / 100);
        d = static_cast<int>(num % 100);
    }
    if (y < 1990 || y > 2200 || m < 1 || m > 12 || d < 1 || d > 31) return false;
    return true;
}

bool is_iso_date(const std::string& s) {
    if (s.size() != 10 || s[4] != '-' || s[7] != '-') return false;
    for (std::size_t i = 0; i < s.size(); ++i) {
        if (i == 4 || i == 7) continue;
        if (s[i] < '0' || s[i] > '9') return false;
    }
    int y = std::stoi(s.substr(0, 4));
    int m = std::stoi(s.substr(5, 2));
    int d = std::stoi(s.substr(8, 2));
    return y >= 1990 && y <= 2200 && m >= 1 && m <= 12 && d >= 1 && d <= 31;
}

std::string iso_from_int(std::int64_t n) {
    if (n < 0) n = -n;
    int y = static_cast<int>(n / 10000);
    int m = static_cast<int>((n % 10000) / 100);
    int d = static_cast<int>(n % 100);
    char b[16];
    std::snprintf(b, sizeof(b), "%04d-%02d-%02d", y, m, d);
    return b;
}

std::string code_from_six(const std::uint8_t* p) {
    std::size_t n = 0;
    while (n < 6 && p[n] != 0) ++n;
    return std::string(reinterpret_cast<const char*>(p), n);
}

bool market_key(std::uint16_t m, std::string& out) {
    if (m == 0) out = "CN.SZ";
    else if (m == 1) out = "CN.SH";
    else if (m == 2) out = "CN.BJ";
    else return false;
    return true;
}

bool market_key(std::uint8_t m, std::string& out) {
    return market_key(static_cast<std::uint16_t>(m), out);
}

}  // namespace

std::uint16_t read_u16(const std::uint8_t* p) {
    return static_cast<std::uint16_t>(p[0]) | (static_cast<std::uint16_t>(p[1]) << 8);
}
std::uint32_t read_u32(const std::uint8_t* p, std::size_t off) {
    return static_cast<std::uint32_t>(p[off]) |
           (static_cast<std::uint32_t>(p[off + 1]) << 8) |
           (static_cast<std::uint32_t>(p[off + 2]) << 16) |
           (static_cast<std::uint32_t>(p[off + 3]) << 24);
}
std::int32_t read_i32(const std::uint8_t* p, std::size_t off) {
    return static_cast<std::int32_t>(read_u32(p, off));
}
void put_u16(Bytes& out, std::uint16_t v) {
    out.push_back(static_cast<std::uint8_t>(v & 0xFF));
    out.push_back(static_cast<std::uint8_t>((v >> 8) & 0xFF));
}
void put_u32(Bytes& out, std::uint32_t v) {
    out.push_back(static_cast<std::uint8_t>(v & 0xFF));
    out.push_back(static_cast<std::uint8_t>((v >> 8) & 0xFF));
    out.push_back(static_cast<std::uint8_t>((v >> 16) & 0xFF));
    out.push_back(static_cast<std::uint8_t>((v >> 24) & 0xFF));
}
void put_i32(Bytes& out, std::int32_t v) {
    put_u32(out, static_cast<std::uint32_t>(v));
}
void put_f32(Bytes& out, float v) {
    std::uint32_t bits = 0;
    std::memcpy(&bits, &v, sizeof(bits));
    put_u32(out, bits);
}
float get_f32(const std::uint8_t* p) {
    std::uint32_t bits = read_u32(p);
    float v = 0.0f;
    std::memcpy(&v, &bits, sizeof(v));
    return v;
}

std::string to_hex(const std::uint8_t* p, std::size_t n) {
    static const char* d = "0123456789abcdef";
    std::string s(n * 2, '0');
    for (std::size_t i = 0; i < n; ++i) {
        s[2 * i] = d[(p[i] >> 4) & 0xF];
        s[2 * i + 1] = d[p[i] & 0xF];
    }
    return s;
}
std::string to_hex(const Bytes& b) { return to_hex(b.data(), b.size()); }

Bytes from_hex(const std::string& s) {
    auto val = [](char c) -> int {
        if (c >= '0' && c <= '9') return c - '0';
        if (c >= 'a' && c <= 'f') return c - 'a' + 10;
        if (c >= 'A' && c <= 'F') return c - 'A' + 10;
        return -1;
    };
    Bytes out;
    out.reserve(s.size() / 2);
    for (std::size_t i = 0; i + 1 < s.size(); i += 2) {
        int a = val(s[i]), b = val(s[i + 1]);
        if (a < 0 || b < 0) break;
        out.push_back(static_cast<std::uint8_t>((a << 4) | b));
    }
    return out;
}

std::string sql_quote(const std::string& s) {
    std::string o = "'";
    for (char c : s) {
        if (c == '\'') o += "''";
        else o += c;
    }
    o += "'";
    return o;
}

bool read_varint(const Bytes& b, std::size_t& pos, std::int64_t& value) {
    if (pos >= b.size()) return false;
    std::uint8_t first = b[pos++];
    std::uint64_t mag = first & 0x3F;
    bool negative = (first & 0x40) != 0;
    if (first & 0x80) {
        int shift = 6;
        for (int i = 0; i < 8; ++i) {
            if (pos >= b.size()) return false;
            std::uint8_t x = b[pos++];
            mag |= static_cast<std::uint64_t>(x & 0x7F) << shift;
            shift += 7;
            if (!(x & 0x80)) {
                value = negative ? -static_cast<std::int64_t>(mag)
                                 : static_cast<std::int64_t>(mag);
                return true;
            }
        }
        return false;
    }
    value = negative ? -static_cast<std::int64_t>(mag) : static_cast<std::int64_t>(mag);
    return true;
}

void write_varint(Bytes& out, std::int64_t value) {
    bool negative = value < 0;
    std::uint64_t mag = negative
        ? static_cast<std::uint64_t>(-(value + 1)) + 1
        : static_cast<std::uint64_t>(value);
    std::uint8_t first = static_cast<std::uint8_t>(mag & 0x3F);
    if (negative) first |= 0x40;
    mag >>= 6;
    if (mag) first |= 0x80;
    out.push_back(first);
    while (mag) {
        std::uint8_t b = static_cast<std::uint8_t>(mag & 0x7F);
        mag >>= 7;
        if (mag) b |= 0x80;
        out.push_back(b);
    }
}

Bytes build_wire_response(std::uint32_t customize, std::uint16_t msg_id, const Bytes& body) {
    Bytes out;
    if (body.size() > 0xFFFFu) return out;
    out.reserve(16 + body.size());
    put_u32(out, 0x0074cbb1u);
    out.push_back(0x0cu);  // uncompressed: zipsz == unzsz
    put_u32(out, customize);
    out.push_back(0);
    put_u16(out, msg_id);
    put_u16(out, static_cast<std::uint16_t>(body.size()));
    put_u16(out, static_cast<std::uint16_t>(body.size()));
    out.insert(out.end(), body.begin(), body.end());
    return out;
}

std::int64_t now_ms() {
    using namespace std::chrono;
    return duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count();
}

std::string shanghai_date(std::int64_t epoch_ms) {
    std::time_t tt = static_cast<std::time_t>(epoch_ms / 1000 + 8 * 3600);
    std::tm tm{};
    gmtime_s(&tm, &tt);
    char b[16];
    std::strftime(b, sizeof(b), "%Y-%m-%d", &tm);
    return b;
}

bool is_supported_msg(std::uint16_t msg_id) {
    return msg_id == 0x0523 || msg_id == 0x0537 || msg_id == 0x0feb || msg_id == 0x0fb4;
}

std::string QuerySpec::series_key() const {
    if (kind == QueryKind::KLine) {
        return "p" + std::to_string(period) + ":t" + std::to_string(times) +
               ":a" + std::to_string(adjust) + ":s" + std::to_string(start) +
               ":c" + std::to_string(count);
    }
    if (kind == QueryKind::TickChart) {
        return "s" + std::to_string(start) + ":c" + std::to_string(count);
    }
    return "default";
}

std::string QuerySpec::identity() const {
    return std::to_string(static_cast<int>(kind)) + "|" + market_key + "|" + code + "|" +
           trade_date + "|" + series_key();
}

bool decode_query_raw(const Bytes& raw, QuerySpec& out, std::string& error) {
    if (raw.size() < 12) {
        error = "request shorter than 12 bytes";
        return false;
    }
    std::uint16_t b1 = read_u16(raw.data() + 6);
    std::uint16_t b2 = read_u16(raw.data() + 8);
    std::uint16_t body_len = b1 ? b1 : b2;
    if (raw.size() < static_cast<std::size_t>(10 + body_len) || body_len < 2) {
        error = "request body truncated";
        return false;
    }
    Bytes body(raw.begin() + 10, raw.begin() + 10 + body_len);
    out = QuerySpec{};
    out.msg_id = read_u16(body.data());
    std::string mk, code;
    if (out.msg_id == 0x0523) {
        if (body.size() < 28) {
            error = "short K-line request";
            return false;
        }
        if (!market_key(read_u16(body.data() + 2), mk)) {
            error = "unknown K-line market id";
            return false;
        }
        out.kind = QueryKind::KLine;
        out.market_key = mk;
        out.code = code_from_six(body.data() + 4);
        out.period = read_u16(body.data() + 10);
        out.times = read_u16(body.data() + 12);
        out.start = read_u16(body.data() + 14);
        out.count = read_u16(body.data() + 16);
        out.adjust = read_u16(body.data() + 18);
    } else if (out.msg_id == 0x0537) {
        if (body.size() < 14) {
            error = "short TickChart request";
            return false;
        }
        if (!market_key(read_u16(body.data() + 2), mk)) {
            error = "unknown TickChart market id";
            return false;
        }
        out.kind = QueryKind::TickChart;
        out.market_key = mk;
        out.code = code_from_six(body.data() + 4);
        out.start = read_u16(body.data() + 10);
        out.count = read_u16(body.data() + 12);
    } else if (out.msg_id == 0x0feb) {
        if (body.size() < 13) {
            error = "short HistoryTickChart request";
            return false;
        }
        std::int32_t date_raw = read_i32(body.data() + 2);
        if (!market_key(body[6], mk)) {
            error = "unknown HistoryTickChart market id";
            return false;
        }
        out.kind = QueryKind::HistoryTickChart;
        out.market_key = mk;
        out.code = code_from_six(body.data() + 7);
        out.trade_date = iso_from_int(date_raw);
        out.has_explicit_date = true;
    } else if (out.msg_id == 0x0fb4) {
        if (body.size() < 13) {
            error = "short HistoryOrders request";
            return false;
        }
        std::uint32_t date_raw = read_u32(body.data() + 2);
        if (!market_key(body[6], mk)) {
            error = "unknown HistoryOrders market id";
            return false;
        }
        out.kind = QueryKind::HistoryOrders;
        out.market_key = mk;
        out.code = code_from_six(body.data() + 7);
        out.trade_date = iso_from_int(date_raw);
        out.has_explicit_date = true;
    } else {
        error = "unsupported semantic message";
        return false;
    }
    if (out.code.empty()) {
        error = "empty instrument code";
        return false;
    }
    if (out.has_explicit_date && !is_iso_date(out.trade_date)) {
        error = "invalid trade date in request";
        return false;
    }
    return true;
}

void apply_time_policy(QuerySpec& spec, std::int64_t now) {
    const std::string today = shanghai_date(now);
    if (spec.has_explicit_date) {
        // A dated request for a day that has already passed is a frozen
        // historical query. Today/future data can still change and gets a TTL.
        spec.historical = spec.trade_date < today;
    } else {
        spec.historical = false;
    }
    if (spec.kind == QueryKind::KLine) {
        // K-line requests have no explicit date/end; start is offset from the
        // newest bar, so the membership of the page can change with each new bar.
        spec.historical = false;
        spec.trade_date = "1970-01-01";
    } else if (spec.kind == QueryKind::TickChart) {
        // Live TickChart has no date in the request and always denotes the
        // current session. Key snapshots by today's Shanghai date.
        spec.trade_date = today;
        spec.historical = false;
    }
}

bool decode_query(const Bytes& raw, std::int64_t now, QuerySpec& out, std::string& error) {
    if (!decode_query_raw(raw, out, error)) return false;
    apply_time_policy(out, now);
    return true;
}

std::string market_name_from_byte(std::uint8_t m, std::uint8_t code[6]) {
    std::string mk;
    if (!market_key(m, mk)) return "";
    return mk + "." + code_from_six(code);
}

// ------------------------------------------------------------- HistoryOrders
bool parse_history_orders(const Bytes& body, HistoryOrdersBody& out, std::string& error) {
    out = HistoryOrdersBody{};
    if (body.size() < 6) {
        error = "HistoryOrders body shorter than header";
        return false;
    }
    std::uint16_t count = read_u16(body.data());
    out.pre_close = get_f32(body.data() + 2);
    std::size_t pos = 6;
    out.points.reserve(count);
    std::int64_t cum_price = 0;
    std::int64_t cum_avg = 0;
    std::int64_t first_price = 0;
    for (std::uint16_t i = 0; i < count; ++i) {
        HistoryOrderPoint p;
        if (!read_varint(body, pos, p.price_delta) ||
            !read_varint(body, pos, p.avg_delta) ||
            !read_varint(body, pos, p.volume_delta)) {
            error = "HistoryOrders varint stream truncated";
            return false;
        }
        if (i == 0) first_price = p.price_delta;
        cum_price += p.price_delta;
        cum_avg += p.avg_delta;
        p.last_raw = cum_price;
        p.avg_scaled = first_price * 100 + cum_avg;
        out.points.push_back(p);
    }
    if (pos != body.size()) {
        error = "HistoryOrders body has trailing bytes";
        return false;
    }
    return true;
}

Bytes build_history_orders(const HistoryOrdersBody& in) {
    Bytes out;
    if (in.points.size() > 0xFFFFu) return out;
    put_u16(out, static_cast<std::uint16_t>(in.points.size()));
    put_f32(out, in.pre_close);
    for (const auto& p : in.points) {
        write_varint(out, p.price_delta);
        write_varint(out, p.avg_delta);
        write_varint(out, p.volume_delta);
    }
    return out;
}

namespace {

bool parse_tick_points(const Bytes& body, std::size_t pos, std::size_t count,
                       std::vector<TickPoint>& points, std::string& error) {
    points.clear();
    points.reserve(count);
    std::int64_t base_price = 0;
    std::int64_t base_avg = 0;
    for (std::size_t i = 0; i < count; ++i) {
        TickPoint p;
        if (!read_varint(body, pos, p.price_delta) ||
            !read_varint(body, pos, p.avg_delta) ||
            !read_varint(body, pos, p.volume_delta)) {
            error = "tick varint stream truncated";
            return false;
        }
        p.price = base_price + p.price_delta;
        p.avg_price = base_avg + p.avg_delta;
        p.volume = p.volume_delta;
        points.push_back(p);
        if (base_price == 0) base_price = p.price_delta;
        if (base_avg == 0) base_avg = p.avg_delta;
    }
    if (pos != body.size()) {
        error = "tick body has trailing bytes";
        return false;
    }
    return true;
}

Bytes build_tick_points(const std::vector<TickPoint>& points) {
    Bytes out;
    for (const auto& p : points) {
        write_varint(out, p.price_delta);
        write_varint(out, p.avg_delta);
        write_varint(out, p.volume_delta);
    }
    return out;
}

}  // namespace

bool parse_tick_chart(const Bytes& body, TickBody& out, std::string& error) {
    out = TickBody{};
    if (body.size() < 4) {
        error = "TickChart body shorter than header";
        return false;
    }
    out.count = read_u16(body.data());
    out.header2 = read_u16(body.data() + 2);
    return parse_tick_points(body, 4, out.count, out.points, error);
}

Bytes build_tick_chart(const TickBody& in) {
    Bytes out;
    if (in.points.size() > 0xFFFFu) return out;
    put_u16(out, static_cast<std::uint16_t>(in.points.size()));
    put_u16(out, in.header2);
    Bytes p = build_tick_points(in.points);
    out.insert(out.end(), p.begin(), p.end());
    return out;
}

bool parse_history_tick_chart(const Bytes& body, HistoryTickBody& out, std::string& error) {
    out = HistoryTickBody{};
    if (body.size() < 10) {
        error = "HistoryTickChart body shorter than header";
        return false;
    }
    out.count = read_u16(body.data());
    out.header2 = read_u32(body.data() + 2);
    out.header3 = read_u32(body.data() + 6);
    return parse_tick_points(body, 10, out.count, out.points, error);
}

Bytes build_history_tick_chart(const HistoryTickBody& in) {
    Bytes out;
    if (in.points.size() > 0xFFFFu) return out;
    put_u16(out, static_cast<std::uint16_t>(in.points.size()));
    put_u32(out, in.header2);
    put_u32(out, in.header3);
    Bytes p = build_tick_points(in.points);
    out.insert(out.end(), p.begin(), p.end());
    return out;
}

// ----------------------------------------------------------------- K-line
bool parse_kline(const Bytes& body, std::uint16_t period, KlineBody& out, std::string& error) {
    out = KlineBody{};
    if (body.size() < 2) {
        error = "K-line body shorter than count";
        return false;
    }
    std::uint16_t count = read_u16(body.data());
    std::size_t pos = 2;
    int now_year = std::stoi(shanghai_date(now_ms()).substr(0, 4));
    out.bars.reserve(count);
    for (std::uint16_t i = 0; i < count; ++i) {
        if (pos + 4 > body.size()) {
            error = "K-line date truncated";
            return false;
        }
        KlineBar bar;
        bar.date_num = read_u32(body.data() + pos);
        pos += 4;
        if (!read_varint(body, pos, bar.open_raw) ||
            !read_varint(body, pos, bar.close_raw) ||
            !read_varint(body, pos, bar.high_raw) ||
            !read_varint(body, pos, bar.low_raw)) {
            error = "K-line price varint truncated";
            return false;
        }
        if (pos + 8 > body.size()) {
            error = "K-line float tail truncated";
            return false;
        }
        bar.volume = get_f32(body.data() + pos);
        bar.amount = get_f32(body.data() + pos + 4);
        pos += 8;

        // Up/down counts are optional 4-byte tails.  They are present unless
        // the next four bytes look like a valid next date.
        if (pos + 4 <= body.size()) {
            std::int64_t peek = read_u32(body.data() + pos);
            int y = 0, m = 0, d = 0;
            int cy = 0, cm = 0, cd = 0;
            bool next_ok = decode_date_num(peek, period, y, m, d);
            bool cur_ok = decode_date_num(bar.date_num, period, cy, cm, cd);
            bool is_next_date = next_ok && cur_ok && y >= cy && y <= now_year;
            if (!is_next_date) {
                if (pos + 4 > body.size()) {
                    error = "K-line count tail truncated";
                    return false;
                }
                bar.up_count = read_u16(body.data() + pos);
                bar.down_count = read_u16(body.data() + pos + 2);
                bar.has_counts = true;
                pos += 4;
            }
        }
        out.bars.push_back(bar);
    }
    if (pos != body.size()) {
        error = "K-line body has trailing bytes";
        return false;
    }
    return true;
}

Bytes build_kline(const KlineBody& in, std::uint16_t /*period*/) {
    Bytes out;
    if (in.bars.size() > 0xFFFFu) return out;
    put_u16(out, static_cast<std::uint16_t>(in.bars.size()));
    for (const auto& b : in.bars) {
        put_u32(out, static_cast<std::uint32_t>(b.date_num));
        write_varint(out, b.open_raw);
        write_varint(out, b.close_raw);
        write_varint(out, b.high_raw);
        write_varint(out, b.low_raw);
        put_f32(out, static_cast<float>(b.volume));
        put_f32(out, static_cast<float>(b.amount));
        if (b.has_counts) {
            put_u16(out, static_cast<std::uint16_t>(std::clamp(b.up_count, 0, 65535)));
            put_u16(out, static_cast<std::uint16_t>(std::clamp(b.down_count, 0, 65535)));
        }
    }
    return out;
}

bool kline_time_label(std::int64_t date_num, std::uint16_t period, std::string& out) {
    int y = 0, m = 0, d = 0;
    if (!decode_date_num(date_num, period, y, m, d)) return false;
    char buf[32];
    if (period == 13) {
        std::uint32_t secs = static_cast<std::uint32_t>(date_num % 86400);
        std::snprintf(buf, sizeof(buf), "%04d-%02d-%02dT%02u:%02u:%02u",
                      y, m, d, secs / 3600u, (secs / 60u) % 60u, secs % 60u);
    } else if (is_minute_period(period)) {
        std::uint32_t mins = static_cast<std::uint32_t>(date_num) >> 16;
        std::snprintf(buf, sizeof(buf), "%04d-%02d-%02dT%02u:%02u:00",
                      y, m, d, mins / 60u, mins % 60u);
    } else {
        std::snprintf(buf, sizeof(buf), "%04d-%02d-%02d", y, m, d);
    }
    out = buf;
    return true;
}

}  // namespace tdx
