#include "extra_codecs.hpp"

#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <limits>
#include <string>
#include <utility>

// Structured protocol documents for the standard quotation list messages:
//   0x054b QuotesList, 0x054c Quotes, 0x053e QuotesDetail, 0x0547 QuotesEncrypt,
//   0x044d List, 0x0450 List2, 0x044e Count, 0x0452 f452, 0x051d IndexInfo.
//
// JSON conventions shared with the other codec modules:
//   * fixed-width numbers and decoded TDX variable integers are JSON integers;
//   * *_diff fields are the signed wire offsets.  The legacy client exposed the
//     absolute value (close + offset); the offset itself is what is needed to
//     re-emit the body, so both are not duplicated here;
//   * float32 fields keep a numeric value ("amount") and the exact 32-bit wire
//     pattern as an unsigned JSON integer ("amount_bits").  build() prefers the
//     *_bits field, so NaN/-0.0 round-trip even though JSON has no NaN;
//   * variable byte strings (codes, GBK names, opaque metadata) are lowercase
//     hex strings;
//   * the legacy get_price() reader accepts non-canonical varint encodings
//     (for example a negative zero or an over-long continuation).  Whenever a
//     varint on the wire is not the shortest encoding, its original bytes are
//     kept in the record's "raw_varints" object, keyed by field path.  Normal
//     canonical varints need no entry and are rebuilt with write_varint().
//
// The body length must be consumed exactly (header count plus records).  The
// old Python parsers mostly indexed by count and ignored any trailing suffix;
// like the hand-written protocol.cpp parsers, this module rejects such bodies
// instead of silently dropping bytes.
//
// Request bodies (after the 2-byte msg id) follow the legacy constructors:
//   0x054b <9H>      category, sort_type, start, count, sort_reverse, 5,
//                    filter_raw, 1, 0
//   0x054c / 0x053e  <H6sH> 5, six zero bytes, n; then n * <B6s>
//   0x0547           <H> n; then n * <B6sHH> (trailer constants 22234, 2)
//   0x044d           <H3I> market, start, count, 0
//   0x0450           <HH>  market, start
//   0x044e           <HI>  market, date as yyyymmdd
//   0x0452           <IIIH> start, count, 1, 0
//   0x051d           <H6sI> market, code, 0
// A response document already carries every field of the response body, so
// parse()/build() do not need to consult the request (raw_request is unused).

namespace tdx {
namespace {

bool fail(std::string& err, const std::string& message) {
    err = message;
    return false;
}

// -------------------------------------------------------------- JSON numbers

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

bool need_u8(const Json& object, const char* key, std::uint8_t& out,
             std::string& err) {
    std::uint64_t value = 0;
    if (!need_u64(object, key, 0xFFULL, value, err)) return false;
    out = static_cast<std::uint8_t>(value);
    return true;
}

bool need_u16(const Json& object, const char* key, std::uint16_t& out,
              std::string& err) {
    std::uint64_t value = 0;
    if (!need_u64(object, key, 0xFFFFULL, value, err)) return false;
    out = static_cast<std::uint16_t>(value);
    return true;
}

bool need_u32(const Json& object, const char* key, std::uint32_t& out,
              std::string& err) {
    std::uint64_t value = 0;
    if (!need_u64(object, key, 0xFFFFFFFFULL, value, err)) return false;
    out = static_cast<std::uint32_t>(value);
    return true;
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
        return fail(err, std::string("field '") + key + "' must be a signed 64-bit integer");
    }
    return true;
}

bool need_i16(const Json& object, const char* key, std::int16_t& out,
              std::string& err) {
    std::int64_t value = 0;
    if (!need_i64(object, key, value, err)) return false;
    if (value < -32768 || value > 32767) {
        return fail(err, std::string("field '") + key + "' must fit in a signed 16-bit integer");
    }
    out = static_cast<std::int16_t>(value);
    return true;
}

// ---------------------------------------------------------------- JSON bytes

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

// ------------------------------------------------------------------- floats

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

// ------------------------------------------------------------------ varints

// A TDX get_price() value is normally re-encoded in its canonical (shortest)
// form.  The legacy reader also accepts non-minimal encodings; those exact
// bytes are kept in "raw_varints" when present.  Every value in raw_varints
// must decode to the same number as the logical field or build() rejects it.
bool put_varint_field(const Json& owner, const std::string& path,
                      std::int64_t value, Bytes& out, std::string& err) {
    const Json* raw_map = owner.get("raw_varints");
    if (raw_map != nullptr && raw_map->type != Json::Type::Null) {
        if (raw_map->type != Json::Type::Object) {
            return fail(err, "field 'raw_varints' must be a JSON object");
        }
        const Json* raw = raw_map->get(path);
        if (raw != nullptr) {
            if (raw->type != Json::Type::String) {
                return fail(err, "raw_varints['" + path + "'] must be a hex string");
            }
            Bytes bytes;
            if (!decode_hex(raw->string, bytes)) {
                return fail(err, "raw_varints['" + path + "'] contains invalid hex");
            }
            if (bytes.empty()) {
                return fail(err, "raw_varints['" + path + "'] is empty");
            }
            std::int64_t decoded = 0;
            std::size_t pos = 0;
            if (!read_varint(bytes, pos, decoded) || pos != bytes.size()) {
                return fail(err, "raw_varints['" + path +
                                     "'] is not exactly one TDX varint");
            }
            if (decoded != value) {
                return fail(err, "raw_varints['" + path + "'] decodes to " +
                                     std::to_string(decoded) + " but the field is " +
                                     std::to_string(value));
            }
            out.insert(out.end(), bytes.begin(), bytes.end());
            return true;
        }
    }
    write_varint(out, value);
    return true;
}

bool put_varint_at(const Json& value_object, const char* key,
                   const Json& override_owner, const std::string& path,
                   Bytes& body, std::string& err) {
    std::int64_t value = 0;
    if (!need_i64(value_object, key, value, err)) return false;
    return put_varint_field(override_owner, path, value, body, err);
}

bool put_own_varint(const Json& object, const char* key, Bytes& body,
                    std::string& err) {
    return put_varint_at(object, key, object, key, body, err);
}

void attach_raw_varints(Json& object, Json& overrides) {
    if (overrides.type == Json::Type::Object && !overrides.object.empty()) {
        object.set("raw_varints", std::move(overrides));
    }
}

// -------------------------------------------------------------- body cursor

struct Cursor {
    const Bytes& body;
    std::size_t pos;
    std::string& err;

    Cursor(const Bytes& b, std::size_t start, std::string& e)
        : body(b), pos(start), err(e) {}

    bool need(std::size_t n, const std::string& path) {
        if (pos > body.size() || n > body.size() - pos) {
            return fail(err, path + ": body truncated at offset " +
                                 std::to_string(pos) + " (need " +
                                 std::to_string(n) + " bytes)");
        }
        return true;
    }

