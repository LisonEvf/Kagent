#include "extra_codecs.hpp"

#include <cmath>
#include <cstdio>
#include <cstring>
#include <string>
#include <utility>
#include <vector>

namespace tdx {
namespace {

// ---------------------------------------------------------------------------
// Small helpers shared by the six MAC quotation codecs.
//
// The legacy Python parsers unpack float32 values as Python floats (which are
// doubles), remember them as ordinary named fields, and never inspect the wire
// representation again.  A JSON number cannot faithfully carry NaN, +/-inf or
// the sign of -0.0, so every float is emitted twice: the readable value under
// its original name and the exact IEEE-754 bit pattern under "<name>_bits".
// build() prefers the bit-pattern field, which guarantees an exact roundtrip.
//
// Text fields are fixed-width GBK byte strings on the wire.  They are emitted
// as both the stripped legacy value ("name", "code", ...) and as the complete
// fixed-width hex field ("name_hex", "code_hex", ...).  build() prefers the
// hex field so trailing NUL padding and arbitrary bytes survive a roundtrip.
// ---------------------------------------------------------------------------

bool fail(std::string& err, const std::string& message) {
    err = message;
    return false;
}

std::string hex_slice(const std::uint8_t* p, std::size_t n) {
    return to_hex(p, n);
}

std::string strip_trailing_nul(const std::uint8_t* p, std::size_t n) {
    while (n > 0 && p[n - 1] == 0) --n;
    return std::string(reinterpret_cast<const char*>(p), n);
}

std::string strip_all_nul(const std::uint8_t* p, std::size_t n) {
    std::string s;
    s.reserve(n);
    for (std::size_t i = 0; i < n; ++i) {
        if (p[i] != 0) s.push_back(static_cast<char>(p[i]));
    }
    return s;
}

float f32_from_bits(std::uint32_t bits) {
    float v = 0.0f;
    std::memcpy(&v, &bits, sizeof(v));
    return v;
}

std::uint32_t bits_from_f32(float v) {
    std::uint32_t bits = 0;
    std::memcpy(&bits, &v, sizeof(bits));
    return bits;
}

std::string format_double(double v, int precision) {
    char buf[256];
    if (precision == 2) std::snprintf(buf, sizeof(buf), "%.2f", v);
    else std::snprintf(buf, sizeof(buf), "%.1f", v);
    return std::string(buf);
}

std::string hms_from_seconds(std::uint32_t seconds) {
    char buf[64];
    const unsigned h = static_cast<unsigned>(seconds / 3600u);
    const unsigned m = static_cast<unsigned>((seconds % 3600u) / 60u);
    const unsigned s = static_cast<unsigned>(seconds % 60u);
    std::snprintf(buf, sizeof(buf), "%02u:%02u:%02u", h, m, s);
    return std::string(buf);
}

std::string hms_from_minutes(std::uint16_t minutes, bool wrap_day) {
    unsigned h = static_cast<unsigned>(minutes / 60u);
    if (wrap_day) h %= 24u;
    const unsigned m = static_cast<unsigned>(minutes % 60u);
    char buf[32];
    std::snprintf(buf, sizeof(buf), "%02u:%02u:00", h, m);
    return std::string(buf);
}

std::string date_from_ymd(std::uint32_t ymd) {
    char buf[32];
    std::snprintf(buf, sizeof(buf), "%04u-%02u-%02u",
                  static_cast<unsigned>(ymd / 10000u),
                  static_cast<unsigned>((ymd % 10000u) / 100u),
                  static_cast<unsigned>(ymd % 100u));
    return std::string(buf);
}

bool parse_iso_date(const std::string& s, std::uint32_t& ymd) {
    unsigned y = 0, m = 0, d = 0;
    if (std::sscanf(s.c_str(), "%u-%u-%u", &y, &m, &d) != 3) return false;
    if (y > 9999 || m > 12 || d > 31) return false;
    ymd = static_cast<std::uint32_t>(y * 10000u + m * 100u + d);
    return true;
}

std::string datetime_from_raw(std::uint32_t date_raw, std::uint32_t time_raw) {
    char buf[64];
    std::snprintf(buf, sizeof(buf), "%04u-%02u-%02u %02u:%02u:%02u",
                  static_cast<unsigned>(date_raw / 10000u),
                  static_cast<unsigned>((date_raw % 10000u) / 100u),
                  static_cast<unsigned>(date_raw % 100u),
                  static_cast<unsigned>(time_raw / 10000u),
                  static_cast<unsigned>((time_raw % 10000u) / 100u),
                  static_cast<unsigned>(time_raw % 100u));
    return std::string(buf);
}

unsigned days_in_month(unsigned year, unsigned month) {
    static const unsigned dim[12] = {31, 28, 31, 30, 31, 30,
                                     31, 31, 30, 31, 30, 31};
    if (month < 1 || month > 12) return 31;
    if (month == 2) {
        const bool leap = (year % 4 == 0 && year % 100 != 0) || (year % 400 == 0);
        return leap ? 29 : 28;
    }
    return dim[month - 1];
}

// Mirrors opentdx.utils.help.combine_to_datetime for SymbolBar charts.
// For periods < 4, 7 and 8 an hour in 0..5 belongs to the next trading day.
std::string bar_chart_datetime(std::uint32_t ymd, std::uint32_t time_num, bool shift_day) {
    unsigned year = static_cast<unsigned>(ymd / 10000u);
    unsigned month = static_cast<unsigned>((ymd % 10000u) / 100u);
    unsigned day = static_cast<unsigned>(ymd % 100u);
    const unsigned hour = static_cast<unsigned>(time_num / 3600u);
    const unsigned minute = static_cast<unsigned>((time_num % 3600u) / 60u);
    if (shift_day && hour <= 5) {
        ++day;
        if (day > days_in_month(year, month)) {
            day = 1;
            ++month;
            if (month > 12) {
                month = 1;
                ++year;
            }
        }
    }
    char buf[64];
    std::snprintf(buf, sizeof(buf), "%04u-%02u-%02u %02u:%02u:00",
                  year, month, day, hour, minute);
    return std::string(buf);
}

// ---------------------------------------------------------------------------
// JSON access helpers.  They accept an integer stored either as JSON Int or as
// an integral JSON number, and reject missing/wrong-typed/out-of-range fields.
// ---------------------------------------------------------------------------

bool value_int(const Json& v, const char* what, std::int64_t lo, std::int64_t hi,
               std::int64_t& out, std::string& err) {
    if (v.type == Json::Type::Int) {
        out = v.integer;
    } else if (v.type == Json::Type::Double) {
        const double d = v.number;
        if (!std::isfinite(d) || std::floor(d) != d) {
            return fail(err, std::string("field '") + what + "' must be an integer");
        }
        if (d < static_cast<double>(lo) || d > static_cast<double>(hi)) {
            return fail(err, std::string("field '") + what + "' is out of range");
        }
        out = static_cast<std::int64_t>(d);
    } else {
        return fail(err, std::string("field '") + what + "' must be an integer");
    }
    if (out < lo || out > hi) {
        return fail(err, std::string("field '") + what + "' is out of range");
    }
    return true;
}

bool j_int_range(const Json& obj, const char* key, std::int64_t lo, std::int64_t hi,
                 std::int64_t& out, std::string& err) {
    const Json* v = obj.get(key);
    if (!v) return fail(err, std::string("missing integer field '") + key + "'");
    return value_int(*v, key, lo, hi, out, err);
}

bool j_f32(const Json& obj, const char* key, float& out, std::string& err) {
    const std::string bits_key = std::string(key) + "_bits";
    const Json* bits_json = obj.get(bits_key);
    if (bits_json) {
        std::int64_t raw = 0;
        if (!j_int_range(obj, bits_key.c_str(), 0, 4294967295LL, raw, err)) return false;
        const std::uint32_t bits = static_cast<std::uint32_t>(raw);
        const Json* value_json = obj.get(key);
        if (value_json &&
            (value_json->type == Json::Type::Int || value_json->type == Json::Type::Double)) {
            const double d = value_json->type == Json::Type::Int
                                 ? static_cast<double>(value_json->integer)
                                 : value_json->number;
            const float readable = static_cast<float>(d);
            if (bits_from_f32(readable) == bits) {
                out = readable;
                return true;
            }
            // json_dump writes -0.0 as "-0", which json_parse reads back as the
            // integer 0.  Keep the stored sign bit in that one ambiguous case.
            if (bits == 0x80000000u && readable == 0.0f) {
                out = f32_from_bits(bits);
                return true;
            }
            // A differing ordinary number is a deliberate edit of the named
            // field; honour it rather than the stale cached bit pattern.
            out = readable;
            return true;
        }
        out = f32_from_bits(bits);
        return true;
    }
    const Json* v = obj.get(key);
    if (!v) return fail(err, std::string("missing numeric field '") + key + "'");
    if (v->type == Json::Type::Int) {
        out = static_cast<float>(v->integer);
        return true;
    }
    if (v->type == Json::Type::Double) {
        out = static_cast<float>(v->number);
        return true;
    }
    return fail(err, std::string("field '") + key + "' must be numeric");
}

bool decode_hex_exact(const std::string& s, Bytes& out, std::string& err) {
    auto hx = [](char c) -> int {
        if (c >= '0' && c <= '9') return c - '0';
        if (c >= 'a' && c <= 'f') return c - 'a' + 10;
        if (c >= 'A' && c <= 'F') return c - 'A' + 10;
        return -1;
    };
    if (s.size() % 2 != 0) return fail(err, "hex string has odd length");
    out.assign(s.size() / 2, 0);
    for (std::size_t i = 0; i < out.size(); ++i) {
        const int a = hx(s[2 * i]);
        const int b = hx(s[2 * i + 1]);
        if (a < 0 || b < 0) return fail(err, "hex string contains a non-hex digit");
        out[i] = static_cast<std::uint8_t>((a << 4) | b);
    }
    return true;
}

bool j_fixed_text(const Json& obj, const char* key, std::size_t n, Bytes& out,
                  std::string& err) {
    const std::string hex_key = std::string(key) + "_hex";
    if (const Json* h = obj.get(hex_key)) {
        if (h->type != Json::Type::String) {
            return fail(err, std::string("field '") + hex_key + "' must be a hex string");
        }
        Bytes b;
        if (!decode_hex_exact(h->string, b, err)) {
            err = std::string("field '") + hex_key + "': " + err;
            return false;
        }
        if (b.size() != n) {
            return fail(err, std::string("field '") + hex_key + "' must decode to " +
                                   std::to_string(n) + " bytes");
        }
        out = std::move(b);
        return true;
    }
    const Json* s = obj.get(key);
    if (!s) return fail(err, std::string("missing text field '") + key + "'");
    if (s->type != Json::Type::String) {
        return fail(err, std::string("field '") + key + "' must be a string");
    }
    if (s->string.size() > n) {
        return fail(err, std::string("field '") + key + "' is longer than " +
                               std::to_string(n) + " bytes");
    }
    out.assign(s->string.begin(), s->string.end());
    out.resize(n, 0);
    return true;
}

bool append_text_field(const Json& obj, const char* key, std::size_t n, Bytes& out,
                       std::string& err) {
    Bytes b;
    if (!j_fixed_text(obj, key, n, b, err)) return false;
    out.insert(out.end(), b.begin(), b.end());
    return true;
}

bool append_hex_field(const Json& obj, const char* key, std::size_t n, Bytes& out,
                      std::string& err) {
    const Json* v = obj.get(key);
    if (!v) return fail(err, std::string("missing hex field '") + key + "'");
    if (v->type != Json::Type::String) {
        return fail(err, std::string("field '") + key + "' must be a hex string");
    }
    Bytes b;
    if (!decode_hex_exact(v->string, b, err)) {
        err = std::string("field '") + key + "': " + err;
        return false;
    }
    if (b.size() != n) {
        return fail(err, std::string("field '") + key + "' must decode to " +
                               std::to_string(n) + " bytes");
    }
    out.insert(out.end(), b.begin(), b.end());
    return true;
}

bool append_u8_field(const Json& obj, const char* key, Bytes& out, std::string& err) {
    std::int64_t v = 0;
    if (!j_int_range(obj, key, 0, 255, v, err)) return false;
    out.push_back(static_cast<std::uint8_t>(v));
    return true;
}

bool append_u16_field(const Json& obj, const char* key, Bytes& out, std::string& err) {
    std::int64_t v = 0;
    if (!j_int_range(obj, key, 0, 65535, v, err)) return false;
    put_u16(out, static_cast<std::uint16_t>(v));
    return true;
}

bool append_u32_field(const Json& obj, const char* key, Bytes& out, std::string& err) {
    std::int64_t v = 0;
    if (!j_int_range(obj, key, 0, 4294967295LL, v, err)) return false;
    put_u32(out, static_cast<std::uint32_t>(v));
    return true;
}

bool append_i32_field(const Json& obj, const char* key, Bytes& out, std::string& err) {
    std::int64_t v = 0;
    if (!j_int_range(obj, key, -2147483648LL, 2147483647LL, v, err)) return false;
    put_i32(out, static_cast<std::int32_t>(v));
    return true;
}

bool append_f32_field(const Json& obj, const char* key, Bytes& out, std::string& err) {
    float f = 0.0f;
    if (!j_f32(obj, key, f, err)) return false;
    put_f32(out, f);
    return true;
}

void set_f32_field(Json& obj, const char* key, const std::uint8_t* p) {
    const std::uint32_t bits = read_u32(p);
    const float f = get_f32(p);
    obj.set(key, Json::double_value(static_cast<double>(f)));
    obj.set(std::string(key) + "_bits",
            Json::int_value(static_cast<std::int64_t>(bits)));
}

bool j_f32_array(const Json& obj, const char* key, std::size_t n,
                 std::vector<float>& out, std::string& err) {
    const std::string bits_key = std::string(key) + "_bits";
    if (const Json* arr = obj.get(bits_key)) {
        if (arr->type != Json::Type::Array || arr->array.size() != n) {
            return fail(err, std::string("field '") + bits_key +
                                   "' must be an array of " + std::to_string(n) + " integers");
        }
        out.resize(n);
        for (std::size_t i = 0; i < n; ++i) {
            std::int64_t raw = 0;
            if (!value_int(arr->array[i], bits_key.c_str(), 0, 4294967295LL, raw, err)) {
                return false;
            }
            out[i] = f32_from_bits(static_cast<std::uint32_t>(raw));
        }
        return true;
    }
    const Json* arr = obj.get(key);
    if (!arr) return fail(err, std::string("missing array field '") + key + "'");
    if (arr->type != Json::Type::Array || arr->array.size() != n) {
        return fail(err, std::string("field '") + key + "' must be an array of " +
                               std::to_string(n) + " numbers");
    }
    out.resize(n);
    for (std::size_t i = 0; i < n; ++i) {
        const Json& e = arr->array[i];
        if (e.type == Json::Type::Int) out[i] = static_cast<float>(e.integer);
        else if (e.type == Json::Type::Double) out[i] = static_cast<float>(e.number);
        else {
            return fail(err, std::string("field '") + key +
                                   "' elements must be numeric");
        }
    }
    return true;
}

bool j_u32_array(const Json& obj, const char* key, std::size_t n,
                 std::vector<std::uint32_t>& out, std::string& err) {
    const Json* arr = obj.get(key);
    if (!arr) return fail(err, std::string("missing array field '") + key + "'");
    if (arr->type != Json::Type::Array || arr->array.size() != n) {
        return fail(err, std::string("field '") + key + "' must be an array of " +
                               std::to_string(n) + " integers");
    }
    out.resize(n);
    for (std::size_t i = 0; i < n; ++i) {
        std::int64_t v = 0;
        if (!value_int(arr->array[i], key, 0, 4294967295LL, v, err)) return false;
        out[i] = static_cast<std::uint32_t>(v);
    }
    return true;
}

// ---------------------------------------------------------------------------
// The 120-byte quotation summary tail shared by SymbolBar, SymbolTickChart and
// TickCharts:  struct format "<44sBHf5x2I5ffIf12s2fI".
// ---------------------------------------------------------------------------

// 中文行情名在 TDX 线协议里是 GBK 字节，不是 UTF-8。落 serve.documents 前
// 必须把无效 UTF-8 替换掉，否则 DuckDB 的 VARCHAR 构造会直接报错；
// 原始字节仍保存在 name_hex，重编码响应时优先从 name_hex 还原，因此
// Socket 兼容口对旧客户端仍是逐字节等价的。
std::string utf8_safe_for_json(const std::string& raw) {
    std::string out;
    out.reserve(raw.size());
    for (std::size_t i = 0; i < raw.size();) {
        const unsigned char c = static_cast<unsigned char>(raw[i]);
        std::size_t need = 0;
        if (c < 0x80) need = 0;
        else if ((c & 0xE0) == 0xC0) need = 1;
        else if ((c & 0xF0) == 0xE0) need = 2;
        else if ((c & 0xF8) == 0xF0) need = 3;
        else { out.push_back('?'); ++i; continue; }
        if (need != 0 && i + need >= raw.size()) {
            out.push_back('?');
            ++i;
            continue;
        }
        bool ok = i + need < raw.size() || need == 0;
        for (std::size_t k = 1; ok && k <= need; ++k) {
            const unsigned char cc = static_cast<unsigned char>(raw[i + k]);
            if ((cc & 0xC0) != 0x80) ok = false;
        }
        if (!ok) {
            out.push_back('?');
            ++i;
            continue;
        }
        out.append(raw, i, need + 1);
        i += need + 1;
    }
    return out;
}

void parse_market_tail(Json& doc, const std::uint8_t* p,
                       bool remove_all_nul_name = false) {
    const std::string raw_name = remove_all_nul_name
        ? strip_all_nul(p, 44)
        : strip_trailing_nul(p, 44);
    doc.set("name", Json::string_value(utf8_safe_for_json(raw_name)));
    doc.set("name_hex", Json::string_value(hex_slice(p, 44)));
    doc.set("decimal", Json::int_value(p[44]));
    doc.set("category", Json::int_value(read_u16(p + 45)));
    set_f32_field(doc, "vol_unit", p + 47);
    doc.set("tail_reserved_hex", Json::string_value(hex_slice(p + 51, 5)));
    const std::uint32_t date_raw = read_u32(p + 56);
    const std::uint32_t time_raw = read_u32(p + 60);
    doc.set("date_raw", Json::int_value(static_cast<std::int64_t>(date_raw)));
    doc.set("time_raw", Json::int_value(static_cast<std::int64_t>(time_raw)));
    doc.set("time", Json::string_value(datetime_from_raw(date_raw, time_raw)));
    set_f32_field(doc, "pre_close", p + 64);
    set_f32_field(doc, "open", p + 68);
    set_f32_field(doc, "high", p + 72);
    set_f32_field(doc, "low", p + 76);
    set_f32_field(doc, "close", p + 80);
    set_f32_field(doc, "momentum", p + 84);
    doc.set("vol", Json::int_value(static_cast<std::int64_t>(read_u32(p + 88))));
    set_f32_field(doc, "amount", p + 92);
    doc.set("tail_pad", Json::string_value(hex_slice(p + 96, 12)));
    set_f32_field(doc, "turnover", p + 108);
    set_f32_field(doc, "avg", p + 112);
    doc.set("industry", Json::int_value(static_cast<std::int64_t>(read_u32(p + 116))));
}

bool build_market_tail(const Json& doc, Bytes& out, std::string& err) {
    if (!append_text_field(doc, "name", 44, out, err)) return false;
    if (!append_u8_field(doc, "decimal", out, err)) return false;
    if (!append_u16_field(doc, "category", out, err)) return false;
    if (!append_f32_field(doc, "vol_unit", out, err)) return false;
    if (!append_hex_field(doc, "tail_reserved_hex", 5, out, err)) return false;
    if (!append_u32_field(doc, "date_raw", out, err)) return false;
    if (!append_u32_field(doc, "time_raw", out, err)) return false;
    if (!append_f32_field(doc, "pre_close", out, err)) return false;
    if (!append_f32_field(doc, "open", out, err)) return false;
    if (!append_f32_field(doc, "high", out, err)) return false;
    if (!append_f32_field(doc, "low", out, err)) return false;
    if (!append_f32_field(doc, "close", out, err)) return false;
    if (!append_f32_field(doc, "momentum", out, err)) return false;
    if (!append_u32_field(doc, "vol", out, err)) return false;
    if (!append_f32_field(doc, "amount", out, err)) return false;
    if (!append_hex_field(doc, "tail_pad", 12, out, err)) return false;
    if (!append_f32_field(doc, "turnover", out, err)) return false;
    if (!append_f32_field(doc, "avg", out, err)) return false;
    if (!append_u32_field(doc, "industry", out, err)) return false;
    return true;
}

// ---------------------------------------------------------------------------
// 0x122E SymbolBar -- legacy symbol_bar.py
// ---------------------------------------------------------------------------

constexpr std::size_t kBarHeader = 33;  // "<H12s10xBHHI"
constexpr std::size_t kBarChart = 36;   // "<II7f"
constexpr std::size_t kMarketTail = 120;

bool parse_symbol_bar(const Bytes& raw_request, const Bytes& body, Json& out,
                      std::string& err) {
    (void)raw_request;
    if (body.size() < kBarHeader) {
        return fail(err, "SymbolBar: body shorter than 33-byte header");
    }
    std::uint16_t count = read_u16(body.data() + 27);
    const std::size_t need = kBarHeader + static_cast<std::size_t>(count) * kBarChart +
                             kMarketTail;
    if (body.size() < need) {
        return fail(err, "SymbolBar: truncated chart/tail body (need " +
                             std::to_string(need) + " bytes, got " +
                             std::to_string(body.size()) + ")");
    }
    if (body.size() != need) {
        return fail(err, "SymbolBar: trailing bytes after summary tail (" +
                             std::to_string(body.size() - need) + " extra)");
    }

    Json doc = Json::object_value();
    doc.set("market", Json::int_value(read_u16(body.data())));
    doc.set("code", Json::string_value(strip_trailing_nul(body.data() + 2, 12)));
    doc.set("code_hex", Json::string_value(hex_slice(body.data() + 2, 12)));
    doc.set("header_reserved_hex",
            Json::string_value(hex_slice(body.data() + 14, 10)));
    const std::uint8_t period = body[24];
    doc.set("period", Json::int_value(period));
    doc.set("category_flag", Json::int_value(read_u16(body.data() + 25)));
    doc.set("count", Json::int_value(count));
    doc.set("start", Json::int_value(static_cast<std::int64_t>(read_u32(body.data() + 29))));

    const bool shift_day = period < 4 || period == 7 || period == 8;
    Json charts = Json::array_value();
    charts.array.reserve(count);
    for (std::uint16_t i = 0; i < count; ++i) {
        const std::uint8_t* p = body.data() + kBarHeader +
                                static_cast<std::size_t>(i) * kBarChart;
        const std::uint32_t ymd = read_u32(p);
        const std::uint32_t time_num = read_u32(p + 4);
        Json chart = Json::object_value();
        chart.set("ymd", Json::int_value(static_cast<std::int64_t>(ymd)));
        chart.set("time_num", Json::int_value(static_cast<std::int64_t>(time_num)));
        chart.set("datetime", Json::string_value(bar_chart_datetime(ymd, time_num, shift_day)));
        set_f32_field(chart, "open", p + 8);
        set_f32_field(chart, "high", p + 12);
        set_f32_field(chart, "low", p + 16);
        set_f32_field(chart, "close", p + 20);
        set_f32_field(chart, "amount", p + 24);
        set_f32_field(chart, "vol", p + 28);
        set_f32_field(chart, "float_shares", p + 32);
        charts.array.push_back(std::move(chart));
    }
    doc.set("charts", std::move(charts));
    parse_market_tail(doc, body.data() + kBarHeader +
                                 static_cast<std::size_t>(count) * kBarChart);
    out = std::move(doc);
    return true;
}

bool build_symbol_bar(const Bytes& raw_request, const Json& in, Bytes& body,
                      std::string& err) {
    (void)raw_request;
    err.clear();
    if (in.type != Json::Type::Object) {
        return fail(err, "SymbolBar: document must be a JSON object");
    }
    const Json* charts = in.get("charts");
    if (!charts || charts->type != Json::Type::Array) {
        return fail(err, "SymbolBar: missing 'charts' array");
    }
    if (charts->array.size() > 65535) {
        return fail(err, "SymbolBar: too many charts for a u16 count");
    }
    std::size_t count = charts->array.size();
    if (in.get("count")) {
        std::int64_t declared = 0;
        if (!j_int_range(in, "count", 0, 65535, declared, err)) return false;
        if (static_cast<std::size_t>(declared) != count) {
            return fail(err, "SymbolBar: 'count' does not match charts length");
        }
        count = static_cast<std::size_t>(declared);
    }

    Bytes result;
    result.reserve(kBarHeader + count * kBarChart + kMarketTail);
    if (!append_u16_field(in, "market", result, err)) return false;
    if (!append_text_field(in, "code", 12, result, err)) return false;
    if (!append_hex_field(in, "header_reserved_hex", 10, result, err)) return false;
    if (!append_u8_field(in, "period", result, err)) return false;
    if (!append_u16_field(in, "category_flag", result, err)) return false;
    put_u16(result, static_cast<std::uint16_t>(count));
    if (!append_u32_field(in, "start", result, err)) return false;

    for (std::size_t i = 0; i < count; ++i) {
        const Json& chart = charts->array[i];
        if (chart.type != Json::Type::Object) {
            return fail(err, "SymbolBar: charts[" + std::to_string(i) +
                                 "] must be an object");
        }
        if (!append_u32_field(chart, "ymd", result, err)) return false;
        if (!append_u32_field(chart, "time_num", result, err)) return false;
        if (!append_f32_field(chart, "open", result, err)) return false;
        if (!append_f32_field(chart, "high", result, err)) return false;
        if (!append_f32_field(chart, "low", result, err)) return false;
        if (!append_f32_field(chart, "close", result, err)) return false;
        if (!append_f32_field(chart, "amount", result, err)) return false;
        if (!append_f32_field(chart, "vol", result, err)) return false;
        if (!append_f32_field(chart, "float_shares", result, err)) return false;
    }
    if (!build_market_tail(in, result, err)) {
        err = "SymbolBar tail: " + err;
        return false;
    }
    body = std::move(result);
    return true;
}

// ---------------------------------------------------------------------------
// 0x122D SymbolTickChart -- legacy symbol_tick_chart.py
// ---------------------------------------------------------------------------

constexpr std::size_t kTickChartHeader = 35; // "<H22sIBfH"
constexpr std::size_t kTickChartPoint = 18;  // "<HffIf"

bool parse_symbol_tick_chart(const Bytes& raw_request, const Bytes& body, Json& out,
                             std::string& err) {
    (void)raw_request;
    if (body.size() < kTickChartHeader) {
        return fail(err, "SymbolTickChart: body shorter than 35-byte header");
    }
    const std::uint16_t count = read_u16(body.data() + 33);
    const std::size_t need = kTickChartHeader +
                             static_cast<std::size_t>(count) * kTickChartPoint +
                             kMarketTail;
    if (body.size() < need) {
        return fail(err, "SymbolTickChart: truncated chart/tail body (need " +
                             std::to_string(need) + " bytes, got " +
                             std::to_string(body.size()) + ")");
    }
    if (body.size() != need) {
        return fail(err, "SymbolTickChart: trailing bytes after summary tail (" +
                             std::to_string(body.size() - need) + " extra)");
    }

    Json doc = Json::object_value();
    doc.set("market", Json::int_value(read_u16(body.data())));
    doc.set("code", Json::string_value(strip_all_nul(body.data() + 2, 22)));
    doc.set("code_hex", Json::string_value(hex_slice(body.data() + 2, 22)));
    doc.set("query_date",
            Json::int_value(static_cast<std::int64_t>(read_u32(body.data() + 24))));
    doc.set("reserved_flags", Json::int_value(body[28]));
    set_f32_field(doc, "ref_price", body.data() + 29);
    doc.set("count", Json::int_value(count));

    Json charts = Json::array_value();
    charts.array.reserve(count);
    for (std::uint16_t i = 0; i < count; ++i) {
        const std::uint8_t* p = body.data() + kTickChartHeader +
                                static_cast<std::size_t>(i) * kTickChartPoint;
        const std::uint16_t minutes = read_u16(p);
        const std::uint32_t vol = read_u32(p + 10);
        Json chart = Json::object_value();
        chart.set("time", Json::string_value(hms_from_minutes(minutes, true)));
        chart.set("minutes", Json::int_value(minutes));
        set_f32_field(chart, "price", p + 2);
        set_f32_field(chart, "avg", p + 6);
        chart.set("vol", Json::int_value(static_cast<std::int64_t>(vol)));
        set_f32_field(chart, "momentum", p + 14);
        charts.array.push_back(std::move(chart));
    }
    doc.set("charts", std::move(charts));
    parse_market_tail(doc, body.data() + kTickChartHeader +
                                 static_cast<std::size_t>(count) * kTickChartPoint,
                      true);
    out = std::move(doc);
    return true;
}

bool build_symbol_tick_chart(const Bytes& raw_request, const Json& in, Bytes& body,
                             std::string& err) {
    (void)raw_request;
    err.clear();
    if (in.type != Json::Type::Object) {
        return fail(err, "SymbolTickChart: document must be a JSON object");
    }
    const Json* charts = in.get("charts");
    if (!charts || charts->type != Json::Type::Array) {
        return fail(err, "SymbolTickChart: missing 'charts' array");
    }
    if (charts->array.size() > 65535) {
        return fail(err, "SymbolTickChart: too many chart points for a u16 count");
    }
    const std::size_t count = charts->array.size();
    if (in.get("count")) {
        std::int64_t declared = 0;
        if (!j_int_range(in, "count", 0, 65535, declared, err)) return false;
        if (static_cast<std::size_t>(declared) != count) {
            return fail(err, "SymbolTickChart: 'count' does not match charts length");
        }
    }

    Bytes result;
    result.reserve(kTickChartHeader + count * kTickChartPoint + kMarketTail);
    if (!append_u16_field(in, "market", result, err)) return false;
    if (!append_text_field(in, "code", 22, result, err)) return false;
    if (!append_u32_field(in, "query_date", result, err)) return false;
    if (!append_u8_field(in, "reserved_flags", result, err)) return false;
    if (!append_f32_field(in, "ref_price", result, err)) return false;
    put_u16(result, static_cast<std::uint16_t>(count));

    for (std::size_t i = 0; i < count; ++i) {
        const Json& chart = charts->array[i];
        if (chart.type != Json::Type::Object) {
            return fail(err, "SymbolTickChart: charts[" + std::to_string(i) +
                                 "] must be an object");
        }
        if (chart.get("minutes")) {
            if (!append_u16_field(chart, "minutes", result, err)) return false;
        } else if (chart.get("time") && chart.get("time")->type == Json::Type::String) {
            const std::string& s = chart.get("time")->string;
            unsigned h = 0, m = 0;
            if (std::sscanf(s.c_str(), "%u:%u", &h, &m) != 2) {
                return fail(err, "SymbolTickChart: bad chart time string '" + s + "'");
            }
            put_u16(result, static_cast<std::uint16_t>(h * 60u + m));
        } else {
            return fail(err, "SymbolTickChart: charts[" + std::to_string(i) +
                                 "] missing 'minutes'");
        }
        if (!append_f32_field(chart, "price", result, err)) return false;
        if (!append_f32_field(chart, "avg", result, err)) return false;
        if (!append_u32_field(chart, "vol", result, err)) return false;
        if (!append_f32_field(chart, "momentum", result, err)) return false;
    }
    if (!build_market_tail(in, result, err)) {
        err = "SymbolTickChart tail: " + err;
        return false;
    }
    body = std::move(result);
    return true;
}

// ---------------------------------------------------------------------------
// 0x123E TickCharts -- legacy symbol_tick_charts.py
// ---------------------------------------------------------------------------

constexpr std::size_t kTickChartsPrefix = 71; // 24 header + 40 pre-close + 7 meta
constexpr std::size_t kTickChartsTick = 14;   // "<HffHH"

bool parse_tick_charts(const Bytes& raw_request, const Bytes& body, Json& out,
                       std::string& err) {
    (void)raw_request;
    if (body.size() < kTickChartsPrefix) {
        return fail(err, "TickCharts: body shorter than 71-byte prefix");
    }
    const std::uint16_t count = read_u16(body.data() + 64);
    const std::uint8_t send_last = body[66];
    const std::uint16_t page_size = read_u16(body.data() + 67);
    const std::uint16_t total = read_u16(body.data() + 69);
    if (count > 5) {
        return fail(err, "TickCharts: count " + std::to_string(count) +
                             " exceeds the 5 pre-close slots");
    }
    const std::size_t tick_count = static_cast<std::size_t>(count) *
                                   static_cast<std::size_t>(page_size);
    const std::size_t need = kTickChartsPrefix + tick_count * kTickChartsTick +
                             kMarketTail;
    if (body.size() < need) {
        return fail(err, "TickCharts: truncated chart/tail body (need " +
                             std::to_string(need) + " bytes, got " +
                             std::to_string(body.size()) + ")");
    }
    if (body.size() != need) {
        return fail(err, "TickCharts: trailing bytes after summary tail (" +
                             std::to_string(body.size() - need) + " extra)");
    }

    Json doc = Json::object_value();
    doc.set("market", Json::int_value(read_u16(body.data())));
    doc.set("code", Json::string_value(strip_trailing_nul(body.data() + 2, 22)));
    doc.set("code_hex", Json::string_value(hex_slice(body.data() + 2, 22)));

    Json dates = Json::array_value();
    Json values = Json::array_value();
    Json value_bits = Json::array_value();
    for (std::size_t i = 0; i < 5; ++i) {
        dates.array.push_back(Json::int_value(static_cast<std::int64_t>(
            read_u32(body.data() + 24 + 4 * i))));
        const std::uint8_t* vp = body.data() + 44 + 4 * i;
        values.array.push_back(Json::double_value(static_cast<double>(get_f32(vp))));
        value_bits.array.push_back(Json::int_value(static_cast<std::int64_t>(
            read_u32(vp))));
    }
    doc.set("pre_close_dates", std::move(dates));
    doc.set("pre_close_values", std::move(values));
    doc.set("pre_close_values_bits", std::move(value_bits));
    doc.set("count", Json::int_value(count));
    doc.set("send_last", Json::int_value(send_last));
    doc.set("page_size", Json::int_value(page_size));
    doc.set("total", Json::int_value(total));

    Json charts = Json::array_value();
    charts.array.reserve(count);
    for (std::size_t d = 0; d < count; ++d) {
        const std::uint32_t date_num = read_u32(body.data() + 24 + 4 * d);
        Json chart = Json::object_value();
        chart.set("date_num", Json::int_value(static_cast<std::int64_t>(date_num)));
        chart.set("date", Json::string_value(date_from_ymd(date_num)));
        set_f32_field(chart, "pre_close", body.data() + 44 + 4 * d);
        Json ticks = Json::array_value();
        ticks.array.reserve(page_size);
        for (std::size_t t = 0; t < page_size; ++t) {
            const std::size_t index = d * page_size + t;
            const std::uint8_t* p = body.data() + kTickChartsPrefix +
                                    index * kTickChartsTick;
            const std::uint16_t minutes = read_u16(p);
            Json tick = Json::object_value();
            tick.set("time", Json::string_value(hms_from_minutes(minutes, false)));
            tick.set("minutes", Json::string_value(hms_from_minutes(minutes, false)));
            tick.set("minutes_raw", Json::int_value(minutes));
            set_f32_field(tick, "price", p + 2);
            set_f32_field(tick, "avg", p + 6);
            tick.set("vol", Json::int_value(read_u16(p + 10)));
            tick.set("tick_reserved", Json::int_value(read_u16(p + 12)));
            ticks.array.push_back(std::move(tick));
        }
        chart.set("ticks", std::move(ticks));
        charts.array.push_back(std::move(chart));
    }
    doc.set("charts", std::move(charts));
    parse_market_tail(doc, body.data() + kTickChartsPrefix +
                                 tick_count * kTickChartsTick);
    out = std::move(doc);
    return true;
}

bool read_tick_minutes(const Json& tick, std::uint16_t& out, std::string& err) {
    if (tick.get("minutes_raw")) {
        std::int64_t v = 0;
        if (!j_int_range(tick, "minutes_raw", 0, 65535, v, err)) return false;
        out = static_cast<std::uint16_t>(v);
        return true;
    }
    if (const Json* m = tick.get("minutes")) {
        if (m->type == Json::Type::Int) {
            std::int64_t v = 0;
            if (!value_int(*m, "minutes", 0, 65535, v, err)) return false;
            out = static_cast<std::uint16_t>(v);
            return true;
        }
        if (m->type == Json::Type::String) {
            unsigned h = 0, mi = 0;
            if (std::sscanf(m->string.c_str(), "%u:%u", &h, &mi) != 2) {
                return fail(err, "TickCharts: bad tick time string '" + m->string + "'");
            }
            out = static_cast<std::uint16_t>(h * 60u + mi);
            return true;
        }
    }
    return fail(err, "TickCharts: tick is missing 'minutes_raw'/'minutes'");
}

bool build_tick_charts(const Bytes& raw_request, const Json& in, Bytes& body,
                       std::string& err) {
    (void)raw_request;
    err.clear();
    if (in.type != Json::Type::Object) {
        return fail(err, "TickCharts: document must be a JSON object");
    }
    const Json* charts = in.get("charts");
    if (!charts || charts->type != Json::Type::Array) {
        return fail(err, "TickCharts: missing 'charts' array");
    }
    if (charts->array.size() > 5) {
        return fail(err, "TickCharts: charts length exceeds the 5 pre-close slots");
    }
    const std::size_t count = charts->array.size();
    if (in.get("count")) {
        std::int64_t declared = 0;
        if (!j_int_range(in, "count", 0, 65535, declared, err)) return false;
        if (static_cast<std::size_t>(declared) != count) {
            return fail(err, "TickCharts: 'count' does not match charts length");
        }
    }
    std::size_t page_size = 0;
    if (in.get("page_size")) {
        std::int64_t v = 0;
        if (!j_int_range(in, "page_size", 0, 65535, v, err)) return false;
        page_size = static_cast<std::size_t>(v);
    } else if (count > 0 && charts->array[0].type == Json::Type::Object) {
        const Json* ticks = charts->array[0].get("ticks");
        if (ticks && ticks->type == Json::Type::Array) page_size = ticks->array.size();
    }
    if (page_size > 65535) {
        return fail(err, "TickCharts: page_size exceeds u16 range");
    }
    for (std::size_t d = 0; d < count; ++d) {
        const Json& chart = charts->array[d];
        if (chart.type != Json::Type::Object) {
            return fail(err, "TickCharts: charts[" + std::to_string(d) +
                                 "] must be an object");
        }
        const Json* ticks = chart.get("ticks");
        if (!ticks || ticks->type != Json::Type::Array) {
            return fail(err, "TickCharts: charts[" + std::to_string(d) +
                                 "] missing 'ticks' array");
        }
        if (ticks->array.size() != page_size) {
            return fail(err, "TickCharts: charts[" + std::to_string(d) +
                                 "].ticks length differs from page_size");
        }
    }

    std::vector<std::uint32_t> pre_dates(5, 0);
    std::vector<float> pre_values(5, 0.0f);
    if (in.get("pre_close_dates") &&
        !j_u32_array(in, "pre_close_dates", 5, pre_dates, err)) {
        return false;
    }
    if ((in.get("pre_close_values") || in.get("pre_close_values_bits")) &&
        !j_f32_array(in, "pre_close_values", 5, pre_values, err)) {
        return false;
    }
    // The per-chart date/pre_close copies are derived from the five-slot
    // arrays on parse.  If a caller edits one of those named chart fields,
    // apply it to the corresponding pre-close slot before encoding.
    for (std::size_t d = 0; d < count; ++d) {
        const Json& chart = charts->array[d];
        if (const Json* ds = chart.get("date")) {
            if (ds->type == Json::Type::String) {
                std::uint32_t ymd = 0;
                if (!parse_iso_date(ds->string, ymd)) {
                    return fail(err, "TickCharts: charts[" + std::to_string(d) +
                                         "] has an invalid 'date' string");
                }
                pre_dates[d] = ymd;
            }
        } else if (chart.get("date_num")) {
            std::int64_t v = 0;
            if (!j_int_range(chart, "date_num", 0, 4294967295LL, v, err)) return false;
            pre_dates[d] = static_cast<std::uint32_t>(v);
        }
        if (chart.get("pre_close") || chart.get("pre_close_bits")) {
            float f = 0.0f;
            if (!j_f32(chart, "pre_close", f, err)) return false;
            pre_values[d] = f;
        }
    }

    Bytes result;
    result.reserve(kTickChartsPrefix + count * page_size * kTickChartsTick +
                   kMarketTail);
    if (!append_u16_field(in, "market", result, err)) return false;
    if (!append_text_field(in, "code", 22, result, err)) return false;
    for (std::size_t i = 0; i < 5; ++i) put_u32(result, pre_dates[i]);
    for (std::size_t i = 0; i < 5; ++i) put_f32(result, pre_values[i]);

    put_u16(result, static_cast<std::uint16_t>(count));
    if (!append_u8_field(in, "send_last", result, err)) return false;
    put_u16(result, static_cast<std::uint16_t>(page_size));
    if (!append_u16_field(in, "total", result, err)) return false;

    for (std::size_t d = 0; d < count; ++d) {
        const Json& chart = charts->array[d];
        const Json* ticks = chart.get("ticks");
        for (std::size_t t = 0; t < page_size; ++t) {
            const Json& tick = ticks->array[t];
            if (tick.type != Json::Type::Object) {
                return fail(err, "TickCharts: charts[" + std::to_string(d) +
                                     "].ticks[" + std::to_string(t) +
                                     "] must be an object");
            }
            std::uint16_t minutes = 0;
            if (!read_tick_minutes(tick, minutes, err)) return false;
            put_u16(result, minutes);
            if (!append_f32_field(tick, "price", result, err)) return false;
            if (!append_f32_field(tick, "avg", result, err)) return false;
            if (!append_u16_field(tick, "vol", result, err)) return false;
            if (!append_u16_field(tick, "tick_reserved", result, err)) return false;
        }
    }
    if (!build_market_tail(in, result, err)) {
        err = "TickCharts tail: " + err;
        return false;
    }
    body = std::move(result);
    return true;
}

// ---------------------------------------------------------------------------
// 0x122F SymbolTransaction -- legacy symbol_transaction.py
// ---------------------------------------------------------------------------

constexpr std::size_t kTransactionHeader = 39; // "<H22sIBHII"
constexpr std::size_t kTransactionItem = 18;   // "<IfIIH"

bool parse_symbol_transaction(const Bytes& raw_request, const Bytes& body, Json& out,
                              std::string& err) {
    (void)raw_request;
    if (body.size() < kTransactionHeader) {
        return fail(err, "SymbolTransaction: body shorter than 39-byte header");
    }
    const std::uint16_t count = read_u16(body.data() + 29);
    const std::size_t need = kTransactionHeader +
                             static_cast<std::size_t>(count) * kTransactionItem;
    if (body.size() < need) {
        return fail(err, "SymbolTransaction: truncated transaction array (need " +
                             std::to_string(need) + " bytes, got " +
                             std::to_string(body.size()) + ")");
    }
    if (body.size() != need) {
        return fail(err, "SymbolTransaction: trailing bytes after transaction array (" +
                             std::to_string(body.size() - need) + " extra)");
    }

    Json doc = Json::object_value();
    doc.set("market", Json::int_value(read_u16(body.data())));
    doc.set("code", Json::string_value(strip_all_nul(body.data() + 2, 22)));
    doc.set("code_hex", Json::string_value(hex_slice(body.data() + 2, 22)));
    doc.set("query_date",
            Json::int_value(static_cast<std::int64_t>(read_u32(body.data() + 24))));
    doc.set("flag", Json::int_value(body[28]));
    doc.set("count", Json::int_value(count));
    doc.set("start", Json::int_value(static_cast<std::int64_t>(read_u32(body.data() + 31))));
    doc.set("total", Json::int_value(static_cast<std::int64_t>(read_u32(body.data() + 35))));

    Json items = Json::array_value();
    items.array.reserve(count);
    for (std::uint16_t i = 0; i < count; ++i) {
        const std::uint8_t* p = body.data() + kTransactionHeader +
                                static_cast<std::size_t>(i) * kTransactionItem;
        const std::uint32_t time_sec = read_u32(p);
        Json item = Json::object_value();
        item.set("time", Json::string_value(hms_from_seconds(time_sec)));
        item.set("time_sec", Json::int_value(static_cast<std::int64_t>(time_sec)));
        set_f32_field(item, "price", p + 4);
        item.set("vol", Json::int_value(static_cast<std::int64_t>(read_u32(p + 8))));
        item.set("trade_count",
                 Json::int_value(static_cast<std::int64_t>(read_u32(p + 12))));
        item.set("bs_flag", Json::int_value(read_u16(p + 16)));
        items.array.push_back(std::move(item));
    }
    doc.set("transactions", std::move(items));
    out = std::move(doc);
    return true;
}

bool build_symbol_transaction(const Bytes& raw_request, const Json& in, Bytes& body,
                              std::string& err) {
    (void)raw_request;
    err.clear();
    if (in.type != Json::Type::Object) {
        return fail(err, "SymbolTransaction: document must be a JSON object");
    }
    const Json* items = in.get("transactions");
    if (!items || items->type != Json::Type::Array) {
        return fail(err, "SymbolTransaction: missing 'transactions' array");
    }
    if (items->array.size() > 65535) {
        return fail(err, "SymbolTransaction: too many transactions for a u16 count");
    }
    const std::size_t count = items->array.size();
    if (in.get("count")) {
        std::int64_t declared = 0;
        if (!j_int_range(in, "count", 0, 65535, declared, err)) return false;
        if (static_cast<std::size_t>(declared) != count) {
            return fail(err, "SymbolTransaction: 'count' does not match transactions length");
        }
    }

    Bytes result;
    result.reserve(kTransactionHeader + count * kTransactionItem);
    if (!append_u16_field(in, "market", result, err)) return false;
    if (!append_text_field(in, "code", 22, result, err)) return false;
    if (!append_u32_field(in, "query_date", result, err)) return false;
    if (!append_u8_field(in, "flag", result, err)) return false;
    put_u16(result, static_cast<std::uint16_t>(count));
    if (!append_u32_field(in, "start", result, err)) return false;
    if (!append_u32_field(in, "total", result, err)) return false;

    for (std::size_t i = 0; i < count; ++i) {
        const Json& item = items->array[i];
        if (item.type != Json::Type::Object) {
            return fail(err, "SymbolTransaction: transactions[" + std::to_string(i) +
                                 "] must be an object");
        }
        if (item.get("time_sec")) {
            if (!append_u32_field(item, "time_sec", result, err)) return false;
        } else if (item.get("time") && item.get("time")->type == Json::Type::String) {
            unsigned h = 0, m = 0, s = 0;
            if (std::sscanf(item.get("time")->string.c_str(), "%u:%u:%u",
                            &h, &m, &s) != 3) {
                return fail(err, "SymbolTransaction: bad transaction time string '" +
                                     item.get("time")->string + "'");
            }
            put_u32(result, h * 3600u + m * 60u + s);
        } else {
            return fail(err, "SymbolTransaction: transactions[" + std::to_string(i) +
                                 "] missing 'time_sec'");
        }
        if (!append_f32_field(item, "price", result, err)) return false;
        if (!append_u32_field(item, "vol", result, err)) return false;
        if (!append_u32_field(item, "trade_count", result, err)) return false;
        if (!append_u16_field(item, "bs_flag", result, err)) return false;
    }
    body = std::move(result);
    return true;
}

// ---------------------------------------------------------------------------
// 0x123D Auction -- legacy symbol_auction.py
// ---------------------------------------------------------------------------

constexpr std::size_t kAuctionHeader = 36; // "<H22sI" + 8 reserved bytes
constexpr std::size_t kAuctionItem = 16;   // "<IfIi"

bool parse_symbol_auction(const Bytes& raw_request, const Bytes& body, Json& out,
                          std::string& err) {
    (void)raw_request;
    if (body.size() < kAuctionHeader) {
        return fail(err, "Auction: body shorter than 36-byte header");
    }
    const std::uint32_t count = read_u32(body.data() + 24);
    if (count > (body.size() - kAuctionHeader) / kAuctionItem) {
        return fail(err, "Auction: item count exceeds available body bytes");
    }
    const std::size_t need = kAuctionHeader +
                             static_cast<std::size_t>(count) * kAuctionItem;
    if (body.size() != need) {
        return fail(err, "Auction: trailing bytes after item array (" +
                             std::to_string(body.size() - need) + " extra)");
    }

    Json doc = Json::object_value();
    doc.set("market", Json::int_value(read_u16(body.data())));
    doc.set("code", Json::string_value(strip_all_nul(body.data() + 2, 22)));
    doc.set("code_hex", Json::string_value(hex_slice(body.data() + 2, 22)));
    doc.set("count", Json::int_value(static_cast<std::int64_t>(count)));
    doc.set("padding_hex", Json::string_value(hex_slice(body.data() + 28, 8)));

    Json items = Json::array_value();
    items.array.reserve(static_cast<std::size_t>(count));
    for (std::size_t i = 0; i < static_cast<std::size_t>(count); ++i) {
        const std::uint8_t* p = body.data() + kAuctionHeader + i * kAuctionItem;
        const std::uint32_t time_sec = read_u32(p);
        Json item = Json::object_value();
        item.set("time", Json::string_value(hms_from_seconds(time_sec)));
        item.set("time_sec", Json::int_value(static_cast<std::int64_t>(time_sec)));
        set_f32_field(item, "price", p + 4);
        item.set("matched",
                 Json::int_value(static_cast<std::int64_t>(read_u32(p + 8))));
        item.set("unmatched",
                 Json::int_value(static_cast<std::int64_t>(read_i32(p + 12))));
        items.array.push_back(std::move(item));
    }
    doc.set("items", std::move(items));
    out = std::move(doc);
    return true;
}

bool build_symbol_auction(const Bytes& raw_request, const Json& in, Bytes& body,
                          std::string& err) {
    (void)raw_request;
    err.clear();
    if (in.type != Json::Type::Object) {
        return fail(err, "Auction: document must be a JSON object");
    }
    const Json* items = in.get("items");
    if (!items || items->type != Json::Type::Array) {
        return fail(err, "Auction: missing 'items' array");
    }
    if (items->array.size() > 4294967295ULL) {
        return fail(err, "Auction: too many items for a u32 count");
    }
    const std::size_t count = items->array.size();
    if (in.get("count")) {
        std::int64_t declared = 0;
        if (!j_int_range(in, "count", 0, 4294967295LL, declared, err)) return false;
        if (static_cast<std::size_t>(declared) != count) {
            return fail(err, "Auction: 'count' does not match items length");
        }
    }

    Bytes result;
    result.reserve(kAuctionHeader + count * kAuctionItem);
    if (!append_u16_field(in, "market", result, err)) return false;
    if (!append_text_field(in, "code", 22, result, err)) return false;
    put_u32(result, static_cast<std::uint32_t>(count));
    if (!append_hex_field(in, "padding_hex", 8, result, err)) return false;

    for (std::size_t i = 0; i < count; ++i) {
        const Json& item = items->array[i];
        if (item.type != Json::Type::Object) {
            return fail(err, "Auction: items[" + std::to_string(i) +
                                 "] must be an object");
        }
        if (item.get("time_sec")) {
            if (!append_u32_field(item, "time_sec", result, err)) return false;
        } else if (item.get("time") && item.get("time")->type == Json::Type::String) {
            unsigned h = 0, m = 0, s = 0;
            if (std::sscanf(item.get("time")->string.c_str(), "%u:%u:%u",
                            &h, &m, &s) != 3) {
                return fail(err, "Auction: bad item time string '" +
                                     item.get("time")->string + "'");
            }
            put_u32(result, h * 3600u + m * 60u + s);
        } else {
            return fail(err, "Auction: items[" + std::to_string(i) +
                                 "] missing 'time_sec'");
        }
        if (!append_f32_field(item, "price", result, err)) return false;
        if (!append_u32_field(item, "matched", result, err)) return false;
        if (!append_i32_field(item, "unmatched", result, err)) return false;
    }
    body = std::move(result);
    return true;
}

// ---------------------------------------------------------------------------
// 0x1237 Unusual -- legacy unusual.py
// ---------------------------------------------------------------------------

constexpr std::size_t kUnusualHeader = 2;
constexpr std::size_t kUnusualItem = 32;

std::string pct2(double value) {
    return format_double(value, 2) + "%";
}

// Replicates opentdx.utils.help.unpack_by_type's (desc, value) strings.
void unusual_text(std::uint8_t unusual_type, std::uint8_t v1, float v2, float v3,
                  std::uint32_t v4, std::uint8_t sub_type, std::string& desc,
                  std::string& value) {
    desc.clear();
    value.clear();
    const double d2 = static_cast<double>(v2);
    const double d3 = static_cast<double>(v3);
    switch (unusual_type) {
        case 0x03:
            desc = std::string("主力") + (v1 == 0x00 ? "买入" : "卖出");
            value = format_double(d2, 2) + "/" + format_double(d3, 2);
            break;
        case 0x04:
            desc = "加速拉升";
            value = pct2(d2 * 100.0);
            break;
        case 0x05:
            desc = "加速下跌";
            break;
        case 0x06:
            desc = "低位反弹";
            value = pct2(d2 * 100.0);
            break;
        case 0x07:
            desc = "高位回落";
            value = pct2(d2 * 100.0);
            break;
        case 0x08:
            desc = "撑杆跳高";
            value = pct2(d2 * 100.0);
            break;
        case 0x09:
            desc = "平台跳水";
            value = pct2(d2 * 100.0);
            break;
        case 0x0a:
            desc = std::string("单笔冲") + (v2 < 0.0f ? "跌" : "涨");
            value = pct2(d2 * 100.0);
            break;
        case 0x0b:
            desc = std::string("区间放量") +
                   (v3 == 0.0f ? "平" : (v3 < 0.0f ? "跌" : "涨"));
            value = format_double(d2, 1) + "倍" +
                    (v3 == 0.0f ? std::string() : pct2(d3 * 100.0));
            break;
        case 0x0c:
            desc = "区间缩量";
            break;
        case 0x10:
            desc = "大单托盘";
            value = format_double(static_cast<double>(v4), 2) + "/" +
                    format_double(d3, 2);
            break;
        case 0x11:
            desc = "大单压盘";
            value = format_double(d2, 2) + "/" + format_double(d3, 2);
            break;
        case 0x12:
            desc = "大单锁盘";
            break;
        case 0x13:
            desc = "竞价试买";
            value = format_double(d2, 2) + "/" + format_double(d3, 2);
            break;
        case 0x14: {
            const std::string direction = v1 == 0x00 ? "涨" : "跌";
            if (sub_type == 0x01) desc = "逼近" + direction + "停";
            else if (sub_type == 0x02) desc = "封" + direction + "停板";
            else if (sub_type == 0x04) desc = "封" + direction + "大减";
            else if (sub_type == 0x05) desc = "打开" + direction + "停";
            value = format_double(d2, 2) + "/" + format_double(d3, 2);
            break;
        }
        case 0x15: {
            if (v1 == 0x00) desc = "尾盘??";
            else if (v1 == 0x01) desc = "尾盘对倒";
            else if (v1 == 0x02) desc = "尾盘拉升";
            else desc = "尾盘打压";
            value = pct2(d2 * 100.0) + "/" + format_double(d3, 2);
            break;
        }
        case 0x16:
            desc = std::string("盘中") + (v2 < 0.0f ? "弱" : "强") + "势";
            value = pct2(d2 * 100.0);
            break;
        case 0x1d:
            desc = "急速拉升";
            value = pct2(d2 * 100.0);
            break;
        case 0x1e:
            desc = "急速下跌";
            value = pct2(d2 * 100.0);
            break;
        default:
            break;
    }
}

std::vector<std::string> split_unusual_names(const Bytes& body, std::size_t start) {
    std::size_t a = start;
    std::size_t b = body.size();
    while (a < b && body[a] == static_cast<std::uint8_t>(',')) ++a;
    while (b > a && body[b - 1] == static_cast<std::uint8_t>(',')) --b;
    std::vector<std::string> names;
    if (a == b) {
        names.emplace_back();
        return names;
    }
    std::size_t segment = a;
    for (std::size_t i = a; i <= b; ++i) {
        if (i == b || body[i] == static_cast<std::uint8_t>(',')) {
            names.emplace_back(reinterpret_cast<const char*>(body.data() + segment),
                               i - segment);
            segment = i + 1;
        }
    }
    return names;
}

bool parse_unusual(const Bytes& raw_request, const Bytes& body, Json& out,
                   std::string& err) {
    (void)raw_request;
    if (body.size() < kUnusualHeader) {
        return fail(err, "Unusual: body shorter than 2-byte count");
    }
    const std::uint16_t count = read_u16(body.data());
    if (static_cast<std::size_t>(count) >
        (body.size() - kUnusualHeader) / kUnusualItem) {
        return fail(err, "Unusual: record count " + std::to_string(count) +
                             " exceeds available body bytes");
    }
    const std::size_t binary_length =
        kUnusualHeader + static_cast<std::size_t>(count) * kUnusualItem;
    const std::vector<std::string> names = split_unusual_names(body, binary_length);

    Json doc = Json::object_value();
    doc.set("count", Json::int_value(count));
    doc.set("text_tail_hex",
            Json::string_value(hex_slice(body.data() + binary_length,
                                         body.size() - binary_length)));
    Json names_json = Json::array_value();
    Json names_hex_json = Json::array_value();
    for (const std::string& name : names) {
        names_json.array.push_back(Json::string_value(name));
        names_hex_json.array.push_back(
            Json::string_value(hex_slice(reinterpret_cast<const std::uint8_t*>(name.data()),
                                         name.size())));
    }
    doc.set("names", std::move(names_json));
    doc.set("names_hex", std::move(names_hex_json));

    Json items = Json::array_value();
    items.array.reserve(count);
    for (std::uint16_t i = 0; i < count; ++i) {
        const std::uint8_t* r = body.data() + kUnusualHeader +
                                static_cast<std::size_t>(i) * kUnusualItem;
        const std::uint16_t market = read_u16(r);
        const std::uint8_t reserved1 = r[8];
        const std::uint8_t unusual_type = r[9];
        const std::uint8_t reserved2 = r[10];
        const std::uint16_t index = read_u16(r + 11);
        const std::uint16_t z = read_u16(r + 13);
        const std::uint8_t v1 = r[15];
        const std::uint32_t v2_bits = read_u32(r + 16);
        const std::uint32_t v3_bits = read_u32(r + 20);
        const std::uint32_t v4 = read_u32(r + 24);
        const float v2_wire = f32_from_bits(v2_bits);
        const float v3_wire = f32_from_bits(v3_bits);
        const std::uint8_t flag = r[28];
        const std::uint8_t hour = r[29];
        const std::uint16_t minute_sec = read_u16(r + 30);

        // unpack_by_type() reinterprets bytes 1..9 as "<Bff" for type 0x14,
        // so the returned v2/v3 differ from the two wire floats in that case.
        float v2 = v2_wire;
        float v3 = v3_wire;
        std::uint8_t sub_type = 0;
        if (unusual_type == 0x14) {
            sub_type = static_cast<std::uint8_t>(v2_bits & 0xFFu);
            const std::uint32_t new_v2_bits = (v2_bits >> 8) |
                                               ((v3_bits & 0xFFu) << 24);
            const std::uint32_t new_v3_bits = (v3_bits >> 8) |
                                               ((v4 & 0xFFu) << 24);
            v2 = f32_from_bits(new_v2_bits);
            v3 = f32_from_bits(new_v3_bits);
        }
        std::string desc;
        std::string value;
        unusual_text(unusual_type, v1, v2, v3, v4, sub_type, desc, value);

        Json item = Json::object_value();
        item.set("index", Json::int_value(index));
        item.set("market", Json::int_value(market));
        item.set("code", Json::string_value(strip_all_nul(r + 2, 6)));
        item.set("code_hex", Json::string_value(hex_slice(r + 2, 6)));
        item.set("time", Json::string_value(
                             [&]() {
                                 char buf[32];
                                 std::snprintf(buf, sizeof(buf), "%02u:%02u:%02u",
                                               static_cast<unsigned>(hour),
                                               static_cast<unsigned>(minute_sec / 100u),
                                               static_cast<unsigned>(minute_sec % 100u));
                                 return std::string(buf);
                             }()));
        item.set("hour", Json::int_value(hour));
        item.set("minute_sec", Json::int_value(minute_sec));
        item.set("desc", Json::string_value(desc));
        item.set("value", Json::string_value(value));
        item.set("unusual_type", Json::int_value(unusual_type));
        item.set("v1", Json::int_value(v1));
        item.set("v2", Json::double_value(static_cast<double>(v2)));
        item.set("v3", Json::double_value(static_cast<double>(v3)));
        item.set("v2_bits", Json::int_value(static_cast<std::int64_t>(bits_from_f32(v2))));
        item.set("v3_bits", Json::int_value(static_cast<std::int64_t>(bits_from_f32(v3))));
        item.set("v4", Json::int_value(static_cast<std::int64_t>(v4)));
        item.set("v2_wire", Json::double_value(static_cast<double>(v2_wire)));
        item.set("v2_wire_bits", Json::int_value(static_cast<std::int64_t>(v2_bits)));
        item.set("v3_wire", Json::double_value(static_cast<double>(v3_wire)));
        item.set("v3_wire_bits", Json::int_value(static_cast<std::int64_t>(v3_bits)));
        if (unusual_type == 0x14) item.set("sub_type", Json::int_value(sub_type));
        item.set("flag", Json::int_value(flag));
        item.set("reserved1", Json::int_value(reserved1));
        item.set("reserved2", Json::int_value(reserved2));
        item.set("z", Json::int_value(z));
        if (i < names.size()) item.set("name", Json::string_value(names[i]));
        items.array.push_back(std::move(item));
    }
    doc.set("items", std::move(items));
    out = std::move(doc);
    return true;
}

bool build_unusual(const Bytes& raw_request, const Json& in, Bytes& body,
                   std::string& err) {
    (void)raw_request;
    err.clear();
    if (in.type != Json::Type::Object) {
        return fail(err, "Unusual: document must be a JSON object");
    }
    const Json* items = in.get("items");
    if (!items || items->type != Json::Type::Array) {
        return fail(err, "Unusual: missing 'items' array");
    }
    if (items->array.size() > 65535) {
        return fail(err, "Unusual: too many items for a u16 count");
    }
    const std::size_t count = items->array.size();
    if (in.get("count")) {
        std::int64_t declared = 0;
        if (!j_int_range(in, "count", 0, 65535, declared, err)) return false;
        if (static_cast<std::size_t>(declared) != count) {
            return fail(err, "Unusual: 'count' does not match items length");
        }
    }

    Bytes result;
    result.reserve(kUnusualHeader + count * kUnusualItem);
    put_u16(result, static_cast<std::uint16_t>(count));
    for (std::size_t i = 0; i < count; ++i) {
        const Json& item = items->array[i];
        if (item.type != Json::Type::Object) {
            return fail(err, "Unusual: items[" + std::to_string(i) +
                                 "] must be an object");
        }
        const std::string prefix = "Unusual: items[" + std::to_string(i) + "] ";
        if (!append_u16_field(item, "market", result, err)) { err = prefix + err; return false; }
        if (!append_text_field(item, "code", 6, result, err)) { err = prefix + err; return false; }
        if (!append_u8_field(item, "reserved1", result, err)) { err = prefix + err; return false; }
        if (!append_u8_field(item, "unusual_type", result, err)) { err = prefix + err; return false; }
        if (!append_u8_field(item, "reserved2", result, err)) { err = prefix + err; return false; }
        if (!append_u16_field(item, "index", result, err)) { err = prefix + err; return false; }
        if (!append_u16_field(item, "z", result, err)) { err = prefix + err; return false; }
        if (!append_u8_field(item, "v1", result, err)) { err = prefix + err; return false; }
        std::int64_t unusual_type_value = 0;
        if (!j_int_range(item, "unusual_type", 0, 255, unusual_type_value, err)) {
            err = prefix + err;
            return false;
        }
        // For type 0x14 unpack_by_type() returns v2/v3 reinterpreted from the
        // raw bytes, so the original wire floats live in v2_wire/v3_wire.
        const char* v2_key = unusual_type_value == 0x14 ? "v2_wire" : "v2";
        const char* v3_key = unusual_type_value == 0x14 ? "v3_wire" : "v3";
        if (!append_f32_field(item, v2_key, result, err)) { err = prefix + err; return false; }
        if (!append_f32_field(item, v3_key, result, err)) { err = prefix + err; return false; }
        if (!append_u32_field(item, "v4", result, err)) { err = prefix + err; return false; }
        if (!append_u8_field(item, "flag", result, err)) { err = prefix + err; return false; }
        if (!append_u8_field(item, "hour", result, err)) { err = prefix + err; return false; }
        if (!append_u16_field(item, "minute_sec", result, err)) { err = prefix + err; return false; }
    }

    if (const Json* th = in.get("text_tail_hex")) {
        if (th->type != Json::Type::String) {
            return fail(err, "Unusual: 'text_tail_hex' must be a hex string");
        }
        Bytes tail;
        if (!decode_hex_exact(th->string, tail, err)) {
            err = "Unusual text_tail_hex: " + err;
            return false;
        }
        result.insert(result.end(), tail.begin(), tail.end());
    } else {
        Bytes tail;
        const Json* names = in.get("names");
        if (names && names->type == Json::Type::Array) {
            for (std::size_t i = 0; i < names->array.size(); ++i) {
                if (names->array[i].type != Json::Type::String) {
                    return fail(err, "Unusual: 'names' elements must be strings");
                }
                if (i) tail.push_back(static_cast<std::uint8_t>(','));
                const std::string& s = names->array[i].string;
                tail.insert(tail.end(), s.begin(), s.end());
            }
        } else {
            for (std::size_t i = 0; i < count; ++i) {
                const Json* name = items->array[i].get("name");
                if (i) tail.push_back(static_cast<std::uint8_t>(','));
                if (name && name->type == Json::Type::String) {
                    tail.insert(tail.end(), name->string.begin(), name->string.end());
                }
            }
        }
        result.insert(result.end(), tail.begin(), tail.end());
    }
    body = std::move(result);
    return true;
}

// ---------------------------------------------------------------------------
// Date policies.  Request layouts (after the 2-byte msg id):
//   0x122D: <H22s I 5H   -> query_date at offset 24
//   0x123E: <H22s I H H 6x -> query_date at offset 24
//   0x122F: <H22s I I H 10x -> query_date at offset 24
// ---------------------------------------------------------------------------

bool request_query_date(const Bytes& raw_request, std::size_t ymd_offset,
                        std::string& trade_date) {
    trade_date.clear();
    const std::string body = extra_body_after_msg(raw_request);
    if (body.size() < ymd_offset + 4) return false;
    const auto* p = reinterpret_cast<const std::uint8_t*>(body.data());
    const std::uint32_t ymd = read_u32(p, ymd_offset);
    if (ymd == 0) return false;
    trade_date = extra_date_from_yyyymmdd(static_cast<std::int64_t>(ymd));
    return !trade_date.empty();
}

bool date_policy_symbol_tick_chart(const Bytes& raw_request, std::string& trade_date) {
    return request_query_date(raw_request, 24, trade_date);
}

bool date_policy_tick_charts(const Bytes& raw_request, std::string& trade_date) {
    return request_query_date(raw_request, 24, trade_date);
}

bool date_policy_symbol_transaction(const Bytes& raw_request, std::string& trade_date) {
    return request_query_date(raw_request, 24, trade_date);
}

}  // namespace

void register_mac_series_codecs() {
    register_extra_codec({0x122E, "mac.symbol_bar", &parse_symbol_bar,
                          &build_symbol_bar, nullptr});
    register_extra_codec({0x122D, "mac.symbol_tick_chart", &parse_symbol_tick_chart,
                          &build_symbol_tick_chart, &date_policy_symbol_tick_chart});
    register_extra_codec({0x123E, "mac.symbol_tick_charts", &parse_tick_charts,
                          &build_tick_charts, &date_policy_tick_charts});
    register_extra_codec({0x122F, "mac.symbol_transaction", &parse_symbol_transaction,
                          &build_symbol_transaction, &date_policy_symbol_transaction});
    register_extra_codec({0x123D, "mac.symbol_auction", &parse_symbol_auction,
                          &build_symbol_auction, nullptr});
    register_extra_codec({0x1237, "mac.unusual", &parse_unusual, &build_unusual, nullptr});
}

namespace {
struct MacSeriesCodecRegistrar {
    MacSeriesCodecRegistrar() { register_mac_series_codecs(); }
};
const MacSeriesCodecRegistrar g_mac_series_codec_registrar;
}  // namespace

}  // namespace tdx
