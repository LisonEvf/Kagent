#pragma once

#include <cstdint>
#include <string>
#include <vector>

namespace tdx {

using Bytes = std::vector<std::uint8_t>;

// ----------------------------------------------------------------- wire basics
std::uint16_t read_u16(const std::uint8_t* p);
std::uint32_t read_u32(const std::uint8_t* p, std::size_t off = 0);
std::int32_t read_i32(const std::uint8_t* p, std::size_t off = 0);
void put_u16(Bytes& out, std::uint16_t v);
void put_u32(Bytes& out, std::uint32_t v);
void put_i32(Bytes& out, std::int32_t v);
void put_f32(Bytes& out, float v);
float get_f32(const std::uint8_t* p);
std::string to_hex(const std::uint8_t* p, std::size_t n);
std::string to_hex(const Bytes& b);
Bytes from_hex(const std::string& s);
std::string sql_quote(const std::string& s);

// TDX signed variable-width integer used by K-line / tick payloads.
bool read_varint(const Bytes& b, std::size_t& pos, std::int64_t& value);
void write_varint(Bytes& out, std::int64_t value);

// 16-byte plain (zipsz == unzsz) TDX response frame around a business body.
Bytes build_wire_response(std::uint32_t customize, std::uint16_t msg_id, const Bytes& body);

std::int64_t now_ms();
std::string shanghai_date(std::int64_t epoch_ms);

// ----------------------------------------------------------------- requests
enum class QueryKind {
    KLine,               // 0x0523
    TickChart,           // 0x0537: today's intraday series
    HistoryTickChart,    // 0x0feb: fixed historical intraday series
    HistoryOrders,       // 0x0fb4: fixed-date per-minute series/orders
};

bool is_supported_msg(std::uint16_t msg_id);

struct QuerySpec {
    QueryKind kind = QueryKind::KLine;
    std::uint16_t msg_id = 0;
    std::string market_key;       // CN.SZ / CN.SH / CN.BJ
    std::string code;             // e.g. 000001
    std::string trade_date;       // YYYY-MM-DD; empty until policy applied
    bool has_explicit_date = false;
    bool historical = false;      // frozen historical request, no TTL
    std::uint16_t period = 0;
    std::uint16_t times = 1;
    std::uint16_t start = 0;
    std::uint16_t count = 0;
    std::uint16_t adjust = 0;

    std::string series_key() const;
    std::string identity() const;
    std::string instrument_id() const { return market_key + "." + code; }
};

// Decode the complete request (10-byte header + body) into a semantic query.
// now is epoch milliseconds; it decides whether an explicit date is frozen.
bool decode_query(const Bytes& raw_request, std::int64_t now, QuerySpec& out,
                  std::string& error);

// Decode without applying the live/history classification (useful for tests).
bool decode_query_raw(const Bytes& raw_request, QuerySpec& out, std::string& error);
void apply_time_policy(QuerySpec& spec, std::int64_t now);

// Parse a closed market code only. This intentionally does not try to infer
// asset type or whether the six-byte code contains index/stock namespaces.
std::string market_name_from_byte(std::uint8_t m, std::uint8_t code[6]);

// ----------------------------------------------------------------- payloads
struct HistoryOrderPoint {
    std::int64_t price_delta = 0;
    std::int64_t avg_delta = 0;
    std::int64_t volume_delta = 0;
    std::int64_t last_raw = 0;   // cumulative price in code units (normally cents)
    std::int64_t avg_scaled = 0; // 10000 * displayed average price
};

struct HistoryOrdersBody {
    float pre_close = 0.0f;
    std::vector<HistoryOrderPoint> points;
};

bool parse_history_orders(const Bytes& body, HistoryOrdersBody& out, std::string& error);
Bytes build_history_orders(const HistoryOrdersBody& in);

struct TickPoint {
    std::int64_t price_delta = 0;
    std::int64_t avg_delta = 0;
    std::int64_t volume_delta = 0;
    std::int64_t price = 0;      // parsed/reconstructed price in raw code units
    std::int64_t avg_price = 0;  // parsed/reconstructed average in raw code units
    std::int64_t volume = 0;
};

struct TickBody {
    std::uint16_t count = 0;
    std::uint16_t header2 = 0;   // ignored by the legacy parser, kept for assembly
    std::vector<TickPoint> points;
};

bool parse_tick_chart(const Bytes& body, TickBody& out, std::string& error);
Bytes build_tick_chart(const TickBody& in);

struct HistoryTickBody {
    std::uint16_t count = 0;
    std::uint32_t header2 = 0;
    std::uint32_t header3 = 0;
    std::vector<TickPoint> points;
};

bool parse_history_tick_chart(const Bytes& body, HistoryTickBody& out, std::string& error);
Bytes build_history_tick_chart(const HistoryTickBody& in);

struct KlineBar {
    std::int64_t date_num = 0;
    std::int64_t open_raw = 0;
    std::int64_t high_raw = 0;
    std::int64_t low_raw = 0;
    std::int64_t close_raw = 0;
    double volume = 0.0;
    double amount = 0.0;
    int up_count = 0;
    int down_count = 0;
    bool has_counts = false;
};

struct KlineBody {
    std::vector<KlineBar> bars;
};

bool parse_kline(const Bytes& body, std::uint16_t period, KlineBody& out,
                 std::string& error);
Bytes build_kline(const KlineBody& in, std::uint16_t period);

// Human-readable label for a K-line `date_num`.  Daily/weekly/monthly bars
// return YYYY-MM-DD; intraday bars include the time (YYYY-MM-DDTHH:MM:00);
// PERIOD.SECONDS includes seconds.  Returns false when the raw counter does
// not decode to a valid date for the supplied period.
bool kline_time_label(std::int64_t date_num, std::uint16_t period, std::string& out);

}  // namespace tdx
