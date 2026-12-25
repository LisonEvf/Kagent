#pragma once

// Small dependency-free JSON value used by the generic protocol documents in
// serve.documents.  Protocol codecs can serialize parsed records as named JSON
// fields and rebuild their wire body from those fields, without a third-party
// JSON dependency in the C++ build.

#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <iomanip>
#include <sstream>
#include <string>
#include <utility>
#include <vector>

namespace tdx {

struct Json {
    enum class Type { Null, Bool, Int, Double, String, Array, Object };
    Type type = Type::Null;
    bool boolean = false;
    std::int64_t integer = 0;
    double number = 0.0;
    std::string string;
    std::vector<Json> array;
    std::vector<std::pair<std::string, Json>> object;

    static Json null() { return Json{}; }
    static Json boolean_value(bool b) { Json j; j.type = Type::Bool; j.boolean = b; return j; }
    static Json int_value(std::int64_t i) { Json j; j.type = Type::Int; j.integer = i; return j; }
    static Json double_value(double d) { Json j; j.type = Type::Double; j.number = d; return j; }
    static Json string_value(std::string s) { Json j; j.type = Type::String; j.string = std::move(s); return j; }
    static Json array_value() { Json j; j.type = Type::Array; return j; }
    static Json object_value() { Json j; j.type = Type::Object; return j; }

