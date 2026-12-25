#pragma once

#include "mini_json.hpp"
#include "protocol.hpp"

#include <cstdint>
#include <string>
#include <vector>

namespace tdx {

// A data-query protocol migrated from the old client's parser registry.
//
// parse() turns one complete upstream business body into a JSON document with
// named fields.  build() must construct the TDX business body again from that
// JSON document (not from the original request or cached wire bytes).
// date_policy() is optional: if the request carries an explicit YYYY-MM-DD
// trade date, set trade_date so the service can apply historical/TTL policy.
struct ExtraCodec {
    std::uint16_t msg_id = 0;
    const char* name = "";
    bool (*parse)(const Bytes& raw_request, const Bytes& body, Json&, std::string&) = nullptr;
    bool (*build)(const Bytes& raw_request, const Json&, Bytes&, std::string&) = nullptr;
    bool (*date_policy)(const Bytes&, std::string& trade_date) = nullptr;
};

void register_extra_codec(const ExtraCodec& codec);
const ExtraCodec* find_extra_codec(std::uint16_t msg_id);
std::vector<std::uint16_t> extra_codec_ids();

// Content-based TTL layers for structured-document protocols.
//   Live          : realtime quote/tick family -> --realtime-ttl-sec (default 3s)
//   Reference     : slowly changing lists/counts -> --reference-ttl-sec (default 300s)
//   ReferenceLong : company/F10 document data -> --reference-long-ttl-sec (default 3600s)
//   NoCache       : low-value echo protocol 0x124a -> fresh parse+build, no snapshot
enum class ExtraTtlClass : std::uint8_t {
    Live = 0,
    Reference = 1,
    ReferenceLong = 2,
    NoCache = 3,
};

ExtraTtlClass extra_ttl_class(std::uint16_t msg_id, const Bytes& raw_request);
const char* extra_ttl_class_name(ExtraTtlClass ttl_class);
std::int64_t extra_ttl_ms(ExtraTtlClass ttl_class, std::int64_t live_ms,
                          std::int64_t reference_ms,
                          std::int64_t reference_long_ms);

// Exact-request identity for generic protocols, normalized only for the
// per-call customize field (header bytes 1..4).
std::string normalize_extra_request_hex(const Bytes& raw_request);

// Helpers for protocol modules.
std::string extra_body_after_msg(const Bytes& raw_request);
std::string extra_hex(const std::uint8_t* p, std::size_t n);
std::string extra_date_from_yyyymmdd(std::int64_t n);

}  // namespace tdx
