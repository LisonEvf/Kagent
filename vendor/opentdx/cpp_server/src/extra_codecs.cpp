#include "extra_codecs.hpp"

#include <cstdio>

namespace tdx {
namespace {

std::vector<ExtraCodec>& registry() {
    static std::vector<ExtraCodec> r;
    return r;
}

}  // namespace

void register_extra_codec(const ExtraCodec& codec) {
    auto& r = registry();
    for (auto& existing : r) {
        if (existing.msg_id == codec.msg_id) {
            existing = codec;
            return;
        }
    }
    r.push_back(codec);
}

const ExtraCodec* find_extra_codec(std::uint16_t msg_id) {
    for (const auto& codec : registry()) {
        if (codec.msg_id == msg_id) return &codec;
    }
    return nullptr;
}

std::vector<std::uint16_t> extra_codec_ids() {
    std::vector<std::uint16_t> ids;
    for (const auto& codec : registry()) ids.push_back(codec.msg_id);
    return ids;
}

std::string normalize_extra_request_hex(const Bytes& raw_request) {
    std::string h = to_hex(raw_request);
    for (char& c : h) {
        if (c >= 'A' && c <= 'F') c = static_cast<char>(c - 'A' + 'a');
    }
    // bytes 1..4 (hex positions 2..9) are per-call customize
    if (h.size() >= 10) for (std::size_t i = 2; i < 10; ++i) h[i] = '0';
    return h;
}

std::string extra_body_after_msg(const Bytes& raw_request) {
    if (raw_request.size() < 12) return {};
    std::uint16_t b1 = read_u16(raw_request.data() + 6);
    std::uint16_t b2 = read_u16(raw_request.data() + 8);
    std::size_t len = b1 ? b1 : b2;
    if (len < 2 || raw_request.size() < 10 + len) return {};
    return std::string(reinterpret_cast<const char*>(raw_request.data() + 12),
                       reinterpret_cast<const char*>(raw_request.data() + 10 + len));
}

std::string extra_hex(const std::uint8_t* p, std::size_t n) {
    return to_hex(p, n);
}

std::string extra_date_from_yyyymmdd(std::int64_t n) {
    if (n <= 0) n = -n;
    int y = static_cast<int>(n / 10000);
    int m = static_cast<int>((n % 10000) / 100);
    int d = static_cast<int>(n % 100);
    if (y < 1990 || y > 2200 || m < 1 || m > 12 || d < 1 || d > 31) return "";
    char b[16];
    std::snprintf(b, sizeof(b), "%04d-%02d-%02d", y, m, d);
    return b;
}

ExtraTtlClass extra_ttl_class(std::uint16_t msg_id, const Bytes& raw_request) {
    switch (msg_id) {
        // Company / F10 documents: almost static (quarterly at most).
        case 0x000f:  // XDXR
        case 0x0010:  // Finance
        case 0x02cf:  // Category
        case 0x02d0:  // Content
            return ExtraTtlClass::ReferenceLong;
        // Lists, counts and tables: quasi-static market structure.
        case 0x044d:  // List
        case 0x044e:  // Count
        case 0x0450:  // List2
        case 0x1231:  // BoardList
        case 0x23f0:  // ex.Count
        case 0x23f4:  // ex.CategoryList
        case 0x23f5:  // ex.List
        case 0x23f6:  // ex.F23F6
        case 0x2422:  // ex.Table
        case 0x2423:  // ex.TableDetail
        case 0x2562:  // F2562 / GoodsList
            return ExtraTtlClass::Reference;
        // 0x1218 has two variants under one msg_id: belong-board is a slow
        // reference query, capital-flow is a realtime series.
        case 0x1218: {
            const std::string body = extra_body_after_msg(raw_request);
            if (body.find("Stock_ZJLX") != std::string::npos) {
                return ExtraTtlClass::Live;
            }
            if (body.find("Stock_GLHQ") != std::string::npos) {
                return ExtraTtlClass::Reference;
            }
            return (!raw_request.empty() && raw_request[0] == 2)
                       ? ExtraTtlClass::Live
                       : ExtraTtlClass::Reference;
        }
        // 0x124a returns only an 8-byte echo (total is the request count,
        // returned=0); keeping a snapshot has no value.
        case 0x124a:
            return ExtraTtlClass::NoCache;
        default:
            return ExtraTtlClass::Live;
    }
}

const char* extra_ttl_class_name(ExtraTtlClass ttl_class) {
    switch (ttl_class) {
        case ExtraTtlClass::Live: return "live";
        case ExtraTtlClass::Reference: return "reference";
        case ExtraTtlClass::ReferenceLong: return "reference_long";
        case ExtraTtlClass::NoCache: return "no_cache";
    }
    return "unknown";
}

std::int64_t extra_ttl_ms(ExtraTtlClass ttl_class, std::int64_t live_ms,
                          std::int64_t reference_ms,
                          std::int64_t reference_long_ms) {
    switch (ttl_class) {
        case ExtraTtlClass::Reference: return reference_ms;
        case ExtraTtlClass::ReferenceLong: return reference_long_ms;
        case ExtraTtlClass::Live:
        case ExtraTtlClass::NoCache:
        default: return live_ms;
    }
}

}  // namespace tdx
