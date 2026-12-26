#include "service.hpp"

#include <algorithm>
#include <chrono>
#include <thread>
#include <utility>

namespace tdx {

SemanticService::SemanticService(SemanticStore& store, UpstreamGateway& gateway,
                                 std::int64_t realtime_ttl_ms,
                                 std::int64_t reference_ttl_ms,
                                 std::int64_t reference_long_ttl_ms)
    : store_(store),
      gateway_(gateway),
      ttl_ms_(realtime_ttl_ms),
      reference_ttl_ms_(reference_ttl_ms),
      reference_long_ttl_ms_(reference_long_ttl_ms) {}

bool SemanticService::build_body(const QuerySpec& spec, const SnapshotData& snap,
                                 Bytes& out, std::string& error) const {
    out.clear();
    if (spec.kind == QueryKind::HistoryOrders) {
        HistoryOrdersBody body;
        body.pre_close = static_cast<float>(snap.meta.pre_close);
        body.points.reserve(snap.points.size());
        for (const auto& p : snap.points) {
            HistoryOrderPoint q;
            q.price_delta = p.price_delta;
            q.avg_delta = p.avg_delta;
            q.volume_delta = p.volume_delta;
            q.last_raw = p.last_raw;
            q.avg_scaled = p.avg_scaled;
            body.points.push_back(q);
        }
        out = build_history_orders(body);
    } else if (spec.kind == QueryKind::TickChart) {
        TickBody body;
        body.header2 = static_cast<std::uint16_t>(snap.meta.header2);
        body.points.reserve(snap.points.size());
        for (const auto& p : snap.points) {
            TickPoint q;
            q.price_delta = p.price_delta;
            q.avg_delta = p.avg_delta;
            q.volume_delta = p.volume_delta;
            q.price = p.price;
            q.avg_price = p.avg_price;
            q.volume = p.volume;
            body.points.push_back(q);
        }
        out = build_tick_chart(body);
    } else if (spec.kind == QueryKind::HistoryTickChart) {
        HistoryTickBody body;
        body.header2 = static_cast<std::uint32_t>(snap.meta.header2);
        body.header3 = static_cast<std::uint32_t>(snap.meta.header3);
        body.points.reserve(snap.points.size());
        for (const auto& p : snap.points) {
            TickPoint q;
            q.price_delta = p.price_delta;
            q.avg_delta = p.avg_delta;
            q.volume_delta = p.volume_delta;
            q.price = p.price;
            q.avg_price = p.avg_price;
            q.volume = p.volume;
            body.points.push_back(q);
        }
        out = build_history_tick_chart(body);
    } else if (spec.kind == QueryKind::KLine) {
        KlineBody body;
        body.bars.reserve(snap.points.size());
        for (const auto& p : snap.points) {
            KlineBar b;
            b.date_num = p.date_num;
            b.open_raw = p.open_raw;
            b.high_raw = p.high_raw;
            b.low_raw = p.low_raw;
            b.close_raw = p.close_raw;
            b.volume = p.volume_raw;
            b.amount = p.amount;
            b.up_count = p.up_count;
            b.down_count = p.down_count;
            b.has_counts = p.has_counts;
            body.bars.push_back(b);
        }
        out = build_kline(body, spec.period);
    } else {
        error = "unknown query kind";
        return false;
    }
    if (out.empty()) {
        error = "assembled response body is empty";
        return false;
    }
    return true;
}

bool SemanticService::canonical_history_orders(const QuerySpec& spec, Bytes& body,
                                                std::string& error) {
    std::vector<StoredPoint> points;
    double pre_close = 0.0;
    std::string why;
    if (!store_.load_canonical_history_orders(spec, points, pre_close, why)) {
        error = why;
        return false;
    }
    HistoryOrdersBody b;
    b.pre_close = static_cast<float>(pre_close);
    b.points.reserve(points.size());
    for (const auto& p : points) {
        HistoryOrderPoint q;
        q.price_delta = p.price_delta;
        q.avg_delta = p.avg_delta;
        q.volume_delta = p.volume_delta;
        q.last_raw = p.last_raw;
        q.avg_scaled = p.avg_scaled;
        b.points.push_back(q);
    }
    body = build_history_orders(b);
    if (body.empty()) {
        error = "canonical HistoryOrders assembled an empty body";
        return false;
    }
    // Defensive post-condition: the bytes we are about to send must decode
    // back to exactly the structured rows and pre_close we loaded.
    HistoryOrdersBody decoded;
    if (!parse_history_orders(body, decoded, error) ||
        decoded.points.size() != points.size() ||
        decoded.pre_close != static_cast<float>(pre_close)) {
        if (error.empty()) error = "canonical HistoryOrders assembled body failed verification";
        return false;
    }
    for (std::size_t i = 0; i < points.size(); ++i) {
        if (decoded.points[i].price_delta != points[i].price_delta ||
            decoded.points[i].avg_delta != points[i].avg_delta ||
            decoded.points[i].volume_delta != points[i].volume_delta) {
            error = "canonical HistoryOrders assembled body differs from loaded rows";
            return false;
        }
    }
    return true;
}

bool SemanticService::try_ready(const QuerySpec& spec, std::int64_t now,
                                ServiceReply& reply, std::string& error) {
    if (spec.kind == QueryKind::HistoryOrders && spec.historical) {
        Bytes body;
        std::string why;
        if (canonical_history_orders(spec, body, why)) {
            reply = ServiceReply{};
            reply.ok = true;
            reply.from_store = true;
            reply.note = "assembled from canonical md.intraday_minute";
            reply.body = std::move(body);
            reply.meta.finalized = true;
            reply.meta.expires_ms = 0;
            return true;
        }
    }
    SnapshotData snap;
    LookupStatus st = store_.lookup(spec, now, snap, error);
    if (st != LookupStatus::Ready) return false;
    Bytes body;
    if (!build_body(spec, snap, body, error)) return false;
    reply = ServiceReply{};
    reply.ok = true;
    reply.from_store = true;
    reply.note = spec.historical ? "assembled from finalized semantic store"
                                 : "assembled from fresh TTL snapshot";
    reply.body = std::move(body);
    reply.meta = snap.meta;
    return true;
}

bool SemanticService::refresh(const QuerySpec& spec, const Bytes& raw_request,
                              ServiceReply& reply, std::string& error) {
    if (!gateway_.enabled) {
        error = "semantic cache miss and upstream is disabled";
        return false;
    }
    UpstreamReply ur;
    if (!gateway_.fetch(raw_request, spec.msg_id, ur, error)) {
        ++refresh_fail;
        return false;
    }

    SnapshotData snap;
    try {
        if (spec.kind == QueryKind::HistoryOrders) {
            HistoryOrdersBody b;
            if (!parse_history_orders(ur.body, b, error)) {
                ++parse_fail;
                ++refresh_fail;
                return false;
            }
            if (b.points.size() > 0xFFFFu) {
                error = "HistoryOrders point count overflow";
                ++parse_fail;
                ++refresh_fail;
                return false;
            }
            snap.meta.pre_close = b.pre_close;
            snap.meta.header1 = static_cast<std::int64_t>(b.points.size());
            snap.points.reserve(b.points.size());
            for (std::size_t i = 0; i < b.points.size(); ++i) {
                StoredPoint p;
                p.point_index = static_cast<int>(i);
                p.price_delta = b.points[i].price_delta;
                p.avg_delta = b.points[i].avg_delta;
                p.volume_delta = b.points[i].volume_delta;
                p.last_raw = b.points[i].last_raw;
                p.avg_scaled = b.points[i].avg_scaled;
                p.volume = b.points[i].volume_delta;
                snap.points.push_back(p);
            }
        } else if (spec.kind == QueryKind::TickChart) {
            TickBody b;
            if (!parse_tick_chart(ur.body, b, error)) {
                ++parse_fail;
                ++refresh_fail;
                return false;
            }
            snap.meta.header1 = b.count;
            snap.meta.header2 = b.header2;
            snap.points.reserve(b.points.size());
            for (std::size_t i = 0; i < b.points.size(); ++i) {
                StoredPoint p;
                p.point_index = static_cast<int>(i);
                p.price_delta = b.points[i].price_delta;
                p.avg_delta = b.points[i].avg_delta;
                p.volume_delta = b.points[i].volume_delta;
                p.price = b.points[i].price;
                p.avg_price = b.points[i].avg_price;
                p.volume = b.points[i].volume;
                snap.points.push_back(p);
            }
        } else if (spec.kind == QueryKind::HistoryTickChart) {
            HistoryTickBody b;
            if (!parse_history_tick_chart(ur.body, b, error)) {
                ++parse_fail;
                ++refresh_fail;
                return false;
            }
            snap.meta.header1 = b.count;
            snap.meta.header2 = b.header2;
            snap.meta.header3 = b.header3;
            snap.points.reserve(b.points.size());
            for (std::size_t i = 0; i < b.points.size(); ++i) {
                StoredPoint p;
                p.point_index = static_cast<int>(i);
                p.price_delta = b.points[i].price_delta;
                p.avg_delta = b.points[i].avg_delta;
                p.volume_delta = b.points[i].volume_delta;
                p.price = b.points[i].price;
                p.avg_price = b.points[i].avg_price;
                p.volume = b.points[i].volume;
                snap.points.push_back(p);
            }
        } else if (spec.kind == QueryKind::KLine) {
            KlineBody b;
            if (!parse_kline(ur.body, spec.period, b, error)) {
                ++parse_fail;
                ++refresh_fail;
                return false;
            }
            snap.points.reserve(b.bars.size());
            for (std::size_t i = 0; i < b.bars.size(); ++i) {
                const auto& x = b.bars[i];
                StoredPoint p;
                p.point_index = static_cast<int>(i);
                p.date_num = x.date_num;
                p.open_raw = x.open_raw;
                p.high_raw = x.high_raw;
                p.low_raw = x.low_raw;
                p.close_raw = x.close_raw;
                p.volume_raw = x.volume;
                p.amount = x.amount;
                p.up_count = x.up_count;
                p.down_count = x.down_count;
                p.has_counts = x.has_counts;
                snap.points.push_back(p);
            }
        }
    } catch (const std::exception& e) {
        error = std::string("parse failure: ") + e.what();
        ++parse_fail;
        ++refresh_fail;
        return false;
    }

    const std::int64_t observed = now_ms();
    snap.meta.row_count = static_cast<int>(snap.points.size());
    snap.meta.observed_ms = observed;
    snap.meta.finalized = spec.historical;
    snap.meta.expires_ms = spec.historical ? 0 : observed + ttl_ms_;
    for (auto& p : snap.points) p.observed_ms = observed;

    if (!store_.save_snapshot(spec, snap, error)) {
        ++refresh_fail;
        return false;
    }

    // Deliberately read the rows back and assemble from the persisted
    // structured snapshot, not from the upstream wire body.
    SnapshotData stored;
    std::string read_error;
    if (store_.lookup(spec, observed, stored, read_error) != LookupStatus::Ready) {
        error = "stored snapshot not readable after save: " + read_error;
        ++refresh_fail;
        return false;
    }
    Bytes body;
    if (!build_body(spec, stored, body, read_error)) {
        error = read_error;
        ++refresh_fail;
        return false;
    }
    reply = ServiceReply{};
    reply.ok = true;
    reply.from_store = true;
    reply.refreshed = true;
    reply.note = spec.historical ? "fetched, parsed, finalized, then assembled"
                                 : "fetched, parsed, TTL-snapshot stored, then assembled";
    reply.body = std::move(body);
    reply.meta = stored.meta;
    ++refresh_ok;
    return true;
}

ServiceReply SemanticService::handle(const QuerySpec& spec, const Bytes& raw_request) {
    ServiceReply reply;
    std::string error;
    const std::int64_t started = now_ms();
    if (try_ready(spec, started, reply, error)) {
        ++semantic_hits;
        return reply;
    }

    ++semantic_misses;
    const std::string key = spec.identity();
    std::shared_ptr<Flight> mine;
    for (;;) {
        // A different request may have completed this semantic snapshot while
        // we waited for the per-identity single-flight leader.
        if (try_ready(spec, now_ms(), reply, error)) {
            ++semantic_hits;
            return reply;
        }
        std::shared_ptr<Flight> wait_for;
        {
            std::lock_guard<std::mutex> lk(flight_mu_);
            auto it = flights_.find(key);
            if (it != flights_.end()) {
                wait_for = it->second;
            } else {
                mine = std::make_shared<Flight>();
                flights_[key] = mine;
                break;
            }
        }
        {
            std::unique_lock<std::mutex> fl(wait_for->mu);
            wait_for->cv.wait(fl, [&] { return wait_for->done; });
        }
        if (!wait_for->ok) {
            reply = ServiceReply{};
            reply.error = "another request failed to refresh this semantic snapshot";
            return reply;
        }
    }

    const bool ok = refresh(spec, raw_request, reply, error);
    if (!ok && reply.error.empty()) reply.error = error;
    {
        std::lock_guard<std::mutex> lk(flight_mu_);
        flights_.erase(key);
    }
    {
        std::lock_guard<std::mutex> lk(mine->mu);
        mine->done = true;
        mine->ok = ok;
    }
    mine->cv.notify_all();
    return reply;
}

bool SemanticService::try_extra_ready(const ExtraCodec& codec,
                                      const std::string& identity, bool historical,
                                      const Bytes& raw_request, std::int64_t now,
                                      bool structured_only, ServiceReply& reply,
                                      std::string& error) {
    std::string document;
    DocumentMeta document_meta;
    LookupStatus st = store_.lookup_document(codec.name, identity, historical, now,
                                             document, error, &document_meta);
    if (st != LookupStatus::Ready) return false;
    if (structured_only) {
        // Native structured reply: skip json_parse + codec.build entirely.
        reply = ServiceReply{};
        reply.ok = true;
        reply.from_store = true;
        reply.note = historical
                         ? "structured document hit (finalized; no TDX assembly)"
                         : "structured document hit (no TDX assembly)";
        reply.document_json = std::move(document);
        reply.document_observed_ms = document_meta.observed_ms;
        reply.document_expires_ms = document_meta.expires_ms;
        reply.document_finalized = document_meta.finalized;
        return true;
    }
    Json parsed;
    if (!json_parse(document, parsed, error)) return false;
    Bytes body;
    if (!codec.build(raw_request, parsed, body, error)) return false;
    reply = ServiceReply{};
    reply.ok = true;
    reply.from_store = true;
    reply.note = historical ? "assembled from finalized structured protocol document"
                            : "assembled from fresh TTL structured protocol document";
    reply.body = std::move(body);
    reply.document_json = document;
    reply.document_observed_ms = document_meta.observed_ms;
    reply.document_expires_ms = document_meta.expires_ms;
    reply.document_finalized = document_meta.finalized;
    return true;
}

bool SemanticService::refresh_extra(const ExtraCodec& codec, const std::string& identity,
                                    bool historical, const Bytes& raw_request,
                                    std::int64_t ttl_ms, bool structured_only,
                                    ServiceReply& reply, std::string& error) {
    if (!gateway_.enabled) {
        error = "semantic document miss and upstream is disabled";
        return false;
    }
    UpstreamReply ur;
    if (!gateway_.fetch(raw_request, codec.msg_id, ur, error)) {
        ++refresh_fail;
        return false;
    }
    Json document;
    if (!codec.parse(raw_request, ur.body, document, error)) {
        ++parse_fail;
        ++refresh_fail;
        return false;
    }
    std::string json = json_dump(document);
    const std::int64_t observed = now_ms();
    const std::int64_t expires = historical ? 0 : observed + ttl_ms;
    if (!store_.save_document(codec.name, identity, codec.msg_id, json, observed,
                              expires, historical, error)) {
        ++refresh_fail;
        return false;
    }
    if (structured_only) {
        // Persisted above for semantic reuse; build the reply from the
        // in-memory parsed document, not a second lookup + parse + TDX build.
        reply = ServiceReply{};
        reply.ok = true;
        reply.from_store = true;
        reply.refreshed = true;
        reply.note = historical
                         ? "fetched, parsed, finalized (structured reply)"
                         : "fetched, parsed, TTL stored (structured reply)";
        reply.document_json = std::move(json);
        reply.document_observed_ms = observed;
        reply.document_expires_ms = expires;
        reply.document_finalized = historical;
        ++refresh_ok;
        return true;
    }
    std::string stored;
    std::string read_error;
    DocumentMeta document_meta;
    if (store_.lookup_document(codec.name, identity, historical, observed, stored,
                               read_error, &document_meta) != LookupStatus::Ready) {
        error = "stored protocol document not readable after save: " + read_error;
        ++refresh_fail;
        return false;
    }
    Json reparsed;
    if (!json_parse(stored, reparsed, read_error)) {
        error = read_error;
        ++refresh_fail;
        return false;
    }
    Bytes body;
    if (!codec.build(raw_request, reparsed, body, read_error)) {
        error = read_error;
        ++refresh_fail;
        return false;
    }
    reply = ServiceReply{};
    reply.ok = true;
    reply.from_store = true;
    reply.refreshed = true;
    reply.note = historical ? "fetched, parsed, finalized, then assembled"
                            : "fetched, parsed, TTL-document stored, then assembled";
    reply.body = std::move(body);
    reply.document_json = stored;
    reply.document_observed_ms = document_meta.observed_ms;
    reply.document_expires_ms = document_meta.expires_ms;
    reply.document_finalized = document_meta.finalized;
    ++refresh_ok;
    return true;
}

ServiceReply SemanticService::handle_extra(const ExtraCodec& codec,
                                           const Bytes& raw_request,
                                           bool structured_only) {
    const std::string identity = normalize_extra_request_hex(raw_request);
    std::string trade_date;
    if (codec.date_policy) codec.date_policy(raw_request, trade_date);
    const std::string today = shanghai_date(now_ms());
    const bool historical = !trade_date.empty() && trade_date < today;
    const std::string key = std::string("doc|") + codec.name + "|" + identity;

    const ExtraTtlClass extra_class = extra_ttl_class(codec.msg_id, raw_request);
    if (extra_class == ExtraTtlClass::NoCache) {
        // Deliberately not snapshotted: always take a fresh upstream body and
        // still exercise the codec's parse/build (no raw-wire replay cache).
        ServiceReply live_reply;
        std::string live_error;
        if (!gateway_.enabled) {
            live_reply.error = "protocol is configured no-cache and upstream is disabled";
            return live_reply;
        }
        UpstreamReply ur;
        if (!gateway_.fetch(raw_request, codec.msg_id, ur, live_error)) {
            ++refresh_fail;
            live_reply.error = live_error;
            return live_reply;
        }
        Json document;
        if (!codec.parse(raw_request, ur.body, document, live_error)) {
            ++parse_fail;
            ++refresh_fail;
            live_reply.error = live_error;
            return live_reply;
        }
        if (!structured_only &&
            !codec.build(raw_request, document, live_reply.body, live_error)) {
            ++refresh_fail;
            live_reply.error = live_error;
            return live_reply;
        }
        live_reply.ok = true;
        live_reply.refreshed = true;
        live_reply.note = "policy no-cache: parsed and rebuilt from fresh upstream body";
        live_reply.document_json = json_dump(document);
        live_reply.document_observed_ms = now_ms();
        live_reply.document_expires_ms = live_reply.document_observed_ms;
        live_reply.document_finalized = false;
        ++refresh_ok;
        return live_reply;
    }
    const std::int64_t extra_ttl = extra_ttl_ms(
        extra_class, ttl_ms_, reference_ttl_ms_, reference_long_ttl_ms_);

    ServiceReply reply;
    std::string error;
    if (try_extra_ready(codec, identity, historical, raw_request, now_ms(),
                        structured_only, reply, error)) {
        ++semantic_hits;
        return reply;
    }
    ++semantic_misses;

    std::shared_ptr<Flight> mine;
    for (;;) {
        if (try_extra_ready(codec, identity, historical, raw_request, now_ms(),
                            structured_only, reply, error)) {
            ++semantic_hits;
            return reply;
        }
        std::shared_ptr<Flight> wait_for;
        {
            std::lock_guard<std::mutex> lk(flight_mu_);
            auto it = flights_.find(key);
            if (it != flights_.end()) wait_for = it->second;
            else {
                mine = std::make_shared<Flight>();
                flights_[key] = mine;
                break;
            }
        }
        {
            std::unique_lock<std::mutex> fl(wait_for->mu);
            wait_for->cv.wait(fl, [&] { return wait_for->done; });
        }
        if (!wait_for->ok) {
            ServiceReply failed;
            failed.error = "another request failed to refresh this protocol document";
            return failed;
        }
    }

    const bool ok = refresh_extra(codec, identity, historical, raw_request,
                                  extra_ttl, structured_only, reply, error);
    if (!ok && reply.error.empty()) reply.error = error;
    {
        std::lock_guard<std::mutex> lk(flight_mu_);
        flights_.erase(key);
    }
    {
        std::lock_guard<std::mutex> lk(mine->mu);
        mine->done = true;
        mine->ok = ok;
    }
    mine->cv.notify_all();
    return reply;
}

}  // namespace tdx
