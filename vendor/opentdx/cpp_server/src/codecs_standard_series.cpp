#include "extra_codecs.hpp"

#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <limits>
#include <string>
#include <utility>

// Structured protocol documents for the standard quotation series messages
// whose legacy parsers live in opentdx/parser/quotation:
//
//   0x0fc5 quotation.transaction
//   0x0fb5 quotation.history_transaction
//   0x0fc6 quotation.history_transaction_with_trans
//   0x056a quotation.auction
//   0x051a quotation.volume_profile
//   0x051c quotation.index_momentum
//   0x0fd1 quotation.chart_sampling
//   0x053f quotation.top_board
//   0x0563 quotation.unusual
//
// The documents keep the primitive wire components needed to rebuild the
// business body (which starts at field offset 0, without a frame or msg_id):
//
//   * fixed-width integers are stored as named integers;
//   * float32 fields keep both a readable value (`price`) and their exact
//     32-bit pattern (`price_bits`, an unsigned integer).  build() prefers the
//     bits field, so NaN, -0.0 and subnormals also round-trip exactly;
//   * code and reserved byte strings are stored as hex;
//   * TDX variable-width integers are stored as their signed decoded value
//     (`price_delta`) and as the exact bytes that encoded them
//     (`price_delta_hex`).  The legacy get_price() helper also accepts
//     non-minimal encodings, so keeping the wire bytes lets build() reproduce
//     those as well; when no *_hex field is present write_varint(value) is the
//     fallback.
//
// Derived fields (`time`, `action`, running `price`, `values`, ...) are for
// readability only and are never used by build().
//
// Length policy: the legacy parsers generally did not validate lengths or
// trailing data.  This module requires every other body to end exactly after
// the rows announced by its count.  The exception is 0x0fd1 ChartSampling,
// whose legacy code explicitly reads min(count, available) floats and ignores
// the remaining suffix; that suffix is preserved in `trailing_hex`.
//
// VolumeProfile note: the old parser reused the names `price` and `vol` for
// the vol_profile loop, overwriting the first quote `price`/`vol` by the last
// profile row.  This document keeps the actual wire components instead:
// `base_price` is the first get_price value (the anchor used for
// pre_close/open/high/low and handicap quotes), `total_vol` is the standalone
// quote volume, and each vol_profile row has its own `price_delta` plus the
// running `price` the old parser exposed.

