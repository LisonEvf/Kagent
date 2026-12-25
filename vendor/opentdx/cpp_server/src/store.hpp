#pragma once

#include "protocol.hpp"

#include <cstdint>
#include <memory>
#include <string>
#include <vector>

namespace tdx {

struct SnapshotMeta {
    int row_count = 0;
    std::int64_t header1 = 0;
    std::int64_t header2 = 0;
    std::int64_t header3 = 0;
    double pre_close = 0.0;
    std::int64_t observed_ms = 0;
    std::int64_t expires_ms = 0;
    bool finalized = false;
};

struct StoredPoint {
    int point_index = 0;
    std::int64_t date_num = 0;
    std::int64_t open_raw = 0;
    std::int64_t high_raw = 0;
    std::int64_t low_raw = 0;
    std::int64_t close_raw = 0;
    double volume_raw = 0.0;
    double amount = 0.0;
    int up_count = 0;
    int down_count = 0;
    bool has_counts = false;
    std::int64_t price_delta = 0;
    std::int64_t avg_delta = 0;
    std::int64_t volume_delta = 0;
    std::int64_t last_raw = 0;
    std::int64_t avg_scaled = 0;
    std::int64_t price = 0;
    std::int64_t avg_price = 0;
    std::int64_t volume = 0;
    std::int64_t observed_ms = 0;
};

struct SnapshotData {
    SnapshotMeta meta;
    std::vector<StoredPoint> points;
};

enum class LookupStatus { Missing, Ready, Stale };

struct DocumentMeta {
    std::int64_t observed_ms = 0;
    std::int64_t expires_ms = 0;
    bool finalized = false;
};

struct InstrumentInfo {
    std::string instrument_id;
    std::string market_key;
    std::string code;
    std::string name;
    std::string instrument_kind;
    std::string status;
    std::string currency;
    std::string volume_unit;
    int decimal_point = 2;
};

class SemanticStore {
public:
    // state_db is a persistent DuckDB database for live/semantic snapshots.
    // parquet_root points at the canonical Parquet warehouse used for
    // historical HistoryOrders queries.
    SemanticStore(std::string parquet_root, std::string state_db, std::string duckdb_dll);
    ~SemanticStore();
    SemanticStore(const SemanticStore&) = delete;
    SemanticStore& operator=(const SemanticStore&) = delete;

    bool open(std::string& error);

    LookupStatus lookup(const QuerySpec& spec, std::int64_t now_ms,
                        SnapshotData& out, std::string& error);

    bool save_snapshot(const QuerySpec& spec, const SnapshotData& data,
                       std::string& error);

    // Generic semantic document for protocols whose parsed result is not a
    // single numeric time series.  The document is named-field JSON, never a
    // copy of the upstream response bytes.
    LookupStatus lookup_document(const std::string& kind, const std::string& identity,
                                 bool historical, std::int64_t now_ms,
                                 std::string& document, std::string& error,
                                 DocumentMeta* meta = nullptr);
    bool save_document(const std::string& kind, const std::string& identity,
                       std::uint16_t msg_id, const std::string& document,
                       std::int64_t observed_ms, std::int64_t expires_ms,
                       bool finalized, std::string& error);

    // Delete expired non-finalized snapshots/documents (points first) and
    // return the number of snapshot/document rows removed.
    std::size_t prune_expired(std::int64_t now_ms, std::string& error);

    // Forward a DuckDB memory limit (e.g. "1GB") to the state connection.
    bool set_memory_limit(const std::string& limit, std::string& error);

    // Read a fixed-date HistoryOrders day from the canonical backfill
    // (md.intraday_minute + meta) and reconstruct the protocol fields in
    // memory.  Returns false on missing/incomplete data, never half a day.
    bool load_canonical_history_orders(const QuerySpec& spec,
                                       std::vector<StoredPoint>& points,
                                       double& pre_close,
                                       std::string& error);

    // Look up reference metadata from the canonical `ref.instrument`
    // Parquet dataset (decimal_point drives human-readable prices).
    bool lookup_instrument(const std::string& instrument_id, InstrumentInfo& out,
                           std::string& error);
    // Substring search over code/name/instrument_id.  `query` may be empty.
    bool search_instruments(const std::string& query, const std::string& market_key,
                            int limit, int offset, std::vector<InstrumentInfo>& out,
                            int& total, std::string& error);

    const std::string& root() const;

private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
};

}  // namespace tdx