    Json& set(const std::string& key, Json value) {
        if (type != Type::Object) { type = Type::Object; object.clear(); }
        for (auto& kv : object) {
            if (kv.first == key) { kv.second = std::move(value); return kv.second; }
        }
        object.emplace_back(key, std::move(value));
        return object.back().second;
    }
    const Json* get(const std::string& key) const {
        if (type != Type::Object) return nullptr;
        for (const auto& kv : object) if (kv.first == key) return &kv.second;
        return nullptr;
    }
    bool is_null() const { return type == Type::Null; }
    bool as_bool(bool fallback = false) const { return type == Type::Bool ? boolean : fallback; }
    std::int64_t as_int(std::int64_t fallback = 0) const {
        return type == Type::Int ? integer : type == Type::Double ? static_cast<std::int64_t>(number) : fallback;
    }
    double as_double(double fallback = 0.0) const {
        return type == Type::Double ? number : type == Type::Int ? static_cast<double>(integer) : fallback;
    }
    const std::string& as_string() const { return string; }
};

inline std::string json_quote(const std::string& s) {
    static const char* hex = "0123456789abcdef";
    std::string out = "\"";
    for (std::size_t i = 0; i < s.size();) {
        const unsigned char c = static_cast<unsigned char>(s[i]);
        if (c < 0x80) {
            switch (c) {
                case '"': out += "\\\""; break;
                case '\\': out += "\\\\"; break;
                case '\n': out += "\\n"; break;
                case '\r': out += "\\r"; break;
                case '\t': out += "\\t"; break;
                default:
                    if (c < 0x20) {
                        // NUL/其他控制字节同样可能来自固定宽度行情字段；DuckDB
                        // 的 JSON/VARCHAR 不接受 \u0000，统一降级为 '?'。
                        out.push_back('?');
                    } else {
                        out += static_cast<char>(c);
                    }
            }
            ++i;
            continue;
        }
        // TDX 行情中的中文名常是 GBK 原始字节；DuckDB 的 VARCHAR 只接受
        // 合法 UTF-8，否则 doc 落库直接失败。原始字节已经保存在 *_hex
        // 字段里供协议重建，这里是给文档展示层的 UTF-8 安全视图。
        std::size_t need = 0;
        std::uint32_t cp = 0;
        if (c >= 0xC2 && c <= 0xDF) { need = 1; cp = c & 0x1F; }
        else if (c >= 0xE0 && c <= 0xEF) { need = 2; cp = c & 0x0F; }
        else if (c >= 0xF0 && c <= 0xF4) { need = 3; cp = c & 0x07; }
        bool ok = need > 0 && i + need < s.size();
        for (std::size_t k = 1; ok && k <= need; ++k) {
            const unsigned char cc = static_cast<unsigned char>(s[i + k]);
            if ((cc & 0xC0) != 0x80) ok = false;
            else cp = (cp << 6) | (cc & 0x3F);
        }
        // 完整 UTF-8 合法性：拒绝 overlong、代理区、>U+10FFFF、NUL。
        if (ok && ((need == 1 && cp < 0x80) || (need == 2 && cp < 0x800) ||
                   (need == 3 && cp < 0x10000) ||
                   (cp >= 0xD800 && cp <= 0xDFFF) || cp > 0x10FFFF || cp == 0)) {
            ok = false;
        }
        if (!ok) {
            out.push_back('?');
            ++i;
            continue;
        }
        out.append(s, i, need + 1);
        i += need + 1;
    }
    out += '"';
    return out;
}

inline std::string json_dump(const Json& j) {
    std::ostringstream os;
    os << std::setprecision(17);
    switch (j.type) {
        case Json::Type::Null: return "null";
        case Json::Type::Bool: return j.boolean ? "true" : "false";
        case Json::Type::Int: return std::to_string(j.integer);
        case Json::Type::Double:
            if (!std::isfinite(j.number)) return "null";
            os << j.number;
            return os.str();
        case Json::Type::String: return json_quote(j.string);
        case Json::Type::Array: {
            std::string out = "[";
            for (std::size_t i = 0; i < j.array.size(); ++i) {
                if (i) out += ",";
                out += json_dump(j.array[i]);
            }
            return out + "]";
        }
        case Json::Type::Object: {
            std::string out = "{";
            for (std::size_t i = 0; i < j.object.size(); ++i) {
                if (i) out += ",";
                out += json_quote(j.object[i].first) + ":" + json_dump(j.object[i].second);
            }
            return out + "}";
        }
    }
    return "null";
}

class JsonParser {
public:
    explicit JsonParser(const std::string& s) : s_(s) {}
    bool parse(Json& out, std::string& error) {
        skip();
        if (!value(out, error)) return false;
        skip();
        if (p_ != s_.size()) { error = "trailing JSON bytes"; return false; }
        return true;
    }
private:
    const std::string& s_;
    std::size_t p_ = 0;
    void skip() { while (p_ < s_.size() && (s_[p_] == ' ' || s_[p_] == '\n' || s_[p_] == '\r' || s_[p_] == '\t')) ++p_; }
    bool value(Json& out, std::string& e) {
        skip();
        if (p_ >= s_.size()) { e = "unexpected end of JSON"; return false; }
        char c = s_[p_];
        if (c == '{') return object(out, e);
        if (c == '[') return array(out, e);
        if (c == '"') { out = Json::string_value(""); return str(out.string, e); }
        if (c == 't' && s_.compare(p_, 4, "true") == 0) { p_ += 4; out = Json::boolean_value(true); return true; }
        if (c == 'f' && s_.compare(p_, 5, "false") == 0) { p_ += 5; out = Json::boolean_value(false); return true; }
        if (c == 'n' && s_.compare(p_, 4, "null") == 0) { p_ += 4; out = Json::null(); return true; }
        if (c == '-' || (c >= '0' && c <= '9')) return number(out, e);
        e = "invalid JSON token"; return false;
    }
    bool object(Json& out, std::string& e) {
        ++p_; out = Json::object_value(); skip();
        if (p_ < s_.size() && s_[p_] == '}') { ++p_; return true; }
        for (;;) {
            skip();
            if (p_ >= s_.size() || s_[p_] != '"') { e = "object key must be string"; return false; }
            std::string key; if (!str(key, e)) return false;
            skip(); if (p_ >= s_.size() || s_[p_] != ':') { e = "missing colon"; return false; }
            ++p_;
            Json val; if (!value(val, e)) return false;
            out.set(key, std::move(val));
            skip();
            if (p_ >= s_.size()) { e = "unexpected end of object"; return false; }
            if (s_[p_] == '}') { ++p_; return true; }
            if (s_[p_] != ',') { e = "expected comma in object"; return false; }
            ++p_;
        }
    }
    bool array(Json& out, std::string& e) {
        ++p_; out = Json::array_value(); skip();
        if (p_ < s_.size() && s_[p_] == ']') { ++p_; return true; }
        for (;;) {
            Json val; if (!value(val, e)) return false;
            out.array.push_back(std::move(val));
            skip();
            if (p_ >= s_.size()) { e = "unexpected end of array"; return false; }
            if (s_[p_] == ']') { ++p_; return true; }
            if (s_[p_] != ',') { e = "expected comma in array"; return false; }
            ++p_;
        }
    }
    static int hx(char c) {
        if (c >= '0' && c <= '9') return c - '0';
        if (c >= 'a' && c <= 'f') return c - 'a' + 10;
        if (c >= 'A' && c <= 'F') return c - 'A' + 10;
        return -1;
    }
    bool str(std::string& out, std::string& e) {
        if (p_ >= s_.size() || s_[p_] != '"') { e = "expected string"; return false; }
        ++p_; out.clear();
        while (p_ < s_.size()) {
            unsigned char c = static_cast<unsigned char>(s_[p_++]);
            if (c == '"') return true;
            if (c != '\\') { out += static_cast<char>(c); continue; }
            if (p_ >= s_.size()) { e = "bad JSON escape"; return false; }
            char x = s_[p_++];
            switch (x) {
                case '"': out += '"'; break;
                case '\\': out += '\\'; break;
                case '/': out += '/'; break;
                case 'n': out += '\n'; break;
                case 'r': out += '\r'; break;
                case 't': out += '\t'; break;
                case 'b': out += '\b'; break;
                case 'f': out += '\f'; break;
                case 'u': {
                    if (p_ + 4 > s_.size()) { e = "short unicode escape"; return false; }
                    int a = hx(s_[p_]), b = hx(s_[p_ + 1]), c = hx(s_[p_ + 2]), d = hx(s_[p_ + 3]);
                    if (a < 0 || b < 0 || c < 0 || d < 0) { e = "bad unicode escape"; return false; }
                    p_ += 4;
                    int code = (a << 12) | (b << 8) | (c << 4) | d;
                    // Our writer uses \u00XX to preserve arbitrary bytes.  Bytes
                    // 0x80..0xFF are reconstructed as original single bytes.
                    out += static_cast<char>(code & 0xFF);
                    break;
                }
                default: e = "unknown JSON escape"; return false;
            }
        }
        e = "unterminated JSON string"; return false;
    }
    bool number(Json& out, std::string& e) {
        std::size_t start = p_;
        bool so_far_int = true;
        if (s_[p_] == '-') ++p_;
        std::size_t digits = p_;
        while (p_ < s_.size() && s_[p_] >= '0' && s_[p_] <= '9') ++p_;
        if (p_ == digits) { e = "bad number"; return false; }
        if (p_ < s_.size() && s_[p_] == '.') { so_far_int = false; ++p_; while (p_ < s_.size() && s_[p_] >= '0' && s_[p_] <= '9') ++p_; }
        if (p_ < s_.size() && (s_[p_] == 'e' || s_[p_] == 'E')) {
            so_far_int = false; ++p_; if (p_ < s_.size() && (s_[p_] == '+' || s_[p_] == '-')) ++p_;
            while (p_ < s_.size() && s_[p_] >= '0' && s_[p_] <= '9') ++p_;
        }
        std::string num = s_.substr(start, p_ - start);
        try {
            if (so_far_int) out = Json::int_value(std::stoll(num));
            else out = Json::double_value(std::stod(num));
        } catch (...) { e = "number out of range"; return false; }
        return true;
    }
};

inline bool json_parse(const std::string& s, Json& out, std::string& error) {
    JsonParser parser(s);
    return parser.parse(out, error);
}

}  // namespace tdx
