#include "extra_codecs.hpp"

#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

namespace tdx {
namespace {

static_assert(sizeof(float) == 4, "TDX float32 fields need a 4-byte float");

// ---------------------------------------------------------------------------
// Small helpers shared by the standard-info codecs.
// ---------------------------------------------------------------------------

// Returns the raw fixed-width text bytes up to the first NUL.  This is a
// convenience display value only; the full padded bytes live in *_hex fields.
std::string text_prefix(const std::uint8_t* p, std::size_t n) {
    std::size_t len = 0;
    while (len < n && p[len] != 0) ++len;
    return std::string(reinterpret_cast<const char*>(p), len);
}

float float_from_bits(std::uint32_t bits) {
    float f = 0.0f;
    std::memcpy(&f, &bits, sizeof(f));
    return f;
}

std::uint32_t bits_from_float(float f) {
    std::uint32_t bits = 0;
    std::memcpy(&bits, &f, sizeof(bits));
    return bits;
}

int hex_nibble(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

bool decode_hex_strict(const std::string& s, Bytes& out, std::string& error,
                       const std::string& ctx, const char* key) {
    if (s.size() % 2 != 0) {
        error = ctx + ": field '" + key + "' has odd-length hex";
        return false;
    }
    out.clear();
    out.reserve(s.size() / 2);
    for (std::size_t i = 0; i < s.size(); i += 2) {
        int a = hex_nibble(s[i]);
        int b = hex_nibble(s[i + 1]);
        if (a < 0 || b < 0) {
            error = ctx + ": field '" + key + "' is not valid hex";
            return false;
        }
        out.push_back(static_cast<std::uint8_t>((a << 4) | b));
    }
    return true;
}

// Reads an optionally-present hex string.  When required, absence is an error.
bool json_hex(const Json& obj, const char* key, bool required, Bytes& out,
              bool& present, std::string& error, const std::string& ctx) {
    out.clear();
    present = false;
    const Json* p = obj.get(key);
    if (!p) {
        if (required) {
            error = ctx + ": missing hex field '" + key + "'";
            return false;
        }
        return true;
    }
    present = true;
    if (p->type != Json::Type::String) {
        error = ctx + ": field '" + key + "' must be a hex string";
        return false;
    }
    return decode_hex_strict(p->string, out, error, ctx, key);
}

bool json_hex_fixed(const Json& obj, const char* key, std::size_t expected,
                    Bytes& out, std::string& error, const std::string& ctx) {
    bool present = false;
    if (!json_hex(obj, key, true, out, present, error, ctx)) return false;
    if (out.size() != expected) {
        error = ctx + ": field '" + key + "' must be " + std::to_string(expected) +
                " bytes, got " + std::to_string(out.size());
        return false;
    }
    return true;
}

bool json_u64(const Json& obj, const char* key, std::uint64_t max_value,
              std::uint64_t& out, bool required, bool& present,
              std::string& error, const std::string& ctx) {
    present = false;
    const Json* p = obj.get(key);
    if (!p) {
        if (required) error = ctx + ": missing integer field '" + key + "'";
        return !required;
    }
    present = true;
    if (p->type != Json::Type::Int) {
        error = ctx + ": field '" + key + "' must be an integer";
        return false;
    }
    if (p->integer < 0) {
        error = ctx + ": field '" + key + "' is negative";
        return false;
    }
    std::uint64_t v = static_cast<std::uint64_t>(p->integer);
    if (v > max_value) {
        error = ctx + ": field '" + key + "' is out of range";
        return false;
    }
    out = v;
    return true;
}

bool json_u64_required(const Json& obj, const char* key, std::uint64_t max_value,
                       std::uint64_t& out, std::string& error,
                       const std::string& ctx) {
    bool present = false;
    return json_u64(obj, key, max_value, out, true, present, error, ctx);
}

// Reads a float32 as its exact raw bit pattern.  <name>_bits is the lossless
// value written by the parsers; <name> is accepted as a fallback for
// hand-written JSON documents.
bool json_float_bits(const Json& obj, const std::string& name, std::uint32_t& bits,
                     std::string& error, const std::string& ctx) {
    const std::string bits_key = name + "_bits";
    if (const Json* p = obj.get(bits_key)) {
        if (p->type != Json::Type::Int) {
            error = ctx + ": field '" + bits_key + "' must be a uint32 bit pattern";
            return false;
        }
        if (p->integer < 0 || p->integer > 4294967295LL) {
            error = ctx + ": field '" + bits_key + "' is out of uint32 range";
            return false;
        }
        bits = static_cast<std::uint32_t>(p->integer);
        return true;
    }
    if (const Json* p = obj.get(name)) {
        double d = 0.0;
        if (p->type == Json::Type::Int) {
            d = static_cast<double>(p->integer);
        } else if (p->type == Json::Type::Double) {
            d = p->number;
        } else {
            error = ctx + ": field '" + name + "' must be numeric";
            return false;
        }
        float f = static_cast<float>(d);
        bits = bits_from_float(f);
        return true;
    }
    error = ctx + ": missing float field '" + name + "' (or '" + bits_key + "')";
    return false;
}

bool json_float_bits_optional(const Json& obj, const std::string& name,
                              std::uint32_t& bits, bool& present,
                              std::string& error, const std::string& ctx) {
    present = false;
    if (!obj.get(name + "_bits") && !obj.get(name)) return true;
    present = true;
    return json_float_bits(obj, name, bits, error, ctx);
}

void json_set_float(Json& obj, const char* name, std::uint32_t bits) {
    obj.set(std::string(name) + "_bits",
            Json::int_value(static_cast<std::int64_t>(bits)));
    obj.set(name, Json::double_value(static_cast<double>(float_from_bits(bits))));
}

// ---------------------------------------------------------------------------
// 0x000f XDXR (corporate actions)
// ---------------------------------------------------------------------------

const char* xdxr_category_name(std::uint8_t category) {
    switch (category) {
        case 1: return "\xe9\x99\xa4\xe6\x9d\x83\xe9\x99\xa4\xe6\x81\xaf";          // 除权除息
        case 2: return "\xe9\x80\x81\xe9\x85\x8d\xe8\x82\xa1\xe4\xb8\x8a\xe5\xb8\x82"; // 送配股上市
        case 3: return "\xe9\x9d\x9e\xe6\xb5\x81\xe9\x80\x9a\xe8\x82\xa1\xe4\xb8\x8a\xe5\xb8\x82"; // 非流通股上市
        case 4: return "\xe6\x9c\xaa\xe7\x9f\xa5\xe8\x82\xa1\xe6\x9c\xac\xe5\x8f\x98\xe5\x8a\xa8"; // 未知股本变动
        case 5: return "\xe8\x82\xa1\xe6\x9c\xac\xe5\x8f\x98\xe5\x8c\x96"; // 股本变化
        case 6: return "\xe5\xa2\x9e\xe5\x8f\x91\xe6\x96\xb0\xe8\x82\xa1"; // 增发新股
        case 7: return "\xe8\x82\xa1\xe4\xbb\xbd\xe5\x9b\x9e\xe8\xb4\xad"; // 股份回购
        case 8: return "\xe5\xa2\x9e\xe5\x8f\x91\xe6\x96\xb0\xe8\x82\xa1\xe4\xb8\x8a\xe5\xb8\x82"; // 增发新股上市
        case 9: return "\xe8\xbd\xac\xe9\x85\x8d\xe8\x82\xa1\xe4\xb8\x8a\xe5\xb8\x82"; // 转配股上市
        case 10: return "\xe5\x8f\xaf\xe8\xbd\xac\xe5\x80\xba\xe4\xb8\x8a\xe5\xb8\x82"; // 可转债上市
        case 11: return "\xe6\x89\xa9\xe7\xbc\xa9\xe8\x82\xa1"; // 扩缩股
        case 12: return "\xe9\x9d\x9e\xe6\xb5\x81\xe9\x80\x9a\xe8\x82\xa1\xe7\xbc\xa9\xe8\x82\xa1"; // 非流通股缩股
        case 13: return "\xe9\x80\x81\xe8\xae\xa4\xe8\xb4\xad\xe6\x9d\x83\xe8\xaf\x81"; // 送认购权证
        case 14: return "\xe9\x80\x81\xe8\xae\xa4\xe6\xb2\xbd\xe6\x9d\x83\xe8\xaf\x81"; // 送认沽权证
        default: return nullptr;
    }
}

const char* xdxr_slot_name(std::uint8_t category, int slot) {
    static const char* const kDividend[4] = {"fenhong", "peigujia", "songzhuangu", "peigu"};
    static const char* const kShares[4] = {"panqianliutong", "qianzongguben",
                                            "panhouliutong", "houzongguben"};
    if (category == 1) return kDividend[slot];
    if (category == 11 || category == 12) return slot == 2 ? "suogu" : nullptr;
    if (category == 13 || category == 14) {
        if (slot == 0) return "xingquanjia";
        if (slot == 2) return "fenshu";
        return nullptr;
    }
    return kShares[slot];
}

bool parse_xdxr(const Bytes& raw_request, const Bytes& body, Json& out,
                std::string& error) {
    (void)raw_request;
    out = Json::object_value();
    if (body.size() < 11) {
        error = "XDXR body shorter than 11-byte header";
        return false;
    }
    std::uint16_t market = read_u16(body.data());
    std::uint8_t market_or = body[2];
    std::uint16_t count = read_u16(body.data() + 9);
    std::size_t need = 11 + static_cast<std::size_t>(count) * 29;
    if (body.size() < need) {
        error = "XDXR body truncated: " + std::to_string(count) + " records need " +
                std::to_string(need) + " bytes, got " + std::to_string(body.size());
        return false;
    }

    out.set("market", Json::int_value(market));
    out.set("market_or", Json::int_value(market_or));
    out.set("code_hex", Json::string_value(extra_hex(body.data() + 3, 6)));
    out.set("code", Json::string_value(text_prefix(body.data() + 3, 6)));
    out.set("count", Json::int_value(count));

    Json records = Json::array_value();
    for (std::uint32_t i = 0; i < count; ++i) {
        const std::uint8_t* r = body.data() + 11 + static_cast<std::size_t>(i) * 29;
        Json rec = Json::object_value();
        rec.set("market", Json::int_value(r[0]));
        rec.set("code_hex", Json::string_value(extra_hex(r + 1, 6)));
        rec.set("code", Json::string_value(text_prefix(r + 1, 6)));
        rec.set("unknown", Json::int_value(r[7]));
        std::uint32_t date_raw = read_u32(r + 8);
        rec.set("date_raw", Json::int_value(date_raw));
        std::string date = extra_date_from_yyyymmdd(date_raw);
        rec.set("date", date.empty() ? Json::null() : Json::string_value(date));
        std::uint8_t category = r[12];
        rec.set("category", Json::int_value(category));

        std::uint32_t fb[4];
        float ff[4];
        for (int k = 0; k < 4; ++k) {
            fb[k] = read_u32(r + 13 + 4 * k);
            ff[k] = float_from_bits(fb[k]);
            const std::string idx = std::to_string(k + 1);
            rec.set("f" + idx + "_bits",
                    Json::int_value(static_cast<std::int64_t>(fb[k])));
            rec.set("f" + idx,
                    Json::double_value(static_cast<double>(ff[k])));
        }

        const char* cname = xdxr_category_name(category);
        if (cname) {
            rec.set("name", Json::string_value(cname));
            rec.set("category_name", Json::string_value(cname));
        } else {
            // Legacy parser exposes the raw integer category as `name`.
            rec.set("name", Json::int_value(category));
            rec.set("category_name", Json::null());
        }

        static const char* const kLegacyNames[] = {
            "fenhong", "peigujia", "songzhuangu", "peigu", "suogu",
            "xingquanjia", "fenshu", "panqianliutong", "qianzongguben",
            "panhouliutong", "houzongguben"};
        for (const char* n : kLegacyNames) rec.set(n, Json::null());
        auto set_named = [&](const char* n, int k) {
            rec.set(n, Json::double_value(static_cast<double>(ff[k])));
        };
        if (category == 1) {
            set_named("fenhong", 0);
            set_named("peigujia", 1);
            set_named("songzhuangu", 2);
            set_named("peigu", 3);
        } else if (category == 11 || category == 12) {
            set_named("suogu", 2);
        } else if (category == 13 || category == 14) {
            set_named("xingquanjia", 0);
            set_named("fenshu", 2);
        } else {
            set_named("panqianliutong", 0);
            set_named("qianzongguben", 1);
            set_named("panhouliutong", 2);
            set_named("houzongguben", 3);
        }
        records.array.push_back(std::move(rec));
    }
    out.set("records", std::move(records));
    if (body.size() > need) {
        out.set("trailing_hex",
                Json::string_value(extra_hex(body.data() + need, body.size() - need)));
    }
    return true;
}

bool build_xdxr(const Bytes& raw_request, const Json& in, Bytes& body,
                std::string& error) {
    (void)raw_request;
    body.clear();
    if (in.type != Json::Type::Object) {
        error = "XDXR document must be a JSON object";
        return false;
    }
    const std::string root_ctx = "XDXR";
    std::uint64_t v = 0;
    if (!json_u64_required(in, "market", 0xffff, v, error, root_ctx)) return false;
    put_u16(body, static_cast<std::uint16_t>(v));
    if (!json_u64_required(in, "market_or", 0xff, v, error, root_ctx)) return false;
    body.push_back(static_cast<std::uint8_t>(v));
    Bytes code;
    if (!json_hex_fixed(in, "code_hex", 6, code, error, root_ctx)) return false;
    body.insert(body.end(), code.begin(), code.end());

    const Json* records = in.get("records");
    if (!records || records->type != Json::Type::Array) {
        error = "XDXR: missing array field 'records'";
        return false;
    }
    if (records->array.size() > 0xffff) {
        error = "XDXR: too many records";
        return false;
    }
    {
        bool present = false;
        std::uint64_t count_field = 0;
        if (!json_u64(in, "count", 0xffff, count_field, false, present, error, root_ctx))
            return false;
        if (present && count_field != records->array.size()) {
            error = "XDXR: count does not match records length";
            return false;
        }
    }
    put_u16(body, static_cast<std::uint16_t>(records->array.size()));

    for (std::size_t i = 0; i < records->array.size(); ++i) {
        const Json& rec = records->array[i];
        const std::string ctx = "XDXR record " + std::to_string(i);
        if (rec.type != Json::Type::Object) {
            error = ctx + " must be a JSON object";
            return false;
        }
        if (!json_u64_required(rec, "market", 0xff, v, error, ctx)) return false;
        body.push_back(static_cast<std::uint8_t>(v));
        if (!json_hex_fixed(rec, "code_hex", 6, code, error, ctx)) return false;
        body.insert(body.end(), code.begin(), code.end());
        if (!json_u64_required(rec, "unknown", 0xff, v, error, ctx)) return false;
        body.push_back(static_cast<std::uint8_t>(v));
        if (!json_u64_required(rec, "date_raw", 0xffffffffu, v, error, ctx)) return false;
        put_u32(body, static_cast<std::uint32_t>(v));
        if (!json_u64_required(rec, "category", 0xff, v, error, ctx)) return false;
        std::uint8_t category = static_cast<std::uint8_t>(v);
        body.push_back(category);

        for (int k = 0; k < 4; ++k) {
            const std::string fname = "f" + std::to_string(k + 1);
            std::uint32_t bits = 0;
            bool found = false;
            if (!json_float_bits_optional(rec, fname, bits, found, error, ctx))
                return false;
            if (!found) {
                const char* named = xdxr_slot_name(category, k);
                if (named) {
                    if (!json_float_bits_optional(rec, named, bits, found, error, ctx))
                        return false;
                }
            }
            if (!found) bits = 0;
            put_u32(body, bits);
        }
    }

    Bytes trailing;
    bool has_trailing = false;
    if (!json_hex(in, "trailing_hex", false, trailing, has_trailing, error, root_ctx))
        return false;
    body.insert(body.end(), trailing.begin(), trailing.end());
    return true;
}

// ---------------------------------------------------------------------------
// 0x0010 Finance
// ---------------------------------------------------------------------------

const char* const kFinanceFloatNames[] = {
    "liutongguben",
    "zongguben", "guojiagu", "FaQiRenFaRenGu", "FaRenGu", "BGu", "HGu",
    "MeiGuShouYi", "ZiChanZongJi", "LiuDongZiChanZongJi", "GuDingZiChanJinE",
    "WuXingZiChan", "GuDongRenShu", "LiuDongFuZhaiHeJi", "changqifuzhai",
    "ZiBenGongJiJin", "GuiMuQuanYiHeJi", "YinYeZongShouRu", "YinYeChengBen",
    "YingShouZhangKuan", "YinYeLiRun", "TouZiShouYi", "JingYinXianJinLiuJinE",
    "zongxianjinliu", "CunHuo", "LiRunZongE", "ShuiHouLiRun", "GuiMuJinLiRun",
    "WeiFenLiRun", "MeiGuJinZiChan", "baoliu2"};

constexpr std::size_t kFinanceFloatCount =
    sizeof(kFinanceFloatNames) / sizeof(kFinanceFloatNames[0]);

bool parse_finance(const Bytes& raw_request, const Bytes& body, Json& out,
                   std::string& error) {
    (void)raw_request;
    out = Json::object_value();
    if (body.size() != 145) {
        error = "Finance body must be exactly 145 bytes, got " +
                std::to_string(body.size());
        return false;
    }
    const std::uint8_t* p = body.data();
    out.set("num", Json::int_value(read_u16(p)));
    out.set("market", Json::int_value(p[2]));
    out.set("code_hex", Json::string_value(extra_hex(p + 3, 6)));
    out.set("code", Json::string_value(text_prefix(p + 3, 6)));

    auto put_float = [&](const char* name, std::size_t off) {
        json_set_float(out, name, read_u32(p + off));
    };
    put_float(kFinanceFloatNames[0], 9);
    out.set("province", Json::int_value(read_u16(p + 13)));
    out.set("industry", Json::int_value(read_u16(p + 15)));
    out.set("updated_date", Json::int_value(read_u32(p + 17)));
    out.set("ipo_date", Json::int_value(read_u32(p + 21)));
    for (std::size_t i = 1; i < kFinanceFloatCount; ++i) {
        put_float(kFinanceFloatNames[i], 25 + (i - 1) * 4);
    }
    return true;
}

bool build_finance(const Bytes& raw_request, const Json& in, Bytes& body,
                   std::string& error) {
    (void)raw_request;
    body.clear();
    if (in.type != Json::Type::Object) {
        error = "Finance document must be a JSON object";
        return false;
    }
    const std::string ctx = "Finance";
    std::uint64_t v = 0;
    if (!json_u64_required(in, "num", 0xffff, v, error, ctx)) return false;
    put_u16(body, static_cast<std::uint16_t>(v));
    if (!json_u64_required(in, "market", 0xff, v, error, ctx)) return false;
    body.push_back(static_cast<std::uint8_t>(v));
    Bytes code;
    if (!json_hex_fixed(in, "code_hex", 6, code, error, ctx)) return false;
    body.insert(body.end(), code.begin(), code.end());

    std::uint32_t bits = 0;
    if (!json_float_bits(in, kFinanceFloatNames[0], bits, error, ctx)) return false;
    put_u32(body, bits);
    if (!json_u64_required(in, "province", 0xffff, v, error, ctx)) return false;
    put_u16(body, static_cast<std::uint16_t>(v));
    if (!json_u64_required(in, "industry", 0xffff, v, error, ctx)) return false;
    put_u16(body, static_cast<std::uint16_t>(v));
    if (!json_u64_required(in, "updated_date", 0xffffffffu, v, error, ctx)) return false;
    put_u32(body, static_cast<std::uint32_t>(v));
    if (!json_u64_required(in, "ipo_date", 0xffffffffu, v, error, ctx)) return false;
    put_u32(body, static_cast<std::uint32_t>(v));
    for (std::size_t i = 1; i < kFinanceFloatCount; ++i) {
        if (!json_float_bits(in, kFinanceFloatNames[i], bits, error, ctx)) return false;
        put_u32(body, bits);
    }
    return true;
}

// ---------------------------------------------------------------------------
// 0x02cf Category
// ---------------------------------------------------------------------------

bool parse_category(const Bytes& raw_request, const Bytes& body, Json& out,
                    std::string& error) {
    (void)raw_request;
    out = Json::object_value();
    if (body.size() < 2) {
        error = "Category body shorter than count";
        return false;
    }
    std::uint16_t count = read_u16(body.data());
    std::size_t need = 2 + static_cast<std::size_t>(count) * 152;
    if (body.size() < need) {
        error = "Category body truncated: " + std::to_string(count) +
                " categories need " + std::to_string(need) + " bytes, got " +
                std::to_string(body.size());
        return false;
    }
    out.set("count", Json::int_value(count));
    Json categories = Json::array_value();
    for (std::uint32_t i = 0; i < count; ++i) {
        const std::uint8_t* r = body.data() + 2 + static_cast<std::size_t>(i) * 152;
        Json cat = Json::object_value();
        cat.set("name_hex", Json::string_value(extra_hex(r, 64)));
        cat.set("filename_hex", Json::string_value(extra_hex(r + 64, 80)));
        cat.set("start", Json::int_value(read_u32(r + 144)));
        cat.set("length", Json::int_value(read_u32(r + 148)));
        categories.array.push_back(std::move(cat));
    }
    out.set("categories", std::move(categories));
    if (body.size() > need) {
        out.set("trailing_hex",
                Json::string_value(extra_hex(body.data() + need, body.size() - need)));
    }
    return true;
}

bool build_category(const Bytes& raw_request, const Json& in, Bytes& body,
                    std::string& error) {
    (void)raw_request;
    body.clear();
    if (in.type != Json::Type::Object) {
        error = "Category document must be a JSON object";
        return false;
    }
    const std::string ctx = "Category";
    const Json* categories = in.get("categories");
    if (!categories || categories->type != Json::Type::Array) {
        error = "Category: missing array field 'categories'";
        return false;
    }
    if (categories->array.size() > 0xffff) {
        error = "Category: too many categories";
        return false;
    }
    {
        bool present = false;
        std::uint64_t count_field = 0;
        if (!json_u64(in, "count", 0xffff, count_field, false, present, error, ctx))
            return false;
        if (present && count_field != categories->array.size()) {
            error = "Category: count does not match categories length";
            return false;
        }
    }
    put_u16(body, static_cast<std::uint16_t>(categories->array.size()));
    std::uint64_t v = 0;
    Bytes text;
    for (std::size_t i = 0; i < categories->array.size(); ++i) {
        const Json& cat = categories->array[i];
        const std::string cctx = "Category entry " + std::to_string(i);
        if (cat.type != Json::Type::Object) {
            error = cctx + " must be a JSON object";
            return false;
        }
        if (!json_hex_fixed(cat, "name_hex", 64, text, error, cctx)) return false;
        body.insert(body.end(), text.begin(), text.end());
        if (!json_hex_fixed(cat, "filename_hex", 80, text, error, cctx)) return false;
        body.insert(body.end(), text.begin(), text.end());
        if (!json_u64_required(cat, "start", 0xffffffffu, v, error, cctx)) return false;
        put_u32(body, static_cast<std::uint32_t>(v));
        if (!json_u64_required(cat, "length", 0xffffffffu, v, error, cctx)) return false;
        put_u32(body, static_cast<std::uint32_t>(v));
    }
    Bytes trailing;
    bool has_trailing = false;
    if (!json_hex(in, "trailing_hex", false, trailing, has_trailing, error, ctx))
        return false;
    body.insert(body.end(), trailing.begin(), trailing.end());
    return true;
}

// ---------------------------------------------------------------------------
// 0x02d0 Content
// ---------------------------------------------------------------------------

bool parse_content(const Bytes& raw_request, const Bytes& body, Json& out,
                   std::string& error) {
    (void)raw_request;
    out = Json::object_value();
    if (body.size() < 12) {
        error = "Content body shorter than 12-byte header";
        return false;
    }
    const std::uint8_t* p = body.data();
    std::uint16_t length = read_u16(p + 10);
    std::size_t available = body.size() - 12;
    std::size_t content_len = available < length ? available : length;
    out.set("market", Json::int_value(read_u16(p)));
    out.set("code_hex", Json::string_value(extra_hex(p + 2, 6)));
    out.set("code", Json::string_value(text_prefix(p + 2, 6)));
    out.set("market_or", Json::int_value(read_u16(p + 8)));
    out.set("length", Json::int_value(length));
    out.set("content_hex", Json::string_value(extra_hex(p + 12, content_len)));
    out.set("content_bytes", Json::int_value(
        static_cast<std::int64_t>(content_len)));
    out.set("short_read", Json::boolean_value(available < length));
    bool has_trailing = available > length;
    out.set("has_trailing", Json::boolean_value(has_trailing));
    if (has_trailing) {
        out.set("trailing_hex", Json::string_value(extra_hex(p + 12 + length,
                                                             available - length)));
    }
    return true;
}

bool build_content(const Bytes& raw_request, const Json& in, Bytes& body,
                   std::string& error) {
    (void)raw_request;
    body.clear();
    if (in.type != Json::Type::Object) {
        error = "Content document must be a JSON object";
        return false;
    }
    const std::string ctx = "Content";
    std::uint64_t v = 0;
    if (!json_u64_required(in, "market", 0xffff, v, error, ctx)) return false;
    put_u16(body, static_cast<std::uint16_t>(v));
    Bytes code;
    if (!json_hex_fixed(in, "code_hex", 6, code, error, ctx)) return false;
    body.insert(body.end(), code.begin(), code.end());
    if (!json_u64_required(in, "market_or", 0xffff, v, error, ctx)) return false;
    put_u16(body, static_cast<std::uint16_t>(v));
    if (!json_u64_required(in, "length", 0xffff, v, error, ctx)) return false;
    std::uint16_t length = static_cast<std::uint16_t>(v);
    put_u16(body, length);

    Bytes content;
    bool present = false;
    if (!json_hex(in, "content_hex", false, content, present, error, ctx))
        return false;
    if (!present) {
        // Accept a literal `content` string when no hex payload is provided.
        const Json* c = in.get("content");
        if (c && c->type == Json::Type::String) {
            content.assign(c->string.begin(), c->string.end());
        } else {
            error = "Content: missing field 'content_hex'";
            return false;
        }
    }
    if (content.size() > length) {
        error = "Content: content_hex is longer than the declared length";
        return false;
    }
    body.insert(body.end(), content.begin(), content.end());
    Bytes trailing;
    bool has_trailing = false;
    if (!json_hex(in, "trailing_hex", false, trailing, has_trailing, error, ctx))
        return false;
    body.insert(body.end(), trailing.begin(), trailing.end());
    return true;
}

// ---------------------------------------------------------------------------
// 0x052d K_Line_Offset
//
// The legacy parser is `class K_Line_Offset(K_Line): pass`: it uses the very
// same response decoder as K_Line (0x0523) and the same request body layout
// (market, code, period, times, start, count, adjust, 8 reserved bytes).
// Period lives at payload offset 8 (after the 2-byte msg id) and is only used
// by the legacy up/down-count date heuristic.
// ---------------------------------------------------------------------------

bool is_minute_period(std::uint16_t period) {
    return period < 4 || period == 7 || period == 8;
}

int days_in_month(int year, int month) {
    static const int kDays[12] = {31, 28, 31, 30, 31, 30,
                                  31, 31, 30, 31, 30, 31};
    if (month == 2) {
        bool leap = (year % 4 == 0 && year % 100 != 0) || (year % 400 == 0);
        return leap ? 29 : 28;
    }
    return kDays[month - 1];
}

bool valid_ymd(int year, int month, int day) {
    if (year < 1 || year > 9999) return false;
    if (month < 1 || month > 12) return false;
    if (day < 1 || day > days_in_month(year, month)) return false;
    return true;
}

// Mirrors the legacy `to_datetime(num, with_time)` validation: invalid dates
// (or a year after the current year) make the heuristic treat the next four
// bytes as up/down counts rather than the next bar's date.
bool decode_kline_datetime(std::uint32_t num, bool minute_category, int now_year,
                           int& year, int& month, int& day, int& hour, int& minute) {
    if (minute_category) {
        std::uint32_t zip = num & 0xFFFFu;
        year = static_cast<int>(zip >> 11) + 2004;
        int md = static_cast<int>(zip & 0x7FFu);
        month = md / 100;
        day = md % 100;
        std::uint32_t minutes = num >> 16;
        hour = static_cast<int>(minutes / 60);
        minute = static_cast<int>(minutes % 60);
        if (year > now_year) return false;
        if (!valid_ymd(year, month, day)) return false;
        if (hour > 23) return false;
        return true;
    }
    year = static_cast<int>(num / 10000);
    month = static_cast<int>((num % 10000) / 100);
    day = static_cast<int>(num % 100);
    hour = 15;
    minute = 0;
    if (year > now_year) return false;
    if (!valid_ymd(year, month, day)) return false;
    return true;
}

int current_year() {
    std::string today = shanghai_date(now_ms());
    if (today.size() < 4) return 9999;
    int y = 0;
    for (int i = 0; i < 4; ++i) {
        if (today[i] < '0' || today[i] > '9') return 9999;
        y = y * 10 + (today[i] - '0');
    }
    return y;
}

bool kline_offset_period(const Bytes& raw_request, std::uint16_t& period,
                         std::string& error) {
    std::string payload = extra_body_after_msg(raw_request);
    if (payload.size() >= 10) {
        period = read_u16(reinterpret_cast<const std::uint8_t*>(payload.data()) + 8);
        return true;
    }
    // Tolerate callers whose request header left the length fields zero but
    // still provided the complete 10-byte header + msg id + K-line payload.
    if (raw_request.size() >= 22) {
        period = read_u16(raw_request.data() + 20);
        return true;
    }
    error = "K_Line_Offset request payload too short for the period field";
    return false;
}

// The legacy get_price() reader accepts non-minimal varints and, after eight
// continuation bytes, stops even if the eighth byte still had bit 0x80 set.
// read_varint() is stricter about that last form, so reproduce the legacy
// reader for those bodies and keep the original bytes in *_hex fields.
bool take_kline_varint(const Bytes& body, std::size_t& pos, std::int64_t& value,
                       std::string& wire_hex, const char* field,
                       const std::string& ctx, std::string& error) {
    if (pos >= body.size()) {
        error = ctx + ": truncated varint field '" + field + "'";
        return false;
    }
    const std::size_t start = pos;
    if (!read_varint(body, pos, value)) {
        pos = start;
        const std::uint8_t first = body[pos++];
        std::uint64_t magnitude = first & 0x3F;
        const bool negative = (first & 0x40) != 0;
        if (first & 0x80) {
            int shift = 6;
            for (int i = 0; i < 8; ++i) {
                if (pos >= body.size()) {
                    error = ctx + ": malformed varint field '" + field + "'";
                    return false;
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

bool parse_kline_offset(const Bytes& raw_request, const Bytes& body, Json& out,
                        std::string& error) {
    out = Json::object_value();
    std::uint16_t period = 0;
    if (!kline_offset_period(raw_request, period, error)) return false;
    if (body.size() < 2) {
        error = "K_Line_Offset body shorter than count";
        return false;
    }
    std::uint16_t count = read_u16(body.data());
    bool minute_category = is_minute_period(period);
    int now_year = current_year();
    out.set("period", Json::int_value(period));
    out.set("count", Json::int_value(count));

    Json bars = Json::array_value();
    std::size_t pos = 2;
    for (std::uint32_t i = 0; i < count; ++i) {
        const std::string ctx = "K_Line_Offset bar " + std::to_string(i);
        if (pos + 4 > body.size()) {
            error = ctx + ": date truncated";
            return false;
        }
        std::uint32_t date_num = read_u32(body.data() + pos);
        pos += 4;
        int year = 0, month = 0, day = 0, hour = 0, minute = 0;
        if (!decode_kline_datetime(date_num, minute_category, now_year, year,
                                   month, day, hour, minute)) {
            error = ctx + ": invalid date_num " + std::to_string(date_num);
            return false;
        }
        std::int64_t open_raw = 0, close_raw = 0, high_raw = 0, low_raw = 0;
        std::string open_hex, close_hex, high_hex, low_hex;
        if (!take_kline_varint(body, pos, open_raw, open_hex, "open_raw", ctx, error) ||
            !take_kline_varint(body, pos, close_raw, close_hex, "close_raw", ctx, error) ||
            !take_kline_varint(body, pos, high_raw, high_hex, "high_raw", ctx, error) ||
            !take_kline_varint(body, pos, low_raw, low_hex, "low_raw", ctx, error)) {
            return false;
        }
        if (pos + 8 > body.size()) {
            error = ctx + ": truncated volume/amount";
            return false;
        }
        std::uint32_t volume_bits = read_u32(body.data() + pos);
        std::uint32_t amount_bits = read_u32(body.data() + pos + 4);
        pos += 8;

        Json bar = Json::object_value();
        bar.set("date_num", Json::int_value(date_num));
        char dt[40];
        std::snprintf(dt, sizeof(dt), "%04d-%02d-%02d %02d:%02d:00",
                      year, month, day, hour, minute);
        bar.set("datetime", Json::string_value(dt));
        bar.set("open_raw", Json::int_value(open_raw));
        bar.set("close_raw", Json::int_value(close_raw));
        bar.set("high_raw", Json::int_value(high_raw));
        bar.set("low_raw", Json::int_value(low_raw));
        bar.set("open_raw_hex", Json::string_value(open_hex));
        bar.set("close_raw_hex", Json::string_value(close_hex));
        bar.set("high_raw_hex", Json::string_value(high_hex));
        bar.set("low_raw_hex", Json::string_value(low_hex));
        // Legacy display names (values are the unscaled varint ints).
        bar.set("open", Json::int_value(open_raw));
        bar.set("close", Json::int_value(close_raw));
        bar.set("high", Json::int_value(high_raw));
        bar.set("low", Json::int_value(low_raw));
        bar.set("volume_bits",
                Json::int_value(static_cast<std::int64_t>(volume_bits)));
        bar.set("volume",
                Json::double_value(static_cast<double>(float_from_bits(volume_bits))));
        bar.set("vol",
                Json::double_value(static_cast<double>(float_from_bits(volume_bits))));
        bar.set("amount_bits",
                Json::int_value(static_cast<std::int64_t>(amount_bits)));
        bar.set("amount",
                Json::double_value(static_cast<double>(float_from_bits(amount_bits))));

        bool has_counts = false;
        std::uint16_t up_count = 0;
        std::uint16_t down_count = 0;
        if (pos < body.size()) {
            if (body.size() - pos < 4) {
                error = ctx + ": truncated optional count/date tail (1-3 bytes)";
                return false;
            }
            std::uint32_t peek = read_u32(body.data() + pos);
            int ny = 0, nm = 0, nd = 0, nh = 0, nmin = 0;
            bool next_ok = decode_kline_datetime(peek, minute_category, now_year,
                                                 ny, nm, nd, nh, nmin);
            // Legacy: next 4 bytes are a date only when they decode and their
            // year is not earlier than the current bar's year.
            bool next_is_date = next_ok && ny >= year;
            if (!next_is_date) {
                has_counts = true;
                up_count = read_u16(body.data() + pos);
                down_count = read_u16(body.data() + pos + 2);
                pos += 4;
            }
        }
        bar.set("has_counts", Json::boolean_value(has_counts));
        bar.set("up_count", Json::int_value(up_count));
        bar.set("down_count", Json::int_value(down_count));
        bars.array.push_back(std::move(bar));
    }
    out.set("bars", std::move(bars));
    if (pos < body.size()) {
        out.set("trailing_hex",
                Json::string_value(extra_hex(body.data() + pos, body.size() - pos)));
    }
    return true;
}

bool build_kline_offset(const Bytes& raw_request, const Json& in, Bytes& body,
                        std::string& error) {
    (void)raw_request;
    body.clear();
    if (in.type != Json::Type::Object) {
        error = "K_Line_Offset document must be a JSON object";
        return false;
    }
    const Json* bars = in.get("bars");
    if (!bars || bars->type != Json::Type::Array) {
        error = "K_Line_Offset: missing array field 'bars'";
        return false;
    }
    if (bars->array.size() > 0xffff) {
        error = "K_Line_Offset: too many bars";
        return false;
    }
    {
        bool present = false;
        std::uint64_t count_field = 0;
        if (!json_u64(in, "count", 0xffff, count_field, false, present, error,
                      "K_Line_Offset"))
            return false;
        if (present && count_field != bars->array.size()) {
            error = "K_Line_Offset: count does not match bars length";
            return false;
        }
    }
    put_u16(body, static_cast<std::uint16_t>(bars->array.size()));

    for (std::size_t i = 0; i < bars->array.size(); ++i) {
        const Json& bar = bars->array[i];
        const std::string ctx = "K_Line_Offset bar " + std::to_string(i);
        if (bar.type != Json::Type::Object) {
            error = ctx + " must be a JSON object";
            return false;
        }
        std::uint64_t date_num = 0;
        if (!json_u64_required(bar, "date_num", 0xffffffffu, date_num, error, ctx))
            return false;
        put_u32(body, static_cast<std::uint32_t>(date_num));

        auto read_price = [&](const char* raw_key, const char* legacy_key,
                              std::int64_t& out) -> bool {
            const Json* p = bar.get(raw_key);
            if (!p) p = bar.get(legacy_key);
            if (!p) {
                error = ctx + ": missing integer field '" + raw_key + "'";
                return false;
            }
            if (p->type != Json::Type::Int) {
                error = ctx + ": field '" + raw_key + "' must be an integer";
                return false;
            }
            out = p->integer;
            return true;
        };
        std::int64_t open_raw = 0, close_raw = 0, high_raw = 0, low_raw = 0;
        if (!read_price("open_raw", "open", open_raw) ||
            !read_price("close_raw", "close", close_raw) ||
            !read_price("high_raw", "high", high_raw) ||
            !read_price("low_raw", "low", low_raw))
            return false;
        auto append_price_varint = [&](const char* key, std::int64_t value) -> bool {
            const std::string hex_key = std::string(key) + "_hex";
            if (const Json* wire = bar.get(hex_key)) {
                if (wire->type != Json::Type::String) {
                    error = ctx + ": field '" + hex_key + "' must be a hex string";
                    return false;
                }
                Bytes raw;
                if (!decode_hex_strict(wire->string, raw, error, ctx, hex_key.c_str()))
                    return false;
                if (raw.empty()) {
                    error = ctx + ": field '" + hex_key + "' must not be empty";
                    return false;
                }
                body.insert(body.end(), raw.begin(), raw.end());
                return true;
            }
            write_varint(body, value);
            return true;
        };
        if (!append_price_varint("open_raw", open_raw) ||
            !append_price_varint("close_raw", close_raw) ||
            !append_price_varint("high_raw", high_raw) ||
            !append_price_varint("low_raw", low_raw))
            return false;

        auto read_price_float = [&](const char* primary, const char* fallback,
                                    std::uint32_t& bits) -> bool {
            bool found = false;
            if (!json_float_bits_optional(bar, primary, bits, found, error, ctx))
                return false;
            if (found) return true;
            if (fallback) {
                if (!json_float_bits_optional(bar, fallback, bits, found, error, ctx))
                    return false;
                if (found) return true;
            }
            error = ctx + ": missing float field '" + primary + "'";
            return false;
        };
        std::uint32_t volume_bits = 0, amount_bits = 0;
        if (!read_price_float("volume", "vol", volume_bits)) return false;
        if (!read_price_float("amount", nullptr, amount_bits)) return false;
        put_u32(body, volume_bits);
        put_u32(body, amount_bits);

        bool has_counts = false;
        if (const Json* hc = bar.get("has_counts")) {
            if (hc->type != Json::Type::Bool) {
                error = ctx + ": field 'has_counts' must be a boolean";
                return false;
            }
            has_counts = hc->boolean;
        } else if (bar.get("up_count") || bar.get("down_count")) {
            has_counts = true;
        }
        if (has_counts) {
            std::uint64_t up = 0, down = 0;
            bool present = false;
            if (!json_u64(bar, "up_count", 0xffff, up, false, present, error, ctx))
                return false;
            if (!json_u64(bar, "down_count", 0xffff, down, false, present, error, ctx))
                return false;
            put_u16(body, static_cast<std::uint16_t>(up));
            put_u16(body, static_cast<std::uint16_t>(down));
        }
    }

    Bytes trailing;
    bool has_trailing = false;
    if (!json_hex(in, "trailing_hex", false, trailing, has_trailing, error,
                  "K_Line_Offset"))
        return false;
    body.insert(body.end(), trailing.begin(), trailing.end());
    return true;
}

// ---------------------------------------------------------------------------
// Registration (run at static initialization time).
// ---------------------------------------------------------------------------

[[maybe_unused]] const bool kStandardInfoCodecsRegistered = [] {
    register_extra_codec({0x000f, "quotation.XDXR", parse_xdxr, build_xdxr, nullptr});
    register_extra_codec({0x0010, "quotation.Finance", parse_finance, build_finance, nullptr});
    register_extra_codec({0x02cf, "quotation.Category", parse_category, build_category, nullptr});
    register_extra_codec({0x02d0, "quotation.Content", parse_content, build_content, nullptr});
    register_extra_codec({0x052d, "quotation.K_Line_Offset", parse_kline_offset,
                          build_kline_offset, nullptr});
    return true;
}();

}  // namespace
}  // namespace tdx
