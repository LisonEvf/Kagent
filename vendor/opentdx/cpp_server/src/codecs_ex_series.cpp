#include "extra_codecs.hpp"

#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <limits>
#include <string>
#include <utility>

// Structured protocol documents for the extended-quotation series messages.
//
// The JSON documents keep both the displayed float values and their exact
// 32-bit wire patterns.  build() uses the *_bits fields when present, so NaN,
// -0.0 and other values which JSON cannot represent still round-trip exactly.
// String fields such as code_hex are raw GBK/market-code bytes in hex.
//
// The legacy parsers did not validate slice bounds or trailing data.  Except
// for 0x254d (whose legacy source explicitly observes trailing "mystery hex"),
// this implementation requires the body length to match the header count
// exactly.  For 0x254d the uninterpreted suffix is preserved verbatim as
// trailing_hex so that it can be reconstructed without interpreting it.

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

bool optional_trailing_hex(const Json& object, Bytes& out, std::string& err) {
    const Json* value = object.get("trailing_hex");
    if (value == nullptr || value->is_null()) return true;
    if (value->type != Json::Type::String) {
        return fail(err, "field 'trailing_hex' must be a hex string");
    }
    Bytes decoded;
    if (!decode_hex(value->string, decoded)) {
        return fail(err, "field 'trailing_hex' contains invalid hex");
    }
    out.insert(out.end(), decoded.begin(), decoded.end());
    return true;
}

float f32_from_bits(std::uint32_t bits) {
    float value = 0.0f;
    std::memcpy(&value, &bits, sizeof(value));
    return value;
}

void add_f32(Json& object, const char* key, std::uint32_t bits) {
    object.set(std::string(key) + "_bits", Json::int_value(bits));
    object.set(key, Json::double_value(static_cast<double>(f32_from_bits(bits))));
}

