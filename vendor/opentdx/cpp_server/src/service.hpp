#pragma once

#include "extra_codecs.hpp"
#include "protocol.hpp"
#include "store.hpp"
#include "upstream.hpp"

#include <atomic>
#include <condition_variable>
#include <cstdint>
#include <memory>
#include <mutex>
#include <string>
#include <unordered_map>

namespace tdx {

struct ServiceReply {
    bool ok = false;
    bool from_store = false;
    bool refreshed = false;
    std::string note;
    std::string error;
    Bytes body;
    // Freshness metadata for the HTTP presentation layer.  Numeric series
    // fill `meta`; generic protocol documents fill `document_json` and the
    // document_* fields.
    SnapshotMeta meta;
    std::string document_json;
    std::int64_t document_observed_ms = 0;
    std::int64_t document_expires_ms = 0;
    bool document_finalized = false;
};

class SemanticService {
public:
    SemanticService(SemanticStore& store, UpstreamGateway& gateway,
                    std::int64_t realtime_ttl_ms,
                    std::int64_t reference_ttl_ms = 300000,
                    std::int64_t reference_long_ttl_ms = 3600000);

    ServiceReply handle(const QuerySpec& spec, const Bytes& raw_request);
    // structured_only: skip TDX binary assembly; return the parsed document JSON
    // in ServiceReply::document_json for the native structured socket transport.
    ServiceReply handle_extra(const ExtraCodec& codec, const Bytes& raw_request,
                              bool structured_only = false);

    std::atomic<std::uint64_t> semantic_hits{0};
    std::atomic<std::uint64_t> semantic_misses{0};
    std::atomic<std::uint64_t> stale_refreshes{0};
    std::atomic<std::uint64_t> refresh_ok{0};
    std::atomic<std::uint64_t> refresh_fail{0};
    std::atomic<std::uint64_t> parse_fail{0};

private:
    struct Flight {
        std::mutex mu;
        std::condition_variable cv;
        bool done = false;
        bool ok = false;
    };

    SemanticStore& store_;
    UpstreamGateway& gateway_;
    std::int64_t ttl_ms_;
    std::int64_t reference_ttl_ms_;
    std::int64_t reference_long_ttl_ms_;
    std::mutex flight_mu_;
    std::unordered_map<std::string, std::shared_ptr<Flight>> flights_;

    bool build_body(const QuerySpec& spec, const SnapshotData& snap, Bytes& out,
                    std::string& error) const;
    bool try_ready(const QuerySpec& spec, std::int64_t now, ServiceReply& reply,
                   std::string& error);
    bool refresh(const QuerySpec& spec, const Bytes& raw_request,
                 ServiceReply& reply, std::string& error);
    bool try_extra_ready(const ExtraCodec& codec, const std::string& identity,
                         bool historical, const Bytes& raw_request,
                         std::int64_t now, bool structured_only,
                         ServiceReply& reply,
                         std::string& error);
    bool refresh_extra(const ExtraCodec& codec, const std::string& identity,
                       bool historical, const Bytes& raw_request,
                       std::int64_t ttl_ms, bool structured_only,
                       ServiceReply& reply, std::string& error);
    bool canonical_history_orders(const QuerySpec& spec, Bytes& body,
                                  std::string& error);
};

}  // namespace tdx