namespace tdx {
namespace {

bool fail(std::string& err, const std::string& message) {
    err = message;
    return false;
}

bool get_u64(const Json& value, std::uint64_t maximum, std::uint64_t& out) {
    if (value.type == Json::Type::Int) {
        if (value.integer < 0) return false;
        const std::uint64_t u = static_cast<std::uint64_t>(value.integer);
        if (u > maximum) return false;
        out = u;
        return true;
    }
    if (value.type == Json::Type::Double) {
        const double d = value.number;
        if (!std::isfinite(d) || d < 0.0 || std::floor(d) != d) return false;
        if (d > static_cast<double>(maximum)) return false;
        out = static_cast<std::uint64_t>(d);
        return true;
    }
    return false;
}

bool need_u64(const Json& object, const char* key, std::uint64_t maximum,
              std::uint64_t& out, std::string& err) {
    if (object.type != Json::Type::Object) {
        return fail(err, std::string("expected JSON object containing '") + key + "'");
    }
    const Json* value = object.get(key);
    if (value == nullptr) {
        return fail(err, std::string("missing field '") + key + "'");
    }
    if (!get_u64(*value, maximum, out)) {
        return fail(err, std::string("field '") + key +
                             "' must be an integer in 0.." + std::to_string(maximum));
    }
    return true;
}

bool need_u32(const Json& object, const char* key, std::uint32_t& out,
              std::string& err) {
    std::uint64_t value = 0;
    if (!need_u64(object, key, 0xFFFFFFFFULL, value, err)) return false;
    out = static_cast<std::uint32_t>(value);
    return true;
}

bool need_u16(const Json& object, const char* key, std::uint16_t& out,
              std::string& err) {
    std::uint64_t value = 0;
    if (!need_u64(object, key, 0xFFFFULL, value, err)) return false;
    out = static_cast<std::uint16_t>(value);
    return true;
}

bool need_u8(const Json& object, const char* key, std::uint8_t& out,
             std::string& err) {
    std::uint64_t value = 0;
    if (!need_u64(object, key, 0xFFULL, value, err)) return false;
    out = static_cast<std::uint8_t>(value);
    return true;
}

bool get_i64(const Json& value, std::int64_t& out) {
    if (value.type == Json::Type::Int) {
        out = value.integer;
        return true;
    }
    if (value.type == Json::Type::Double) {
        const double d = value.number;
        if (!std::isfinite(d) || std::floor(d) != d) return false;
        if (d < -9223372036854775808.0 || d >= 9223372036854775808.0) return false;
        out = static_cast<std::int64_t>(d);
        return true;
    }
    return false;
}

bool need_i64(const Json& object, const char* key, std::int64_t& out,
              std::string& err) {
    if (object.type != Json::Type::Object) {
        return fail(err, std::string("expected JSON object containing '") + key + "'");
    }
    const Json* value = object.get(key);
    if (value == nullptr) {
        return fail(err, std::string("missing field '") + key + "'");
    }
    if (!get_i64(*value, out)) {
        return fail(err, std::string("field '") + key +
                             "' must be a signed 64-bit integer");
    }
    return true;
}

bool need_i32(const Json& object, const char* key, std::int32_t& out,
              std::string& err) {
    std::int64_t value = 0;
    if (!need_i64(object, key, value, err)) return false;
    if (value < static_cast<std::int64_t>(std::numeric_limits<std::int32_t>::min()) ||
        value > static_cast<std::int64_t>(std::numeric_limits<std::int32_t>::max())) {
        return fail(err, std::string("field '") + key +
                             "' must fit in a signed 32-bit integer");
    }
    out = static_cast<std::int32_t>(value);
    return true;
}

int hex_nibble(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

bool decode_hex(const std::string& text, Bytes& out) {
    if (text.size() % 2 != 0) return false;
    out.clear();
    out.reserve(text.size() / 2);
    for (std::size_t i = 0; i < text.size(); i += 2) {
        const int high = hex_nibble(text[i]);
        const int low = hex_nibble(text[i + 1]);
        if (high < 0 || low < 0) return false;
        out.push_back(static_cast<std::uint8_t>((high << 4) | low));
    }
    return true;
}

bool need_hex(const Json& object, const char* key, std::size_t bytes,
              Bytes& out, std::string& err) {
    const Json* value = object.get(key);
    if (value == nullptr) {
        return fail(err, std::string("missing field '") + key + "'");
    }
    if (value->type != Json::Type::String) {
        return fail(err, std::string("field '") + key + "' must be a hex string");
    }
    if (value->string.size() != bytes * 2) {
        return fail(err, std::string("field '") + key + "' must contain exactly " +
                             std::to_string(bytes) + " bytes of hex");
    }
    if (!decode_hex(value->string, out)) {
        return fail(err, std::string("field '") + key + "' contains invalid hex");
    }
    return true;
}

bool optional_hex(const Json& object, const char* key, Bytes& out,
                  std::string& err) {
    const Json* value = object.get(key);
    if (value == nullptr || value->is_null()) return true;
    if (value->type != Json::Type::String) {
        return fail(err, std::string("field '") + key + "' must be a hex string");
    }
    Bytes decoded;
    if (!decode_hex(value->string, decoded)) {
        return fail(err, std::string("field '") + key + "' contains invalid hex");
    }
    out.insert(out.end(), decoded.begin(), decoded.end());
    return true;
}

const Json* need_array(const Json& object, const char* key, std::string& err) {
    if (object.type != Json::Type::Object) {
        fail(err, std::string("expected JSON object containing '") + key + "'");
        return nullptr;
    }
    const Json* value = object.get(key);
    if (value == nullptr) {
        fail(err, std::string("missing field '") + key + "'");
        return nullptr;
    }
    if (value->type != Json::Type::Array) {
        fail(err, std::string("field '") + key + "' must be an array");
        return nullptr;
    }
    return value;
}

const Json* need_object(const Json& object, const char* key, std::string& err) {
    if (object.type != Json::Type::Object) {
        fail(err, std::string("expected JSON object containing '") + key + "'");
        return nullptr;
    }
    const Json* value = object.get(key);
    if (value == nullptr) {
        fail(err, std::string("missing field '") + key + "'");
        return nullptr;
    }
    if (value->type != Json::Type::Object) {
        fail(err, std::string("field '") + key + "' must be an object");
        return nullptr;
    }
    return value;
}

float f32_from_bits(std::uint32_t bits) {
    float value = 0.0f;
    std::memcpy(&value, &bits, sizeof(value));
    return value;
}

// Store both the exact bit pattern (authoritative for build) and a readable
// double rendering of the float32.
void add_f32(Json& object, const char* key, std::uint32_t bits) {
    object.set(std::string(key) + "_bits", Json::int_value(bits));
    object.set(key, Json::double_value(static_cast<double>(f32_from_bits(bits))));
}

bool put_f32_field(const Json& object, const char* key, Bytes& out,
                   std::string& err) {
    const std::string bits_key = std::string(key) + "_bits";
    const Json* bits = object.get(bits_key);
    if (bits != nullptr && !bits->is_null()) {
        std::uint64_t value = 0;
        if (!get_u64(*bits, 0xFFFFFFFFULL, value)) {
            return fail(err, std::string("field '") + bits_key +
                                 "' must be an unsigned 32-bit integer");
        }
        put_u32(out, static_cast<std::uint32_t>(value));
        return true;
    }

    const Json* value = object.get(key);
    if (value == nullptr) {
        return fail(err, "missing field '" + std::string(key) + "' or '" +
                             bits_key + "'");
    }
    double number = 0.0;
    if (value->type == Json::Type::Int) {
        number = static_cast<double>(value->integer);
    } else if (value->type == Json::Type::Double) {
        number = value->number;
    } else {
        return fail(err, std::string("field '") + key +
                             "' must be a number when no bits field is present");
    }
    if (!std::isfinite(number) ||
        std::fabs(number) > static_cast<double>(std::numeric_limits<float>::max())) {
        return fail(err, std::string("field '") + key +
                             "' is not representable as a finite float32");
    }
    put_f32(out, static_cast<float>(number));
    return true;
}

std::string format_hms(int hour, int minute, int second) {
    char buffer[32];
    std::snprintf(buffer, sizeof(buffer), "%02d:%02d:%02d", hour, minute, second);
    return std::string(buffer);
}

std::string format_minutes(std::uint16_t minutes) {
    return format_hms(static_cast<int>((minutes / 60) % 24),
                      static_cast<int>(minutes % 60), 0);
}

std::string transaction_action(std::int64_t buy_sell) {
    switch (buy_sell) {
        case 0: return "BUY";
        case 1: return "SELL";
        case 2: return "NEUTRAL";
        case 5: return "AFTER_HOURS";  // 15:05-15:18 after-hours fixed-price trades
        default: return "UNKNOWN";
    }
}

std::int64_t sat_add(std::int64_t a, std::int64_t b) {
    if (b > 0 && a > std::numeric_limits<std::int64_t>::max() - b)
        return std::numeric_limits<std::int64_t>::max();
    if (b < 0 && a < std::numeric_limits<std::int64_t>::min() - b)
        return std::numeric_limits<std::int64_t>::min();
    return a + b;
}

bool take_u16(const Bytes& body, std::size_t& pos, std::uint16_t& out,
              const char* field, std::string& err) {
    if (pos > body.size() || body.size() - pos < 2) {
        return fail(err, std::string("truncated u16 field '") + field + "'");
    }
    out = read_u16(body.data() + pos);
    pos += 2;
    return true;
}

bool take_varint_field(const Bytes& body, std::size_t& pos,
                       std::int64_t& value, std::string& wire_hex,
                       const char* field, std::string& err) {
    if (pos >= body.size()) {
        return fail(err, std::string("truncated varint field '") + field + "'");
    }
    const std::size_t start = pos;
    if (!read_varint(body, pos, value)) {
        // The legacy get_price() consumes at most eight continuation bytes
        // and then accepts the value even if that eighth byte still had bit
        // 0x80 set.  read_varint() is stricter about that last, overlong
        // form; reproduce the legacy reader here so such bodies still parse
        // (the exact bytes are kept in *_hex and rebuilt verbatim).
        pos = start;
        const std::uint8_t first = body[pos++];
        std::uint64_t magnitude = first & 0x3F;
        const bool negative = (first & 0x40) != 0;
        if (first & 0x80) {
            int shift = 6;
            for (int i = 0; i < 8; ++i) {
                if (pos >= body.size()) {
                    return fail(err, std::string("malformed varint field '") +
                                         field + "'");
                }
                const std::uint8_t next = body[pos++];
                magnitude |= static_cast<std::uint64_t>(next & 0x7F) << shift;
                shift += 7;
                if (!(next & 0x80)) break;
            }
        }
        value = negative ? -static_cast<std::int64_t>(magnitude)
                         : static_cast<std::int64_t>(magnitude);
    }
    wire_hex = extra_hex(body.data() + start, pos - start);
    return true;
}

void add_varint(Json& object, const char* key, std::int64_t value,
                const std::string& wire_hex) {
    object.set(key, Json::int_value(value));
    object.set(std::string(key) + "_hex", Json::string_value(wire_hex));
}

// Append the exact varint bytes saved by parse(); fall back to the canonical
// write_varint(value) encoding when the optional *_hex field is absent.
bool put_varint_field(const Json& object, const char* key, std::int64_t value,
                      Bytes& out, std::string& err) {
    const std::string hex_key = std::string(key) + "_hex";
    const Json* wire = object.get(hex_key);
    if (wire != nullptr && !wire->is_null()) {
        if (wire->type != Json::Type::String) {
            return fail(err, std::string("field '") + hex_key +
                                 "' must be a hex string");
        }
        Bytes decoded;
        if (!decode_hex(wire->string, decoded)) {
            return fail(err, std::string("field '") + hex_key +
                                 "' contains invalid hex");
        }
        if (decoded.empty()) {
            return fail(err, std::string("field '") + hex_key +
                                 "' must not be empty");
        }
        out.insert(out.end(), decoded.begin(), decoded.end());
        return true;
    }
    write_varint(out, value);
    return true;
}

// --------------------------------------------------------------------- 0x0fc5
// Request : <H6sHH> (market, code, start, count).
// Response: <H> count, then count x (u16 minutes, varint price_delta, vol,
//           trans, buy_sell, unknown).  price accumulates from zero.
bool parse_transaction(const Bytes& /*raw_request*/, const Bytes& body,
                       Json& out, std::string& err) {
    if (body.size() < 2) {
        return fail(err, "Transaction body is shorter than its 2-byte count");
    }
    const std::uint16_t count = read_u16(body.data());
    if (static_cast<std::size_t>(count) * 7 > body.size() - 2) {
        return fail(err, "Transaction body is too short for its count (" +
                             std::to_string(count) + " records)");
    }
    out = Json::object_value();
    out.set("count", Json::int_value(count));
    Json transactions = Json::array_value();
    std::size_t pos = 2;
    std::int64_t last_price = 0;
    for (std::size_t i = 0; i < count; ++i) {
        const std::string where = "Transaction transactions[" + std::to_string(i) + "]";
        std::uint16_t minutes = 0;
        std::int64_t price_delta = 0, vol = 0, trans = 0, buy_sell = 0, unknown = 0;
        std::string price_hex, vol_hex, trans_hex, buy_sell_hex, unknown_hex;
        if (!take_u16(body, pos, minutes, "minutes", err) ||
            !take_varint_field(body, pos, price_delta, price_hex, "price_delta", err) ||
            !take_varint_field(body, pos, vol, vol_hex, "vol", err) ||
            !take_varint_field(body, pos, trans, trans_hex, "trans", err) ||
            !take_varint_field(body, pos, buy_sell, buy_sell_hex, "buy_sell", err) ||
            !take_varint_field(body, pos, unknown, unknown_hex, "unknown", err)) {
            err = where + ": " + err;
            return false;
        }
        last_price = sat_add(last_price, price_delta);
        Json row = Json::object_value();
        row.set("minutes", Json::int_value(minutes));
        row.set("time", Json::string_value(format_minutes(minutes)));
        add_varint(row, "price_delta", price_delta, price_hex);
        row.set("price", Json::int_value(last_price));
        add_varint(row, "vol", vol, vol_hex);
        add_varint(row, "trans", trans, trans_hex);
        add_varint(row, "buy_sell", buy_sell, buy_sell_hex);
        row.set("action", Json::string_value(transaction_action(buy_sell)));
        add_varint(row, "unknown", unknown, unknown_hex);
        transactions.array.push_back(std::move(row));
    }
    if (pos != body.size()) {
        return fail(err, "Transaction body has " + std::to_string(body.size() - pos) +
                             " trailing bytes after its count records");
    }
    out.set("transactions", std::move(transactions));
    return true;
}

bool build_transaction(const Bytes& /*raw_request*/, const Json& doc, Bytes& body,
                       std::string& err) {
    if (doc.type != Json::Type::Object) {
        return fail(err, "Transaction document must be a JSON object");
    }
    std::uint16_t count = 0;
    if (!need_u16(doc, "count", count, err)) return false;
    const Json* transactions = need_array(doc, "transactions", err);
    if (transactions == nullptr) return false;
    if (transactions->array.size() != count) {
        return fail(err, "Transaction transactions length does not match 'count'");
    }
    body.clear();
    body.reserve(2 + static_cast<std::size_t>(count) * 16);
    put_u16(body, count);
    for (std::size_t i = 0; i < transactions->array.size(); ++i) {
        const Json& row = transactions->array[i];
        if (row.type != Json::Type::Object) {
            return fail(err, "Transaction transaction must be a JSON object");
        }
        const std::string where = "Transaction transactions[" + std::to_string(i) + "]";
        std::uint16_t minutes = 0;
        std::int64_t price_delta = 0, vol = 0, trans = 0, buy_sell = 0, unknown = 0;
        if (!need_u16(row, "minutes", minutes, err) ||
            !need_i64(row, "price_delta", price_delta, err) ||
            !need_i64(row, "vol", vol, err) ||
            !need_i64(row, "trans", trans, err) ||
            !need_i64(row, "buy_sell", buy_sell, err) ||
            !need_i64(row, "unknown", unknown, err)) {
            err = where + ": " + err;
            return false;
        }
        put_u16(body, minutes);
        if (!put_varint_field(row, "price_delta", price_delta, body, err) ||
            !put_varint_field(row, "vol", vol, body, err) ||
            !put_varint_field(row, "trans", trans, body, err) ||
            !put_varint_field(row, "buy_sell", buy_sell, body, err) ||
            !put_varint_field(row, "unknown", unknown, body, err)) {
            err = where + ": " + err;
            return false;
        }
    }
    return true;
}

// --------------------------------------------------------------------- 0x0fb5
// Request : <IH6sHH> (YYYYMMDD date, market, code, start, count).
// Response: <Hf> count + pre_close, then count x (u16 minutes, varint
//           price_delta, vol, buy_sell, unknown).
bool parse_history_transaction(const Bytes& /*raw_request*/, const Bytes& body,
                               Json& out, std::string& err) {
    if (body.size() < 6) {
        return fail(err, "HistoryTransaction body is shorter than its 6-byte header");
    }
    const std::uint16_t count = read_u16(body.data());
    if (static_cast<std::size_t>(count) * 6 > body.size() - 6) {
        return fail(err, "HistoryTransaction body is too short for its count (" +
                             std::to_string(count) + " records)");
    }
    out = Json::object_value();
    out.set("count", Json::int_value(count));
    add_f32(out, "pre_close", read_u32(body.data() + 2));
    Json transactions = Json::array_value();
    std::size_t pos = 6;
    std::int64_t last_price = 0;
    for (std::size_t i = 0; i < count; ++i) {
        const std::string where =
            "HistoryTransaction transactions[" + std::to_string(i) + "]";
        std::uint16_t minutes = 0;
        std::int64_t price_delta = 0, vol = 0, buy_sell = 0, unknown = 0;
        std::string price_hex, vol_hex, buy_sell_hex, unknown_hex;
        if (!take_u16(body, pos, minutes, "minutes", err) ||
            !take_varint_field(body, pos, price_delta, price_hex, "price_delta", err) ||
            !take_varint_field(body, pos, vol, vol_hex, "vol", err) ||
            !take_varint_field(body, pos, buy_sell, buy_sell_hex, "buy_sell", err) ||
            !take_varint_field(body, pos, unknown, unknown_hex, "unknown", err)) {
            err = where + ": " + err;
            return false;
        }
        last_price = sat_add(last_price, price_delta);
        Json row = Json::object_value();
        row.set("minutes", Json::int_value(minutes));
        row.set("time", Json::string_value(format_minutes(minutes)));
        add_varint(row, "price_delta", price_delta, price_hex);
        row.set("price", Json::int_value(last_price));
        add_varint(row, "vol", vol, vol_hex);
        add_varint(row, "buy_sell", buy_sell, buy_sell_hex);
        row.set("action", Json::string_value(transaction_action(buy_sell)));
        add_varint(row, "unknown", unknown, unknown_hex);
        transactions.array.push_back(std::move(row));
    }
    if (pos != body.size()) {
        return fail(err, "HistoryTransaction body has " +
                             std::to_string(body.size() - pos) +
                             " trailing bytes after its count records");
    }
    out.set("transactions", std::move(transactions));
    return true;
}

bool build_history_transaction(const Bytes& /*raw_request*/, const Json& doc,
                               Bytes& body, std::string& err) {
    if (doc.type != Json::Type::Object) {
        return fail(err, "HistoryTransaction document must be a JSON object");
    }
    std::uint16_t count = 0;
    if (!need_u16(doc, "count", count, err)) return false;
    const Json* transactions = need_array(doc, "transactions", err);
    if (transactions == nullptr) return false;
    if (transactions->array.size() != count) {
        return fail(err,
                    "HistoryTransaction transactions length does not match 'count'");
    }
    body.clear();
    body.reserve(6 + static_cast<std::size_t>(count) * 16);
    put_u16(body, count);
    if (!put_f32_field(doc, "pre_close", body, err)) return false;
    for (std::size_t i = 0; i < transactions->array.size(); ++i) {
        const Json& row = transactions->array[i];
        if (row.type != Json::Type::Object) {
            return fail(err, "HistoryTransaction transaction must be a JSON object");
        }
        const std::string where =
            "HistoryTransaction transactions[" + std::to_string(i) + "]";
        std::uint16_t minutes = 0;
        std::int64_t price_delta = 0, vol = 0, buy_sell = 0, unknown = 0;
        if (!need_u16(row, "minutes", minutes, err) ||
            !need_i64(row, "price_delta", price_delta, err) ||
            !need_i64(row, "vol", vol, err) ||
            !need_i64(row, "buy_sell", buy_sell, err) ||
            !need_i64(row, "unknown", unknown, err)) {
            err = where + ": " + err;
            return false;
        }
        put_u16(body, minutes);
        if (!put_varint_field(row, "price_delta", price_delta, body, err) ||
            !put_varint_field(row, "vol", vol, body, err) ||
            !put_varint_field(row, "buy_sell", buy_sell, body, err) ||
            !put_varint_field(row, "unknown", unknown, body, err)) {
            err = where + ": " + err;
            return false;
        }
    }
    return true;
}

// --------------------------------------------------------------------- 0x0fc6
// Request : <IH6sHH> (same as 0x0fb5).
// Response: <Hf> count + pre_close, then count x (u16 minutes, varint
//           price_delta, vol, num, u16 buy_sell).
bool parse_history_transaction_with_trans(const Bytes& /*raw_request*/,
                                          const Bytes& body, Json& out,
                                          std::string& err) {
    if (body.size() < 6) {
        return fail(err,
                    "HistoryTransactionWithTrans body is shorter than its 6-byte header");
    }
    const std::uint16_t count = read_u16(body.data());
    if (static_cast<std::size_t>(count) * 7 > body.size() - 6) {
        return fail(err,
                    "HistoryTransactionWithTrans body is too short for its count (" +
                        std::to_string(count) + " records)");
    }
    out = Json::object_value();
    out.set("count", Json::int_value(count));
    add_f32(out, "pre_close", read_u32(body.data() + 2));
    Json transactions = Json::array_value();
    std::size_t pos = 6;
    std::int64_t last_price = 0;
    for (std::size_t i = 0; i < count; ++i) {
        const std::string where =
            "HistoryTransactionWithTrans transactions[" + std::to_string(i) + "]";
        std::uint16_t minutes = 0;
        std::int64_t price_delta = 0, vol = 0, num = 0;
        std::string price_hex, vol_hex, num_hex;
        if (!take_u16(body, pos, minutes, "minutes", err) ||
            !take_varint_field(body, pos, price_delta, price_hex, "price_delta", err) ||
            !take_varint_field(body, pos, vol, vol_hex, "vol", err) ||
            !take_varint_field(body, pos, num, num_hex, "num", err)) {
            err = where + ": " + err;
            return false;
        }
        std::uint16_t buy_sell = 0;
        if (!take_u16(body, pos, buy_sell, "buy_sell", err)) {
            err = where + ": " + err;
            return false;
        }
        last_price = sat_add(last_price, price_delta);
        Json row = Json::object_value();
        row.set("minutes", Json::int_value(minutes));
        row.set("time", Json::string_value(format_minutes(minutes)));
        add_varint(row, "price_delta", price_delta, price_hex);
        row.set("price", Json::int_value(last_price));
        add_varint(row, "vol", vol, vol_hex);
        add_varint(row, "num", num, num_hex);
        row.set("buy_sell", Json::int_value(buy_sell));
        row.set("action", Json::string_value(transaction_action(buy_sell)));
        transactions.array.push_back(std::move(row));
    }
    if (pos != body.size()) {
        return fail(err, "HistoryTransactionWithTrans body has " +
                             std::to_string(body.size() - pos) +
                             " trailing bytes after its count records");
    }
    out.set("transactions", std::move(transactions));
    return true;
}

bool build_history_transaction_with_trans(const Bytes& /*raw_request*/,
                                          const Json& doc, Bytes& body,
                                          std::string& err) {
    if (doc.type != Json::Type::Object) {
        return fail(err,
                    "HistoryTransactionWithTrans document must be a JSON object");
    }
    std::uint16_t count = 0;
    if (!need_u16(doc, "count", count, err)) return false;
    const Json* transactions = need_array(doc, "transactions", err);
    if (transactions == nullptr) return false;
    if (transactions->array.size() != count) {
        return fail(err,
                    "HistoryTransactionWithTrans transactions length does not match 'count'");
    }
    body.clear();
    body.reserve(6 + static_cast<std::size_t>(count) * 16);
    put_u16(body, count);
    if (!put_f32_field(doc, "pre_close", body, err)) return false;
    for (std::size_t i = 0; i < transactions->array.size(); ++i) {
        const Json& row = transactions->array[i];
        if (row.type != Json::Type::Object) {
            return fail(err,
                        "HistoryTransactionWithTrans transaction must be a JSON object");
        }
        const std::string where =
            "HistoryTransactionWithTrans transactions[" + std::to_string(i) + "]";
        std::uint16_t minutes = 0, buy_sell = 0;
        std::int64_t price_delta = 0, vol = 0, num = 0;
        if (!need_u16(row, "minutes", minutes, err) ||
            !need_i64(row, "price_delta", price_delta, err) ||
            !need_i64(row, "vol", vol, err) ||
            !need_i64(row, "num", num, err) ||
            !need_u16(row, "buy_sell", buy_sell, err)) {
            err = where + ": " + err;
            return false;
        }
        put_u16(body, minutes);
        if (!put_varint_field(row, "price_delta", price_delta, body, err) ||
            !put_varint_field(row, "vol", vol, body, err) ||
            !put_varint_field(row, "num", num, body, err)) {
            err = where + ": " + err;
            return false;
        }
        put_u16(body, buy_sell);
    }
    return true;
}

// --------------------------------------------------------------------- 0x056a
// Request : <H6sIIIII> (market, code, 0, 3, 0, start, count).
// Response: <H> count, then count x <HfIiBB> (16 bytes):
//           time_raw, price, matched, unmatched, reserved, second.
bool parse_auction(const Bytes& /*raw_request*/, const Bytes& body, Json& out,
                   std::string& err) {
    if (body.size() < 2) {
        return fail(err, "Auction body is shorter than its 2-byte count");
    }
    const std::uint16_t count = read_u16(body.data());
    const std::size_t expected = 2 + static_cast<std::size_t>(count) * 16;
    if (body.size() != expected) {
        return fail(err, "Auction body length (" + std::to_string(body.size()) +
                             ") does not match count " + std::to_string(count) +
                             " (expected " + std::to_string(expected) + " bytes)");
    }
    out = Json::object_value();
    out.set("count", Json::int_value(count));
    Json auctions = Json::array_value();
    for (std::size_t i = 0; i < count; ++i) {
        const std::uint8_t* p = body.data() + 2 + i * 16;
        const std::uint16_t time_raw = read_u16(p);
        const std::uint32_t price_bits = read_u32(p + 2);
        const std::int32_t matched = read_i32(p + 6);
        const std::uint32_t unmatched = read_u32(p + 10);
        const std::uint8_t reserved = p[14];
        const std::uint8_t second = p[15];
        Json row = Json::object_value();
        row.set("time_raw", Json::int_value(time_raw));
        row.set("time", Json::string_value(format_hms(
                            static_cast<int>(time_raw / 60),
                            static_cast<int>(time_raw % 60),
                            static_cast<int>(second))));
        add_f32(row, "price", price_bits);
        row.set("matched", Json::int_value(matched));
        row.set("unmatched", Json::int_value(unmatched));
        row.set("reserved", Json::int_value(reserved));
        row.set("second", Json::int_value(second));
        auctions.array.push_back(std::move(row));
    }
    out.set("auctions", std::move(auctions));
    return true;
}

bool build_auction(const Bytes& /*raw_request*/, const Json& doc, Bytes& body,
                   std::string& err) {
    if (doc.type != Json::Type::Object) {
        return fail(err, "Auction document must be a JSON object");
    }
    std::uint16_t count = 0;
    if (!need_u16(doc, "count", count, err)) return false;
    const Json* auctions = need_array(doc, "auctions", err);
    if (auctions == nullptr) return false;
    if (auctions->array.size() != count) {
        return fail(err, "Auction auctions length does not match 'count'");
    }
    body.clear();
    body.reserve(2 + static_cast<std::size_t>(count) * 16);
    put_u16(body, count);
    for (std::size_t i = 0; i < auctions->array.size(); ++i) {
        const Json& row = auctions->array[i];
        if (row.type != Json::Type::Object) {
            return fail(err, "Auction auction must be a JSON object");
        }
        const std::string where = "Auction auctions[" + std::to_string(i) + "]";
        std::uint16_t time_raw = 0;
        std::int32_t matched = 0;
        std::uint32_t unmatched = 0;
        std::uint8_t reserved = 0, second = 0;
        if (!need_u16(row, "time_raw", time_raw, err) ||
            !need_i32(row, "matched", matched, err) ||
            !need_u32(row, "unmatched", unmatched, err) ||
            !need_u8(row, "reserved", reserved, err) ||
            !need_u8(row, "second", second, err)) {
            err = where + ": " + err;
            return false;
        }
        put_u16(body, time_raw);
        if (!put_f32_field(row, "price", body, err)) {
            err = where + ": " + err;
            return false;
        }
        put_i32(body, matched);
        put_u32(body, unmatched);
        body.push_back(reserved);
        body.push_back(second);
    }
    return true;
}

// --------------------------------------------------------------------- 0x051a
// Request : <H6s> (market, code).
// Response: <HB6sH> count, market, code, active; then the variable-width
// quote block (9 values, f32 amount, 4 values), 3 interleaved
// (bid_delta, ask_delta, bid_vol, ask_vol) handicap levels, u16 unknown, and
// count x (price_delta, vol, buy, sell) volume-profile rows.
bool parse_volume_profile(const Bytes& /*raw_request*/, const Bytes& body,
                          Json& out, std::string& err) {
    if (body.size() < 11) {
        return fail(err, "VolumeProfile body is shorter than its 11-byte header");
    }
    const std::uint16_t count = read_u16(body.data());
    out = Json::object_value();
    out.set("count", Json::int_value(count));
    out.set("market", Json::int_value(body[2]));
    out.set("code_hex", Json::string_value(extra_hex(body.data() + 3, 6)));
    out.set("active", Json::int_value(read_u16(body.data() + 9)));
    std::size_t pos = 11;
    static const char* const quote_names[9] = {
        "base_price", "pre_close_delta", "open_delta", "high_delta",
        "low_delta", "server_time", "neg_price", "total_vol", "cur_vol"};
    std::int64_t base_price = 0;
    for (std::size_t i = 0; i < 9; ++i) {
        std::int64_t value = 0;
        std::string wire_hex;
        if (!take_varint_field(body, pos, value, wire_hex, quote_names[i], err)) {
            return fail(err, std::string("VolumeProfile header: ") + err);
        }
        add_varint(out, quote_names[i], value, wire_hex);
        if (i == 0) base_price = value;
    }
    if (body.size() - pos < 4) {
        return fail(err, "VolumeProfile body is truncated before its amount field");
    }
    add_f32(out, "amount", read_u32(body.data() + pos));
    pos += 4;
    static const char* const flow_names[4] = {
        "in_vol", "out_vol", "s_amount", "open_amount"};
    for (std::size_t i = 0; i < 4; ++i) {
        std::int64_t value = 0;
        std::string wire_hex;
        if (!take_varint_field(body, pos, value, wire_hex, flow_names[i], err)) {
            return fail(err, std::string("VolumeProfile quote block: ") + err);
        }
        add_varint(out, flow_names[i], value, wire_hex);
    }
    Json handicap = Json::object_value();
    Json bids = Json::array_value();
    Json asks = Json::array_value();
    for (std::size_t level = 0; level < 3; ++level) {
        std::int64_t bid_delta = 0, ask_delta = 0, bid_vol = 0, ask_vol = 0;
        std::string bid_delta_hex, ask_delta_hex, bid_vol_hex, ask_vol_hex;
        if (!take_varint_field(body, pos, bid_delta, bid_delta_hex,
                               "bid_price_delta", err) ||
            !take_varint_field(body, pos, ask_delta, ask_delta_hex,
                               "ask_price_delta", err) ||
            !take_varint_field(body, pos, bid_vol, bid_vol_hex,
                               "bid_vol", err) ||
            !take_varint_field(body, pos, ask_vol, ask_vol_hex,
                               "ask_vol", err)) {
            err = "VolumeProfile handicap level " + std::to_string(level) + ": " + err;
            return false;
        }
        Json bid = Json::object_value();
        add_varint(bid, "price_delta", bid_delta, bid_delta_hex);
        bid.set("price", Json::int_value(sat_add(base_price, bid_delta)));
        add_varint(bid, "vol", bid_vol, bid_vol_hex);
        bids.array.push_back(std::move(bid));
        Json ask = Json::object_value();
        add_varint(ask, "price_delta", ask_delta, ask_delta_hex);
        ask.set("price", Json::int_value(sat_add(base_price, ask_delta)));
        add_varint(ask, "vol", ask_vol, ask_vol_hex);
        asks.array.push_back(std::move(ask));
    }
    handicap.set("bid", std::move(bids));
    handicap.set("ask", std::move(asks));
    out.set("handicap", std::move(handicap));
    std::uint16_t unknown = 0;
    if (!take_u16(body, pos, unknown, "unknown", err)) {
        return fail(err, "VolumeProfile: " + err);
    }
    out.set("unknown", Json::int_value(unknown));
    Json profile = Json::array_value();
    std::int64_t start_price = 0;
    for (std::size_t i = 0; i < count; ++i) {
        const std::string where =
            "VolumeProfile vol_profile[" + std::to_string(i) + "]";
        std::int64_t price_delta = 0, vol = 0, buy = 0, sell = 0;
        std::string price_hex, vol_hex, buy_hex, sell_hex;
        if (!take_varint_field(body, pos, price_delta, price_hex,
                               "price_delta", err) ||
            !take_varint_field(body, pos, vol, vol_hex, "vol", err) ||
            !take_varint_field(body, pos, buy, buy_hex, "buy", err) ||
            !take_varint_field(body, pos, sell, sell_hex, "sell", err)) {
            err = where + ": " + err;
            return false;
        }
        // The wire encodes negative price_delta values as 32-bit two's
        // complement inside the 6+7-bit varint (e.g. FFFFFFFF -> -1).
        // Accumulate the signed int32 view; price_delta_hex remains intact so
        // build_volume_profile still reproduces the original bytes.
        std::int64_t signed_delta = price_delta;
        if (signed_delta >= 0x80000000LL && signed_delta <= 0xFFFFFFFFLL) {
            signed_delta -= 0x100000000LL;
        }
        start_price = sat_add(start_price, signed_delta);
        Json row = Json::object_value();
        add_varint(row, "price_delta", price_delta, price_hex);
        row.set("price", Json::int_value(start_price));
        add_varint(row, "vol", vol, vol_hex);
        add_varint(row, "buy", buy, buy_hex);
        add_varint(row, "sell", sell, sell_hex);
        profile.array.push_back(std::move(row));
    }
    if (pos != body.size()) {
        return fail(err, "VolumeProfile body has " +
                             std::to_string(body.size() - pos) +
                             " trailing bytes after its vol_profile rows");
    }
    out.set("vol_profile", std::move(profile));
    return true;
}

bool build_volume_profile(const Bytes& /*raw_request*/, const Json& doc,
                          Bytes& body, std::string& err) {
    if (doc.type != Json::Type::Object) {
        return fail(err, "VolumeProfile document must be a JSON object");
    }
    std::uint16_t count = 0, active = 0;
    std::uint8_t market = 0;
    Bytes code;
    if (!need_u16(doc, "count", count, err) ||
        !need_u8(doc, "market", market, err) ||
        !need_hex(doc, "code_hex", 6, code, err) ||
        !need_u16(doc, "active", active, err)) {
        return false;
    }
    body.clear();
    body.reserve(64 + static_cast<std::size_t>(count) * 8);
    put_u16(body, count);
    body.push_back(market);
    body.insert(body.end(), code.begin(), code.end());
    put_u16(body, active);
    static const char* const quote_names[9] = {
        "base_price", "pre_close_delta", "open_delta", "high_delta",
        "low_delta", "server_time", "neg_price", "total_vol", "cur_vol"};
    for (const char* name : quote_names) {
        std::int64_t value = 0;
        if (!need_i64(doc, name, value, err)) return false;
        if (!put_varint_field(doc, name, value, body, err)) return false;
    }
    if (!put_f32_field(doc, "amount", body, err)) return false;
    static const char* const flow_names[4] = {
        "in_vol", "out_vol", "s_amount", "open_amount"};
    for (const char* name : flow_names) {
        std::int64_t value = 0;
        if (!need_i64(doc, name, value, err)) return false;
        if (!put_varint_field(doc, name, value, body, err)) return false;
    }
    const Json* handicap = need_object(doc, "handicap", err);
    if (handicap == nullptr) return false;
    const Json* bids = need_array(*handicap, "bid", err);
    if (bids == nullptr) return false;
    const Json* asks = need_array(*handicap, "ask", err);
    if (asks == nullptr) return false;
    if (bids->array.size() != 3 || asks->array.size() != 3) {
        return fail(err, "VolumeProfile handicap bid/ask arrays must both have 3 levels");
    }
    for (std::size_t level = 0; level < 3; ++level) {
        const Json& bid = bids->array[level];
        const Json& ask = asks->array[level];
        if (bid.type != Json::Type::Object || ask.type != Json::Type::Object) {
            return fail(err, "VolumeProfile handicap bid/ask levels must be JSON objects");
        }
        const std::string where =
            "VolumeProfile handicap level " + std::to_string(level);
        std::int64_t bid_delta = 0, ask_delta = 0, bid_vol = 0, ask_vol = 0;
        if (!need_i64(bid, "price_delta", bid_delta, err) ||
            !need_i64(ask, "price_delta", ask_delta, err) ||
            !need_i64(bid, "vol", bid_vol, err) ||
            !need_i64(ask, "vol", ask_vol, err)) {
            err = where + ": " + err;
            return false;
        }
        if (!put_varint_field(bid, "price_delta", bid_delta, body, err) ||
            !put_varint_field(ask, "price_delta", ask_delta, body, err) ||
            !put_varint_field(bid, "vol", bid_vol, body, err) ||
            !put_varint_field(ask, "vol", ask_vol, body, err)) {
            err = where + ": " + err;
            return false;
        }
    }
    std::uint16_t unknown = 0;
    if (!need_u16(doc, "unknown", unknown, err)) return false;
    put_u16(body, unknown);
    const Json* profile = need_array(doc, "vol_profile", err);
    if (profile == nullptr) return false;
    if (profile->array.size() != count) {
        return fail(err, "VolumeProfile vol_profile length does not match 'count'");
    }
    for (std::size_t i = 0; i < profile->array.size(); ++i) {
        const Json& row = profile->array[i];
        if (row.type != Json::Type::Object) {
            return fail(err, "VolumeProfile vol_profile row must be a JSON object");
        }
        const std::string where =
            "VolumeProfile vol_profile[" + std::to_string(i) + "]";
        std::int64_t price_delta = 0, vol = 0, buy = 0, sell = 0;
        if (!need_i64(row, "price_delta", price_delta, err) ||
            !need_i64(row, "vol", vol, err) ||
            !need_i64(row, "buy", buy, err) ||
            !need_i64(row, "sell", sell, err)) {
            err = where + ": " + err;
            return false;
        }
        if (!put_varint_field(row, "price_delta", price_delta, body, err) ||
            !put_varint_field(row, "vol", vol, body, err) ||
            !put_varint_field(row, "buy", buy, body, err) ||
            !put_varint_field(row, "sell", sell, body, err)) {
            err = where + ": " + err;
            return false;
        }
    }
    return true;
}

// --------------------------------------------------------------------- 0x051c
// Request : <H6s> (market, code).
// Response: <H> count, then count signed varint momentum deltas.  The legacy
// parser returns the running cumulative values.
bool parse_index_momentum(const Bytes& /*raw_request*/, const Bytes& body,
                          Json& out, std::string& err) {
    if (body.size() < 2) {
        return fail(err, "IndexMomentum body is shorter than its 2-byte count");
    }
    const std::uint16_t count = read_u16(body.data());
    if (static_cast<std::size_t>(count) > body.size() - 2) {
        return fail(err, "IndexMomentum body is too short for its count (" +
                             std::to_string(count) + " varints)");
    }
    out = Json::object_value();
    out.set("count", Json::int_value(count));
    Json momenta = Json::array_value();
    std::size_t pos = 2;
    std::int64_t momentum = 0;
    for (std::size_t i = 0; i < count; ++i) {
        const std::string where =
            "IndexMomentum momenta[" + std::to_string(i) + "]";
        std::int64_t delta = 0;
        std::string delta_hex;
        if (!take_varint_field(body, pos, delta, delta_hex, "delta", err)) {
            err = where + ": " + err;
            return false;
        }
        momentum = sat_add(momentum, delta);
        Json row = Json::object_value();
        add_varint(row, "delta", delta, delta_hex);
        row.set("momentum", Json::int_value(momentum));
        momenta.array.push_back(std::move(row));
    }
    if (pos != body.size()) {
        return fail(err, "IndexMomentum body has " +
                             std::to_string(body.size() - pos) +
                             " trailing bytes after its count varints");
    }
    out.set("momenta", std::move(momenta));
    return true;
}

bool build_index_momentum(const Bytes& /*raw_request*/, const Json& doc,
                          Bytes& body, std::string& err) {
    if (doc.type != Json::Type::Object) {
        return fail(err, "IndexMomentum document must be a JSON object");
    }
    std::uint16_t count = 0;
    if (!need_u16(doc, "count", count, err)) return false;
    const Json* momenta = need_array(doc, "momenta", err);
    if (momenta == nullptr) return false;
    if (momenta->array.size() != count) {
        return fail(err, "IndexMomentum momenta length does not match 'count'");
    }
    body.clear();
    body.reserve(2 + static_cast<std::size_t>(count) * 5);
    put_u16(body, count);
    for (std::size_t i = 0; i < momenta->array.size(); ++i) {
        const Json& row = momenta->array[i];
        if (row.type != Json::Type::Object) {
            return fail(err, "IndexMomentum momentum row must be a JSON object");
        }
        const std::string where =
            "IndexMomentum momenta[" + std::to_string(i) + "]";
        std::int64_t delta = 0;
        if (!need_i64(row, "delta", delta, err)) {
            err = where + ": " + err;
            return false;
        }
        if (!put_varint_field(row, "delta", delta, body, err)) {
            err = where + ": " + err;
            return false;
        }
    }
    return true;
}

// --------------------------------------------------------------------- 0x0fd1
// Request : <H6s> plus 24 fixed bytes.
// Response: <H6s> market/code, 16 reserved bytes, u16 mode, u16 divisor,
//           6 padding bytes, u16 interval, f32 pre_close, u16 count, then
//           4-byte float32 samples.  The legacy parser returns the first
//           min(count, available) floats and ignores the rest of the body;
//           everything after those floats is preserved as trailing_hex.
bool parse_chart_sampling(const Bytes& /*raw_request*/, const Bytes& body,
                          Json& out, std::string& err) {
    constexpr std::size_t kHeader = 42;
    if (body.size() < kHeader) {
        return fail(err, "ChartSampling body is shorter than its 42-byte header");
    }
    const std::uint16_t count = read_u16(body.data() + 40);
    const std::size_t available = (body.size() - kHeader) / 4;
    const std::size_t visible =
        available < static_cast<std::size_t>(count) ? available
                                                    : static_cast<std::size_t>(count);
    out = Json::object_value();
    out.set("market", Json::int_value(read_u16(body.data())));
    out.set("code_hex", Json::string_value(extra_hex(body.data() + 2, 6)));
    out.set("reserved_hex", Json::string_value(extra_hex(body.data() + 8, 16)));
    out.set("mode", Json::int_value(read_u16(body.data() + 24)));
    out.set("divisor", Json::int_value(read_u16(body.data() + 26)));
    out.set("padding_hex", Json::string_value(extra_hex(body.data() + 28, 6)));
    out.set("interval", Json::int_value(read_u16(body.data() + 34)));
    add_f32(out, "pre_close", read_u32(body.data() + 36));
    out.set("count", Json::int_value(count));
    Json prices = Json::array_value();
    Json price_bits = Json::array_value();
    for (std::size_t i = 0; i < visible; ++i) {
        const std::uint32_t bits = read_u32(body.data() + kHeader + 4 * i);
        prices.array.push_back(
            Json::double_value(static_cast<double>(f32_from_bits(bits))));
        price_bits.array.push_back(Json::int_value(bits));
    }
    out.set("prices", std::move(prices));
    out.set("price_bits", std::move(price_bits));
    const std::size_t end = kHeader + visible * 4;
    if (end < body.size()) {
        out.set("trailing_hex",
                Json::string_value(extra_hex(body.data() + end, body.size() - end)));
    }
    return true;
}

bool build_chart_sampling(const Bytes& /*raw_request*/, const Json& doc,
                          Bytes& body, std::string& err) {
    if (doc.type != Json::Type::Object) {
        return fail(err, "ChartSampling document must be a JSON object");
    }
    std::uint16_t market = 0, mode = 0, divisor = 0, interval = 0, count = 0;
    Bytes code, reserved, padding;
    if (!need_u16(doc, "market", market, err) ||
        !need_hex(doc, "code_hex", 6, code, err) ||
        !need_hex(doc, "reserved_hex", 16, reserved, err) ||
        !need_u16(doc, "mode", mode, err) ||
        !need_u16(doc, "divisor", divisor, err) ||
        !need_hex(doc, "padding_hex", 6, padding, err) ||
        !need_u16(doc, "interval", interval, err) ||
        !need_u16(doc, "count", count, err)) {
        return false;
    }
    const Json* prices = need_array(doc, "prices", err);
    if (prices == nullptr) return false;
    if (prices->array.size() > count) {
        return fail(err,
                    "ChartSampling prices length exceeds the declared 'count'; "
                    "extra bytes belong in 'trailing_hex'");
    }
    const Json* price_bits = doc.get("price_bits");
    if (price_bits != nullptr && price_bits->type != Json::Type::Array) {
        return fail(err, "field 'price_bits' must be an array");
    }
    if (price_bits != nullptr &&
        price_bits->array.size() != prices->array.size()) {
        return fail(err, "ChartSampling price_bits length does not match 'prices'");
    }
    body.clear();
    body.reserve(42 + prices->array.size() * 4);
    put_u16(body, market);
    body.insert(body.end(), code.begin(), code.end());
    body.insert(body.end(), reserved.begin(), reserved.end());
    put_u16(body, mode);
    put_u16(body, divisor);
    body.insert(body.end(), padding.begin(), padding.end());
    put_u16(body, interval);
    if (!put_f32_field(doc, "pre_close", body, err)) return false;
    put_u16(body, count);
    for (std::size_t i = 0; i < prices->array.size(); ++i) {
        if (price_bits != nullptr) {
            const Json& bits = price_bits->array[i];
            std::uint64_t value = 0;
            if (!get_u64(bits, 0xFFFFFFFFULL, value)) {
                return fail(err, "ChartSampling price_bits[" + std::to_string(i) +
                                     "] must be an unsigned 32-bit integer");
            }
            put_u32(body, static_cast<std::uint32_t>(value));
        } else {
            const Json& value = prices->array[i];
            double number = 0.0;
            if (value.type == Json::Type::Int) {
                number = static_cast<double>(value.integer);
            } else if (value.type == Json::Type::Double) {
                number = value.number;
            } else {
                return fail(err, "ChartSampling prices[" + std::to_string(i) +
                                     "] must be a number when no price_bits are present");
            }
            if (!std::isfinite(number) ||
                std::fabs(number) >
                    static_cast<double>(std::numeric_limits<float>::max())) {
                return fail(err, "ChartSampling prices[" + std::to_string(i) +
                                     "] is not representable as a finite float32");
            }
            put_f32(body, static_cast<float>(number));
        }
    }
    if (!optional_hex(doc, "trailing_hex", body, err)) return false;
    return true;
}

// --------------------------------------------------------------------- 0x053f
// Request : <BB7sB> (category, 5, 7 fixed bytes, size).
// Response: <B> size, then 9 boards x size x <B6sff> (15-byte rows):
//           market, code, price, value.  Board order is fixed by the legacy
//           result dictionary insertion order.
bool parse_top_board(const Bytes& /*raw_request*/, const Bytes& body, Json& out,
                     std::string& err) {
    if (body.empty()) {
        return fail(err, "TopBoard body is shorter than its 1-byte size");
    }
    const std::uint8_t size = body[0];
    const std::size_t expected = 1 + 9 * static_cast<std::size_t>(size) * 15;
    if (body.size() != expected) {
        return fail(err, "TopBoard body length (" + std::to_string(body.size()) +
                             ") does not match size " + std::to_string(size) +
                             " (expected " + std::to_string(expected) + " bytes)");
    }
    static const char* const board_names[9] = {
        "increase", "decrease", "amplitude", "rise_speed", "fall_speed",
        "vol_ratio", "pos_commission_ratio", "neg_commission_ratio", "turnover"};
    out = Json::object_value();
    out.set("size", Json::int_value(size));
    Json boards = Json::object_value();
    std::size_t pos = 1;
    for (std::size_t b = 0; b < 9; ++b) {
        Json rows = Json::array_value();
        for (std::size_t i = 0; i < size; ++i) {
            const std::uint8_t* p = body.data() + pos;
            pos += 15;
            Json row = Json::object_value();
            row.set("market", Json::int_value(p[0]));
            row.set("code_hex", Json::string_value(extra_hex(p + 1, 6)));
            add_f32(row, "price", read_u32(p + 7));
            add_f32(row, "value", read_u32(p + 11));
            rows.array.push_back(std::move(row));
        }
        boards.set(board_names[b], std::move(rows));
    }
    out.set("boards", std::move(boards));
    return true;
}

bool build_top_board(const Bytes& /*raw_request*/, const Json& doc, Bytes& body,
                     std::string& err) {
    if (doc.type != Json::Type::Object) {
        return fail(err, "TopBoard document must be a JSON object");
    }
    std::uint8_t size = 0;
    if (!need_u8(doc, "size", size, err)) return false;
    const Json* boards = need_object(doc, "boards", err);
    if (boards == nullptr) return false;
    static const char* const board_names[9] = {
        "increase", "decrease", "amplitude", "rise_speed", "fall_speed",
        "vol_ratio", "pos_commission_ratio", "neg_commission_ratio", "turnover"};
    const Json* arrays[9] = {nullptr};
    for (std::size_t b = 0; b < 9; ++b) {
        arrays[b] = need_array(*boards, board_names[b], err);
        if (arrays[b] == nullptr) return false;
        if (arrays[b]->array.size() != size) {
            return fail(err, std::string("TopBoard board '") + board_names[b] +
                                 "' length does not match 'size'");
        }
    }
    body.clear();
    body.reserve(1 + 9 * static_cast<std::size_t>(size) * 15);
    body.push_back(size);
    for (std::size_t b = 0; b < 9; ++b) {
        for (std::size_t i = 0; i < arrays[b]->array.size(); ++i) {
            const Json& row = arrays[b]->array[i];
            if (row.type != Json::Type::Object) {
                return fail(err, std::string("TopBoard ") + board_names[b] +
                                     " row must be a JSON object");
            }
            const std::string where = std::string("TopBoard ") + board_names[b] +
                                      "[" + std::to_string(i) + "]";
            std::uint8_t market = 0;
            Bytes code;
            if (!need_u8(row, "market", market, err) ||
                !need_hex(row, "code_hex", 6, code, err)) {
                err = where + ": " + err;
                return false;
            }
            body.push_back(market);
            body.insert(body.end(), code.begin(), code.end());
            if (!put_f32_field(row, "price", body, err) ||
                !put_f32_field(row, "value", body, err)) {
                err = where + ": " + err;
                return false;
            }
        }
    }
    return true;
}

// --------------------------------------------------------------------- 0x0563
// Request : <HII> (market, start, count).
// Response: <H> count, then count x 32-byte records:
//   <H6sBBBHH> market, code, reserved1, unusual_type, reserved2, index, z;
//   <B2fI> v1, v2, v3, v4; <B> flag; <BH> hour, minute_sec.
bool parse_unusual(const Bytes& /*raw_request*/, const Bytes& body, Json& out,
                   std::string& err) {
    if (body.size() < 2) {
        return fail(err, "Unusual body is shorter than its 2-byte count");
    }
    const std::uint16_t count = read_u16(body.data());
    const std::size_t expected = 2 + static_cast<std::size_t>(count) * 32;
    if (body.size() != expected) {
        return fail(err, "Unusual body length (" + std::to_string(body.size()) +
                             ") does not match count " + std::to_string(count) +
                             " (expected " + std::to_string(expected) + " bytes)");
    }
    out = Json::object_value();
    out.set("count", Json::int_value(count));
    Json rows = Json::array_value();
    for (std::size_t i = 0; i < count; ++i) {
        const std::uint8_t* p = body.data() + 2 + i * 32;
        const std::uint16_t market = read_u16(p);
        const std::uint8_t reserved1 = p[8];
        const std::uint8_t unusual_type = p[9];
        const std::uint8_t reserved2 = p[10];
        const std::uint16_t index = read_u16(p + 11);
        const std::uint16_t z = read_u16(p + 13);
        const std::uint8_t v1 = p[15];
        const std::uint32_t v2_bits = read_u32(p + 16);
        const std::uint32_t v3_bits = read_u32(p + 20);
        const std::uint32_t v4 = read_u32(p + 24);
        const std::uint8_t flag = p[28];
        const std::uint8_t hour = p[29];
        const std::uint16_t minute_sec = read_u16(p + 30);
        Json row = Json::object_value();
        row.set("index", Json::int_value(index));
        row.set("market", Json::int_value(market));
        row.set("code_hex", Json::string_value(extra_hex(p + 2, 6)));
        row.set("time", Json::string_value(
                            format_hms(static_cast<int>(hour),
                                       static_cast<int>(minute_sec / 100),
                                       static_cast<int>(minute_sec % 100))));
        row.set("unusual_type", Json::int_value(unusual_type));
        row.set("v1", Json::int_value(v1));
        add_f32(row, "v2", v2_bits);
        add_f32(row, "v3", v3_bits);
        row.set("v4", Json::int_value(v4));
        row.set("flag", Json::int_value(flag));
        row.set("hour", Json::int_value(hour));
        row.set("minute_sec", Json::int_value(minute_sec));
        row.set("reserved1", Json::int_value(reserved1));
        row.set("reserved2", Json::int_value(reserved2));
        row.set("reserved3", Json::int_value(z));
        rows.array.push_back(std::move(row));
    }
    out.set("unusuals", std::move(rows));
    return true;
}

bool build_unusual(const Bytes& /*raw_request*/, const Json& doc, Bytes& body,
                   std::string& err) {
    if (doc.type != Json::Type::Object) {
        return fail(err, "Unusual document must be a JSON object");
    }
    std::uint16_t count = 0;
    if (!need_u16(doc, "count", count, err)) return false;
    const Json* rows = need_array(doc, "unusuals", err);
    if (rows == nullptr) return false;
    if (rows->array.size() != count) {
        return fail(err, "Unusual unusuals length does not match 'count'");
    }
    body.clear();
    body.reserve(2 + static_cast<std::size_t>(count) * 32);
    put_u16(body, count);
    for (std::size_t i = 0; i < rows->array.size(); ++i) {
        const Json& row = rows->array[i];
        if (row.type != Json::Type::Object) {
            return fail(err, "Unusual row must be a JSON object");
        }
        const std::string where = "Unusual unusuals[" + std::to_string(i) + "]";
        std::uint16_t market = 0, index = 0, z = 0, minute_sec = 0;
        std::uint8_t reserved1 = 0, unusual_type = 0, reserved2 = 0;
        std::uint8_t v1 = 0, flag = 0, hour = 0;
        std::uint32_t v4 = 0;
        Bytes code;
        if (!need_u16(row, "market", market, err) ||
            !need_hex(row, "code_hex", 6, code, err) ||
            !need_u8(row, "reserved1", reserved1, err) ||
            !need_u8(row, "unusual_type", unusual_type, err) ||
            !need_u8(row, "reserved2", reserved2, err) ||
            !need_u16(row, "index", index, err) ||
            !need_u16(row, "reserved3", z, err) ||
            !need_u8(row, "v1", v1, err) ||
            !need_u32(row, "v4", v4, err) ||
            !need_u8(row, "flag", flag, err) ||
            !need_u8(row, "hour", hour, err) ||
            !need_u16(row, "minute_sec", minute_sec, err)) {
            err = where + ": " + err;
            return false;
        }
        put_u16(body, market);
        body.insert(body.end(), code.begin(), code.end());
        body.push_back(reserved1);
        body.push_back(unusual_type);
        body.push_back(reserved2);
        put_u16(body, index);
        put_u16(body, z);
        body.push_back(v1);
        if (!put_f32_field(row, "v2", body, err) ||
            !put_f32_field(row, "v3", body, err)) {
            err = where + ": " + err;
            return false;
        }
        put_u32(body, v4);
        body.push_back(flag);
        body.push_back(hour);
        put_u16(body, minute_sec);
    }
    return true;
}

// ---------------------------------------------------------------- date policy
// 0x0fb5 and 0x0fc6 requests start with the YYYYMMDD trade date as u32
// (the remaining request fields are not needed for the date policy).
bool date_policy_from_request(const Bytes& raw_request, std::string& trade_date) {
    const std::string request_body = extra_body_after_msg(raw_request);
    if (request_body.size() < 4) return false;
    const std::uint32_t packed = read_u32(
        reinterpret_cast<const std::uint8_t*>(request_body.data()));
    const std::string iso = extra_date_from_yyyymmdd(packed);
    if (iso.empty()) return false;
    // extra_date_from_yyyymmdd only checks day 1..31; reject dates which do
    // not exist in the requested month so an invalid request is not keyed as
    // a historical snapshot.
    const int year = static_cast<int>(packed / 10000);
    const int month = static_cast<int>((packed / 100) % 100);
    const int day = static_cast<int>(packed % 100);
    static const int month_days[12] = {31, 28, 31, 30, 31, 30,
                                       31, 31, 30, 31, 30, 31};
    int limit = (month >= 1 && month <= 12) ? month_days[month - 1] : 0;
    if (month == 2 &&
        ((year % 4 == 0 && year % 100 != 0) || year % 400 == 0)) {
        limit = 29;
    }
    if (limit == 0 || day < 1 || day > limit) return false;
    trade_date = iso;
    return true;
}

struct StandardSeriesRegistrar {
    StandardSeriesRegistrar() {
        register_extra_codec(ExtraCodec{0x0fc5, "quotation.transaction",
                                        &parse_transaction, &build_transaction,
                                        nullptr});
        register_extra_codec(ExtraCodec{0x0fb5, "quotation.history_transaction",
                                        &parse_history_transaction,
                                        &build_history_transaction,
                                        &date_policy_from_request});
        register_extra_codec(ExtraCodec{0x0fc6,
                                        "quotation.history_transaction_with_trans",
                                        &parse_history_transaction_with_trans,
                                        &build_history_transaction_with_trans,
                                        &date_policy_from_request});
        register_extra_codec(ExtraCodec{0x056a, "quotation.auction",
                                        &parse_auction, &build_auction,
                                        nullptr});
        register_extra_codec(ExtraCodec{0x051a, "quotation.volume_profile",
                                        &parse_volume_profile,
                                        &build_volume_profile, nullptr});
        register_extra_codec(ExtraCodec{0x051c, "quotation.index_momentum",
                                        &parse_index_momentum,
                                        &build_index_momentum, nullptr});
        register_extra_codec(ExtraCodec{0x0fd1, "quotation.chart_sampling",
                                        &parse_chart_sampling,
                                        &build_chart_sampling, nullptr});
        register_extra_codec(ExtraCodec{0x053f, "quotation.top_board",
                                        &parse_top_board, &build_top_board,
                                        nullptr});
        register_extra_codec(ExtraCodec{0x0563, "quotation.unusual",
                                        &parse_unusual, &build_unusual, nullptr});
    }
};

const StandardSeriesRegistrar standard_series_registrar;

}  // namespace
}  // namespace tdx
