// Protocol codecs for the extended-market list / quote / table messages.
//
// parse() receives the decompressed business body (offset 0, without the 2-byte
// msg id) and emits named JSON fields.  build() consumes those fields again and
// assembles the body.  Floating point values are stored twice: as a JSON number
// (for readability) and as the exact little-endian 32-bit wire image in a
// companion *_bits field.  build() prefers the exact bits, so NaN payloads,
// -0.0, infinities and subnormals survive a JSON dump/parse round-trip.

#include "extra_codecs.hpp"

#include <cmath>
#include <cstring>
#include <string>
#include <utility>
#include <vector>

namespace tdx {
namespace {

bool fail(std::string& err, const std::string& message) {
    err = message;
    return false;
}

bool need_body(const Bytes& body, std::size_t need, const char* codec,
               std::string& err) {
    if (body.size() >= need) return true;
    err = std::string(codec) + ": body too short: got " +
          std::to_string(body.size()) + " bytes, need at least " +
          std::to_string(need);
    return false;
}

void put_json_u8(Json& obj, const std::string& key, std::uint8_t v) {
    obj.set(key, Json::int_value(static_cast<std::int64_t>(v)));
}
void put_json_u16(Json& obj, const std::string& key, std::uint16_t v) {
    obj.set(key, Json::int_value(static_cast<std::int64_t>(v)));
}
void put_json_u32(Json& obj, const std::string& key, std::uint32_t v) {
    obj.set(key, Json::int_value(static_cast<std::int64_t>(v)));
}

bool json_uint_value(const Json* v, std::uint64_t limit, std::uint64_t& out) {
    if (!v) return false;
    if (v->type == Json::Type::Int) {
        if (v->integer < 0) return false;
        const auto u = static_cast<std::uint64_t>(v->integer);
        if (u > limit) return false;
        out = u;
        return true;
    }
    if (v->type == Json::Type::Double) {
        if (!std::isfinite(v->number) || v->number < 0.0) return false;
        if (v->number > static_cast<double>(limit)) return false;
        if (std::floor(v->number) != v->number) return false;
        out = static_cast<std::uint64_t>(v->number);
        return true;
    }
    return false;
}

bool uint_field(const Json& obj, const std::string& key, std::uint64_t limit,
                std::uint64_t& out, const std::string& where,
                std::string& err) {
    const Json* v = obj.get(key);
    if (!v) {
        return fail(err, where + ": missing integer field '" + key + "'");
    }
    if (!json_uint_value(v, limit, out)) {
        return fail(err, where + ": field '" + key +
                             "' must be a non-negative integer <= " +
                             std::to_string(limit));
    }
    return true;
}

bool u8_field(const Json& obj, const char* key, std::uint8_t& out,
              const std::string& where, std::string& err) {
    std::uint64_t v = 0;
    if (!uint_field(obj, key, 0xFFu, v, where, err)) return false;
    out = static_cast<std::uint8_t>(v);
    return true;
}
bool u16_field(const Json& obj, const char* key, std::uint16_t& out,
               const std::string& where, std::string& err) {
    std::uint64_t v = 0;
    if (!uint_field(obj, key, 0xFFFFu, v, where, err)) return false;
    out = static_cast<std::uint16_t>(v);
    return true;
}
bool u32_field(const Json& obj, const char* key, std::uint32_t& out,
               const std::string& where, std::string& err) {
    std::uint64_t v = 0;
    if (!uint_field(obj, key, 0xFFFFFFFFu, v, where, err)) return false;
    out = static_cast<std::uint32_t>(v);
    return true;
}

// ----------------------------------------------------------------- float bits

Json float_json_value(std::uint32_t bits) {
    float f = 0.0f;
    std::memcpy(&f, &bits, sizeof(f));
    if (std::isfinite(f)) return Json::double_value(static_cast<double>(f));
    // json_dump() renders non-finite numbers as null; the exact image is kept
    // in the sibling *_bits field.
    return Json::null();
}

void put_float_pair(Json& obj, const std::string& name, std::uint32_t bits) {
    obj.set(name, float_json_value(bits));
    obj.set(name + "_bits", Json::int_value(static_cast<std::int64_t>(bits)));
}

void put_float_array(Json& obj, const std::string& name, const std::uint8_t* p,
                     std::size_t count) {
    Json values = Json::array_value();
    Json bits = Json::array_value();
    values.array.reserve(count);
    bits.array.reserve(count);
    for (std::size_t i = 0; i < count; ++i) {
        const std::uint32_t b = read_u32(p + i * 4);
        values.array.push_back(float_json_value(b));
        bits.array.push_back(Json::int_value(static_cast<std::int64_t>(b)));
    }
    obj.set(name, std::move(values));
    obj.set(name + "_bits", std::move(bits));
}

bool bits_value(const Json* v, std::uint32_t& out) {
    if (!v || v->type != Json::Type::Int) return false;
    if (v->integer < 0 || v->integer > 0xFFFFFFFFLL) return false;
    out = static_cast<std::uint32_t>(v->integer);
    return true;
}

bool append_float_field(const Json& obj, const std::string& name, Bytes& out,
                        const std::string& where, std::string& err) {
    const Json* bits = obj.get(name + "_bits");
    if (bits) {
        std::uint32_t b = 0;
        if (!bits_value(bits, b)) {
            return fail(err, where + ": field '" + name +
                                 "_bits' must be an unsigned 32-bit integer");
        }
        // Normally the exact bits win (NaN payloads, signed zero, ...).  If a
        // caller edited the readable number so that it no longer represents
        // the same float, honor that edit instead of the stale *_bits value.
        const Json* readable = obj.get(name);
        if (readable && readable->type == Json::Type::Int) {
            float bf = 0.0f;
            std::memcpy(&bf, &b, sizeof(bf));
            if (static_cast<double>(readable->integer) !=
                static_cast<double>(bf)) {
                put_f32(out, static_cast<float>(readable->integer));
                return true;
            }
        } else if (readable && readable->type == Json::Type::Double &&
                   std::isfinite(readable->number)) {
            float bf = 0.0f;
            std::memcpy(&bf, &b, sizeof(bf));
            if (readable->number != static_cast<double>(bf)) {
                put_f32(out, static_cast<float>(readable->number));
                return true;
            }
        }
        put_u32(out, b);
        return true;
    }
    const Json* v = obj.get(name);
    if (!v) {
        return fail(err, where + ": missing float field '" + name + "' (or '" +
                             name + "_bits')");
    }
    if (v->type == Json::Type::Int) {
        put_f32(out, static_cast<float>(v->integer));
        return true;
    }
    if (v->type == Json::Type::Double) {
        if (!std::isfinite(v->number)) {
            return fail(err, where + ": non-finite float '" + name +
                                 "' requires '" + name + "_bits'");
        }
        put_f32(out, static_cast<float>(v->number));
        return true;
    }
    return fail(err, where + ": field '" + name + "' must be numeric");
}

bool append_float_array_field(const Json& obj, const std::string& name,
                              std::size_t count, Bytes& out,
                              const std::string& where, std::string& err) {
    const Json* bits = obj.get(name + "_bits");
    if (bits) {
        if (bits->type != Json::Type::Array ||
            bits->array.size() != count) {
            return fail(err, where + ": field '" + name + "_bits' must be an array of " +
                                 std::to_string(count) + " uint32 values");
        }
        const Json* readable = obj.get(name);
        const bool have_readable =
            readable && readable->type == Json::Type::Array &&
            readable->array.size() == count;
        for (std::size_t i = 0; i < count; ++i) {
            std::uint32_t b = 0;
            if (!bits_value(&bits->array[i], b)) {
                return fail(err, where + ": field '" + name + "_bits[" +
                                     std::to_string(i) +
                                     "]' must be an unsigned 32-bit integer");
            }
            if (have_readable) {
                const Json& v = readable->array[i];
                float bf = 0.0f;
                std::memcpy(&bf, &b, sizeof(bf));
                if (v.type == Json::Type::Int &&
                    static_cast<double>(v.integer) !=
                        static_cast<double>(bf)) {
                    put_f32(out, static_cast<float>(v.integer));
                    continue;
                }
                if (v.type == Json::Type::Double &&
                    std::isfinite(v.number) &&
                    v.number != static_cast<double>(bf)) {
                    put_f32(out, static_cast<float>(v.number));
                    continue;
                }
            }
            put_u32(out, b);
        }
        return true;
    }
    const Json* values = obj.get(name);
    if (!values || values->type != Json::Type::Array ||
        values->array.size() != count) {
        return fail(err, where + ": field '" + name + "' must be an array of " +
                             std::to_string(count) + " numbers (or provide '" +
                             name + "_bits')");
    }
    for (std::size_t i = 0; i < count; ++i) {
        const Json& v = values->array[i];
        if (v.type == Json::Type::Int) {
            put_f32(out, static_cast<float>(v.integer));
        } else if (v.type == Json::Type::Double && std::isfinite(v.number)) {
            put_f32(out, static_cast<float>(v.number));
        } else {
            return fail(err, where + ": field '" + name + "[" +
                                 std::to_string(i) + "]' must be a finite number");
        }
    }
    return true;
}

// ------------------------------------------------------------------ text/hex

std::string no_nul_text(const std::uint8_t* p, std::size_t n) {
    std::string s;
    s.reserve(n);
    for (std::size_t i = 0; i < n; ++i) {
        if (p[i] != 0) s.push_back(static_cast<char>(p[i]));
    }
    return s;
}

void put_text_field(Json& obj, const std::string& name, const std::uint8_t* p,
                    std::size_t n) {
    obj.set(name, Json::string_value(no_nul_text(p, n)));
    obj.set(name + "_hex", Json::string_value(extra_hex(p, n)));
}

int hex_digit(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

bool hex_decode_checked(const std::string& s, Bytes& out, std::string& why) {
    if ((s.size() & 1u) != 0) {
        why = "must have an even number of hex digits";
        return false;
    }
    out.clear();
    out.reserve(s.size() / 2);
    for (std::size_t i = 0; i < s.size(); i += 2) {
        const int a = hex_digit(s[i]);
        const int b = hex_digit(s[i + 1]);
        if (a < 0 || b < 0) {
            why = "contains a non-hex character";
            return false;
        }
        out.push_back(static_cast<std::uint8_t>((a << 4) | b));
    }
    return true;
}

bool append_text_field(const Json& obj, const std::string& name,
                       std::size_t width, Bytes& out, const std::string& where,
                       std::string& err) {
    const Json* h = obj.get(name + "_hex");
    if (h) {
        if (h->type != Json::Type::String) {
            return fail(err, where + ": field '" + name +
                                 "_hex' must be a hex string");
        }
        Bytes raw;
        std::string why;
        if (!hex_decode_checked(h->string, raw, why)) {
            return fail(err, where + ": field '" + name + "_hex' " + why);
        }
        if (raw.size() != width) {
            return fail(err, where + ": field '" + name + "_hex' must decode to " +
                                 std::to_string(width) + " bytes, got " +
                                 std::to_string(raw.size()));
        }
        out.insert(out.end(), raw.begin(), raw.end());
        return true;
    }
    const Json* t = obj.get(name);
    if (!t) {
        return fail(err, where + ": missing text field '" + name + "' (or '" +
                             name + "_hex')");
    }
    if (t->type != Json::Type::String) {
        return fail(err, where + ": field '" + name + "' must be a string");
    }
    if (t->string.size() > width) {
        return fail(err, where + ": field '" + name + "' is longer than " +
                             std::to_string(width) + " bytes");
    }
    out.insert(out.end(), t->string.begin(), t->string.end());
    out.resize(out.size() + (width - t->string.size()), 0);
    return true;
}

bool append_text_variable(const Json& obj, const std::string& name, Bytes& out,
                          const std::string& where, std::string& err) {
    const Json* h = obj.get(name + "_hex");
    if (h) {
        if (h->type != Json::Type::String) {
            return fail(err, where + ": field '" + name +
                                 "_hex' must be a hex string");
        }
        Bytes raw;
        std::string why;
        if (!hex_decode_checked(h->string, raw, why)) {
            return fail(err, where + ": field '" + name + "_hex' " + why);
        }
        out.insert(out.end(), raw.begin(), raw.end());
        return true;
    }
    const Json* t = obj.get(name);
    if (!t) {
        return fail(err, where + ": missing text field '" + name + "' (or '" +
                             name + "_hex')");
    }
    if (t->type != Json::Type::String) {
        return fail(err, where + ": field '" + name + "' must be a string");
    }
    out.insert(out.end(), t->string.begin(), t->string.end());
    return true;
}

bool require_array(const Json& obj, const char* key, std::size_t count,
                   const Json*& out, const std::string& where,
                   std::string& err) {
    const Json* a = obj.get(key);
    if (!a || a->type != Json::Type::Array || a->array.size() != count) {
        return fail(err, where + ": field '" + key + "' must be an array of " +
                             std::to_string(count) + " items");
    }
    out = a;
    return true;
}

bool require_object(const Json& j, const std::string& where,
                    std::string& err) {
    if (j.type != Json::Type::Object) {
        return fail(err, where + ": document/item must be a JSON object");
    }
    return true;
}

// -------------------------------------------------------------- 0x23f4 categories

const char* category_type_name(std::uint8_t t) {
    static const char* names[] = {
        "STOCK", "HK", "FUTURES", "FX", "INDEX", "VALUATION", "MONEY",
        "FUND", "MONETARY_FUND", "INDICATOR", "MIRROR", "OPTION", "US",
        "DE", "SG",
    };
    if (t >= 1 && t <= 15) return names[t - 1];
    return "";
}

bool parse_category_list(const Bytes&, const Bytes& body, Json& out,
                         std::string& err) {
    err.clear();
    const char* codec = "ex.CategoryList";
    if (!need_body(body, 2, codec, err)) return false;
    const std::uint16_t count = read_u16(body.data());
    if (!need_body(body, 2 + static_cast<std::size_t>(count) * 64, codec, err)) {
        return false;
    }
    out = Json::object_value();
    put_json_u16(out, "count", count);
    Json items = Json::array_value();
    items.array.reserve(count);
    for (std::size_t i = 0; i < count; ++i) {
        const std::uint8_t* p = body.data() + 2 + i * 64;
        Json c = Json::object_value();
        put_json_u8(c, "goods_type", p[0]);
        c.set("goods_type_name", Json::string_value(category_type_name(p[0])));
        put_text_field(c, "name", p + 1, 32);
        put_json_u8(c, "code", p[33]);
        put_text_field(c, "abbr", p + 34, 30);
        items.array.push_back(std::move(c));
    }
    out.set("categories", std::move(items));
    return true;
}

bool build_category_list(const Bytes&, const Json& doc, Bytes& out,
                         std::string& err) {
    err.clear();
    out.clear();
    const std::string where = "ex.CategoryList";
    if (!require_object(doc, where, err)) return false;
    std::uint64_t count = 0;
    if (!uint_field(doc, "count", 0xFFFFu, count, where, err)) return false;
    const Json* items = nullptr;
    if (!require_array(doc, "categories", static_cast<std::size_t>(count), items,
                       where, err)) {
        return false;
    }
    out.reserve(2 + static_cast<std::size_t>(count) * 64);
    put_u16(out, static_cast<std::uint16_t>(count));
    for (std::size_t i = 0; i < items->array.size(); ++i) {
        const Json& c = items->array[i];
        const std::string at = where + " categories[" + std::to_string(i) + "]";
        if (!require_object(c, at, err)) return false;
        std::uint8_t goods_type = 0, code = 0;
        if (!u8_field(c, "goods_type", goods_type, at, err)) return false;
        out.push_back(goods_type);
        if (!append_text_field(c, "name", 32, out, at, err)) return false;
        if (!u8_field(c, "code", code, at, err)) return false;
        out.push_back(code);
        if (!append_text_field(c, "abbr", 30, out, at, err)) return false;
    }
    return true;
}

// -------------------------------------------------------------- 0x23f0 count

bool parse_count(const Bytes&, const Bytes& body, Json& out,
                 std::string& err) {
    err.clear();
    const char* codec = "ex.Count";
    if (!need_body(body, 31, codec, err)) return false;
    out = Json::object_value();
    put_text_field(out, "market_id", body.data(), 11);
    put_json_u32(out, "u1", read_u32(body.data(), 11));
    put_json_u32(out, "u2", read_u32(body.data(), 15));
    put_json_u32(out, "count", read_u32(body.data(), 19));
    put_json_u32(out, "u4", read_u32(body.data(), 23));
    put_json_u32(out, "u5", read_u32(body.data(), 27));
    return true;
}

bool build_count(const Bytes&, const Json& doc, Bytes& out,
                 std::string& err) {
    err.clear();
    out.clear();
    const std::string where = "ex.Count";
    if (!require_object(doc, where, err)) return false;
    if (!append_text_field(doc, "market_id", 11, out, where, err)) return false;
    const char* names[] = {"u1", "u2", "count", "u4", "u5"};
    for (const char* name : names) {
        std::uint32_t v = 0;
        if (!u32_field(doc, name, v, where, err)) return false;
        put_u32(out, v);
    }
    return true;
}

// -------------------------------------------------------------- 0x23f6 F23F6

bool parse_f23f6(const Bytes&, const Bytes& body, Json& out,
                 std::string& err) {
    err.clear();
    const char* codec = "ex.F23F6";
    if (!need_body(body, 6, codec, err)) return false;
    const std::uint32_t start = read_u32(body.data(), 0);
    const std::uint16_t count = read_u16(body.data() + 4);
    if (!need_body(body, 6 + static_cast<std::size_t>(count) * 34, codec, err)) {
        return false;
    }
    out = Json::object_value();
    put_json_u32(out, "start", start);
    put_json_u16(out, "count", count);
    Json rows = Json::array_value();
    rows.array.reserve(count);
    for (std::size_t i = 0; i < count; ++i) {
        const std::uint8_t* p = body.data() + 6 + i * 34;
        Json r = Json::object_value();
        put_json_u8(r, "a", p[0]);
        put_text_field(r, "b", p + 1, 8);
        put_json_u8(r, "c", p[9]);
        Json words = Json::array_value();
        words.array.reserve(12);
        for (std::size_t j = 0; j < 12; ++j) {
            words.array.push_back(Json::int_value(read_u16(p + 10 + j * 2)));
        }
        r.set("u16s", std::move(words));
        rows.array.push_back(std::move(r));
    }
    out.set("rows", std::move(rows));
    return true;
}

bool build_f23f6(const Bytes&, const Json& doc, Bytes& out,
                 std::string& err) {
    err.clear();
    out.clear();
    const std::string where = "ex.F23F6";
    if (!require_object(doc, where, err)) return false;
    std::uint32_t start = 0;
    std::uint16_t count = 0;
    if (!u32_field(doc, "start", start, where, err)) return false;
    if (!u16_field(doc, "count", count, where, err)) return false;
    const Json* rows = nullptr;
    if (!require_array(doc, "rows", count, rows, where, err)) return false;
    put_u32(out, start);
    put_u16(out, count);
    for (std::size_t i = 0; i < rows->array.size(); ++i) {
        const Json& r = rows->array[i];
        const std::string at = where + " rows[" + std::to_string(i) + "]";
        if (!require_object(r, at, err)) return false;
        std::uint8_t a = 0, c = 0;
        if (!u8_field(r, "a", a, at, err)) return false;
        out.push_back(a);
        if (!append_text_field(r, "b", 8, out, at, err)) return false;
        if (!u8_field(r, "c", c, at, err)) return false;
        out.push_back(c);
        const Json* words = nullptr;
        if (!require_array(r, "u16s", 12, words, at, err)) return false;
        for (std::size_t j = 0; j < words->array.size(); ++j) {
            std::uint64_t v = 0;
            if (!json_uint_value(&words->array[j], 0xFFFFu, v)) {
                return fail(err, at + ": field 'u16s[" + std::to_string(j) +
                                     "]' must be a uint16 value");
            }
            put_u16(out, static_cast<std::uint16_t>(v));
        }
    }
    return true;
}

// -------------------------------------------------------------- 0x2487 F2487

bool parse_f2487(const Bytes&, const Bytes& body, Json& out,
                 std::string& err) {
    err.clear();
    const char* codec = "ex.F2487";
    if (body.size() < 314) {
        err = std::string(codec) + ": body too short: got " +
              std::to_string(body.size()) + " bytes, need exactly 314";
        return false;
    }
    if (body.size() > 314) {
        err = std::string(codec) + ": trailing bytes: got " +
              std::to_string(body.size()) + " bytes, need exactly 314";
        return false;
    }
    const std::uint8_t* p = body.data();
    out = Json::object_value();
    put_json_u8(out, "market", p[0]);
    put_text_field(out, "code", p + 1, 23);
    put_json_u32(out, "active", read_u32(p, 24));
    put_float_pair(out, "pre_close", read_u32(p, 28));
    put_float_pair(out, "open", read_u32(p, 32));
    put_float_pair(out, "high", read_u32(p, 36));
    put_float_pair(out, "low", read_u32(p, 40));
    put_float_pair(out, "close", read_u32(p, 44));
    put_float_pair(out, "u1", read_u32(p, 48));
    put_float_pair(out, "price", read_u32(p, 52));
    put_json_u32(out, "vol", read_u32(p, 56));
    put_json_u32(out, "curr_vol", read_u32(p, 60));
    put_float_pair(out, "amount", read_u32(p, 64));

    Json aux = Json::array_value();
    aux.array.reserve(4);
    for (std::size_t i = 0; i < 4; ++i) {
        aux.array.push_back(Json::int_value(read_u32(p, 68 + i * 4)));
    }
    out.set("aux", std::move(aux));
    put_float_array(out, "extra_stats", p + 84, 20);

    put_json_u16(out, "tail_u16", read_u16(p + 164));
    put_json_u32(out, "tail_u32_1", read_u32(p, 166));
    put_json_u32(out, "tail_u32_2", read_u32(p, 170));
    put_float_array(out, "tail_f24", p + 174, 24);
    put_json_u8(out, "tail_u8", p[270]);
    put_float_array(out, "tail_f10", p + 271, 10);
    put_json_u16(out, "tail_u16_2", read_u16(p + 311));
    put_json_u8(out, "tail_u8_2", p[313]);
    return true;
}

bool build_f2487(const Bytes&, const Json& doc, Bytes& out,
                 std::string& err) {
    err.clear();
    out.clear();
    const std::string where = "ex.F2487";
    if (!require_object(doc, where, err)) return false;
    std::uint8_t market = 0;
    if (!u8_field(doc, "market", market, where, err)) return false;
    out.push_back(market);
    if (!append_text_field(doc, "code", 23, out, where, err)) return false;
    std::uint32_t v = 0;
    if (!u32_field(doc, "active", v, where, err)) return false;
    put_u32(out, v);
    static const char* floats1[] = {"pre_close", "open", "high", "low", "close",
                                    "u1", "price"};
    for (const char* name : floats1) {
        if (!append_float_field(doc, name, out, where, err)) return false;
    }
    if (!u32_field(doc, "vol", v, where, err)) return false;
    put_u32(out, v);
    if (!u32_field(doc, "curr_vol", v, where, err)) return false;
    put_u32(out, v);
    if (!append_float_field(doc, "amount", out, where, err)) return false;

    const Json* aux = nullptr;
    if (!require_array(doc, "aux", 4, aux, where, err)) return false;
    for (std::size_t i = 0; i < aux->array.size(); ++i) {
        std::uint64_t a = 0;
        if (!json_uint_value(&aux->array[i], 0xFFFFFFFFu, a)) {
            return fail(err, where + ": field 'aux[" + std::to_string(i) +
                                 "]' must be a uint32 value");
        }
        put_u32(out, static_cast<std::uint32_t>(a));
    }
    if (!append_float_array_field(doc, "extra_stats", 20, out, where, err)) {
        return false;
    }

    std::uint16_t u16 = 0;
    if (!u16_field(doc, "tail_u16", u16, where, err)) return false;
    put_u16(out, u16);
    if (!u32_field(doc, "tail_u32_1", v, where, err)) return false;
    put_u32(out, v);
    if (!u32_field(doc, "tail_u32_2", v, where, err)) return false;
    put_u32(out, v);
    if (!append_float_array_field(doc, "tail_f24", 24, out, where, err)) {
        return false;
    }
    std::uint8_t b = 0;
    if (!u8_field(doc, "tail_u8", b, where, err)) return false;
    out.push_back(b);
    if (!append_float_array_field(doc, "tail_f10", 10, out, where, err)) {
        return false;
    }
    if (!u16_field(doc, "tail_u16_2", u16, where, err)) return false;
    put_u16(out, u16);
    if (!u8_field(doc, "tail_u8_2", b, where, err)) return false;
    out.push_back(b);
    return true;
}

// -------------------------------------------------------------- 0x2488 f2488

bool parse_f2488(const Bytes&, const Bytes& body, Json& out,
                 std::string& err) {
    err.clear();
    const char* codec = "ex.f2488";
    if (!need_body(body, 38, codec, err)) return false;
    const std::uint16_t count = read_u16(body.data() + 36);
    if (!need_body(body, 38 + static_cast<std::size_t>(count) * 16, codec,
                   err)) {
        return false;
    }
    out = Json::object_value();
    put_json_u8(out, "market", body[0]);
    put_text_field(out, "code", body.data() + 1, 35);
    put_json_u16(out, "count", count);
    Json rows = Json::array_value();
    rows.array.reserve(count);
    for (std::size_t i = 0; i < count; ++i) {
        const std::uint8_t* p = body.data() + 38 + i * 16;
        Json r = Json::object_value();
        put_json_u32(r, "u32", read_u32(p, 0));
        Json words = Json::array_value();
        words.array.reserve(6);
        for (std::size_t j = 0; j < 6; ++j) {
            words.array.push_back(Json::int_value(read_u16(p + 4 + j * 2)));
        }
        r.set("u16s", std::move(words));
        rows.array.push_back(std::move(r));
    }
    out.set("rows", std::move(rows));
    return true;
}

bool build_f2488(const Bytes&, const Json& doc, Bytes& out,
                 std::string& err) {
    err.clear();
    out.clear();
    const std::string where = "ex.f2488";
    if (!require_object(doc, where, err)) return false;
    std::uint8_t market = 0;
    if (!u8_field(doc, "market", market, where, err)) return false;
    out.push_back(market);
    if (!append_text_field(doc, "code", 35, out, where, err)) return false;
    std::uint16_t count = 0;
    if (!u16_field(doc, "count", count, where, err)) return false;
    const Json* rows = nullptr;
    if (!require_array(doc, "rows", count, rows, where, err)) return false;
    put_u16(out, count);
    for (std::size_t i = 0; i < rows->array.size(); ++i) {
        const Json& r = rows->array[i];
        const std::string at = where + " rows[" + std::to_string(i) + "]";
        if (!require_object(r, at, err)) return false;
        std::uint32_t v = 0;
        if (!u32_field(r, "u32", v, at, err)) return false;
        put_u32(out, v);
        const Json* words = nullptr;
        if (!require_array(r, "u16s", 6, words, at, err)) return false;
        for (std::size_t j = 0; j < words->array.size(); ++j) {
            std::uint64_t w = 0;
            if (!json_uint_value(&words->array[j], 0xFFFFu, w)) {
                return fail(err, at + ": field 'u16s[" + std::to_string(j) +
                                     "]' must be a uint16 value");
            }
            put_u16(out, static_cast<std::uint16_t>(w));
        }
    }
    return true;
}

// -------------------------------------------------------------- 0x2562 F2562

// F2562 (ex_quotation/goods.py) and GoodsList (mac_quotation/goods_list.py)
// describe the exact same 0x2562 wire message: identical 10-byte request body
// `<HII` and identical 48-byte response rows.  One codec therefore covers both
// legacy Python classes; both historical field spellings are emitted and
// accepted (market/u, trade_switch/switch, extra[]/code[]).

bool parse_f2562(const Bytes&, const Bytes& body, Json& out,
                 std::string& err) {
    err.clear();
    const char* codec = "ex.F2562";
    if (!need_body(body, 2, codec, err)) return false;
    const std::uint16_t count = read_u16(body.data());
    if (!need_body(body, 2 + static_cast<std::size_t>(count) * 48, codec,
                   err)) {
        return false;
    }
    out = Json::object_value();
    put_json_u16(out, "count", count);
    Json rows = Json::array_value();
    rows.array.reserve(count);
    for (std::size_t i = 0; i < count; ++i) {
        const std::uint8_t* p = body.data() + 2 + i * 48;
        Json r = Json::object_value();
        put_json_u16(r, "category", read_u16(p));
        put_text_field(r, "name", p + 2, 23);
        const std::uint16_t market = read_u16(p + 25);
        put_json_u16(r, "market", market);
        put_json_u16(r, "u", market);
        put_json_u32(r, "index", read_u32(p, 27));
        const std::uint8_t sw = p[31];
        put_json_u8(r, "trade_switch", sw);
        put_json_u8(r, "switch", sw);
        const std::uint32_t pre_bits = read_u32(p, 32);
        const std::uint32_t u3_bits = read_u32(p, 36);
        const std::uint32_t u4_bits = read_u32(p, 40);
        const std::uint16_t u5 = read_u16(p + 44);
        const std::uint16_t u6 = read_u16(p + 46);
        put_float_pair(r, "pre_close", pre_bits);
        put_float_pair(r, "u3", u3_bits);
        put_float_pair(r, "u4", u4_bits);
        put_json_u16(r, "u5", u5);
        put_json_u16(r, "u6", u6);

        // Old F2562 spelling: extra = [u3, u4, u5, u6].
        Json extra = Json::array_value();
        extra.array.push_back(float_json_value(u3_bits));
        extra.array.push_back(float_json_value(u4_bits));
        extra.array.push_back(Json::int_value(u5));
        extra.array.push_back(Json::int_value(u6));
        r.set("extra", std::move(extra));
        // Old mac GoodsList spelling: code = [v1,v2,v3,c1,c2].
        Json code = Json::array_value();
        code.array.push_back(float_json_value(pre_bits));
        code.array.push_back(float_json_value(u3_bits));
        code.array.push_back(float_json_value(u4_bits));
        code.array.push_back(Json::int_value(u5));
        code.array.push_back(Json::int_value(u6));
        r.set("code", std::move(code));

        rows.array.push_back(std::move(r));
    }
    out.set("rows", std::move(rows));
    return true;
}

bool u16_field_alias(const Json& obj, const char* key, const char* alias,
                     std::uint16_t& out, const std::string& where,
                     std::string& err) {
    if (obj.get(key)) return u16_field(obj, key, out, where, err);
    if (obj.get(alias)) return u16_field(obj, alias, out, where, err);
    return fail(err, where + ": missing integer field '" + std::string(key) +
                         "' (or '" + alias + "')");
}

bool u8_field_alias(const Json& obj, const char* key, const char* alias,
                    std::uint8_t& out, const std::string& where,
                    std::string& err) {
    if (obj.get(key)) return u8_field(obj, key, out, where, err);
    if (obj.get(alias)) return u8_field(obj, alias, out, where, err);
    return fail(err, where + ": missing integer field '" + std::string(key) +
                         "' (or '" + alias + "')");
}

bool build_f2562(const Bytes&, const Json& doc, Bytes& out,
                 std::string& err) {
    err.clear();
    out.clear();
    const std::string where = "ex.F2562";
    if (!require_object(doc, where, err)) return false;
    std::uint16_t count = 0;
    if (!u16_field(doc, "count", count, where, err)) return false;
    const Json* rows = nullptr;
    if (!require_array(doc, "rows", count, rows, where, err)) return false;
    put_u16(out, count);
    for (std::size_t i = 0; i < rows->array.size(); ++i) {
        const Json& r = rows->array[i];
        const std::string at = where + " rows[" + std::to_string(i) + "]";
        if (!require_object(r, at, err)) return false;
        std::uint16_t category = 0, market = 0;
        std::uint32_t index = 0;
        std::uint8_t sw = 0;
        if (!u16_field(r, "category", category, at, err)) return false;
        put_u16(out, category);
        if (!append_text_field(r, "name", 23, out, at, err)) return false;
        if (!u16_field_alias(r, "market", "u", market, at, err)) return false;
        put_u16(out, market);
        if (!u32_field(r, "index", index, at, err)) return false;
        put_u32(out, index);
        if (!u8_field_alias(r, "trade_switch", "switch", sw, at, err)) {
            return false;
        }
        out.push_back(sw);
        if (!append_float_field(r, "pre_close", out, at, err)) return false;
        if (!append_float_field(r, "u3", out, at, err)) return false;
        if (!append_float_field(r, "u4", out, at, err)) return false;
        std::uint16_t u5 = 0, u6 = 0;
        if (!u16_field(r, "u5", u5, at, err)) return false;
        put_u16(out, u5);
        if (!u16_field(r, "u6", u6, at, err)) return false;
        put_u16(out, u6);
    }
    return true;
}

// -------------------------------------------------------------- 0x23f5 List

bool parse_list(const Bytes&, const Bytes& body, Json& out,
                std::string& err) {
    err.clear();
    const char* codec = "ex.List";
    if (!need_body(body, 6, codec, err)) return false;
    const std::uint32_t start = read_u32(body.data(), 0);
    const std::uint16_t count = read_u16(body.data() + 4);
    if (!need_body(body, 6 + static_cast<std::size_t>(count) * 64, codec,
                   err)) {
        return false;
    }
    out = Json::object_value();
    put_json_u32(out, "start", start);
    put_json_u16(out, "count", count);
    Json instruments = Json::array_value();
    instruments.array.reserve(count);
    for (std::size_t i = 0; i < count; ++i) {
        const std::uint8_t* p = body.data() + 6 + i * 64;
        Json r = Json::object_value();
        put_json_u8(r, "market", p[0]);
        put_json_u8(r, "category", p[1]);
        put_json_u8(r, "u3", p[2]);
        put_json_u16(r, "u4", read_u16(p + 3));
        put_text_field(r, "code", p + 5, 9);
        put_text_field(r, "name", p + 14, 26);
        put_float_pair(r, "u5", read_u32(p, 40));
        put_float_pair(r, "u6", read_u32(p, 44));
        for (std::size_t j = 0; j < 8; ++j) {
            put_json_u16(r, "u" + std::to_string(7 + j),
                         read_u16(p + 48 + j * 2));
        }
        // Old List parser exposed this positional `desc` array as well.
        Json desc = Json::array_value();
        desc.array.push_back(Json::int_value(p[2]));
        desc.array.push_back(Json::int_value(read_u16(p + 3)));
        desc.array.push_back(float_json_value(read_u32(p, 40)));
        desc.array.push_back(float_json_value(read_u32(p, 44)));
        for (std::size_t j = 0; j < 8; ++j) {
            desc.array.push_back(Json::int_value(read_u16(p + 48 + j * 2)));
        }
        r.set("desc", std::move(desc));
        instruments.array.push_back(std::move(r));
    }
    out.set("instruments", std::move(instruments));
    return true;
}

bool build_list(const Bytes&, const Json& doc, Bytes& out,
                std::string& err) {
    err.clear();
    out.clear();
    const std::string where = "ex.List";
    if (!require_object(doc, where, err)) return false;
    std::uint32_t start = 0;
    std::uint16_t count = 0;
    if (!u32_field(doc, "start", start, where, err)) return false;
    if (!u16_field(doc, "count", count, where, err)) return false;
    const Json* rows = nullptr;
    if (!require_array(doc, "instruments", count, rows, where, err)) return false;
    put_u32(out, start);
    put_u16(out, count);
    for (std::size_t i = 0; i < rows->array.size(); ++i) {
        const Json& r = rows->array[i];
        const std::string at = where + " instruments[" + std::to_string(i) + "]";
        if (!require_object(r, at, err)) return false;
        std::uint8_t market = 0, category = 0, u3 = 0;
        if (!u8_field(r, "market", market, at, err)) return false;
        out.push_back(market);
        if (!u8_field(r, "category", category, at, err)) return false;
        out.push_back(category);
        if (!u8_field(r, "u3", u3, at, err)) return false;
        out.push_back(u3);
        std::uint16_t u16 = 0;
        if (!u16_field(r, "u4", u16, at, err)) return false;
        put_u16(out, u16);
        if (!append_text_field(r, "code", 9, out, at, err)) return false;
        if (!append_text_field(r, "name", 26, out, at, err)) return false;
        if (!append_float_field(r, "u5", out, at, err)) return false;
        if (!append_float_field(r, "u6", out, at, err)) return false;
        for (std::size_t j = 0; j < 8; ++j) {
            const std::string name = "u" + std::to_string(7 + j);
            if (!u16_field(r, name.c_str(), u16, at, err)) return false;
            put_u16(out, u16);
        }
    }
    return true;
}

// -------------------------------------------------------- 0x248a / 0x23fb / 0x2484 quotes

// Parse one unpack_futures() record (code_len is 23 for Quotes/Quotes2/
// QuotesList and 9 for QuotesSingle).
void parse_quote_record(const std::uint8_t* p, std::size_t code_len, Json& out) {
    out = Json::object_value();
    put_json_u8(out, "market", p[0]);
    put_text_field(out, "code", p + 1, code_len);

    const std::size_t b1 = 1 + code_len;
    put_json_u32(out, "active", read_u32(p, b1 + 0));
    put_float_pair(out, "pre_close", read_u32(p, b1 + 4));
    put_float_pair(out, "open", read_u32(p, b1 + 8));
    put_float_pair(out, "high", read_u32(p, b1 + 12));
    put_float_pair(out, "low", read_u32(p, b1 + 16));
    put_float_pair(out, "close", read_u32(p, b1 + 20));
    put_json_u32(out, "open_position", read_u32(p, b1 + 24));
    put_json_u32(out, "add_position", read_u32(p, b1 + 28));
    put_json_u32(out, "vol", read_u32(p, b1 + 32));
    put_json_u32(out, "curr_vol", read_u32(p, b1 + 36));
    put_float_pair(out, "amount", read_u32(p, b1 + 40));
    put_json_u32(out, "in_vol", read_u32(p, b1 + 44));
    put_json_u32(out, "out_vol", read_u32(p, b1 + 48));
    put_json_u32(out, "u14", read_u32(p, b1 + 52));
    put_json_u32(out, "hold_position", read_u32(p, b1 + 56));

    const std::size_t h = 61 + code_len;
    Json handicap = Json::object_value();
    Json bids = Json::array_value();
    Json asks = Json::array_value();
    bids.array.reserve(5);
    asks.array.reserve(5);
    for (std::size_t j = 0; j < 5; ++j) {
        Json b = Json::object_value();
        put_float_pair(b, "price", read_u32(p, h + j * 4));
        put_json_u32(b, "vol", read_u32(p, h + 20 + j * 4));
        bids.array.push_back(std::move(b));
        Json a = Json::object_value();
        put_float_pair(a, "price", read_u32(p, h + 40 + j * 4));
        put_json_u32(a, "vol", read_u32(p, h + 60 + j * 4));
        asks.array.push_back(std::move(a));
    }
    handicap.set("bids", std::move(bids));
    handicap.set("asks", std::move(asks));
    out.set("handicap", std::move(handicap));

    const std::size_t t = 141 + code_len;
    put_json_u16(out, "u1", read_u16(p + t + 0));
    put_float_pair(out, "settlement", read_u32(p, t + 2));
    put_json_u32(out, "u2", read_u32(p, t + 6));
    put_float_pair(out, "avg", read_u32(p, t + 10));
    put_float_pair(out, "pre_settlement", read_u32(p, t + 14));
    Json u3 = Json::array_value();
    u3.array.reserve(4);
    for (std::size_t j = 0; j < 4; ++j) {
        u3.array.push_back(Json::int_value(read_u32(p, t + 18 + j * 4)));
    }
    out.set("u3", std::move(u3));
    put_float_pair(out, "pre_close_tail", read_u32(p, t + 34));

    const std::size_t s = 179 + code_len;
    put_text_field(out, "s1", p + s + 0, 12);
    put_float_pair(out, "pre_vol", read_u32(p, s + 12));
    put_float_pair(out, "u7", read_u32(p, s + 16));
    put_text_field(out, "s2", p + s + 20, 12);
    put_float_pair(out, "u8", read_u32(p, s + 32));
    put_float_pair(out, "day3_raise", read_u32(p, s + 36));
    put_text_field(out, "s3", p + s + 40, 25);
    put_float_pair(out, "settlement2", read_u32(p, s + 65));
    const std::uint32_t date_raw = read_u32(p, s + 69);
    put_json_u32(out, "date_raw", date_raw);
    put_json_u32(out, "u9", read_u32(p, s + 73));
    put_float_pair(out, "raise_speed", read_u32(p, s + 77));
    put_float_pair(out, "u10", read_u32(p, s + 81));
    put_text_field(out, "s4", p + s + 85, 24);
    put_json_u16(out, "u11", read_u16(p + s + 109));
    put_json_u8(out, "u12", p[s + 111]);
    // Old unpack_futures() substituted 1900-01-01 when date_raw carried no date.
    std::string date_text;
    if (date_raw / 10000u == 0) {
        date_text = "1900-01-01";
    } else {
        date_text = extra_date_from_yyyymmdd(date_raw);
    }
    out.set("date", Json::string_value(date_text));
}

bool append_quote_record(const Json& r, std::size_t code_len, Bytes& out,
                         const std::string& where, std::string& err) {
    if (!require_object(r, where, err)) return false;
    std::uint8_t market = 0;
    if (!u8_field(r, "market", market, where, err)) return false;
    out.push_back(market);
    if (!append_text_field(r, "code", code_len, out, where, err)) return false;
    std::uint32_t v = 0;
    if (!u32_field(r, "active", v, where, err)) return false;
    put_u32(out, v);
    static const char* first_floats[] = {"pre_close", "open", "high", "low",
                                         "close"};
    for (const char* name : first_floats) {
        if (!append_float_field(r, name, out, where, err)) return false;
    }
    if (!u32_field(r, "open_position", v, where, err)) return false;
    put_u32(out, v);
    if (!u32_field(r, "add_position", v, where, err)) return false;
    put_u32(out, v);
    if (!u32_field(r, "vol", v, where, err)) return false;
    put_u32(out, v);
    if (!u32_field(r, "curr_vol", v, where, err)) return false;
    put_u32(out, v);
    if (!append_float_field(r, "amount", out, where, err)) return false;
    if (!u32_field(r, "in_vol", v, where, err)) return false;
    put_u32(out, v);
    if (!u32_field(r, "out_vol", v, where, err)) return false;
    put_u32(out, v);
    if (!u32_field(r, "u14", v, where, err)) return false;
    put_u32(out, v);
    if (!u32_field(r, "hold_position", v, where, err)) return false;
    put_u32(out, v);

    const Json* handicap = r.get("handicap");
    if (!handicap || handicap->type != Json::Type::Object) {
        return fail(err, where + ": missing object field 'handicap'");
    }
    const Json* bids = nullptr;
    const Json* asks = nullptr;
    if (!require_array(*handicap, "bids", 5, bids, where + ".handicap", err)) {
        return false;
    }
    if (!require_array(*handicap, "asks", 5, asks, where + ".handicap", err)) {
        return false;
    }
    for (std::size_t j = 0; j < 5; ++j) {
        const std::string at = where + ".handicap.bids[" + std::to_string(j) + "]";
        if (!require_object(bids->array[j], at, err)) return false;
        if (!append_float_field(bids->array[j], "price", out, at, err)) {
            return false;
        }
    }
    for (std::size_t j = 0; j < 5; ++j) {
        const std::string at = where + ".handicap.bids[" + std::to_string(j) + "]";
        if (!u32_field(bids->array[j], "vol", v, at, err)) return false;
        put_u32(out, v);
    }
    for (std::size_t j = 0; j < 5; ++j) {
        const std::string at = where + ".handicap.asks[" + std::to_string(j) + "]";
        if (!require_object(asks->array[j], at, err)) return false;
        if (!append_float_field(asks->array[j], "price", out, at, err)) {
            return false;
        }
    }
    for (std::size_t j = 0; j < 5; ++j) {
        const std::string at = where + ".handicap.asks[" + std::to_string(j) + "]";
        if (!u32_field(asks->array[j], "vol", v, at, err)) return false;
        put_u32(out, v);
    }

    std::uint16_t u16 = 0;
    if (!u16_field(r, "u1", u16, where, err)) return false;
    put_u16(out, u16);
    if (!append_float_field(r, "settlement", out, where, err)) return false;
    if (!u32_field(r, "u2", v, where, err)) return false;
    put_u32(out, v);
    if (!append_float_field(r, "avg", out, where, err)) return false;
    if (!append_float_field(r, "pre_settlement", out, where, err)) return false;
    const Json* u3 = nullptr;
    if (!require_array(r, "u3", 4, u3, where, err)) return false;
    for (std::size_t j = 0; j < u3->array.size(); ++j) {
        std::uint64_t w = 0;
        if (!json_uint_value(&u3->array[j], 0xFFFFFFFFu, w)) {
            return fail(err, where + ": field 'u3[" + std::to_string(j) +
                                 "]' must be a uint32 value");
        }
        put_u32(out, static_cast<std::uint32_t>(w));
    }
    if (!append_float_field(r, "pre_close_tail", out, where, err)) return false;

    if (!append_text_field(r, "s1", 12, out, where, err)) return false;
    if (!append_float_field(r, "pre_vol", out, where, err)) return false;
    if (!append_float_field(r, "u7", out, where, err)) return false;
    if (!append_text_field(r, "s2", 12, out, where, err)) return false;
    if (!append_float_field(r, "u8", out, where, err)) return false;
    if (!append_float_field(r, "day3_raise", out, where, err)) return false;
    if (!append_text_field(r, "s3", 25, out, where, err)) return false;
    if (!append_float_field(r, "settlement2", out, where, err)) return false;
    if (!u32_field(r, "date_raw", v, where, err)) return false;
    put_u32(out, v);
    if (!u32_field(r, "u9", v, where, err)) return false;
    put_u32(out, v);
    if (!append_float_field(r, "raise_speed", out, where, err)) return false;
    if (!append_float_field(r, "u10", out, where, err)) return false;
    if (!append_text_field(r, "s4", 24, out, where, err)) return false;
    if (!u16_field(r, "u11", u16, where, err)) return false;
    put_u16(out, u16);
    if (!u8_field(r, "u12", market, where, err)) return false;
    out.push_back(market);
    return true;
}

bool parse_quotes_common(const Bytes& body, const char* codec, Json& out,
                         std::string& err) {
    err.clear();
    if (!need_body(body, 10, codec, err)) return false;
    const std::uint32_t u = read_u32(body.data(), 0);
    const std::uint32_t unknown = read_u32(body.data(), 4);
    const std::uint16_t count = read_u16(body.data() + 8);
    if (!need_body(body, 10 + static_cast<std::size_t>(count) * 314, codec,
                   err)) {
        return false;
    }
    out = Json::object_value();
    put_json_u32(out, "u", u);
    put_json_u32(out, "unknown", unknown);
    put_json_u16(out, "count", count);
    Json quotes = Json::array_value();
    quotes.array.reserve(count);
    for (std::size_t i = 0; i < count; ++i) {
        Json q;
        parse_quote_record(body.data() + 10 + i * 314, 23, q);
        quotes.array.push_back(std::move(q));
    }
    out.set("quotes", std::move(quotes));
    return true;
}

bool build_quotes_common(const Json& doc, const char* codec, Bytes& out,
                         std::string& err) {
    err.clear();
    out.clear();
    const std::string where = codec;
    if (!require_object(doc, where, err)) return false;
    std::uint32_t u = 0, unknown = 0;
    std::uint16_t count = 0;
    if (!u32_field(doc, "u", u, where, err)) return false;
    if (!u32_field(doc, "unknown", unknown, where, err)) return false;
    if (!u16_field(doc, "count", count, where, err)) return false;
    const Json* quotes = nullptr;
    if (!require_array(doc, "quotes", count, quotes, where, err)) return false;
    put_u32(out, u);
    put_u32(out, unknown);
    put_u16(out, count);
    for (std::size_t i = 0; i < quotes->array.size(); ++i) {
        const std::string at = where + " quotes[" + std::to_string(i) + "]";
        if (!append_quote_record(quotes->array[i], 23, out, at, err)) {
            return false;
        }
    }
    return true;
}

bool parse_quotes(const Bytes& raw, const Bytes& body, Json& out,
                  std::string& err) {
    (void)raw;
    return parse_quotes_common(body, "ex.Quotes", out, err);
}
bool parse_quotes2(const Bytes& raw, const Bytes& body, Json& out,
                   std::string& err) {
    (void)raw;
    return parse_quotes_common(body, "ex.Quotes2", out, err);
}
bool parse_quotes_list(const Bytes& raw, const Bytes& body, Json& out,
                       std::string& err) {
    (void)raw;
    return parse_quotes_common(body, "ex.QuotesList", out, err);
}
bool build_quotes(const Bytes&, const Json& doc, Bytes& out,
                  std::string& err) {
    return build_quotes_common(doc, "ex.Quotes", out, err);
}
bool build_quotes2(const Bytes&, const Json& doc, Bytes& out,
                   std::string& err) {
    return build_quotes_common(doc, "ex.Quotes2", out, err);
}
bool build_quotes_list(const Bytes&, const Json& doc, Bytes& out,
                       std::string& err) {
    return build_quotes_common(doc, "ex.QuotesList", out, err);
}

// -------------------------------------------------------- 0x23fa QuotesSingle

bool parse_quotes_single(const Bytes&, const Bytes& body, Json& out,
                         std::string& err) {
    err.clear();
    const char* codec = "ex.QuotesSingle";
    if (!need_body(body, 300, codec, err)) return false;
    parse_quote_record(body.data(), 9, out);
    return true;
}

bool build_quotes_single(const Bytes&, const Json& doc, Bytes& out,
                         std::string& err) {
    err.clear();
    out.clear();
    if (!append_quote_record(doc, 9, out, "ex.QuotesSingle", err)) {
        return false;
    }
    if (out.size() != 300) {
        return fail(err, "ex.QuotesSingle: assembled body has unexpected size " +
                             std::to_string(out.size()) + " (expected 300)");
    }
    return true;
}

// -------------------------------------------------------- 0x2422 / 0x2423 table

// The legacy parser unpacked '<HBB' from data[32:35] (three bytes), which
// always raised before it could return.  The offsets documented in that
// parser indicate the intended layout: 32 reserved bytes, category u16 @32,
// flag u8 @34, start u32 @35, then a 16-byte server echo and padding up to
// count/ctx_len @161/@165 and the context bytes from @169 to the body end.
// We implement that intended layout and keep the opaque spans as named hex.

bool parse_table(const Bytes&, const Bytes& body, Json& out,
                 std::string& err) {
    err.clear();
    const char* codec = "ex.Table";
    if (!need_body(body, 169, codec, err)) return false;
    const std::uint8_t* p = body.data();
    out = Json::object_value();
    out.set("reserved_header_hex",
            Json::string_value(extra_hex(p, 32)));
    put_json_u16(out, "category", read_u16(p + 32));
    put_json_u8(out, "flag", p[34]);
    put_json_u32(out, "start", read_u32(p, 35));
    // Legacy named the first byte of `start` tail_byte; keep it as a read-only
    // alias (build derives it from start).
    put_json_u8(out, "tail_byte", p[35]);
    out.set("server_echo_hex",
            Json::string_value(extra_hex(p + 39, 16)));
    out.set("padding_hex", Json::string_value(extra_hex(p + 55, 106)));
    put_json_u8(out, "flag2", p[116]);
    put_json_u32(out, "count", read_u32(p, 161));
    put_json_u32(out, "ctx_len", read_u32(p, 165));
    const std::size_t ctx_bytes = body.size() - 169;
    out.set("ctx_hex", Json::string_value(extra_hex(p + 169, ctx_bytes)));
    out.set("ctx", Json::string_value(no_nul_text(p + 169, ctx_bytes)));
    return true;
}

bool build_table(const Bytes&, const Json& doc, Bytes& out,
                 std::string& err) {
    err.clear();
    out.clear();
    const std::string where = "ex.Table";
    if (!require_object(doc, where, err)) return false;

    const Json* header = doc.get("reserved_header_hex");
    if (!header || header->type != Json::Type::String) {
        return fail(err, where + ": missing hex string field 'reserved_header_hex'");
    }
    Bytes raw;
    std::string why;
    if (!hex_decode_checked(header->string, raw, why) || raw.size() != 32) {
        return fail(err, where +
                             ": field 'reserved_header_hex' must be 64 hex digits (32 bytes)");
    }
    out.insert(out.end(), raw.begin(), raw.end());

    std::uint16_t category = 0;
    if (!u16_field(doc, "category", category, where, err)) return false;
    put_u16(out, category);
    std::uint8_t flag = 0;
    if (!u8_field(doc, "flag", flag, where, err)) return false;
    out.push_back(flag);
    std::uint32_t start = 0;
    if (!u32_field(doc, "start", start, where, err)) return false;
    put_u32(out, start);

    const Json* echo = doc.get("server_echo_hex");
    if (!echo || echo->type != Json::Type::String) {
        return fail(err, where + ": missing hex string field 'server_echo_hex'");
    }
    if (!hex_decode_checked(echo->string, raw, why) || raw.size() != 16) {
        return fail(err, where +
                             ": field 'server_echo_hex' must be 32 hex digits (16 bytes)");
    }
    out.insert(out.end(), raw.begin(), raw.end());

    const Json* padding = doc.get("padding_hex");
    if (!padding || padding->type != Json::Type::String) {
        return fail(err, where + ": missing hex string field 'padding_hex'");
    }
    if (!hex_decode_checked(padding->string, raw, why) || raw.size() != 106) {
        return fail(err, where +
                             ": field 'padding_hex' must be 212 hex digits (106 bytes)");
    }
    if (doc.get("flag2")) {
        std::uint8_t flag2 = 0;
        if (!u8_field(doc, "flag2", flag2, where, err)) return false;
        raw[116 - 55] = flag2;
    }
    out.insert(out.end(), raw.begin(), raw.end());

    std::uint32_t count = 0, ctx_len = 0;
    if (!u32_field(doc, "count", count, where, err)) return false;
    put_u32(out, count);
    if (!u32_field(doc, "ctx_len", ctx_len, where, err)) return false;
    put_u32(out, ctx_len);
    if (!append_text_variable(doc, "ctx", out, where, err)) return false;
    return true;
}

// ------------------------------------------------------------------ registry

struct ExListsRegistrar {
    ExListsRegistrar() {
        register_extra_codec({0x23f4, "ex.CategoryList", parse_category_list,
                              build_category_list, nullptr});
        register_extra_codec(
            {0x23f0, "ex.Count", parse_count, build_count, nullptr});
        register_extra_codec(
            {0x23f6, "ex.F23F6", parse_f23f6, build_f23f6, nullptr});
        register_extra_codec(
            {0x2487, "ex.F2487", parse_f2487, build_f2487, nullptr});
        register_extra_codec(
            {0x2488, "ex.f2488", parse_f2488, build_f2488, nullptr});
        register_extra_codec(
            {0x2562, "ex.F2562", parse_f2562, build_f2562, nullptr});
        register_extra_codec(
            {0x23f5, "ex.List", parse_list, build_list, nullptr});
        register_extra_codec(
            {0x248a, "ex.Quotes", parse_quotes, build_quotes, nullptr});
        register_extra_codec(
            {0x23fb, "ex.Quotes2", parse_quotes2, build_quotes2, nullptr});
        register_extra_codec(
            {0x2484, "ex.QuotesList", parse_quotes_list, build_quotes_list,
             nullptr});
        register_extra_codec({0x23fa, "ex.QuotesSingle", parse_quotes_single,
                              build_quotes_single, nullptr});
        register_extra_codec(
            {0x2422, "ex.Table", parse_table, build_table, nullptr});
        register_extra_codec(
            {0x2423, "ex.TableDetail", parse_table, build_table, nullptr});
    }
};

ExListsRegistrar g_ex_lists_registrar;

}  // namespace
}  // namespace tdx