    bool u8(std::uint8_t& value, const std::string& path) {
        if (!need(1, path)) return false;
        value = body[pos++];
        return true;
    }

    bool u16(std::uint16_t& value, const std::string& path) {
        if (!need(2, path)) return false;
        value = read_u16(body.data() + pos);
        pos += 2;
        return true;
    }

    bool i16(std::int16_t& value, const std::string& path) {
        std::uint16_t raw = 0;
        if (!u16(raw, path)) return false;
        value = static_cast<std::int16_t>(raw);
        return true;
    }

    bool u32(std::uint32_t& value, const std::string& path) {
        if (!need(4, path)) return false;
        value = read_u32(body.data() + pos);
        pos += 4;
        return true;
    }

    bool hex(std::string& value, std::size_t bytes, const std::string& path) {
        if (!need(bytes, path)) return false;
        value = extra_hex(body.data() + pos, bytes);
        pos += bytes;
        return true;
    }

    bool varint(const std::string& path, Json& raw_overrides,
                std::int64_t& value) {
        const std::size_t start = pos;
        if (!read_varint(body, pos, value)) {
            return fail(err, path + ": invalid or truncated varint at body offset " +
                                 std::to_string(start));
        }
        // read_varint() and write_varint() are exact inverses.  Remember the
        // original bytes only when the wire used another accepted spelling.
        Bytes canonical;
        write_varint(canonical, value);
        if (canonical.size() != pos - start ||
            std::memcmp(canonical.data(), body.data() + start,
                        canonical.size()) != 0) {
            raw_overrides.set(
                path, Json::string_value(extra_hex(body.data() + start, pos - start)));
        }
        return true;
    }

