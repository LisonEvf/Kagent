// Semantic codecs for the MAC quotation protocols 0x122b / 0x122c / 0x122a /
// 0x1231 / 0x1218 / 0x124a, migrated from the legacy Python parsers
// (opentdx/parser/mac_quotation/*.py).
//
// Document shape notes
// --------------------
// * Text on the wire is GBK; every textual field is stored as hex (the suffix
//   "_hex") so the exact bytes survive the JSON document round trip.
// * Fixed-width float fields are stored twice: "<name>" is the decoded float
//   for readers and "<name>_bits" is the authoritative raw 32-bit pattern.
//   build() prefers the *_bits value, which keeps +/-0, subnormals, NaN and
//   infinity byte-exact.  Hand-written documents may omit *_bits and build
//   falls back to the decoded numeric value.
// * Fields the legacy bitmap did not know are exposed as
//   "unknown_field_0xNN" (the legacy naming) plus "unknown_field_0xNN_bits".
// * Any bytes the legacy parser tolerated after its parsed records are kept in
//   "trailing_hex" so an accepted response still rebuilds byte-for-byte.

#include "extra_codecs.hpp"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <string>
#include <vector>

namespace tdx {
namespace {

// ---------------------------------------------------------------------------
// JSON / number helpers
// ---------------------------------------------------------------------------

bool value_to_u64(const Json& v, std::uint64_t max_value, std::uint64_t& out,
                  const std::string& what, std::string& err) {
    if (v.type == Json::Type::Int) {
        if (v.integer < 0 || static_cast<std::uint64_t>(v.integer) > max_value) {
            err = what + " is out of range";
            return false;
        }
        out = static_cast<std::uint64_t>(v.integer);
        return true;
    }
    if (v.type == Json::Type::Double) {
        const double d = v.number;
        if (!(d >= 0.0) || d > static_cast<double>(max_value) || std::floor(d) != d) {
            err = what + " is not an unsigned integer";
            return false;
        }
        out = static_cast<std::uint64_t>(d);
        return true;
    }
    err = what + " must be an integer";
    return false;
}

bool value_to_i64(const Json& v, std::int64_t min_value, std::int64_t max_value,
                  std::int64_t& out, const std::string& what, std::string& err) {
    if (v.type == Json::Type::Int) {
        if (v.integer < min_value || v.integer > max_value) {
            err = what + " is out of range";
            return false;
        }
        out = v.integer;
        return true;
    }
    if (v.type == Json::Type::Double) {
        const double d = v.number;
        if (!std::isfinite(d) || std::floor(d) != d ||
            d < static_cast<double>(min_value) || d > static_cast<double>(max_value)) {
            err = what + " is not a signed integer";
            return false;
        }
        out = static_cast<std::int64_t>(d);
        return true;
    }
    err = what + " must be an integer";
    return false;
}

bool value_to_double(const Json& v, double& out, const std::string& what,
                     std::string& err) {
    if (v.type == Json::Type::Int) {
        out = static_cast<double>(v.integer);
        return true;
    }
    if (v.type == Json::Type::Double) {
        out = v.number;
        return true;
    }
    err = what + " must be a number";
    return false;
}

bool read_u64(const Json& obj, const char* key, std::uint64_t max_value,
              std::uint64_t& out, std::string& err) {
    const Json* v = obj.get(key);
    if (!v) {
        err = std::string("missing field '") + key + "'";
        return false;
    }
    return value_to_u64(*v, max_value, out, std::string("field '") + key + "'", err);
}

int hex_nibble(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

bool decode_hex_string(const std::string& s, Bytes& out) {
    if (s.size() % 2 != 0) return false;
    out.clear();
    out.reserve(s.size() / 2);
    for (std::size_t i = 0; i < s.size(); i += 2) {
        const int a = hex_nibble(s[i]);
        const int b = hex_nibble(s[i + 1]);
        if (a < 0 || b < 0) return false;
        out.push_back(static_cast<std::uint8_t>((a << 4) | b));
    }
    return true;
}

// Required hex field with a fixed byte length; required=false means "absent ->
// all zero bytes of the expected width".
bool read_hex_exact(const Json& obj, const char* key, std::size_t want_bytes,
                    bool required, Bytes& out, std::string& err) {
    const Json* v = obj.get(key);
    if (!v) {
        if (required) {
            err = std::string("missing field '") + key + "'";
            return false;
        }
        out.assign(want_bytes, 0);
        return true;
    }
    if (v->type != Json::Type::String) {
        err = std::string("field '") + key + "' must be a hex string";
        return false;
    }
    if (!decode_hex_string(v->string, out)) {
        err = std::string("field '") + key + "' is not valid hex";
        return false;
    }
    if (out.size() != want_bytes) {
        err = std::string("field '") + key + "' must decode to " +
              std::to_string(want_bytes) + " bytes, got " + std::to_string(out.size());
        return false;
    }
    return true;
}

bool read_hex_any(const Json& obj, const char* key, Bytes& out, std::string& err) {
    out.clear();
    const Json* v = obj.get(key);
    if (!v || v->type == Json::Type::Null) return true;
    if (v->type != Json::Type::String) {
        err = std::string("field '") + key + "' must be a hex string";
        return false;
    }
    if (!decode_hex_string(v->string, out)) {
        err = std::string("field '") + key + "' is not valid hex";
        return false;
    }
    return true;
}

bool append_u16_field(const Json& obj, const char* key, Bytes& out, std::string& err) {
    std::uint64_t v = 0;
    if (!read_u64(obj, key, 0xffffu, v, err)) return false;
    put_u16(out, static_cast<std::uint16_t>(v));
    return true;
}

bool append_u32_field(const Json& obj, const char* key, Bytes& out, std::string& err) {
    std::uint64_t v = 0;
    if (!read_u64(obj, key, 0xffffffffull, v, err)) return false;
    put_u32(out, static_cast<std::uint32_t>(v));
    return true;
}

// Append one little-endian float32 field.  "<name>_bits" wins when present;
// otherwise the decoded "<name>" number is converted to float.
bool append_float_field(const Json& obj, const char* name, Bytes& out,
                        std::string& err) {
    const std::string bits_key = std::string(name) + "_bits";
    if (const Json* bits = obj.get(bits_key)) {
        std::uint64_t raw = 0;
        if (!value_to_u64(*bits, 0xffffffffull, raw, "field '" + bits_key + "'", err)) {
            return false;
        }
        put_u32(out, static_cast<std::uint32_t>(raw));
        return true;
    }
    const Json* v = obj.get(name);
    if (!v) {
        err = std::string("missing field '") + name + "'";
        return false;
    }
    double d = 0.0;
    if (!value_to_double(*v, d, std::string("field '") + name + "'", err)) return false;
    put_f32(out, static_cast<float>(d));
    return true;
}

// Record a float from fixed-width body bytes as decoded value + raw bits.
void set_float_bits(Json& obj, const char* name, const std::uint8_t* p,
                    std::size_t off) {
    const std::uint32_t bits = read_u32(p, off);
    const float f = get_f32(p + off);
    obj.set(name, Json::double_value(static_cast<double>(f)));
    obj.set(std::string(name) + "_bits", Json::int_value(bits));
}

// ---------------------------------------------------------------------------
// 0x122b / 0x122c -- SymbolQuotes / BoardMembersQuotes (shared row layout)
// ---------------------------------------------------------------------------

struct QuoteField {
    std::uint16_t bit;
    const char* name;
    char fmt;  // 'f' = <f, 'u' = <I, 'i' = <i
};

const QuoteField kQuoteFields[] = {
    {0, "pre_close", 'f'},
    {1, "open", 'f'},
    {2, "high", 'f'},
    {3, "low", 'f'},
    {4, "close", 'f'},
    {5, "vol", 'u'},
    {6, "vol_ratio", 'f'},
    {7, "amount", 'f'},
    {8, "inside_volume", 'u'},
    {9, "outside_volume", 'u'},
    {10, "total_shares", 'f'},
    {11, "float_shares", 'f'},
    {12, "eps", 'f'},
    {13, "net_assets", 'f'},
    {14, "security_type_price", 'f'},
    {15, "total_market_cap_ab", 'f'},
    {16, "pe_dynamic", 'f'},
    {17, "bid_price", 'f'},
    {18, "ask_price", 'f'},
    {19, "server_update_date", 'u'},
    {20, "server_update_time", 'u'},
    {21, "lot_size_info", 'u'},
    {22, "board_strength", 'i'},
    {23, "dividend_yield", 'f'},
    {24, "bid_volume", 'u'},
    {25, "ask_volume", 'u'},
    {26, "last_volume", 'u'},
    {27, "turnover", 'f'},
    {28, "industry", 'u'},
    {29, "industry_change_up", 'f'},
    {30, "stock_tag_flags", 'u'},
    {31, "decimal_point", 'u'},
    {32, "buy_price_limit", 'f'},
    {33, "sell_price_limit", 'f'},
    {34, "price_decimal_info", 'u'},
    {35, "lot_size", 'u'},
    {36, "pre_iopv", 'f'},
    {37, "speed_pct", 'f'},
    {38, "avg_price", 'f'},
    {39, "iopv", 'f'},
    {40, "pe_ttm_vol_related", 'f'},
    {41, "ex_price_placeholder", 'f'},
    {42, "operating_revenue", 'f'},
    {43, "flag_kcb", 'u'},
    {44, "flag_bj", 'u'},
    {45, "circulating_capital_z", 'f'},
    {46, "after_hours_volume", 'i'},
    {48, "pe_ttm", 'f'},
    {49, "pe_static", 'f'},
    {55, "index_metric", 'f'},
    {56, "main_net_amount", 'f'},
    {57, "bid_ask_ratio", 'f'},
    {58, "non_index_flag", 'u'},
    {59, "change_20d_pct", 'f'},
    {60, "ytd_pct", 'f'},
    {62, "stock_class_code", 'u'},
    {63, "percent_base", 'u'},
    {64, "mtd_pct", 'f'},
    {65, "change_1y_pct", 'f'},
    {66, "prev_change_pct", 'f'},
    {67, "change_3d_pct", 'f'},
    {68, "change_60d_pct", 'f'},
    {69, "change_5d_pct", 'f'},
    {70, "change_10d_pct", 'f'},
    {71, "prev2_change_pct", 'f'},
    {72, "bid2_price", 'f'},
    {73, "ask2_price", 'f'},
    {74, "ah_code", 'u'},
    {75, "unknown_code", 'u'},
    {87, "open_amount", 'f'},
    {88, "annual_limit_up_days", 'i'},
    {89, "activity", 'u'},
    {91, "dividend_yield_rate", 'f'},
    {92, "consecutive_up_days", 'i'},
    {93, "limit_up_count", 'u'},
    {94, "limit_down_count", 'u'},
    {95, "industry_sub", 'u'},
    {102, "auction_buy_limit", 'f'},
    {103, "auction_sell_limit", 'f'},
    {104, "vol_speed_pct", 'f'},
    {105, "short_turnover_pct", 'f'},
    {106, "amount_2m", 'f'},
    {107, "main_net_amount_copy", 'f'},
    {108, "main_net_ratio", 'f'},
    {109, "retail_net_amount", 'f'},
    {110, "main_net_5m_amount", 'f'},
    {111, "main_net_3d_amount", 'f'},
    {112, "main_net_5d_amount", 'f'},
    {113, "main_net_10d_amount", 'f'},
    {114, "main_buy_net_amount", 'f'},
    {115, "ddx", 'f'},
    {116, "ddy", 'f'},
    {117, "ddz", 'f'},
    {118, "ddf", 'f'},
    {119, "stock_flag_a", 'f'},
    {120, "stock_flag_b", 'f'},
    {122, "auction_vol_ratio", 'f'},
    {123, "prev_amount", 'f'},
    {125, "recent_indicator", 'f'},
    {128, "bid3_price", 'f'},
    {129, "bid4_price", 'f'},
    {130, "bid5_price", 'f'},
    {131, "ask3_price", 'f'},
    {132, "ask4_price", 'f'},
    {133, "ask5_price", 'f'},
    {134, "bid3_volume", 'u'},
    {135, "bid4_volume", 'u'},
    {136, "up_count", 'u'},
    {137, "ask3_volume", 'u'},
    {138, "ask4_volume", 'u'},
    {139, "down_count", 'u'},
    {140, "bid_ask_diff", 'i'},
    {141, "change_up_type", 'i'},
    {142, "safety_score", 'f'},
    {143, "highlight_count", 'f'},
    {144, "change_at_1000", 'f'},
    {145, "change_at_1030", 'f'},
    {146, "change_at_1100", 'f'},
    {147, "change_at_1130", 'f'},
    {148, "change_at_1330", 'f'},
    {149, "change_at_1400", 'f'},
    {150, "change_at_1430", 'f'},
};

const QuoteField* quote_field(std::uint16_t bit) {
    std::size_t lo = 0;
    std::size_t hi = sizeof(kQuoteFields) / sizeof(kQuoteFields[0]);
    while (lo < hi) {
        const std::size_t mid = lo + (hi - lo) / 2;
        if (kQuoteFields[mid].bit < bit) lo = mid + 1;
        else hi = mid;
    }
    if (lo < sizeof(kQuoteFields) / sizeof(kQuoteFields[0]) &&
        kQuoteFields[lo].bit == bit) {
        return &kQuoteFields[lo];
    }
    return nullptr;
}

std::string unknown_field_name(std::uint16_t bit) {
    char buf[32];
    std::snprintf(buf, sizeof(buf), "unknown_field_0x%02x",
                  static_cast<unsigned int>(bit));
    return std::string(buf);
}

std::vector<std::uint16_t> active_bits_from_bitmap(const std::uint8_t* bitmap) {
    std::vector<std::uint16_t> active;
    for (std::size_t byte = 0; byte < 20; ++byte) {
        const unsigned value = bitmap[byte];
        for (unsigned bit = 0; bit < 8; ++bit) {
            if (value & (1u << bit)) {
                active.push_back(static_cast<std::uint16_t>(byte * 8 + bit));
            }
        }
    }
    return active;
}

bool parse_quote_body(const Bytes& body, Json& out, std::string& err) {
    if (body.size() < 26) {
        err = "quote response is shorter than the 26-byte header";
        return false;
    }
    const std::uint8_t* p = body.data();
    const std::vector<std::uint16_t> active = active_bits_from_bitmap(p);
    const std::uint32_t total = read_u32(p, 20);
    const std::uint16_t row_count = read_u16(p + 24);
    const std::size_t row_len = 68 + 4 * active.size();
    const std::size_t expected =
        26 + row_len * static_cast<std::size_t>(row_count);
    if (body.size() < expected) {
        err = "quote response is truncated: " + std::to_string(row_count) +
              " rows need " + std::to_string(expected) + " bytes, got " +
              std::to_string(body.size());
        return false;
    }

    out = Json::object_value();
    out.set("total", Json::int_value(total));
    out.set("count", Json::int_value(row_count));
    out.set("field_bitmap_hex", Json::string_value(extra_hex(p, 20)));

    Json stocks = Json::array_value();
    for (std::size_t i = 0; i < row_count; ++i) {
        const std::uint8_t* rp = p + 26 + i * row_len;
        const std::uint16_t market = read_u16(rp);
        Json row = Json::object_value();
        row.set("market", Json::int_value(market));
        row.set("code_hex", Json::string_value(extra_hex(rp + 2, 22)));
        row.set("name_hex", Json::string_value(extra_hex(rp + 24, 44)));

        for (std::size_t idx = 0; idx < active.size(); ++idx) {
            const std::uint16_t bit = active[idx];
            const std::uint8_t* vp = rp + 68 + 4 * idx;
            const std::uint32_t raw = read_u32(vp);
            const QuoteField* def = quote_field(bit);
            if (!def) {
                const std::string nm = unknown_field_name(bit);
                const float f = get_f32(vp);
                // Legacy heuristic: a tiny non-zero float is really an int32.
                if (f != 0.0f && std::fabs(static_cast<double>(f)) < 1e-6) {
                    row.set(nm, Json::int_value(read_i32(vp)));
                } else {
                    row.set(nm, Json::double_value(static_cast<double>(f)));
                }
                row.set(nm + "_bits", Json::int_value(raw));
                continue;
            }
            const std::string nm(def->name);
            if (def->fmt == 'f') {
                row.set(nm, Json::double_value(
                                static_cast<double>(get_f32(vp))));
                row.set(nm + "_bits", Json::int_value(raw));
            } else if (def->fmt == 'u') {
                if (bit == 0x4a) {
                    // Legacy FIELD_POSTPROCESS: AH code becomes a zero padded
                    // decimal string (width 5 for CN markets, else 6).
                    std::string text;
                    if (raw != 0) {
                        text = std::to_string(raw);
                        const std::size_t width = (market <= 2) ? 5 : 6;
                        if (text.size() < width) {
                            text.insert(0, width - text.size(), '0');
                        }
                    }
                    row.set("ah_code", Json::string_value(text));
                    row.set("ah_code_bits", Json::int_value(raw));
                } else {
                    row.set(nm, Json::int_value(raw));
                }
            } else {
                row.set(nm, Json::int_value(read_i32(vp)));
            }
        }
        stocks.array.push_back(std::move(row));
    }
    out.set("stocks", std::move(stocks));
    if (body.size() > expected) {
        out.set("trailing_hex", Json::string_value(
                                    extra_hex(p + expected, body.size() - expected)));
    }
    return true;
}

bool append_quote_field(const Json& row, std::uint16_t bit, const QuoteField* def,
                        Bytes& out, std::string& err) {
    const std::string name = def ? std::string(def->name) : unknown_field_name(bit);
    const std::string bits_key = name + "_bits";
    if (const Json* bits = row.get(bits_key)) {
        std::uint64_t raw = 0;
        if (!value_to_u64(*bits, 0xffffffffull, raw, "field '" + bits_key + "'", err)) {
            return false;
        }
        put_u32(out, static_cast<std::uint32_t>(raw));
        return true;
    }
    const Json* v = row.get(name);
    if (!v) {
        err = "missing field '" + name + "' (raw bits field '" + bits_key +
              "' is also absent)";
        return false;
    }
    if (!def) {
        // Unknown bit without *_bits: legacy chose int32 for tiny floats.  The
        // JSON value type is the best remaining hint.
        if (v->type == Json::Type::Int) {
            std::int64_t iv = 0;
            if (!value_to_i64(*v, -2147483648LL, 2147483647LL, iv,
                              "field '" + name + "'", err)) {
                return false;
            }
            put_i32(out, static_cast<std::int32_t>(iv));
            return true;
        }
        double dv = 0.0;
        if (!value_to_double(*v, dv, "field '" + name + "'", err)) return false;
        put_f32(out, static_cast<float>(dv));
        return true;
    }
    if (def->fmt == 'f') {
        double dv = 0.0;
        if (!value_to_double(*v, dv, "field '" + name + "'", err)) return false;
        put_f32(out, static_cast<float>(dv));
        return true;
    }
    if (def->fmt == 'i') {
        std::int64_t iv = 0;
        if (!value_to_i64(*v, -2147483648LL, 2147483647LL, iv,
                          "field '" + name + "'", err)) {
            return false;
        }
        put_i32(out, static_cast<std::int32_t>(iv));
        return true;
    }
    if (bit == 0x4a && v->type == Json::Type::String) {
        std::uint64_t raw = 0;
        for (char c : v->string) {
            if (c < '0' || c > '9') {
                err = "field 'ah_code' is not a decimal string";
                return false;
            }
            raw = raw * 10 + static_cast<unsigned>(c - '0');
            if (raw > 0xffffffffull) {
                err = "field 'ah_code' is out of range";
                return false;
            }
        }
        put_u32(out, static_cast<std::uint32_t>(raw));
        return true;
    }
    std::uint64_t uv = 0;
    if (!value_to_u64(*v, 0xffffffffull, uv, "field '" + name + "'", err)) {
        return false;
    }
    put_u32(out, static_cast<std::uint32_t>(uv));
    return true;
}

bool build_quote_body(const Json& doc, Bytes& out, std::string& err) {
    out.clear();
    std::uint64_t total = 0;
    if (!read_u64(doc, "total", 0xffffffffull, total, err)) return false;
    Bytes bitmap;
    if (!read_hex_exact(doc, "field_bitmap_hex", 20, true, bitmap, err)) return false;
    const std::vector<std::uint16_t> active = active_bits_from_bitmap(bitmap.data());
    const Json* stocks = doc.get("stocks");
    if (!stocks || stocks->type != Json::Type::Array) {
        err = "missing array field 'stocks'";
        return false;
    }
    if (stocks->array.size() > 0xffff) {
        err = "too many quote rows for the 16-bit row count";
        return false;
    }
    if (const Json* cnt = doc.get("count")) {
        std::uint64_t declared = 0;
        if (!value_to_u64(*cnt, 0xffffu, declared, "field 'count'", err)) return false;
        if (declared != stocks->array.size()) {
            err = "field 'count' does not match the number of stocks";
            return false;
        }
    }
    out.insert(out.end(), bitmap.begin(), bitmap.end());
    put_u32(out, static_cast<std::uint32_t>(total));
    put_u16(out, static_cast<std::uint16_t>(stocks->array.size()));
    for (std::size_t i = 0; i < stocks->array.size(); ++i) {
        const Json& row = stocks->array[i];
        if (row.type != Json::Type::Object) {
            err = "stocks[" + std::to_string(i) + "] is not an object";
            return false;
        }
        if (!append_u16_field(row, "market", out, err)) return false;
        Bytes code;
        if (!read_hex_exact(row, "code_hex", 22, true, code, err)) return false;
        out.insert(out.end(), code.begin(), code.end());
        Bytes name;
        if (!read_hex_exact(row, "name_hex", 44, true, name, err)) return false;
        out.insert(out.end(), name.begin(), name.end());
        for (std::uint16_t bit : active) {
            if (!append_quote_field(row, bit, quote_field(bit), out, err)) {
                err = "stocks[" + std::to_string(i) + "]: " + err;
                return false;
            }
        }
    }
    Bytes trailing;
    if (!read_hex_any(doc, "trailing_hex", trailing, err)) return false;
    out.insert(out.end(), trailing.begin(), trailing.end());
    return true;
}

bool parse_symbol_quotes(const Bytes&, const Bytes& body, Json& out, std::string& err) {
    return parse_quote_body(body, out, err);
}

bool build_symbol_quotes(const Bytes&, const Json& doc, Bytes& out, std::string& err) {
    return build_quote_body(doc, out, err);
}

bool parse_board_members_quotes(const Bytes&, const Bytes& body, Json& out,
                               std::string& err) {
    return parse_quote_body(body, out, err);
}

bool build_board_members_quotes(const Bytes&, const Json& doc, Bytes& out,
                                std::string& err) {
    return build_quote_body(doc, out, err);
}

// ---------------------------------------------------------------------------
// 0x122a -- SymbolInfo (fixed 194-byte body)
// ---------------------------------------------------------------------------

bool valid_date_time(std::uint32_t date_raw, std::uint32_t time_raw) {
    const unsigned year = date_raw / 10000;
    const unsigned month = (date_raw / 100) % 100;
    const unsigned day = date_raw % 100;
    const unsigned hour = time_raw / 10000;
    const unsigned minute = (time_raw / 100) % 100;
    const unsigned second = time_raw % 100;
    if (year < 1 || year > 9999 || month < 1 || month > 12) return false;
    if (hour > 23 || minute > 59 || second > 59) return false;
    static const unsigned days_in_month[] = {31, 28, 31, 30, 31, 30,
                                             31, 31, 30, 31, 30, 31};
    unsigned dim = days_in_month[month - 1];
    const bool leap = (year % 4 == 0 && year % 100 != 0) || (year % 400 == 0);
    if (month == 2 && leap) dim = 29;
    return day >= 1 && day <= dim;
}

bool parse_symbol_info(const Bytes&, const Bytes& body, Json& out, std::string& err) {
    if (body.size() < 194) {
        err = "symbol info response is shorter than 194 bytes";
        return false;
    }
    const std::uint8_t* p = body.data();
    const std::uint16_t market = read_u16(p + 8);
    const std::uint32_t date_raw = read_u32(p, 96);
    const std::uint32_t time_raw = read_u32(p, 100);
    if (!valid_date_time(date_raw, time_raw)) {
        err = "symbol info carries an invalid date/time";
        return false;
    }
    out = Json::object_value();
    out.set("market", Json::int_value(market));
    out.set("code_hex", Json::string_value(extra_hex(p + 10, 22)));
    out.set("name_hex", Json::string_value(extra_hex(p + 32, 44)));
    out.set("date_raw", Json::int_value(date_raw));
    out.set("time_raw", Json::int_value(time_raw));
    char time_text[32];
    std::snprintf(time_text, sizeof(time_text), "%04u-%02u-%02u %02u:%02u:%02u",
                  static_cast<unsigned>(date_raw / 10000),
                  static_cast<unsigned>((date_raw / 100) % 100),
                  static_cast<unsigned>(date_raw % 100),
                  static_cast<unsigned>(time_raw / 10000),
                  static_cast<unsigned>((time_raw / 100) % 100),
                  static_cast<unsigned>(time_raw % 100));
    out.set("time", Json::string_value(time_text));
    out.set("activity", Json::int_value(read_u32(p, 104)));
    set_float_bits(out, "pre_close", p, 108);
    set_float_bits(out, "open", p, 112);
    set_float_bits(out, "high", p, 116);
    set_float_bits(out, "low", p, 120);
    set_float_bits(out, "close", p, 124);
    set_float_bits(out, "momentum", p, 128);
    out.set("vol", Json::int_value(read_u32(p, 132)));
    set_float_bits(out, "amount", p, 136);
    out.set("inside_volume", Json::int_value(read_u32(p, 140)));
    out.set("outside_volume", Json::int_value(read_u32(p, 144)));
    out.set("decimal", Json::int_value(read_u16(p + 148)));
    out.set("a", Json::int_value(read_u32(p, 150)));
    set_float_bits(out, "b", p, 154);
    out.set("c", Json::int_value(read_u32(p, 178)));
    set_float_bits(out, "vr", p, 182);
    set_float_bits(out, "turnover", p, 186);
    set_float_bits(out, "avg", p, 190);
    out.set("pad0_hex", Json::string_value(extra_hex(p, 8)));
    out.set("pad1_hex", Json::string_value(extra_hex(p + 76, 20)));
    out.set("pad2_hex", Json::string_value(extra_hex(p + 158, 20)));
    if (body.size() > 194) {
        out.set("trailing_hex", Json::string_value(
                                    extra_hex(p + 194, body.size() - 194)));
    }
    return true;
}

bool build_symbol_info(const Bytes&, const Json& doc, Bytes& out, std::string& err) {
    out.clear();
    Bytes pad0, pad1, pad2;
    if (!read_hex_exact(doc, "pad0_hex", 8, false, pad0, err)) return false;
    if (!read_hex_exact(doc, "pad1_hex", 20, false, pad1, err)) return false;
    if (!read_hex_exact(doc, "pad2_hex", 20, false, pad2, err)) return false;
    out.insert(out.end(), pad0.begin(), pad0.end());
    if (!append_u16_field(doc, "market", out, err)) return false;
    Bytes code;
    if (!read_hex_exact(doc, "code_hex", 22, true, code, err)) return false;
    out.insert(out.end(), code.begin(), code.end());
    Bytes name;
    if (!read_hex_exact(doc, "name_hex", 44, true, name, err)) return false;
    out.insert(out.end(), name.begin(), name.end());
    out.insert(out.end(), pad1.begin(), pad1.end());
    if (!append_u32_field(doc, "date_raw", out, err)) return false;
    if (!append_u32_field(doc, "time_raw", out, err)) return false;
    if (!append_u32_field(doc, "activity", out, err)) return false;
    if (!append_float_field(doc, "pre_close", out, err)) return false;
    if (!append_float_field(doc, "open", out, err)) return false;
    if (!append_float_field(doc, "high", out, err)) return false;
    if (!append_float_field(doc, "low", out, err)) return false;
    if (!append_float_field(doc, "close", out, err)) return false;
    if (!append_float_field(doc, "momentum", out, err)) return false;
    if (!append_u32_field(doc, "vol", out, err)) return false;
    if (!append_float_field(doc, "amount", out, err)) return false;
    if (!append_u32_field(doc, "inside_volume", out, err)) return false;
    if (!append_u32_field(doc, "outside_volume", out, err)) return false;
    if (!append_u16_field(doc, "decimal", out, err)) return false;
    if (!append_u32_field(doc, "a", out, err)) return false;
    if (!append_float_field(doc, "b", out, err)) return false;
    out.insert(out.end(), pad2.begin(), pad2.end());
    if (!append_u32_field(doc, "c", out, err)) return false;
    if (!append_float_field(doc, "vr", out, err)) return false;
    if (!append_float_field(doc, "turnover", out, err)) return false;
    if (!append_float_field(doc, "avg", out, err)) return false;
    Bytes trailing;
    if (!read_hex_any(doc, "trailing_hex", trailing, err)) return false;
    out.insert(out.end(), trailing.begin(), trailing.end());
    return true;
}

// ---------------------------------------------------------------------------
// 0x1231 -- BoardList (4-byte header + 160-byte records)
// ---------------------------------------------------------------------------

bool parse_board_list(const Bytes&, const Bytes& body, Json& out, std::string& err) {
    if (body.size() < 4) {
        err = "board list response is shorter than its 4-byte header";
        return false;
    }
    const std::uint8_t* p = body.data();
    const std::uint16_t count_all = read_u16(p);
    const std::uint16_t total = read_u16(p + 2);
    const std::size_t count = static_cast<std::size_t>(count_all) / 2;
    const std::size_t expected = 4 + count * 160;
    if (body.size() < expected) {
        err = "board list response is truncated: expected " +
              std::to_string(expected) + " bytes, got " +
              std::to_string(body.size());
        return false;
    }
    out = Json::object_value();
    out.set("count_all", Json::int_value(count_all));
    out.set("total", Json::int_value(total));
    Json items = Json::array_value();
    for (std::size_t i = 0; i < count; ++i) {
        const std::uint8_t* rp = p + 4 + i * 160;
        Json item = Json::object_value();
        item.set("market", Json::int_value(read_u16(rp)));
        item.set("code_hex", Json::string_value(extra_hex(rp + 2, 6)));
        item.set("pad1_hex", Json::string_value(extra_hex(rp + 8, 16)));
        item.set("name_hex", Json::string_value(extra_hex(rp + 24, 44)));
        set_float_bits(item, "price", rp, 68);
        set_float_bits(item, "rise_speed", rp, 72);
        set_float_bits(item, "pre_close", rp, 76);
        item.set("symbol_market", Json::int_value(read_u16(rp + 80)));
        item.set("symbol_code_hex", Json::string_value(extra_hex(rp + 82, 6)));
        item.set("pad2_hex", Json::string_value(extra_hex(rp + 88, 16)));
        item.set("symbol_name_hex", Json::string_value(extra_hex(rp + 104, 44)));
        set_float_bits(item, "symbol_price", rp, 148);
        set_float_bits(item, "symbol_rise_speed", rp, 152);
        set_float_bits(item, "symbol_pre_close", rp, 156);
        items.array.push_back(std::move(item));
    }
    out.set("items", std::move(items));
    if (body.size() > expected) {
        out.set("trailing_hex", Json::string_value(
                                    extra_hex(p + expected, body.size() - expected)));
    }
    return true;
}

bool build_board_list(const Bytes&, const Json& doc, Bytes& out, std::string& err) {
    out.clear();
    const Json* items = doc.get("items");
    if (!items || items->type != Json::Type::Array) {
        err = "missing array field 'items'";
        return false;
    }
    std::uint64_t count_all = items->array.size() * 2;
    if (const Json* ca = doc.get("count_all")) {
        std::uint64_t stored = 0;
        if (!value_to_u64(*ca, 0xffffu, stored, "field 'count_all'", err)) return false;
        if (stored / 2 != items->array.size()) {
            err = "field 'count_all' does not match the number of items";
            return false;
        }
        count_all = stored;
    }
    if (count_all > 0xffffu) {
        err = "board list header does not fit the 16-bit count";
        return false;
    }
    put_u16(out, static_cast<std::uint16_t>(count_all));
    if (!append_u16_field(doc, "total", out, err)) return false;
    for (std::size_t i = 0; i < items->array.size(); ++i) {
        const Json& item = items->array[i];
        if (item.type != Json::Type::Object) {
            err = "items[" + std::to_string(i) + "] is not an object";
            return false;
        }
        if (!append_u16_field(item, "market", out, err)) return false;
        Bytes code;
        if (!read_hex_exact(item, "code_hex", 6, true, code, err)) return false;
        out.insert(out.end(), code.begin(), code.end());
        Bytes pad1;
        if (!read_hex_exact(item, "pad1_hex", 16, false, pad1, err)) return false;
        out.insert(out.end(), pad1.begin(), pad1.end());
        Bytes name;
        if (!read_hex_exact(item, "name_hex", 44, true, name, err)) return false;
        out.insert(out.end(), name.begin(), name.end());
        if (!append_float_field(item, "price", out, err)) return false;
        if (!append_float_field(item, "rise_speed", out, err)) return false;
        if (!append_float_field(item, "pre_close", out, err)) return false;
        if (!append_u16_field(item, "symbol_market", out, err)) return false;
        Bytes symbol_code;
        if (!read_hex_exact(item, "symbol_code_hex", 6, true, symbol_code, err)) {
            return false;
        }
        out.insert(out.end(), symbol_code.begin(), symbol_code.end());
        Bytes pad2;
        if (!read_hex_exact(item, "pad2_hex", 16, false, pad2, err)) return false;
        out.insert(out.end(), pad2.begin(), pad2.end());
        Bytes symbol_name;
        if (!read_hex_exact(item, "symbol_name_hex", 44, true, symbol_name, err)) {
            return false;
        }
        out.insert(out.end(), symbol_name.begin(), symbol_name.end());
        if (!append_float_field(item, "symbol_price", out, err)) return false;
        if (!append_float_field(item, "symbol_rise_speed", out, err)) return false;
        if (!append_float_field(item, "symbol_pre_close", out, err)) return false;
    }
    Bytes trailing;
    if (!read_hex_any(doc, "trailing_hex", trailing, err)) return false;
    out.insert(out.end(), trailing.begin(), trailing.end());
    return true;
}

// ---------------------------------------------------------------------------
// 0x124a -- KlineOffset (uint32_BE total + uint32_LE returned)
// ---------------------------------------------------------------------------

bool parse_kline_offset(const Bytes&, const Bytes& body, Json& out, std::string&) {
    out = Json::object_value();
    if (body.size() < 8) {
        // The legacy parser returned zeroes instead of failing for a short
        // body.  Keep that behaviour and stash the raw bytes so build() can
        // still reproduce the exact (short) response.
        out.set("total", Json::int_value(0));
        out.set("returned", Json::int_value(0));
        out.set("short_body_hex", Json::string_value(
                                       extra_hex(body.data(), body.size())));
        return true;
    }
    const std::uint8_t* p = body.data();
    const std::uint32_t total = (static_cast<std::uint32_t>(p[0]) << 24) |
                                (static_cast<std::uint32_t>(p[1]) << 16) |
                                (static_cast<std::uint32_t>(p[2]) << 8) |
                                static_cast<std::uint32_t>(p[3]);
    const std::uint32_t returned = read_u32(p, 4);
    out.set("total", Json::int_value(total));
    out.set("returned", Json::int_value(returned));
    if (body.size() > 8) {
        out.set("trailing_hex", Json::string_value(
                                    extra_hex(p + 8, body.size() - 8)));
    }
    return true;
}

bool build_kline_offset(const Bytes&, const Json& doc, Bytes& out, std::string& err) {
    out.clear();
    if (const Json* short_body = doc.get("short_body_hex")) {
        if (short_body->type != Json::Type::String) {
            err = "field 'short_body_hex' must be a hex string";
            return false;
        }
        Bytes raw;
        if (!decode_hex_string(short_body->string, raw)) {
            err = "field 'short_body_hex' is not valid hex";
            return false;
        }
        if (raw.size() >= 8) {
            err = "field 'short_body_hex' must be shorter than 8 bytes";
            return false;
        }
        out.insert(out.end(), raw.begin(), raw.end());
        return true;
    }
    std::uint64_t total = 0;
    std::uint64_t returned = 0;
    if (!read_u64(doc, "total", 0xffffffffull, total, err)) return false;
    if (!read_u64(doc, "returned", 0xffffffffull, returned, err)) return false;
    const std::uint32_t t = static_cast<std::uint32_t>(total);
    out.push_back(static_cast<std::uint8_t>((t >> 24) & 0xFF));
    out.push_back(static_cast<std::uint8_t>((t >> 16) & 0xFF));
    out.push_back(static_cast<std::uint8_t>((t >> 8) & 0xFF));
    out.push_back(static_cast<std::uint8_t>(t & 0xFF));
    put_u32(out, static_cast<std::uint32_t>(returned));
    Bytes trailing;
    if (!read_hex_any(doc, "trailing_hex", trailing, err)) return false;
    out.insert(out.end(), trailing.begin(), trailing.end());
    return true;
}

// ---------------------------------------------------------------------------
// 0x1218 -- SymbolBelongBoard / SymbolCapitalFlow (same msg id, two variants)
// ---------------------------------------------------------------------------

const char kBelongBoardVariant[] = "symbol_belong_board";
const char kCapitalFlowVariant[] = "symbol_capital_flow";
const char kBelongBoardTag[] = "Stock_GLHQ";
const char kCapitalFlowTag[] = "Stock_ZJLX";

// The legacy client sent head byte 1 for SymbolBelongBoard and head byte 2 for
// SymbolCapitalFlow, and its request body ends in the query tag
// "Stock_GLHQ" (belong board) or "Stock_ZJLX" (capital flow).  Prefer the
// explicit request-body tag, fall back to the head byte.
bool detect_1218_variant(const Bytes& raw_request, std::string& variant,
                         std::string& err) {
    variant.clear();
    if (raw_request.size() >= 12) {
        const std::string rb = extra_body_after_msg(raw_request);
        if (rb.size() > 26) {
            const std::size_t end = std::min<std::size_t>(47, rb.size());
            std::string tag(rb.begin() + 26, rb.begin() + end);
            while (!tag.empty() &&
                   (tag.back() == '\0' || tag.back() == ' ')) {
                tag.pop_back();
            }
            if (tag == kCapitalFlowTag) variant = kCapitalFlowVariant;
            else if (tag == kBelongBoardTag) variant = kBelongBoardVariant;
        }
    }
    if (variant.empty() && !raw_request.empty()) {
        if (raw_request[0] == 2) variant = kCapitalFlowVariant;
        else if (raw_request[0] == 1) variant = kBelongBoardVariant;
    }
    if (variant.empty()) {
        err = "0x1218: cannot determine request variant (no Stock_GLHQ/Stock_ZJLX "
              "tag in the request body and head byte is not 1 or 2)";
        return false;
    }
    return true;
}

void append_u00_escape(std::string& out, unsigned char byte) {
    static const char* hex = "0123456789abcdef";
    out += "\\u00";
    out.push_back(hex[(byte >> 4) & 15]);
    out.push_back(hex[byte & 15]);
}

// mini_json's string decoder only understands \u00XX (one raw byte per
// escape).  The 0x1218 payload is GBK-encoded JSON, so turn every raw
// non-ASCII byte and every \uXXXX escape into \u00XX escapes that mini_json
// can parse back to bytes.  GBK trail bytes that look like JSON syntax (0x5c)
// are consumed as part of their pair, as Python's decode("gbk") would.
bool preprocess_gbk_json(const std::string& raw, std::string& out,
                         std::string& err) {
    out.clear();
    out.reserve(raw.size() + raw.size() / 2);
    std::size_t i = 0;
    while (i < raw.size()) {
        const unsigned char c = static_cast<unsigned char>(raw[i]);
        if (c == '\\') {
            if (i + 1 < raw.size() && raw[i + 1] == 'u') {
                if (i + 6 > raw.size()) {
                    err = "0x1218 json text has a truncated \\u escape";
                    return false;
                }
                int code = 0;
                for (int k = 0; k < 4; ++k) {
                    const int nib = hex_nibble(raw[i + 2 + k]);
                    if (nib < 0) {
                        code = -1;
                        break;
                    }
                    code = (code << 4) | nib;
                }
                if (code < 0) {
                    err = "0x1218 json text has an invalid \\u escape";
                    return false;
                }
                i += 6;
                unsigned int cp = static_cast<unsigned int>(code);
                if (cp >= 0xD800 && cp <= 0xDBFF && i + 6 <= raw.size() &&
                    raw[i] == '\\' && raw[i + 1] == 'u') {
                    int low = 0;
                    for (int k = 0; k < 4; ++k) {
                        const int nib = hex_nibble(raw[i + 2 + k]);
                        if (nib < 0) { low = -1; break; }
                        low = (low << 4) | nib;
                    }
                    if (low >= 0xDC00 && low <= 0xDFFF) {
                        cp = 0x10000u +
                             ((cp - 0xD800u) << 10) +
                             (static_cast<unsigned int>(low) - 0xDC00u);
                        i += 6;
                    }
                }
                std::string utf8;
                if (cp < 0x80) {
                    utf8.push_back(static_cast<char>(cp));
                } else if (cp < 0x800) {
                    utf8.push_back(static_cast<char>(0xC0 | (cp >> 6)));
                    utf8.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
                } else if (cp < 0x10000) {
                    utf8.push_back(static_cast<char>(0xE0 | (cp >> 12)));
                    utf8.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
                    utf8.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
                } else {
                    utf8.push_back(static_cast<char>(0xF0 | (cp >> 18)));
                    utf8.push_back(static_cast<char>(0x80 | ((cp >> 12) & 0x3F)));
                    utf8.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
                    utf8.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
                }
                for (unsigned char b : utf8) append_u00_escape(out, b);
                continue;
            }
            // ordinary JSON escape: copy backslash and the escaped character
            out.push_back('\\');
            ++i;
            if (i < raw.size()) {
                out.push_back(raw[i]);
                ++i;
            }
            continue;
        }
        if (c < 0x80) {
            out.push_back(static_cast<char>(c));
            ++i;
            continue;
        }
        if (c >= 0x81 && c <= 0xFE && i + 1 < raw.size()) {
            const unsigned char c2 = static_cast<unsigned char>(raw[i + 1]);
            if (c2 >= 0x40 && c2 <= 0xFE && c2 != 0x7F) {
                append_u00_escape(out, c);
                append_u00_escape(out, c2);
                i += 2;
                continue;
            }
        }
        append_u00_escape(out, c);
        ++i;
    }
    return true;
}

bool parse_1218_rows(const std::string& text, Json& rows, std::string& err) {
    std::string ascii;
    if (!preprocess_gbk_json(text, ascii, err)) return false;
    std::string jerr;
    if (!json_parse(ascii, rows, jerr)) {
        err = "0x1218 json text is invalid: " + jerr;
        return false;
    }
    if (rows.type != Json::Type::Array) {
        err = "0x1218 json text is not an array";
        return false;
    }
    return true;
}

bool is_ascii_space(unsigned char c) {
    return c == ' ' || c == '\t' || c == '\n' || c == '\r' || c == '\f' ||
           c == '\v';
}

// Python float(value) conversion used by the legacy belong-board/capital-flow
// post-processing (numbers, bools and numeric strings all succeed).
bool try_python_float(const Json& v, double& out) {
    switch (v.type) {
        case Json::Type::Int:
            out = static_cast<double>(v.integer);
            return true;
        case Json::Type::Double:
            out = v.number;
            return true;
        case Json::Type::Bool:
            out = v.boolean ? 1.0 : 0.0;
            return true;
        case Json::Type::String: {
            const std::string& s = v.string;
            std::size_t b = 0;
            std::size_t e = s.size();
            while (b < e && is_ascii_space(static_cast<unsigned char>(s[b]))) ++b;
            while (e > b && is_ascii_space(static_cast<unsigned char>(s[e - 1]))) --e;
            if (b == e) return false;
            const std::string t = s.substr(b, e - b);
            if (t.find_first_of("xXpP") != std::string::npos) return false;
            char* end = nullptr;
            const double d = std::strtod(t.c_str(), &end);
            if (end != t.c_str() + t.size()) return false;
            out = d;
            return true;
        }
        default:
            return false;
    }
}

const char* const kBelongKeys9[] = {
    "board_type", "market", "board_symbol", "board_symbol_name",
    "close", "pre_close",
    "\xE6\xB6\xA8\xE5\x81\x9C\xE6\x95\xB0",  // 涨停数
    "\xE8\xB7\x8C\xE5\x81\x9C\xE6\x95\xB0",  // 跌停数
    "\xE6\x9C\x80\xE7\x9B\xB8\xE4\xBC\xBC",  // 最相似
};

const char* const kBelongKeys13[] = {
    "board_type", "market", "board_symbol", "board_symbol_name",
    "close", "pre_close", "speed_pct", "symbol_market", "symbol",
    "symbol_name", "symbol_close", "symbol_pre_close", "symbol_speed_pct",
};

const char* const kFlowKeys[] = {
    "\xE4\xBB\x8A\xE6\x97\xA5\xE4\xB8\xBB\xE5\x8A\x9B\xE6\xB5\x81\xE5\x85\xA5",  // 今日主力流入
    "\xE4\xBB\x8A\xE6\x97\xA5\xE4\xB8\xBB\xE5\x8A\x9B\xE6\xB5\x81\xE5\x87\xBA",  // 今日主力流出
    "\xE4\xBB\x8A\xE6\x97\xA5\xE6\x95\xA3\xE6\x88\xB7\xE6\xB5\x81\xE5\x85\xA5",  // 今日散户流入
    "\xE4\xBB\x8A\xE6\x97\xA5\xE6\x95\xA3\xE6\x88\xB7\xE6\xB5\x81\xE5\x87\xBA",  // 今日散户流出
    "5\xE6\x97\xA5\xE4\xB8\xBB\xE4\xB9\xB0",  // 5日主买
    "5\xE6\x97\xA5\xE4\xB8\xBB\xE5\x8D\x96",  // 5日主卖
    "5\xE6\x97\xA5\xE8\xB6\x85\xE5\xA4\xA7\xE5\x8D\x95\xE5\x87\x80\xE9\xA2\x9D",  // 5日超大单净额
    "5\xE6\x97\xA5\xE5\xA4\xA7\xE5\x8D\x95\xE5\x87\x80\xE9\xA2\x9D",  // 5日大单净额
    "5\xE6\x97\xA5\xE4\xB8\xAD\xE5\x8D\x95\xE5\x87\x80\xE9\xA2\x9D",  // 5日中单净额
    "5\xE6\x97\xA5\xE5\xB0\x8F\xE5\x8D\x95\xE5\x87\x80\xE9\xA2\x9D",  // 5日小单净额
};

const char* const kFlowNetKeys[] = {
    "\xE4\xBB\x8A\xE6\x97\xA5\xE4\xB8\xBB\xE5\x8A\x9B\xE5\x87\x80\xE6\xB5\x81\xE5\x85\xA5",  // 今日主力净流入
    "\xE4\xBB\x8A\xE6\x97\xA5\xE6\x95\xA3\xE6\x88\xB7\xE5\x87\x80\xE6\xB5\x81\xE5\x85\xA5",  // 今日散户净流入
    "5\xE6\x97\xA5\xE4\xB8\xBB\xE5\x8A\x9B\xE5\x87\x80\xE6\xB5\x81\xE5\x85\xA5",  // 5日主力净流入
};

bool build_belong_board_data(const Json& rows, Json& data, std::string& err) {
    data = Json::array_value();
    if (rows.array.empty()) return true;
    const Json& first = rows.array.front();
    if (first.type != Json::Type::Array) {
        data = rows;
        return true;
    }
    const std::size_t n = first.array.size();
    const char* const* keys = nullptr;
    std::size_t key_count = 0;
    if (n == 9) {
        keys = kBelongKeys9;
        key_count = 9;
    } else if (n == 13) {
        keys = kBelongKeys13;
        key_count = 13;
    } else {
        data = rows;
        return true;
    }
    for (std::size_t r = 0; r < rows.array.size(); ++r) {
        const Json& row = rows.array[r];
        if (row.type != Json::Type::Array) {
            err = "belong_board row " + std::to_string(r) + " is not an array";
            return false;
        }
        Json item = Json::object_value();
        const std::size_t upto = std::min(key_count, row.array.size());
        for (std::size_t c = 0; c < upto; ++c) item.set(keys[c], row.array[c]);
        for (const char* col : {"close", "pre_close"}) {
            const Json* cur = item.get(col);
            if (!cur) continue;
            double d = 0.0;
            if (try_python_float(*cur, d)) item.set(col, Json::double_value(d));
        }
        data.array.push_back(std::move(item));
    }
    return true;
}

bool build_capital_flow_data(const Json& rows, Json& data, std::string& err) {
    if (rows.array.size() < 2) {
        data = Json::null();
        return true;
    }
    const Json& today = rows.array[0];
    const Json& five = rows.array[1];
    if (today.type != Json::Type::Array || five.type != Json::Type::Array) {
        err = "capital_flow expects two array rows";
        return false;
    }
    if (today.array.size() + five.array.size() < 10) {
        err = "capital_flow rows carry fewer than 10 columns";
        return false;
    }
    auto merged_at = [&](std::size_t i) -> const Json& {
        if (i < today.array.size()) return today.array[i];
        return five.array[i - today.array.size()];
    };
    Json d = Json::object_value();
    for (std::size_t i = 0; i < 10; ++i) {
        const Json& raw = merged_at(i);
        double num = 0.0;
        if (try_python_float(raw, num)) {
            d.set(kFlowKeys[i], Json::double_value(num));
        } else {
            d.set(kFlowKeys[i], raw);
        }
    }
    struct NetDef {
        std::size_t out_index;
        std::size_t lhs;
        std::size_t rhs;
    };
    const NetDef nets[] = {{0, 0, 1}, {1, 2, 3}, {2, 4, 5}};
    for (const NetDef& nd : nets) {
        const Json* av = d.get(kFlowKeys[nd.lhs]);
        const Json* bv = d.get(kFlowKeys[nd.rhs]);
        if (!av || !bv || av->type != Json::Type::Double ||
            bv->type != Json::Type::Double) {
            err = "capital_flow net operands are not numeric";
            return false;
        }
        d.set(kFlowNetKeys[nd.out_index],
              Json::double_value(av->number - bv->number));
    }
    data = std::move(d);
    return true;
}

bool parse_symbol_1218(const Bytes& raw_request, const Bytes& body, Json& out,
                       std::string& err) {
    std::string variant;
    if (!detect_1218_variant(raw_request, variant, err)) return false;
    if (body.size() < 27) {
        err = "0x1218 response is shorter than its 27-byte header";
        return false;
    }
    const std::uint8_t* p = body.data();
    const std::uint16_t market = read_u16(p);
    const std::string text(reinterpret_cast<const char*>(p + 27),
                           body.size() - 27);
    Json rows;
    if (!parse_1218_rows(text, rows, err)) return false;
    Json data;
    if (variant == kCapitalFlowVariant) {
        if (!build_capital_flow_data(rows, data, err)) return false;
    } else {
        if (!build_belong_board_data(rows, data, err)) return false;
    }
    out = Json::object_value();
    out.set("variant", Json::string_value(variant));
    out.set("market", Json::int_value(market));
    out.set("query_info", Json::string_value(extra_hex(p + 2, 12)));
    out.set("pad_hex", Json::string_value(extra_hex(p + 14, 5)));
    out.set("ext", Json::string_value(extra_hex(p + 19, 8)));
    out.set("json_text_hex", Json::string_value(
                                 extra_hex(p + 27, body.size() - 27)));
    out.set("rows", std::move(rows));
    out.set("data", std::move(data));
    return true;
}

void append_raw_json_string(std::string& out, const std::string& s) {
    static const char* hex = "0123456789abcdef";
    out.push_back('"');
    for (unsigned char c : s) {
        switch (c) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\b': out += "\\b"; break;
            case '\f': out += "\\f"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (c < 0x20) {
                    out += "\\u00";
                    out.push_back(hex[(c >> 4) & 15]);
                    out.push_back(hex[c & 15]);
                } else {
                    out.push_back(static_cast<char>(c));
                }
        }
    }
    out.push_back('"');
}

void append_raw_json(std::string& out, const Json& j) {
    switch (j.type) {
        case Json::Type::Null:
            out += "null";
            break;
        case Json::Type::Bool:
            out += j.boolean ? "true" : "false";
            break;
        case Json::Type::Int:
            out += std::to_string(j.integer);
            break;
        case Json::Type::Double:
            if (std::isfinite(j.number)) out += json_dump(j);
            else out += "null";
            break;
        case Json::Type::String:
            append_raw_json_string(out, j.string);
            break;
        case Json::Type::Array:
            out.push_back('[');
            for (std::size_t i = 0; i < j.array.size(); ++i) {
                if (i) out.push_back(',');
                append_raw_json(out, j.array[i]);
            }
            out.push_back(']');
            break;
        case Json::Type::Object:
            out.push_back('{');
            for (std::size_t i = 0; i < j.object.size(); ++i) {
                if (i) out.push_back(',');
                append_raw_json_string(out, j.object[i].first);
                out.push_back(':');
                append_raw_json(out, j.object[i].second);
            }
            out.push_back('}');
            break;
    }
}

bool build_symbol_1218(const Bytes& raw_request, const Json& doc, Bytes& out,
                       std::string& err) {
    out.clear();
    std::string req_variant;
    if (!detect_1218_variant(raw_request, req_variant, err)) return false;
    if (const Json* var = doc.get("variant")) {
        if (var->type != Json::Type::String) {
            err = "field 'variant' must be a string";
            return false;
        }
        if (var->string != req_variant) {
            err = "field 'variant' does not match the request variant";
            return false;
        }
    }
    std::uint64_t market = 0;
    if (!read_u64(doc, "market", 0xffffu, market, err)) return false;
    Bytes query_info, pad, ext;
    if (!read_hex_exact(doc, "query_info", 12, true, query_info, err)) return false;
    if (!read_hex_exact(doc, "pad_hex", 5, false, pad, err)) return false;
    if (!read_hex_exact(doc, "ext", 8, true, ext, err)) return false;
    put_u16(out, static_cast<std::uint16_t>(market));
    out.insert(out.end(), query_info.begin(), query_info.end());
    out.insert(out.end(), pad.begin(), pad.end());
    out.insert(out.end(), ext.begin(), ext.end());
    if (const Json* text_hex = doc.get("json_text_hex")) {
        if (text_hex->type != Json::Type::String) {
            err = "field 'json_text_hex' must be a hex string";
            return false;
        }
        Bytes text;
        if (!decode_hex_string(text_hex->string, text)) {
            err = "field 'json_text_hex' is not valid hex";
            return false;
        }
        if (text.empty()) {
            err = "field 'json_text_hex' is empty";
            return false;
        }
        out.insert(out.end(), text.begin(), text.end());
    } else {
        const Json* rows = doc.get("rows");
        if (!rows) {
            err = "missing field 'json_text_hex' (and no 'rows' fallback)";
            return false;
        }
        std::string text;
        append_raw_json(text, *rows);
        out.insert(out.end(), text.begin(), text.end());
    }
    return true;
}

void register_mac_quotes_codecs() {
    register_extra_codec({0x122b, "mac.symbol_quotes", &parse_symbol_quotes,
                          &build_symbol_quotes, nullptr});
    register_extra_codec({0x122c, "mac.board_members_quotes",
                          &parse_board_members_quotes, &build_board_members_quotes,
                          nullptr});
    register_extra_codec({0x122a, "mac.symbol_info", &parse_symbol_info,
                          &build_symbol_info, nullptr});
    register_extra_codec({0x1231, "mac.board_list", &parse_board_list,
                          &build_board_list, nullptr});
    register_extra_codec({0x1218, "mac.symbol_1218", &parse_symbol_1218,
                          &build_symbol_1218, nullptr});
    register_extra_codec({0x124a, "mac.kline_offset", &parse_kline_offset,
                          &build_kline_offset, nullptr});
}

struct MacQuotesRegistrar {
    MacQuotesRegistrar() { register_mac_quotes_codecs(); }
};

const MacQuotesRegistrar g_mac_quotes_registrar;

}  // namespace
}  // namespace tdx