bool put_f32_field(const Json& object, const char* key, Bytes& out,
                   std::string& err) {
    const std::string bits_key = std::string(key) + "_bits";
    const Json* bits = object.get(bits_key);
    if (bits != nullptr) {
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

std::string format_minutes(std::uint16_t minutes) {
    const int hour = static_cast<int>((minutes / 60) % 24);
    const int minute = static_cast<int>(minutes % 60);
    char buffer[16];
    std::snprintf(buffer, sizeof(buffer), "%02d:%02d:00", hour, minute);
    return std::string(buffer);
}

const Json* need_array(const Json& object, const char* key, std::string& err) {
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

std::string transaction_action(std::uint16_t buy_sell) {
    switch (buy_sell) {
        case 0: return "BUY";
        case 1: return "SELL";
        case 2: return "NEUTRAL";
        case 5: return "AFTER_HOURS";
        default: return "UNKNOWN";
    }
}

// --------------------------------------------------------------------- 0x23ff
// Header: <B9sHHIH> (20 bytes), records: <IfffffIf> (32 bytes).
bool parse_ex_kline(const Bytes& /*raw_request*/, const Bytes& body, Json& out,
                    std::string& err) {
    constexpr std::size_t kHeader = 20;
    constexpr std::size_t kRecord = 32;
    if (body.size() < kHeader) {
        return fail(err, "K_Line body is shorter than its 20-byte header");
    }
    const std::uint16_t count = read_u16(body.data() + 18);
    if (body.size() != kHeader + static_cast<std::size_t>(count) * kRecord) {
        return fail(err, "K_Line body length does not match header count");
    }
    out = Json::object_value();
    out.set("market", Json::int_value(body[0]));
    out.set("code_hex", Json::string_value(extra_hex(body.data() + 1, 9)));
    out.set("period", Json::int_value(read_u16(body.data() + 10)));
    out.set("times", Json::int_value(read_u16(body.data() + 12)));
    out.set("start", Json::int_value(read_u32(body.data() + 14)));
    out.set("count", Json::int_value(count));
    Json bars = Json::array_value();
    for (std::size_t i = 0; i < count; ++i) {
        const std::uint8_t* p = body.data() + kHeader + i * kRecord;
        Json bar = Json::object_value();
        bar.set("date_num", Json::int_value(read_u32(p)));
        add_f32(bar, "open", read_u32(p + 4));
        add_f32(bar, "high", read_u32(p + 8));
        add_f32(bar, "low", read_u32(p + 12));
        add_f32(bar, "close", read_u32(p + 16));
        add_f32(bar, "amount", read_u32(p + 20));
        bar.set("vol", Json::int_value(read_u32(p + 24)));
        add_f32(bar, "pad", read_u32(p + 28));
        bars.array.push_back(std::move(bar));
    }
    out.set("bars", std::move(bars));
    return true;
}

bool build_ex_kline(const Bytes& /*raw_request*/, const Json& doc, Bytes& body,
                    std::string& err) {
    if (doc.type != Json::Type::Object) {
        return fail(err, "K_Line document must be a JSON object");
    }
    std::uint16_t market = 0, period = 0, times = 0, count = 0;
    std::uint32_t start = 0;
    Bytes code;
    if (!need_u16(doc, "market", market, err) ||
        !need_hex(doc, "code_hex", 9, code, err) ||
        !need_u16(doc, "period", period, err) ||
        !need_u16(doc, "times", times, err) ||
        !need_u32(doc, "start", start, err) ||
        !need_u16(doc, "count", count, err)) {
        return false;
    }
    const Json* bars = need_array(doc, "bars", err);
    if (bars == nullptr) return false;
    if (bars->array.size() != count) {
        return fail(err, "K_Line bars length does not match 'count'");
    }
    body.clear();
    body.reserve(20 + static_cast<std::size_t>(count) * 32);
    body.push_back(static_cast<std::uint8_t>(market));
    body.insert(body.end(), code.begin(), code.end());
    put_u16(body, period);
    put_u16(body, times);
    put_u32(body, start);
    put_u16(body, count);
    for (std::size_t i = 0; i < bars->array.size(); ++i) {
        const Json& bar = bars->array[i];
        if (bar.type != Json::Type::Object) {
            return fail(err, "K_Line bar must be a JSON object");
        }
        const std::string where = "K_Line bars[" + std::to_string(i) + "]";
        std::uint32_t date_num = 0, vol = 0;
        if (!need_u32(bar, "date_num", date_num, err) ||
            !need_u32(bar, "vol", vol, err)) {
            err = where + ": " + err;
            return false;
        }
        put_u32(body, date_num);
        if (!put_f32_field(bar, "open", body, err) ||
            !put_f32_field(bar, "high", body, err) ||
            !put_f32_field(bar, "low", body, err) ||
            !put_f32_field(bar, "close", body, err) ||
            !put_f32_field(bar, "amount", body, err)) {
            err = where + ": " + err;
            return false;
        }
        put_u32(body, vol);
        if (!put_f32_field(bar, "pad", body, err)) {
            err = where + ": " + err;
            return false;
        }
    }
    return true;
}

// --------------------------------------------------------------------- 0x2489
// Header: <B23sHHIIIH> (42 bytes), records: <IfffffII> (32 bytes).
bool parse_ex_kline2(const Bytes& /*raw_request*/, const Bytes& body, Json& out,
                     std::string& err) {
    constexpr std::size_t kHeader = 42;
    constexpr std::size_t kRecord = 32;
    if (body.size() < kHeader) {
        return fail(err, "K_Line2 body is shorter than its 42-byte header");
    }
    const std::uint16_t count = read_u16(body.data() + 40);
    if (body.size() != kHeader + static_cast<std::size_t>(count) * kRecord) {
        return fail(err, "K_Line2 body length does not match header count");
    }
    out = Json::object_value();
    out.set("market", Json::int_value(body[0]));
    out.set("code_hex", Json::string_value(extra_hex(body.data() + 1, 23)));
    out.set("period", Json::int_value(read_u16(body.data() + 24)));
    out.set("times", Json::int_value(read_u16(body.data() + 26)));
    out.set("start", Json::int_value(read_u32(body.data() + 28)));
    out.set("reserved1", Json::int_value(read_u32(body.data() + 32)));
    out.set("reserved2", Json::int_value(read_u32(body.data() + 36)));
    out.set("count", Json::int_value(count));
    Json bars = Json::array_value();
    for (std::size_t i = 0; i < count; ++i) {
        const std::uint8_t* p = body.data() + kHeader + i * kRecord;
        Json bar = Json::object_value();
        bar.set("date_num", Json::int_value(read_u32(p)));
        add_f32(bar, "open", read_u32(p + 4));
        add_f32(bar, "high", read_u32(p + 8));
        add_f32(bar, "low", read_u32(p + 12));
        add_f32(bar, "close", read_u32(p + 16));
        add_f32(bar, "amount", read_u32(p + 20));
        bar.set("vol", Json::int_value(read_u32(p + 24)));
        bar.set("reserved", Json::int_value(read_u32(p + 28)));
        bars.array.push_back(std::move(bar));
    }
    out.set("bars", std::move(bars));
    return true;
}

bool build_ex_kline2(const Bytes& /*raw_request*/, const Json& doc, Bytes& body,
                     std::string& err) {
    if (doc.type != Json::Type::Object) {
        return fail(err, "K_Line2 document must be a JSON object");
    }
    std::uint16_t market = 0, period = 0, times = 0, count = 0;
    std::uint32_t start = 0, reserved1 = 0, reserved2 = 0;
    Bytes code;
    if (!need_u16(doc, "market", market, err) ||
        !need_hex(doc, "code_hex", 23, code, err) ||
        !need_u16(doc, "period", period, err) ||
        !need_u16(doc, "times", times, err) ||
        !need_u32(doc, "start", start, err) ||
        !need_u32(doc, "reserved1", reserved1, err) ||
        !need_u32(doc, "reserved2", reserved2, err) ||
        !need_u16(doc, "count", count, err)) {
        return false;
    }
    const Json* bars = need_array(doc, "bars", err);
    if (bars == nullptr) return false;
    if (bars->array.size() != count) {
        return fail(err, "K_Line2 bars length does not match 'count'");
    }
    body.clear();
    body.reserve(42 + static_cast<std::size_t>(count) * 32);
    body.push_back(static_cast<std::uint8_t>(market));
    body.insert(body.end(), code.begin(), code.end());
    put_u16(body, period);
    put_u16(body, times);
    put_u32(body, start);
    put_u32(body, reserved1);
    put_u32(body, reserved2);
    put_u16(body, count);
    for (std::size_t i = 0; i < bars->array.size(); ++i) {
        const Json& bar = bars->array[i];
        if (bar.type != Json::Type::Object) {
            return fail(err, "K_Line2 bar must be a JSON object");
        }
        std::uint32_t date_num = 0, vol = 0, reserved = 0;
        if (!need_u32(bar, "date_num", date_num, err)) {
            err = "K_Line2 bars[" + std::to_string(i) + "]: " + err;
            return false;
        }
        put_u32(body, date_num);
        if (!put_f32_field(bar, "open", body, err) ||
            !put_f32_field(bar, "high", body, err) ||
            !put_f32_field(bar, "low", body, err) ||
            !put_f32_field(bar, "close", body, err) ||
            !put_f32_field(bar, "amount", body, err) ||
            !need_u32(bar, "vol", vol, err) ||
            !need_u32(bar, "reserved", reserved, err)) {
            err = "K_Line2 bars[" + std::to_string(i) + "]: " + err;
            return false;
        }
        put_u32(body, vol);
        put_u32(body, reserved);
    }
    return true;
}

// --------------------------------------------------------------------- 0x248b
// Header: <B31sH> (34 bytes), records: <HffII> (18 bytes).
bool parse_ex_tick_chart(const Bytes& /*raw_request*/, const Bytes& body,
                         Json& out, std::string& err) {
    constexpr std::size_t kHeader = 34;
    constexpr std::size_t kRecord = 18;
    if (body.size() < kHeader) {
        return fail(err, "TickChart body is shorter than its 34-byte header");
    }
    const std::uint16_t count = read_u16(body.data() + 32);
    if (body.size() != kHeader + static_cast<std::size_t>(count) * kRecord) {
        return fail(err, "TickChart body length does not match header count");
    }
    out = Json::object_value();
    out.set("market", Json::int_value(body[0]));
    out.set("code_hex", Json::string_value(extra_hex(body.data() + 1, 31)));
    out.set("count", Json::int_value(count));
    Json points = Json::array_value();
    for (std::size_t i = 0; i < count; ++i) {
        const std::uint8_t* p = body.data() + kHeader + i * kRecord;
        const std::uint16_t minutes = read_u16(p);
        Json point = Json::object_value();
        point.set("minutes", Json::int_value(minutes));
        point.set("time", Json::string_value(format_minutes(minutes)));
        add_f32(point, "price", read_u32(p + 2));
        add_f32(point, "avg", read_u32(p + 6));
        point.set("vol", Json::int_value(read_u32(p + 10)));
        point.set("reserved", Json::int_value(read_u32(p + 14)));
        points.array.push_back(std::move(point));
    }
    out.set("points", std::move(points));
    return true;
}

bool build_ex_tick_chart(const Bytes& /*raw_request*/, const Json& doc,
                         Bytes& body, std::string& err) {
    if (doc.type != Json::Type::Object) {
        return fail(err, "TickChart document must be a JSON object");
    }
    std::uint16_t market = 0, count = 0;
    Bytes code;
    if (!need_u16(doc, "market", market, err) ||
        !need_hex(doc, "code_hex", 31, code, err) ||
        !need_u16(doc, "count", count, err)) {
        return false;
    }
    const Json* points = need_array(doc, "points", err);
    if (points == nullptr) return false;
    if (points->array.size() != count) {
        return fail(err, "TickChart points length does not match 'count'");
    }
    body.clear();
    body.reserve(34 + static_cast<std::size_t>(count) * 18);
    body.push_back(static_cast<std::uint8_t>(market));
    body.insert(body.end(), code.begin(), code.end());
    put_u16(body, count);
    for (std::size_t i = 0; i < points->array.size(); ++i) {
        const Json& point = points->array[i];
        if (point.type != Json::Type::Object) {
            return fail(err, "TickChart point must be a JSON object");
        }
        std::uint16_t minutes = 0;
        std::uint32_t vol = 0, reserved = 0;
        if (!need_u16(point, "minutes", minutes, err)) {
            err = "TickChart points[" + std::to_string(i) + "]: " + err;
            return false;
        }
        put_u16(body, minutes);
        if (!put_f32_field(point, "price", body, err) ||
            !put_f32_field(point, "avg", body, err) ||
            !need_u32(point, "vol", vol, err) ||
            !need_u32(point, "reserved", reserved, err)) {
            err = "TickChart points[" + std::to_string(i) + "]: " + err;
            return false;
        }
        put_u32(body, vol);
        put_u32(body, reserved);
    }
    return true;
}

// --------------------------------------------------------------------- 0x248c
// Header: <B23sIfIIH> (42 bytes), records: <HffII> (18 bytes).
bool parse_ex_history_tick_chart(const Bytes& /*raw_request*/, const Bytes& body,
                                 Json& out, std::string& err) {
    constexpr std::size_t kHeader = 42;
    constexpr std::size_t kRecord = 18;
    if (body.size() < kHeader) {
        return fail(err, "HistoryTickChart body is shorter than its 42-byte header");
    }
    const std::uint16_t count = read_u16(body.data() + 40);
    if (body.size() != kHeader + static_cast<std::size_t>(count) * kRecord) {
        return fail(err, "HistoryTickChart body length does not match header count");
    }
    out = Json::object_value();
    out.set("market", Json::int_value(body[0]));
    out.set("code_hex", Json::string_value(extra_hex(body.data() + 1, 23)));
    out.set("date", Json::int_value(read_u32(body.data() + 24)));
    add_f32(out, "avg_price", read_u32(body.data() + 28));
    out.set("reserved1", Json::int_value(read_u32(body.data() + 32)));
    out.set("reserved2", Json::int_value(read_u32(body.data() + 36)));
    out.set("count", Json::int_value(count));
    Json points = Json::array_value();
    for (std::size_t i = 0; i < count; ++i) {
        const std::uint8_t* p = body.data() + kHeader + i * kRecord;
        const std::uint16_t minutes = read_u16(p);
        Json point = Json::object_value();
        point.set("minutes", Json::int_value(minutes));
        point.set("time", Json::string_value(format_minutes(minutes)));
        add_f32(point, "price", read_u32(p + 2));
        add_f32(point, "avg", read_u32(p + 6));
        point.set("vol", Json::int_value(read_u32(p + 10)));
        point.set("reserved", Json::int_value(read_u32(p + 14)));
        points.array.push_back(std::move(point));
    }
    out.set("points", std::move(points));
    return true;
}

bool build_ex_history_tick_chart(const Bytes& /*raw_request*/, const Json& doc,
                                 Bytes& body, std::string& err) {
    if (doc.type != Json::Type::Object) {
        return fail(err, "HistoryTickChart document must be a JSON object");
    }
    std::uint16_t market = 0, count = 0;
    std::uint32_t date = 0, reserved1 = 0, reserved2 = 0;
    Bytes code;
    if (!need_u16(doc, "market", market, err) ||
        !need_hex(doc, "code_hex", 23, code, err) ||
        !need_u32(doc, "date", date, err) ||
        !need_u32(doc, "reserved1", reserved1, err) ||
        !need_u32(doc, "reserved2", reserved2, err) ||
        !need_u16(doc, "count", count, err)) {
        return false;
    }
    const Json* points = need_array(doc, "points", err);
    if (points == nullptr) return false;
    if (points->array.size() != count) {
        return fail(err, "HistoryTickChart points length does not match 'count'");
    }
    body.clear();
    body.reserve(42 + static_cast<std::size_t>(count) * 18);
    body.push_back(static_cast<std::uint8_t>(market));
    body.insert(body.end(), code.begin(), code.end());
    put_u32(body, date);
    if (!put_f32_field(doc, "avg_price", body, err)) return false;
    put_u32(body, reserved1);
    put_u32(body, reserved2);
    put_u16(body, count);
    for (std::size_t i = 0; i < points->array.size(); ++i) {
        const Json& point = points->array[i];
        if (point.type != Json::Type::Object) {
            return fail(err, "HistoryTickChart point must be a JSON object");
        }
        std::uint16_t minutes = 0;
        std::uint32_t vol = 0, reserved = 0;
        if (!need_u16(point, "minutes", minutes, err)) {
            err = "HistoryTickChart points[" + std::to_string(i) + "]: " + err;
            return false;
        }
        put_u16(body, minutes);
        if (!put_f32_field(point, "price", body, err) ||
            !put_f32_field(point, "avg", body, err) ||
            !need_u32(point, "vol", vol, err) ||
            !need_u32(point, "reserved", reserved, err)) {
            err = "HistoryTickChart points[" + std::to_string(i) + "]: " + err;
            return false;
        }
        put_u32(body, vol);
        put_u32(body, reserved);
    }
    return true;
}

// --------------------------------------------------------------------- 0x2412
// Header: <B39sIfIIH> (58 bytes), records: <HIIIH> (16 bytes).
bool parse_ex_history_transaction(const Bytes& /*raw_request*/, const Bytes& body,
                                  Json& out, std::string& err) {
    constexpr std::size_t kHeader = 58;
    constexpr std::size_t kRecord = 16;
    if (body.size() < kHeader) {
        return fail(err, "HistoryTransaction body is shorter than its 58-byte header");
    }
    const std::uint16_t count = read_u16(body.data() + 56);
    if (body.size() != kHeader + static_cast<std::size_t>(count) * kRecord) {
        return fail(err, "HistoryTransaction body length does not match header count");
    }
    out = Json::object_value();
    out.set("market", Json::int_value(body[0]));
    out.set("code_hex", Json::string_value(extra_hex(body.data() + 1, 39)));
    out.set("date", Json::int_value(read_u32(body.data() + 40)));
    add_f32(out, "start_price", read_u32(body.data() + 44));
    out.set("reserved1", Json::int_value(read_u32(body.data() + 48)));
    out.set("reserved2", Json::int_value(read_u32(body.data() + 52)));
    out.set("count", Json::int_value(count));
    Json transactions = Json::array_value();
    for (std::size_t i = 0; i < count; ++i) {
        const std::uint8_t* p = body.data() + kHeader + i * kRecord;
        const std::uint16_t minutes = read_u16(p);
        const std::uint16_t buy_sell = read_u16(p + 14);
        Json transaction = Json::object_value();
        transaction.set("minutes", Json::int_value(minutes));
        transaction.set("time", Json::string_value(format_minutes(minutes)));
        transaction.set("price", Json::int_value(read_u32(p + 2)));
        transaction.set("vol", Json::int_value(read_u32(p + 6)));
        transaction.set("reserved", Json::int_value(read_u32(p + 10)));
        transaction.set("buy_sell", Json::int_value(buy_sell));
        transaction.set("action", Json::string_value(transaction_action(buy_sell)));
        transactions.array.push_back(std::move(transaction));
    }
    out.set("transactions", std::move(transactions));
    return true;
}

bool build_ex_history_transaction(const Bytes& /*raw_request*/, const Json& doc,
                                  Bytes& body, std::string& err) {
    if (doc.type != Json::Type::Object) {
        return fail(err, "HistoryTransaction document must be a JSON object");
    }
    std::uint16_t market = 0, count = 0;
    std::uint32_t date = 0, reserved1 = 0, reserved2 = 0;
    Bytes code;
    if (!need_u16(doc, "market", market, err) ||
        !need_hex(doc, "code_hex", 39, code, err) ||
        !need_u32(doc, "date", date, err) ||
        !need_u32(doc, "reserved1", reserved1, err) ||
        !need_u32(doc, "reserved2", reserved2, err) ||
        !need_u16(doc, "count", count, err)) {
        return false;
    }
    const Json* transactions = need_array(doc, "transactions", err);
    if (transactions == nullptr) return false;
    if (transactions->array.size() != count) {
        return fail(err, "HistoryTransaction rows length does not match 'count'");
    }
    body.clear();
    body.reserve(58 + static_cast<std::size_t>(count) * 16);
    body.push_back(static_cast<std::uint8_t>(market));
    body.insert(body.end(), code.begin(), code.end());
    put_u32(body, date);
    if (!put_f32_field(doc, "start_price", body, err)) return false;
    put_u32(body, reserved1);
    put_u32(body, reserved2);
    put_u16(body, count);
    for (std::size_t i = 0; i < transactions->array.size(); ++i) {
        const Json& row = transactions->array[i];
        if (row.type != Json::Type::Object) {
            return fail(err, "HistoryTransaction row must be a JSON object");
        }
        std::uint16_t minutes = 0, buy_sell = 0;
        std::uint32_t price = 0, vol = 0, reserved = 0;
        std::string where = "HistoryTransaction transactions[" + std::to_string(i) + "]";
        if (!need_u16(row, "minutes", minutes, err)) {
            err = where + ": " + err;
            return false;
        }
        if (!need_u32(row, "price", price, err) ||
            !need_u32(row, "vol", vol, err) ||
            !need_u32(row, "reserved", reserved, err)) {
            err = where + ": " + err;
            return false;
        }
        if (const Json* bs = row.get("buy_sell")) {
            std::uint64_t value = 0;
            if (!get_u64(*bs, 0xFFFFULL, value)) {
                return fail(err, where + ": 'buy_sell' must be an unsigned 16-bit integer");
            }
            buy_sell = static_cast<std::uint16_t>(value);
        } else if (const Json* action = row.get("action")) {
            if (action->type != Json::Type::String) {
                return fail(err, where + ": 'action' must be a string");
            }
            if (action->string == "BUY") buy_sell = 0;
            else if (action->string == "SELL") buy_sell = 1;
            else if (action->string == "NEUTRAL") buy_sell = 2;
            else if (action->string == "AFTER_HOURS") buy_sell = 5;
            else {
                return fail(err, where + ": cannot rebuild unknown action without 'buy_sell'");
            }
        } else {
            return fail(err, where + ": missing field 'buy_sell' or 'action'");
        }
        put_u16(body, minutes);
        put_u32(body, price);
        put_u32(body, vol);
        put_u32(body, reserved);
        put_u16(body, buy_sell);
    }
    return true;
}

// --------------------------------------------------------------------- 0x254d
// Header: <H22s9H> (42 bytes), then count little-endian float32 prices.
// The legacy parser deliberately reads only count floats and ignores any
// following bytes (the source comment notes an observed unexplained suffix).
bool parse_ex_chart_sampling(const Bytes& /*raw_request*/, const Bytes& body,
                             Json& out, std::string& err) {
    constexpr std::size_t kHeader = 42;
    if (body.size() < kHeader) {
        return fail(err, "ChartSampling body is shorter than its 42-byte header");
    }
    const std::uint16_t count = read_u16(body.data() + 40);
    const std::size_t expected = kHeader + static_cast<std::size_t>(count) * 4;
    if (body.size() < expected) {
        return fail(err, "ChartSampling body is shorter than its header count requires");
    }
    out = Json::object_value();
    out.set("market", Json::int_value(read_u16(body.data())));
    out.set("code_hex", Json::string_value(extra_hex(body.data() + 2, 22)));
    static const char* const names[8] = {"a", "b", "c", "d", "e", "f", "g", "h"};
    for (std::size_t i = 0; i < 8; ++i) {
        out.set(names[i], Json::int_value(read_u16(body.data() + 24 + 2 * i)));
    }
    out.set("count", Json::int_value(count));
    Json prices = Json::array_value();
    Json price_bits = Json::array_value();
    for (std::size_t i = 0; i < count; ++i) {
        const std::uint32_t bits = read_u32(body.data() + kHeader + 4 * i);
        prices.array.push_back(
            Json::double_value(static_cast<double>(f32_from_bits(bits))));
        price_bits.array.push_back(Json::int_value(bits));
    }
    out.set("prices", std::move(prices));
    out.set("price_bits", std::move(price_bits));
    if (body.size() > expected) {
        out.set("trailing_hex",
                Json::string_value(extra_hex(body.data() + expected,
                                              body.size() - expected)));
    }
    return true;
}

bool build_ex_chart_sampling(const Bytes& /*raw_request*/, const Json& doc,
                             Bytes& body, std::string& err) {
    if (doc.type != Json::Type::Object) {
        return fail(err, "ChartSampling document must be a JSON object");
    }
    std::uint16_t market = 0, count = 0;
    std::uint16_t header_fields[8] = {0, 0, 0, 0, 0, 0, 0, 0};
    Bytes code;
    if (!need_u16(doc, "market", market, err) ||
        !need_hex(doc, "code_hex", 22, code, err) ||
        !need_u16(doc, "count", count, err)) {
        return false;
    }
    static const char* const names[8] = {"a", "b", "c", "d", "e", "f", "g", "h"};
    for (std::size_t i = 0; i < 8; ++i) {
        if (!need_u16(doc, names[i], header_fields[i], err)) return false;
    }
    const Json* prices = need_array(doc, "prices", err);
    if (prices == nullptr) return false;
    if (prices->array.size() != count) {
        return fail(err, "ChartSampling prices length does not match 'count'");
    }
    const Json* price_bits = doc.get("price_bits");
    if (price_bits != nullptr && price_bits->type != Json::Type::Array) {
        return fail(err, "field 'price_bits' must be an array");
    }
    if (price_bits != nullptr && price_bits->array.size() != count) {
        return fail(err, "ChartSampling price_bits length does not match 'count'");
    }
    body.clear();
    body.reserve(42 + static_cast<std::size_t>(count) * 4);
    put_u16(body, market);
    body.insert(body.end(), code.begin(), code.end());
    for (std::size_t i = 0; i < 8; ++i) put_u16(body, header_fields[i]);
    put_u16(body, count);
    for (std::size_t i = 0; i < count; ++i) {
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
    if (!optional_trailing_hex(doc, body, err)) return false;
    return true;
}

// ---------------------------------------------------------------- date policy
// 0x248c and 0x2412 requests both start with the YYYYMMDD trade date as u32.
bool date_policy_from_request(const Bytes& raw_request, std::string& trade_date) {
    const std::string request_body = extra_body_after_msg(raw_request);
    if (request_body.size() < 4) return false;
    const std::uint32_t packed = read_u32(
        reinterpret_cast<const std::uint8_t*>(request_body.data()));
    const std::string iso = extra_date_from_yyyymmdd(packed);
    if (iso.empty()) return false;
    // extra_date_from_yyyymmdd only checks 1..31 day range; make sure the day
    // is valid for the month so an invalid request date is not treated as a
    // historical policy key.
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

struct ExSeriesRegistrar {
    ExSeriesRegistrar() {
        register_extra_codec(ExtraCodec{0x23ff, "ex.K_Line",
                                        &parse_ex_kline, &build_ex_kline,
                                        nullptr});
        register_extra_codec(ExtraCodec{0x2489, "ex.K_Line2",
                                        &parse_ex_kline2, &build_ex_kline2,
                                        nullptr});
        register_extra_codec(ExtraCodec{0x248b, "ex.TickChart",
                                        &parse_ex_tick_chart,
                                        &build_ex_tick_chart, nullptr});
        register_extra_codec(ExtraCodec{0x248c, "ex.HistoryTickChart",
                                        &parse_ex_history_tick_chart,
                                        &build_ex_history_tick_chart,
                                        &date_policy_from_request});
        register_extra_codec(ExtraCodec{0x2412, "ex.HistoryTransaction",
                                        &parse_ex_history_transaction,
                                        &build_ex_history_transaction,
                                        &date_policy_from_request});
        register_extra_codec(ExtraCodec{0x254d, "ex.ChartSampling",
                                        &parse_ex_chart_sampling,
                                        &build_ex_chart_sampling, nullptr});
    }
};

const ExSeriesRegistrar ex_series_registrar;

}  // namespace
}  // namespace tdx