    bool f32(Json& object, const char* key, const std::string& path) {
        std::uint32_t bits = 0;
        if (!u32(bits, path)) return false;
        add_f32(object, key, bits);
        return true;
    }
};

// ================================================================ 0x054b/0x054c
// QuotesList / Quotes response.
// Header: <HH> block, count.
// Record: <B6sH>, 9 get_price varints, <f>, 4 varints, one 4-varint handicap
// level, then <Hhhfh10sff24sH> (56 bytes).

bool parse_quotes_list_record(Cursor& cur, Json& quote) {
    std::uint8_t market = 0;
    std::uint16_t active = 0;
    std::string code_hex;
    if (!cur.u8(market, "market") || !cur.hex(code_hex, 6, "code_hex") ||
        !cur.u16(active, "active")) {
        return false;
    }
    quote.set("market", Json::int_value(market));
    quote.set("code_hex", Json::string_value(code_hex));
    quote.set("active", Json::int_value(active));

    Json raw = Json::object_value();
    static const char* const pre_names[] = {
        "close", "pre_close_diff", "open_diff", "high_diff", "low_diff",
        "server_time_raw", "neg_price", "vol", "cur_vol"};
    for (const char* name : pre_names) {
        std::int64_t value = 0;
        if (!cur.varint(name, raw, value)) return false;
        quote.set(name, Json::int_value(value));
    }
    if (!cur.f32(quote, "amount", "amount")) return false;

    static const char* const flow_names[] = {
        "in_vol", "out_vol", "s_amount", "open_amount"};
    for (const char* name : flow_names) {
        std::int64_t value = 0;
        if (!cur.varint(name, raw, value)) return false;
        quote.set(name, Json::int_value(value));
    }

    Json bids = Json::array_value();
    Json asks = Json::array_value();
    Json bid = Json::object_value();
    Json ask = Json::object_value();
    std::int64_t value = 0;
    if (!cur.varint("bids[0].price_diff", raw, value)) return false;
    bid.set("price_diff", Json::int_value(value));
    if (!cur.varint("asks[0].price_diff", raw, value)) return false;
    ask.set("price_diff", Json::int_value(value));
    if (!cur.varint("bids[0].vol", raw, value)) return false;
    bid.set("vol", Json::int_value(value));
    if (!cur.varint("asks[0].vol", raw, value)) return false;
    ask.set("vol", Json::int_value(value));
    bids.array.push_back(std::move(bid));
    asks.array.push_back(std::move(ask));
    quote.set("bids", std::move(bids));
    quote.set("asks", std::move(asks));

    if (!cur.need(56, "fixed block")) return false;
    const std::uint8_t* p = cur.body.data() + cur.pos;
    cur.pos += 56;
    quote.set("unknown", Json::int_value(read_u16(p)));
    quote.set("rise_speed", Json::int_value(static_cast<std::int16_t>(read_u16(p + 2))));
    quote.set("short_turnover",
              Json::int_value(static_cast<std::int16_t>(read_u16(p + 4))));
    add_f32(quote, "min2_amount", read_u32(p + 6));
    quote.set("opening_rush",
              Json::int_value(static_cast<std::int16_t>(read_u16(p + 10))));
    quote.set("active_flag", Json::int_value(p[12]));
    quote.set("decimal", Json::int_value(p[13]));
    quote.set("extra_pair_tail_hex", Json::string_value(extra_hex(p + 14, 8)));
    add_f32(quote, "vol_rise_speed", read_u32(p + 22));
    add_f32(quote, "depth", read_u32(p + 26));
    quote.set("extra_meta_hex", Json::string_value(extra_hex(p + 30, 24)));
    quote.set("active2", Json::int_value(read_u16(p + 54)));
    attach_raw_varints(quote, raw);
    return true;
}

bool parse_quote_rows(const char* label, const Bytes& body, Json& out,
                      std::string& err) {
    if (body.size() < 4) {
        return fail(err, std::string(label) + " body is shorter than its 4-byte header");
    }
    const std::uint16_t block = read_u16(body.data());
    const std::uint16_t count = read_u16(body.data() + 2);
    Cursor cur(body, 4, err);
    Json quotes = Json::array_value();
    for (std::size_t i = 0; i < count; ++i) {
        Json quote = Json::object_value();
        if (!parse_quotes_list_record(cur, quote)) {
            err = std::string(label) + " quotes[" + std::to_string(i) + "]: " + err;
            return false;
        }
        quotes.array.push_back(std::move(quote));
    }
    if (cur.pos != body.size()) {
        return fail(err, std::string(label) + " body has " +
                             std::to_string(body.size() - cur.pos) + " trailing bytes");
    }
    out = Json::object_value();
    out.set("block", Json::int_value(block));
    out.set("count", Json::int_value(count));
    out.set("quotes", std::move(quotes));
    return true;
}

bool parse_quotes_list(const Bytes& /*raw_request*/, const Bytes& body,
                       Json& out, std::string& err) {
    return parse_quote_rows("QuotesList", body, out, err);
}

bool parse_quotes(const Bytes& /*raw_request*/, const Bytes& body, Json& out,
                  std::string& err) {
    return parse_quote_rows("Quotes", body, out, err);
}

bool build_quotes_list_record(const Json& quote, Bytes& body, std::string& err) {
    if (quote.type != Json::Type::Object) {
        return fail(err, "quote must be a JSON object");
    }
    std::uint8_t market = 0;
    std::uint16_t active = 0;
    Bytes code;
    if (!need_u8(quote, "market", market, err) ||
        !need_hex(quote, "code_hex", 6, code, err) ||
        !need_u16(quote, "active", active, err)) {
        return false;
    }
    body.push_back(market);
    body.insert(body.end(), code.begin(), code.end());
    put_u16(body, active);

    static const char* const pre_names[] = {
        "close", "pre_close_diff", "open_diff", "high_diff", "low_diff",
        "server_time_raw", "neg_price", "vol", "cur_vol"};
    for (const char* name : pre_names) {
        if (!put_own_varint(quote, name, body, err)) return false;
    }
    if (!put_f32_field(quote, "amount", body, err)) return false;

    static const char* const flow_names[] = {
        "in_vol", "out_vol", "s_amount", "open_amount"};
    for (const char* name : flow_names) {
        if (!put_own_varint(quote, name, body, err)) return false;
    }

    const Json* bids = need_array(quote, "bids", err);
    if (bids == nullptr) return false;
    const Json* asks = need_array(quote, "asks", err);
    if (asks == nullptr) return false;
    if (bids->array.size() != 1 || asks->array.size() != 1) {
        return fail(err, "QuotesList/Quotes requires exactly one bid and one ask level");
    }
    const Json& bid = bids->array[0];
    const Json& ask = asks->array[0];
    if (bid.type != Json::Type::Object || ask.type != Json::Type::Object) {
        return fail(err, "bid and ask entries must be JSON objects");
    }
    if (!put_varint_at(bid, "price_diff", quote, "bids[0].price_diff", body, err) ||
        !put_varint_at(ask, "price_diff", quote, "asks[0].price_diff", body, err) ||
        !put_varint_at(bid, "vol", quote, "bids[0].vol", body, err) ||
        !put_varint_at(ask, "vol", quote, "asks[0].vol", body, err)) {
        return false;
    }

    std::uint16_t unknown = 0;
    std::int16_t rise_speed = 0;
    std::int16_t short_turnover = 0;
    std::int16_t opening_rush = 0;
    std::uint8_t active_flag = 0;
    std::uint8_t decimal = 0;
    std::uint16_t active2 = 0;
    Bytes tail;
    Bytes meta;
    if (!need_u16(quote, "unknown", unknown, err) ||
        !need_i16(quote, "rise_speed", rise_speed, err) ||
        !need_i16(quote, "short_turnover", short_turnover, err) ||
        !need_i16(quote, "opening_rush", opening_rush, err) ||
        !need_u8(quote, "active_flag", active_flag, err) ||
        !need_u8(quote, "decimal", decimal, err) ||
        !need_hex(quote, "extra_pair_tail_hex", 8, tail, err) ||
        !need_hex(quote, "extra_meta_hex", 24, meta, err) ||
        !need_u16(quote, "active2", active2, err)) {
        return false;
    }
    put_u16(body, unknown);
    put_u16(body, static_cast<std::uint16_t>(rise_speed));
    put_u16(body, static_cast<std::uint16_t>(short_turnover));
    if (!put_f32_field(quote, "min2_amount", body, err)) return false;
    put_u16(body, static_cast<std::uint16_t>(opening_rush));
    body.push_back(active_flag);
    body.push_back(decimal);
    body.insert(body.end(), tail.begin(), tail.end());
    if (!put_f32_field(quote, "vol_rise_speed", body, err)) return false;
    if (!put_f32_field(quote, "depth", body, err)) return false;
    body.insert(body.end(), meta.begin(), meta.end());
    put_u16(body, active2);
    return true;
}

bool build_quote_rows(const char* label, const Json& doc, Bytes& body,
                      std::string& err) {
    if (doc.type != Json::Type::Object) {
        return fail(err, std::string(label) + " document must be a JSON object");
    }
    std::uint16_t block = 0;
    std::uint16_t count = 0;
    if (!need_u16(doc, "block", block, err) || !need_u16(doc, "count", count, err)) {
        return false;
    }
    const Json* quotes = need_array(doc, "quotes", err);
    if (quotes == nullptr) return false;
    if (quotes->array.size() != count) {
        return fail(err, std::string(label) + " quotes length does not match 'count'");
    }
    body.clear();
    put_u16(body, block);
    put_u16(body, count);
    for (std::size_t i = 0; i < quotes->array.size(); ++i) {
        if (!build_quotes_list_record(quotes->array[i], body, err)) {
            err = std::string(label) + " quotes[" + std::to_string(i) + "]: " + err;
            return false;
        }
    }
    if (body.size() > 0xFFFFu) {
        return fail(err, std::string(label) + " body exceeds the 65535-byte limit");
    }
    return true;
}

bool build_quotes_list(const Bytes& /*raw_request*/, const Json& doc,
                       Bytes& body, std::string& err) {
    return build_quote_rows("QuotesList", doc, body, err);
}

bool build_quotes(const Bytes& /*raw_request*/, const Json& doc, Bytes& body,
                  std::string& err) {
    return build_quote_rows("Quotes", doc, body, err);
}

// ====================================================================== 0x053e
// QuotesDetail response.
// Header: <HH> (first u16 ignored), count.
// Record: <B6sH>, 9 varints, <f>, 4 varints, five 4-varint levels, <h4shH>.

bool parse_quotes_detail_record(Cursor& cur, Json& quote) {
    std::uint8_t market = 0;
    std::uint16_t active = 0;
    std::string code_hex;
    if (!cur.u8(market, "market") || !cur.hex(code_hex, 6, "code_hex") ||
        !cur.u16(active, "active")) {
        return false;
    }
    quote.set("market", Json::int_value(market));
    quote.set("code_hex", Json::string_value(code_hex));
    quote.set("active", Json::int_value(active));

    Json raw = Json::object_value();
    static const char* const pre_names[] = {
        "close", "pre_close_diff", "open_diff", "high_diff", "low_diff",
        "server_time_raw", "neg_price", "vol", "cur_vol"};
    for (const char* name : pre_names) {
        std::int64_t value = 0;
        if (!cur.varint(name, raw, value)) return false;
        quote.set(name, Json::int_value(value));
    }
    if (!cur.f32(quote, "amount", "amount")) return false;

    static const char* const flow_names[] = {
        "s_vol", "b_vol", "s_amount", "open_amount"};
    for (const char* name : flow_names) {
        std::int64_t value = 0;
        if (!cur.varint(name, raw, value)) return false;
        quote.set(name, Json::int_value(value));
    }

    Json bids = Json::array_value();
    Json asks = Json::array_value();
    for (int level = 0; level < 5; ++level) {
        const std::string level_str = std::to_string(level);
        Json bid = Json::object_value();
        Json ask = Json::object_value();
        std::int64_t value = 0;
        if (!cur.varint("bids[" + level_str + "].price_diff", raw, value)) return false;
        bid.set("price_diff", Json::int_value(value));
        if (!cur.varint("asks[" + level_str + "].price_diff", raw, value)) return false;
        ask.set("price_diff", Json::int_value(value));
        if (!cur.varint("bids[" + level_str + "].vol", raw, value)) return false;
        bid.set("vol", Json::int_value(value));
        if (!cur.varint("asks[" + level_str + "].vol", raw, value)) return false;
        ask.set("vol", Json::int_value(value));
        bids.array.push_back(std::move(bid));
        asks.array.push_back(std::move(ask));
    }
    quote.set("bids", std::move(bids));
    quote.set("asks", std::move(asks));

    if (!cur.need(10, "fixed tail")) return false;
    const std::uint8_t* p = cur.body.data() + cur.pos;
    cur.pos += 10;
    quote.set("unknown", Json::int_value(static_cast<std::int16_t>(read_u16(p))));
    quote.set("reserved_hex", Json::string_value(extra_hex(p + 2, 4)));
    quote.set("rise_speed", Json::int_value(static_cast<std::int16_t>(read_u16(p + 6))));
    quote.set("active2", Json::int_value(read_u16(p + 8)));
    attach_raw_varints(quote, raw);
    return true;
}

bool parse_quotes_detail(const Bytes& /*raw_request*/, const Bytes& body,
                         Json& out, std::string& err) {
    if (body.size() < 4) {
        return fail(err, "QuotesDetail body is shorter than its 4-byte header");
    }
    const std::uint16_t block = read_u16(body.data());
    const std::uint16_t count = read_u16(body.data() + 2);
    Cursor cur(body, 4, err);
    Json quotes = Json::array_value();
    for (std::size_t i = 0; i < count; ++i) {
        Json quote = Json::object_value();
        if (!parse_quotes_detail_record(cur, quote)) {
            err = "QuotesDetail quotes[" + std::to_string(i) + "]: " + err;
            return false;
        }
        quotes.array.push_back(std::move(quote));
    }
    if (cur.pos != body.size()) {
        return fail(err, "QuotesDetail body has " +
                             std::to_string(body.size() - cur.pos) + " trailing bytes");
    }
    out = Json::object_value();
    out.set("block", Json::int_value(block));
    out.set("count", Json::int_value(count));
    out.set("quotes", std::move(quotes));
    return true;
}

bool build_quotes_detail_record(const Json& quote, Bytes& body, std::string& err) {
    if (quote.type != Json::Type::Object) {
        return fail(err, "quote must be a JSON object");
    }
    std::uint8_t market = 0;
    std::uint16_t active = 0;
    Bytes code;
    if (!need_u8(quote, "market", market, err) ||
        !need_hex(quote, "code_hex", 6, code, err) ||
        !need_u16(quote, "active", active, err)) {
        return false;
    }
    body.push_back(market);
    body.insert(body.end(), code.begin(), code.end());
    put_u16(body, active);

    static const char* const pre_names[] = {
        "close", "pre_close_diff", "open_diff", "high_diff", "low_diff",
        "server_time_raw", "neg_price", "vol", "cur_vol"};
    for (const char* name : pre_names) {
        if (!put_own_varint(quote, name, body, err)) return false;
    }
    if (!put_f32_field(quote, "amount", body, err)) return false;

    static const char* const flow_names[] = {
        "s_vol", "b_vol", "s_amount", "open_amount"};
    for (const char* name : flow_names) {
        if (!put_own_varint(quote, name, body, err)) return false;
    }

    const Json* bids = need_array(quote, "bids", err);
    if (bids == nullptr) return false;
    const Json* asks = need_array(quote, "asks", err);
    if (asks == nullptr) return false;
    if (bids->array.size() != 5 || asks->array.size() != 5) {
        return fail(err, "QuotesDetail requires exactly five bid and five ask levels");
    }
    for (std::size_t level = 0; level < 5; ++level) {
        const std::string level_str = std::to_string(level);
        const Json& bid = bids->array[level];
        const Json& ask = asks->array[level];
        if (bid.type != Json::Type::Object || ask.type != Json::Type::Object) {
            return fail(err, "bid and ask entries must be JSON objects");
        }
        if (!put_varint_at(bid, "price_diff", quote,
                           "bids[" + level_str + "].price_diff", body, err) ||
            !put_varint_at(ask, "price_diff", quote,
                           "asks[" + level_str + "].price_diff", body, err) ||
            !put_varint_at(bid, "vol", quote,
                           "bids[" + level_str + "].vol", body, err) ||
            !put_varint_at(ask, "vol", quote,
                           "asks[" + level_str + "].vol", body, err)) {
            return false;
        }
    }

    std::int16_t unknown = 0;
    std::int16_t rise_speed = 0;
    std::uint16_t active2 = 0;
    Bytes reserved;
    if (!need_i16(quote, "unknown", unknown, err) ||
        !need_hex(quote, "reserved_hex", 4, reserved, err) ||
        !need_i16(quote, "rise_speed", rise_speed, err) ||
        !need_u16(quote, "active2", active2, err)) {
        return false;
    }
    put_u16(body, static_cast<std::uint16_t>(unknown));
    body.insert(body.end(), reserved.begin(), reserved.end());
    put_u16(body, static_cast<std::uint16_t>(rise_speed));
    put_u16(body, active2);
    return true;
}

bool build_quotes_detail(const Bytes& /*raw_request*/, const Json& doc,
                         Bytes& body, std::string& err) {
    if (doc.type != Json::Type::Object) {
        return fail(err, "QuotesDetail document must be a JSON object");
    }
    std::uint16_t block = 0;
    std::uint16_t count = 0;
    if (!need_u16(doc, "block", block, err) || !need_u16(doc, "count", count, err)) {
        return false;
    }
    const Json* quotes = need_array(doc, "quotes", err);
    if (quotes == nullptr) return false;
    if (quotes->array.size() != count) {
        return fail(err, "QuotesDetail quotes length does not match 'count'");
    }
    body.clear();
    put_u16(body, block);
    put_u16(body, count);
    for (std::size_t i = 0; i < quotes->array.size(); ++i) {
        if (!build_quotes_detail_record(quotes->array[i], body, err)) {
            err = "QuotesDetail quotes[" + std::to_string(i) + "]: " + err;
            return false;
        }
    }
    if (body.size() > 0xFFFFu) {
        return fail(err, "QuotesDetail body exceeds the 65535-byte limit");
    }
    return true;
}

// ====================================================================== 0x0547
// QuotesEncrypt: every byte of the business body is XORed with 0x93.
// Plain body: <H> count; record <B6sH>, 5 varints, <I> time_raw, 3 varints,
// <f> amount, 4 varints, five 4-varint levels, <HII>, then six groups of four
// varints (the legacy parser read and discarded them).

bool parse_quotes_encrypt_record(Cursor& cur, Json& quote) {
    std::uint8_t market = 0;
    std::uint16_t active = 0;
    std::string code_hex;
    if (!cur.u8(market, "market") || !cur.hex(code_hex, 6, "code_hex") ||
        !cur.u16(active, "active")) {
        return false;
    }
    quote.set("market", Json::int_value(market));
    quote.set("code_hex", Json::string_value(code_hex));
    quote.set("active", Json::int_value(active));

    Json raw = Json::object_value();
    static const char* const price_names[] = {
        "close", "pre_close_diff", "open_diff", "high_diff", "low_diff"};
    for (const char* name : price_names) {
        std::int64_t value = 0;
        if (!cur.varint(name, raw, value)) return false;
        quote.set(name, Json::int_value(value));
    }

    std::uint32_t time_raw = 0;
    if (!cur.u32(time_raw, "time_raw")) return false;
    quote.set("time_raw", Json::int_value(time_raw));

    static const char* const pre_amount_names[] = {"u1", "vol", "cur_vol"};
    for (const char* name : pre_amount_names) {
        std::int64_t value = 0;
        if (!cur.varint(name, raw, value)) return false;
        quote.set(name, Json::int_value(value));
    }
    if (!cur.f32(quote, "amount", "amount")) return false;

    static const char* const flow_names[] = {
        "in_vol", "out_vol", "s_amount", "open_amount"};
    for (const char* name : flow_names) {
        std::int64_t value = 0;
        if (!cur.varint(name, raw, value)) return false;
        quote.set(name, Json::int_value(value));
    }

    Json bids = Json::array_value();
    Json asks = Json::array_value();
    for (int level = 0; level < 5; ++level) {
        const std::string level_str = std::to_string(level);
        Json bid = Json::object_value();
        Json ask = Json::object_value();
        std::int64_t value = 0;
        if (!cur.varint("bids[" + level_str + "].price_diff", raw, value)) return false;
        bid.set("price_diff", Json::int_value(value));
        if (!cur.varint("asks[" + level_str + "].price_diff", raw, value)) return false;
        ask.set("price_diff", Json::int_value(value));
        if (!cur.varint("bids[" + level_str + "].vol", raw, value)) return false;
        bid.set("vol", Json::int_value(value));
        if (!cur.varint("asks[" + level_str + "].vol", raw, value)) return false;
        ask.set("vol", Json::int_value(value));
        bids.array.push_back(std::move(bid));
        asks.array.push_back(std::move(ask));
    }
    quote.set("bids", std::move(bids));
    quote.set("asks", std::move(asks));

    std::uint16_t u2 = 0;
    std::uint32_t u3 = 0;
    std::uint32_t u4 = 0;
    if (!cur.u16(u2, "u2") || !cur.u32(u3, "u3") || !cur.u32(u4, "u4")) {
        return false;
    }
    quote.set("u2", Json::int_value(u2));
    quote.set("u3", Json::int_value(u3));
    quote.set("u4", Json::int_value(u4));

    Json extra = Json::array_value();
    for (int group = 0; group < 6; ++group) {
        const std::string group_str = std::to_string(group);
        Json item = Json::object_value();
        static const char* const keys[] = {"a", "b", "c", "d"};
        for (const char* key : keys) {
            std::int64_t value = 0;
            if (!cur.varint("extra[" + group_str + "]." + key, raw, value)) return false;
            item.set(key, Json::int_value(value));
        }
        extra.array.push_back(std::move(item));
    }
    quote.set("extra", std::move(extra));
    attach_raw_varints(quote, raw);
    return true;
}

bool parse_quotes_encrypt(const Bytes& /*raw_request*/, const Bytes& body,
                          Json& out, std::string& err) {
    if (body.size() < 2) {
        return fail(err, "QuotesEncrypt body is shorter than its 2-byte count");
    }
    Bytes plain = body;
    for (std::uint8_t& byte : plain) byte ^= 0x93;
    const std::uint16_t count = read_u16(plain.data());
    Cursor cur(plain, 2, err);
    Json quotes = Json::array_value();
    for (std::size_t i = 0; i < count; ++i) {
        Json quote = Json::object_value();
        if (!parse_quotes_encrypt_record(cur, quote)) {
            err = "QuotesEncrypt quotes[" + std::to_string(i) + "]: " + err;
            return false;
        }
        quotes.array.push_back(std::move(quote));
    }
    if (cur.pos != plain.size()) {
        return fail(err, "QuotesEncrypt body has " +
                             std::to_string(plain.size() - cur.pos) + " trailing bytes");
    }
    out = Json::object_value();
    out.set("count", Json::int_value(count));
    out.set("quotes", std::move(quotes));
    return true;
}

bool build_quotes_encrypt_record(const Json& quote, Bytes& body, std::string& err) {
    if (quote.type != Json::Type::Object) {
        return fail(err, "quote must be a JSON object");
    }
    std::uint8_t market = 0;
    std::uint16_t active = 0;
    Bytes code;
    if (!need_u8(quote, "market", market, err) ||
        !need_hex(quote, "code_hex", 6, code, err) ||
        !need_u16(quote, "active", active, err)) {
        return false;
    }
    body.push_back(market);
    body.insert(body.end(), code.begin(), code.end());
    put_u16(body, active);

    static const char* const price_names[] = {
        "close", "pre_close_diff", "open_diff", "high_diff", "low_diff"};
    for (const char* name : price_names) {
        if (!put_own_varint(quote, name, body, err)) return false;
    }

    std::uint32_t time_raw = 0;
    if (!need_u32(quote, "time_raw", time_raw, err)) return false;
    put_u32(body, time_raw);

    static const char* const pre_amount_names[] = {"u1", "vol", "cur_vol"};
    for (const char* name : pre_amount_names) {
        if (!put_own_varint(quote, name, body, err)) return false;
    }
    if (!put_f32_field(quote, "amount", body, err)) return false;

    static const char* const flow_names[] = {
        "in_vol", "out_vol", "s_amount", "open_amount"};
    for (const char* name : flow_names) {
        if (!put_own_varint(quote, name, body, err)) return false;
    }

    const Json* bids = need_array(quote, "bids", err);
    if (bids == nullptr) return false;
    const Json* asks = need_array(quote, "asks", err);
    if (asks == nullptr) return false;
    if (bids->array.size() != 5 || asks->array.size() != 5) {
        return fail(err, "QuotesEncrypt requires exactly five bid and five ask levels");
    }
    for (std::size_t level = 0; level < 5; ++level) {
        const std::string level_str = std::to_string(level);
        const Json& bid = bids->array[level];
        const Json& ask = asks->array[level];
        if (bid.type != Json::Type::Object || ask.type != Json::Type::Object) {
            return fail(err, "bid and ask entries must be JSON objects");
        }
        if (!put_varint_at(bid, "price_diff", quote,
                           "bids[" + level_str + "].price_diff", body, err) ||
            !put_varint_at(ask, "price_diff", quote,
                           "asks[" + level_str + "].price_diff", body, err) ||
            !put_varint_at(bid, "vol", quote,
                           "bids[" + level_str + "].vol", body, err) ||
            !put_varint_at(ask, "vol", quote,
                           "asks[" + level_str + "].vol", body, err)) {
            return false;
        }
    }

    std::uint16_t u2 = 0;
    std::uint32_t u3 = 0;
    std::uint32_t u4 = 0;
    if (!need_u16(quote, "u2", u2, err) || !need_u32(quote, "u3", u3, err) ||
        !need_u32(quote, "u4", u4, err)) {
        return false;
    }
    put_u16(body, u2);
    put_u32(body, u3);
    put_u32(body, u4);

    const Json* extra = need_array(quote, "extra", err);
    if (extra == nullptr) return false;
    if (extra->array.size() != 6) {
        return fail(err, "QuotesEncrypt requires exactly six extra varint groups");
    }
    for (std::size_t group = 0; group < 6; ++group) {
        if (extra->array[group].type != Json::Type::Object) {
            return fail(err, "QuotesEncrypt extra entries must be JSON objects");
        }
        const std::string group_str = std::to_string(group);
        const Json& item = extra->array[group];
        static const char* const keys[] = {"a", "b", "c", "d"};
        for (const char* key : keys) {
            if (!put_varint_at(item, key, quote,
                               "extra[" + group_str + "]." + key, body, err)) {
                return false;
            }
        }
    }
    return true;
}

bool build_quotes_encrypt(const Bytes& /*raw_request*/, const Json& doc,
                          Bytes& body, std::string& err) {
    if (doc.type != Json::Type::Object) {
        return fail(err, "QuotesEncrypt document must be a JSON object");
    }
    std::uint16_t count = 0;
    if (!need_u16(doc, "count", count, err)) return false;
    const Json* quotes = need_array(doc, "quotes", err);
    if (quotes == nullptr) return false;
    if (quotes->array.size() != count) {
        return fail(err, "QuotesEncrypt quotes length does not match 'count'");
    }
    body.clear();
    put_u16(body, count);
    for (std::size_t i = 0; i < quotes->array.size(); ++i) {
        if (!build_quotes_encrypt_record(quotes->array[i], body, err)) {
            err = "QuotesEncrypt quotes[" + std::to_string(i) + "]: " + err;
            return false;
        }
    }
    if (body.size() > 0xFFFFu) {
        return fail(err, "QuotesEncrypt body exceeds the 65535-byte limit");
    }
    for (std::uint8_t& byte : body) byte ^= 0x93;
    return true;
}

// ====================================================================== 0x044d
// List response: <H> count, then count records of <6sH16sfBfHH> (37 bytes).

bool parse_list(const Bytes& /*raw_request*/, const Bytes& body, Json& out,
                std::string& err) {
    if (body.size() < 2) {
        return fail(err, "List body is shorter than its 2-byte count");
    }
    const std::uint16_t count = read_u16(body.data());
    const std::size_t expected = 2 + static_cast<std::size_t>(count) * 37;
    if (body.size() != expected) {
        return fail(err, "List body length " + std::to_string(body.size()) +
                             " does not match count " + std::to_string(count) +
                             " (expected " + std::to_string(expected) + " bytes)");
    }
    Json stocks = Json::array_value();
    for (std::size_t i = 0; i < count; ++i) {
        const std::uint8_t* p = body.data() + 2 + i * 37;
        Json stock = Json::object_value();
        stock.set("code_hex", Json::string_value(extra_hex(p, 6)));
        stock.set("vol", Json::int_value(read_u16(p + 6)));
        stock.set("name_hex", Json::string_value(extra_hex(p + 8, 16)));
        add_f32(stock, "unknown1", read_u32(p + 24));
        stock.set("decimal_point", Json::int_value(p[28]));
        add_f32(stock, "pre_close", read_u32(p + 29));
        stock.set("unknown2", Json::int_value(read_u16(p + 33)));
        stock.set("unknown3", Json::int_value(read_u16(p + 35)));
        stocks.array.push_back(std::move(stock));
    }
    out = Json::object_value();
    out.set("count", Json::int_value(count));
    out.set("stocks", std::move(stocks));
    return true;
}

bool build_list(const Bytes& /*raw_request*/, const Json& doc, Bytes& body,
                std::string& err) {
    if (doc.type != Json::Type::Object) {
        return fail(err, "List document must be a JSON object");
    }
    std::uint16_t count = 0;
    if (!need_u16(doc, "count", count, err)) return false;
    const Json* stocks = need_array(doc, "stocks", err);
    if (stocks == nullptr) return false;
    if (stocks->array.size() != count) {
        return fail(err, "List stocks length does not match 'count'");
    }
    body.clear();
    put_u16(body, count);
    for (std::size_t i = 0; i < stocks->array.size(); ++i) {
        const Json& stock = stocks->array[i];
        if (stock.type != Json::Type::Object) {
            return fail(err, "List stocks[" + std::to_string(i) +
                                 "] must be a JSON object");
        }
        const std::string where = "List stocks[" + std::to_string(i) + "]";
        std::uint16_t vol = 0;
        std::uint16_t unknown2 = 0;
        std::uint16_t unknown3 = 0;
        std::uint8_t decimal_point = 0;
        Bytes code;
        Bytes name;
        if (!need_hex(stock, "code_hex", 6, code, err) ||
            !need_u16(stock, "vol", vol, err) ||
            !need_hex(stock, "name_hex", 16, name, err) ||
            !need_u8(stock, "decimal_point", decimal_point, err) ||
            !need_u16(stock, "unknown2", unknown2, err) ||
            !need_u16(stock, "unknown3", unknown3, err)) {
            err = where + ": " + err;
            return false;
        }
        body.insert(body.end(), code.begin(), code.end());
        put_u16(body, vol);
        body.insert(body.end(), name.begin(), name.end());
        if (!put_f32_field(stock, "unknown1", body, err)) {
            err = where + ": " + err;
            return false;
        }
        body.push_back(decimal_point);
        if (!put_f32_field(stock, "pre_close", body, err)) {
            err = where + ": " + err;
            return false;
        }
        put_u16(body, unknown2);
        put_u16(body, unknown3);
    }
    if (body.size() > 0xFFFFu) {
        return fail(err, "List body exceeds the 65535-byte limit");
    }
    return true;
}

// ====================================================================== 0x0450
// List2 response: <H> count, then count records of <6sH8sHHBfHH> (29 bytes).

bool parse_list2(const Bytes& /*raw_request*/, const Bytes& body, Json& out,
                 std::string& err) {
    if (body.size() < 2) {
        return fail(err, "List2 body is shorter than its 2-byte count");
    }
    const std::uint16_t count = read_u16(body.data());
    const std::size_t expected = 2 + static_cast<std::size_t>(count) * 29;
    if (body.size() != expected) {
        return fail(err, "List2 body length " + std::to_string(body.size()) +
                             " does not match count " + std::to_string(count) +
                             " (expected " + std::to_string(expected) + " bytes)");
    }
    Json stocks = Json::array_value();
    for (std::size_t i = 0; i < count; ++i) {
        const std::uint8_t* p = body.data() + 2 + i * 29;
        Json stock = Json::object_value();
        stock.set("code_hex", Json::string_value(extra_hex(p, 6)));
        stock.set("vol", Json::int_value(read_u16(p + 6)));
        stock.set("name_hex", Json::string_value(extra_hex(p + 8, 8)));
        stock.set("unknown1", Json::int_value(read_u16(p + 16)));
        stock.set("reserved", Json::int_value(read_u16(p + 18)));
        stock.set("decimal_point", Json::int_value(p[20]));
        add_f32(stock, "pre_close", read_u32(p + 21));
        stock.set("unknown2", Json::int_value(read_u16(p + 25)));
        stock.set("unknown3", Json::int_value(read_u16(p + 27)));
        stocks.array.push_back(std::move(stock));
    }
    out = Json::object_value();
    out.set("count", Json::int_value(count));
    out.set("stocks", std::move(stocks));
    return true;
}

bool build_list2(const Bytes& /*raw_request*/, const Json& doc, Bytes& body,
                 std::string& err) {
    if (doc.type != Json::Type::Object) {
        return fail(err, "List2 document must be a JSON object");
    }
    std::uint16_t count = 0;
    if (!need_u16(doc, "count", count, err)) return false;
    const Json* stocks = need_array(doc, "stocks", err);
    if (stocks == nullptr) return false;
    if (stocks->array.size() != count) {
        return fail(err, "List2 stocks length does not match 'count'");
    }
    body.clear();
    put_u16(body, count);
    for (std::size_t i = 0; i < stocks->array.size(); ++i) {
        const Json& stock = stocks->array[i];
        if (stock.type != Json::Type::Object) {
            return fail(err, "List2 stocks[" + std::to_string(i) +
                                 "] must be a JSON object");
        }
        const std::string where = "List2 stocks[" + std::to_string(i) + "]";
        std::uint16_t vol = 0;
        std::uint16_t unknown1 = 0;
        std::uint16_t reserved = 0;
        std::uint8_t decimal_point = 0;
        std::uint16_t unknown2 = 0;
        std::uint16_t unknown3 = 0;
        Bytes code;
        Bytes name;
        if (!need_hex(stock, "code_hex", 6, code, err) ||
            !need_u16(stock, "vol", vol, err) ||
            !need_hex(stock, "name_hex", 8, name, err) ||
            !need_u16(stock, "unknown1", unknown1, err) ||
            !need_u16(stock, "reserved", reserved, err) ||
            !need_u8(stock, "decimal_point", decimal_point, err) ||
            !need_u16(stock, "unknown2", unknown2, err) ||
            !need_u16(stock, "unknown3", unknown3, err)) {
            err = where + ": " + err;
            return false;
        }
        body.insert(body.end(), code.begin(), code.end());
        put_u16(body, vol);
        body.insert(body.end(), name.begin(), name.end());
        put_u16(body, unknown1);
        put_u16(body, reserved);
        body.push_back(decimal_point);
        if (!put_f32_field(stock, "pre_close", body, err)) {
            err = where + ": " + err;
            return false;
        }
        put_u16(body, unknown2);
        put_u16(body, unknown3);
    }
    if (body.size() > 0xFFFFu) {
        return fail(err, "List2 body exceeds the 65535-byte limit");
    }
    return true;
}

// ====================================================================== 0x044e
// Count response: the legacy code used struct.unpack('<H', data), so the
// body must be exactly one little-endian u16.

bool parse_count(const Bytes& /*raw_request*/, const Bytes& body, Json& out,
                 std::string& err) {
    if (body.size() != 2) {
        return fail(err, "Count body must be exactly 2 bytes (got " +
                             std::to_string(body.size()) + ")");
    }
    out = Json::object_value();
    out.set("count", Json::int_value(read_u16(body.data())));
    return true;
}

bool build_count(const Bytes& /*raw_request*/, const Json& doc, Bytes& body,
                 std::string& err) {
    if (doc.type != Json::Type::Object) {
        return fail(err, "Count document must be a JSON object");
    }
    std::uint16_t count = 0;
    if (!need_u16(doc, "count", count, err)) return false;
    body.clear();
    put_u16(body, count);
    return true;
}

// ====================================================================== 0x0452
// f452 response: <H> count, then count records of <BIff> (13 bytes).

bool parse_f452(const Bytes& /*raw_request*/, const Bytes& body, Json& out,
                std::string& err) {
    if (body.size() < 2) {
        return fail(err, "f452 body is shorter than its 2-byte count");
    }
    const std::uint16_t count = read_u16(body.data());
    const std::size_t expected = 2 + static_cast<std::size_t>(count) * 13;
    if (body.size() != expected) {
        return fail(err, "f452 body length " + std::to_string(body.size()) +
                             " does not match count " + std::to_string(count) +
                             " (expected " + std::to_string(expected) + " bytes)");
    }
    Json items = Json::array_value();
    for (std::size_t i = 0; i < count; ++i) {
        const std::uint8_t* p = body.data() + 2 + i * 13;
        Json item = Json::object_value();
        item.set("market", Json::int_value(p[0]));
        item.set("code_num", Json::int_value(read_u32(p + 1)));
        add_f32(item, "p1", read_u32(p + 5));
        add_f32(item, "p2", read_u32(p + 9));
        items.array.push_back(std::move(item));
    }
    out = Json::object_value();
    out.set("count", Json::int_value(count));
    out.set("items", std::move(items));
    return true;
}

bool build_f452(const Bytes& /*raw_request*/, const Json& doc, Bytes& body,
                std::string& err) {
    if (doc.type != Json::Type::Object) {
        return fail(err, "f452 document must be a JSON object");
    }
    std::uint16_t count = 0;
    if (!need_u16(doc, "count", count, err)) return false;
    const Json* items = need_array(doc, "items", err);
    if (items == nullptr) return false;
    if (items->array.size() != count) {
        return fail(err, "f452 items length does not match 'count'");
    }
    body.clear();
    put_u16(body, count);
    for (std::size_t i = 0; i < items->array.size(); ++i) {
        const Json& item = items->array[i];
        if (item.type != Json::Type::Object) {
            return fail(err, "f452 items[" + std::to_string(i) +
                                 "] must be a JSON object");
        }
        std::uint8_t market = 0;
        std::uint32_t code_num = 0;
        if (!need_u8(item, "market", market, err) ||
            !need_u32(item, "code_num", code_num, err)) {
            err = "f452 items[" + std::to_string(i) + "]: " + err;
            return false;
        }
        body.push_back(market);
        put_u32(body, code_num);
        if (!put_f32_field(item, "p1", body, err) ||
            !put_f32_field(item, "p2", body, err)) {
            err = "f452 items[" + std::to_string(i) + "]: " + err;
            return false;
        }
    }
    if (body.size() > 0xFFFFu) {
        return fail(err, "f452 body exceeds the 65535-byte limit");
    }
    return true;
}

// ====================================================================== 0x051d
// IndexInfo response.
// Header: <IB6sH> count, market, code, active (13 bytes).
// Then 9 varints, <f> amount, 18 varints, then count records of 3 varints.

const char* const kIndexInfoPreNames[9] = {
    "close", "pre_close_diff", "open_diff", "high_diff", "low_diff",
    "maybe_server_time", "maybe_after_hour", "vol", "maybe_cur_vol"};
const char* const kIndexInfoMidNames[18] = {
    "a", "b", "open_amount", "d", "e", "f", "up_count", "down_count",
    "g", "h", "i", "j", "k", "l", "m", "n", "o", "p"};

bool parse_index_info(const Bytes& /*raw_request*/, const Bytes& body,
                      Json& out, std::string& err) {
    if (body.size() < 13) {
        return fail(err, "IndexInfo body is shorter than its 13-byte header");
    }
    const std::uint32_t count = read_u32(body.data());
    const std::uint8_t market = body[4];
    Cursor cur(body, 13, err);

    Json doc = Json::object_value();
    doc.set("count", Json::int_value(count));
    doc.set("market", Json::int_value(market));
    doc.set("code_hex", Json::string_value(extra_hex(body.data() + 5, 6)));
    doc.set("active", Json::int_value(read_u16(body.data() + 11)));

    Json raw = Json::object_value();
    for (const char* name : kIndexInfoPreNames) {
        std::int64_t value = 0;
        if (!cur.varint(name, raw, value)) return false;
        doc.set(name, Json::int_value(value));
    }
    if (!cur.f32(doc, "amount", "amount")) return false;
    for (const char* name : kIndexInfoMidNames) {
        std::int64_t value = 0;
        if (!cur.varint(name, raw, value)) return false;
        doc.set(name, Json::int_value(value));
    }

    if (static_cast<std::uint64_t>(count) * 3 >
        static_cast<std::uint64_t>(body.size() - cur.pos)) {
        return fail(err, "IndexInfo count " + std::to_string(count) +
                             " exceeds the " + std::to_string(body.size() - cur.pos) +
                             " remaining bytes");
    }
    Json orders = Json::array_value();
    orders.array.reserve(count);
    for (std::size_t i = 0; i < count; ++i) {
        const std::string where = "orders[" + std::to_string(i) + "]";
        Json order = Json::object_value();
        std::int64_t value = 0;
        if (!cur.varint(where + ".price", raw, value)) return false;
        order.set("price", Json::int_value(value));
        if (!cur.varint(where + ".unknown", raw, value)) return false;
        order.set("unknown", Json::int_value(value));
        if (!cur.varint(where + ".vol", raw, value)) return false;
        order.set("vol", Json::int_value(value));
        orders.array.push_back(std::move(order));
    }
    if (cur.pos != body.size()) {
        return fail(err, "IndexInfo body has " +
                             std::to_string(body.size() - cur.pos) + " trailing bytes");
    }
    doc.set("orders", std::move(orders));
    attach_raw_varints(doc, raw);
    out = std::move(doc);
    return true;
}

bool build_index_info(const Bytes& /*raw_request*/, const Json& doc, Bytes& body,
                      std::string& err) {
    if (doc.type != Json::Type::Object) {
        return fail(err, "IndexInfo document must be a JSON object");
    }
    std::uint32_t count = 0;
    std::uint8_t market = 0;
    std::uint16_t active = 0;
    Bytes code;
    if (!need_u32(doc, "count", count, err) ||
        !need_u8(doc, "market", market, err) ||
        !need_hex(doc, "code_hex", 6, code, err) ||
        !need_u16(doc, "active", active, err)) {
        return false;
    }
    body.clear();
    put_u32(body, count);
    body.push_back(market);
    body.insert(body.end(), code.begin(), code.end());
    put_u16(body, active);

    for (const char* name : kIndexInfoPreNames) {
        if (!put_own_varint(doc, name, body, err)) return false;
    }
    if (!put_f32_field(doc, "amount", body, err)) return false;
    for (const char* name : kIndexInfoMidNames) {
        if (!put_own_varint(doc, name, body, err)) return false;
    }

    const Json* orders = need_array(doc, "orders", err);
    if (orders == nullptr) return false;
    if (orders->array.size() != count) {
        return fail(err, "IndexInfo orders length does not match 'count'");
    }
    for (std::size_t i = 0; i < orders->array.size(); ++i) {
        const Json& order = orders->array[i];
        if (order.type != Json::Type::Object) {
            return fail(err, "IndexInfo orders[" + std::to_string(i) +
                                 "] must be a JSON object");
        }
        const std::string where = "orders[" + std::to_string(i) + "]";
        if (!put_varint_at(order, "price", doc, where + ".price", body, err) ||
            !put_varint_at(order, "unknown", doc, where + ".unknown", body, err) ||
            !put_varint_at(order, "vol", doc, where + ".vol", body, err)) {
            err = "IndexInfo " + where + ": " + err;
            return false;
        }
    }
    if (body.size() > 0xFFFFu) {
        return fail(err, "IndexInfo body exceeds the 65535-byte limit");
    }
    return true;
}

struct StandardListsRegistrar {
    StandardListsRegistrar() {
        register_extra_codec(ExtraCodec{0x054b, "quotation.QuotesList",
                                        &parse_quotes_list, &build_quotes_list,
                                        nullptr});
        register_extra_codec(ExtraCodec{0x054c, "quotation.Quotes",
                                        &parse_quotes, &build_quotes, nullptr});
        register_extra_codec(ExtraCodec{0x053e, "quotation.QuotesDetail",
                                        &parse_quotes_detail,
                                        &build_quotes_detail, nullptr});
        register_extra_codec(ExtraCodec{0x0547, "quotation.QuotesEncrypt",
                                        &parse_quotes_encrypt,
                                        &build_quotes_encrypt, nullptr});
        register_extra_codec(ExtraCodec{0x044d, "quotation.List", &parse_list,
                                        &build_list, nullptr});
        register_extra_codec(ExtraCodec{0x0450, "quotation.List2", &parse_list2,
                                        &build_list2, nullptr});
        register_extra_codec(ExtraCodec{0x044e, "quotation.Count", &parse_count,
                                        &build_count, nullptr});
        register_extra_codec(ExtraCodec{0x0452, "quotation.f452", &parse_f452,
                                        &build_f452, nullptr});
        register_extra_codec(ExtraCodec{0x051d, "quotation.IndexInfo",
                                        &parse_index_info, &build_index_info,
                                        nullptr});
    }
};

const StandardListsRegistrar standard_lists_registrar;

}  // namespace
}  // namespace tdx
