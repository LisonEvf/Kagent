#include "store.hpp"

#include <windows.h>
#include <duckdb.h>

#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <iomanip>
#include <mutex>
#include <sstream>
#include <utility>

namespace tdx {
namespace {

std::string sql_number(double v) {
    std::ostringstream os;
    os << std::setprecision(17) << v;
    return os.str();
}

const char* kind_name(QueryKind k) {
    switch (k) {
        case QueryKind::KLine: return "kline";
        case QueryKind::TickChart: return "tick_live";
        case QueryKind::HistoryTickChart: return "tick_hist";
        case QueryKind::HistoryOrders: return "hist_orders";
    }
    return "unknown";
}

int key_start(const QuerySpec& s) {
    return (s.kind == QueryKind::KLine || s.kind == QueryKind::TickChart) ? s.start : 0;
}
int key_count(const QuerySpec& s) {
    return (s.kind == QueryKind::KLine || s.kind == QueryKind::TickChart) ? s.count : 0;
}

std::string key_where(const QuerySpec& s) {
    std::ostringstream os;
    os << "kind=" << sql_quote(kind_name(s.kind))
       << " AND market_key=" << sql_quote(s.market_key)
       << " AND code=" << sql_quote(s.code)
       << " AND series_key=" << sql_quote(s.series_key())
       << " AND trade_date=" << sql_quote(s.trade_date)
       << " AND window_start=" << key_start(s)
       << " AND window_count=" << key_count(s);
    return os.str();
}

std::string csv_path(const std::filesystem::path& p) {
    return std::filesystem::absolute(p).string();
}

std::string forward_slashes(std::string s) {
    for (char& c : s) if (c == '\\') c = '/';
    return s;
}

}  // namespace

struct DuckApi {
    HMODULE h = nullptr;
    decltype(&duckdb_open) open = nullptr;
    decltype(&duckdb_close) close = nullptr;
    decltype(&duckdb_connect) connect = nullptr;
    decltype(&duckdb_disconnect) disconnect = nullptr;
    decltype(&duckdb_query) query = nullptr;
    decltype(&duckdb_destroy_result) destroy_result = nullptr;
    decltype(&duckdb_result_error) result_error = nullptr;
    decltype(&duckdb_row_count) row_count = nullptr;
    decltype(&duckdb_column_count) column_count = nullptr;
    decltype(&duckdb_value_varchar) value_varchar = nullptr;
    decltype(&duckdb_free) free_fn = nullptr;

    template <typename T>
    bool load(T& fn, const char* name) {
        fn = reinterpret_cast<T>(GetProcAddress(h, name));
        if (!fn) {
            std::fprintf(stderr, "Missing DuckDB symbol: %s\n", name);
            return false;
        }
        return true;
    }

    bool load_dll(const std::string& path) {
        h = LoadLibraryA(path.c_str());
        if (!h) {
            std::fprintf(stderr, "LoadLibrary failed for %s error=%lu\n",
                         path.c_str(), static_cast<unsigned long>(GetLastError()));
            return false;
        }
        return load(open, "duckdb_open") && load(close, "duckdb_close") &&
               load(connect, "duckdb_connect") && load(disconnect, "duckdb_disconnect") &&
               load(query, "duckdb_query") && load(destroy_result, "duckdb_destroy_result") &&
               load(result_error, "duckdb_result_error") && load(row_count, "duckdb_row_count") &&
               load(column_count, "duckdb_column_count") &&
               load(value_varchar, "duckdb_value_varchar") && load(free_fn, "duckdb_free");
    }
};

struct SemanticStore::Impl {
    DuckApi d;
    duckdb_database db = nullptr;
    duckdb_connection con = nullptr;
    std::string root;
    std::string state_db;
    std::recursive_mutex mu;

    struct Result {
        std::vector<std::vector<std::string>> rows;
        std::vector<std::vector<bool>> nulls;
        idx_t columns = 0;
    };

    bool exec_unlocked(const std::string& sql, std::string& error) {
        duckdb_result r{};
        if (d.query(con, sql.c_str(), &r) == DuckDBError) {
            const char* e = d.result_error(&r);
            error = e ? e : "DuckDB query failed";
            d.destroy_result(&r);
            return false;
        }
        d.destroy_result(&r);
        return true;
    }

    bool select_unlocked(const std::string& sql, Result& out, std::string& error) {
        duckdb_result r{};
        if (d.query(con, sql.c_str(), &r) == DuckDBError) {
            const char* e = d.result_error(&r);
            error = e ? e : "DuckDB query failed";
            d.destroy_result(&r);
            return false;
        }
        idx_t rows = d.row_count(&r);
        idx_t cols = d.column_count(&r);
        out.columns = cols;
        out.rows.assign(rows, std::vector<std::string>(cols));
        out.nulls.assign(rows, std::vector<bool>(cols, false));
        for (idx_t ri = 0; ri < rows; ++ri) {
            for (idx_t ci = 0; ci < cols; ++ci) {
                char* p = d.value_varchar(&r, ci, ri);
                if (!p) {
                    out.nulls[ri][ci] = true;
                    continue;
                }
                out.rows[ri][ci] = p;
                d.free_fn(p);
            }
        }
        d.destroy_result(&r);
        return true;
    }

    std::string root_glob(const std::string& sub) const {
        return forward_slashes((std::filesystem::path(root) / sub).string());
    }

    bool read_meta_unlocked(const QuerySpec& spec, bool& found, SnapshotMeta& m,
                            std::string& error) {
        found = false;
        Result r;
        const std::string sql =
            "SELECT CAST(row_count AS VARCHAR), CAST(header1 AS VARCHAR), CAST(header2 AS VARCHAR), "
            "CAST(header3 AS VARCHAR), CAST(pre_close AS VARCHAR), CAST(observed_ms AS VARCHAR), "
            "CAST(expires_ms AS VARCHAR), CAST(finalized AS VARCHAR) FROM serve.snapshots WHERE " +
            key_where(spec);
        if (!select_unlocked(sql, r, error)) return false;
        if (r.rows.empty()) return true;
        found = true;
        const auto& x = r.rows[0];
        try {
            m.row_count = std::stoi(x[0]);
            m.header1 = std::stoll(x[1]);
            m.header2 = std::stoll(x[2]);
            m.header3 = std::stoll(x[3]);
            m.pre_close = std::stod(x[4]);
            m.observed_ms = std::stoll(x[5]);
            m.expires_ms = std::stoll(x[6]);
            m.finalized = x[7] == "true" || x[7] == "1";
        } catch (const std::exception& e) {
            error = std::string("bad snapshot metadata: ") + e.what();
            return false;
        }
        return true;
    }

    bool read_points_unlocked(const QuerySpec& spec, std::vector<StoredPoint>& out,
                              std::string& error) {
        out.clear();
        Result r;
        const std::string sql =
            "SELECT CAST(point_index AS VARCHAR), CAST(date_num AS VARCHAR), "
            "CAST(open_raw AS VARCHAR), CAST(high_raw AS VARCHAR), CAST(low_raw AS VARCHAR), "
            "CAST(close_raw AS VARCHAR), CAST(volume_raw AS VARCHAR), CAST(amount AS VARCHAR), "
            "CAST(up_count AS VARCHAR), CAST(down_count AS VARCHAR), CAST(has_counts AS VARCHAR), "
            "CAST(price_delta AS VARCHAR), CAST(avg_delta AS VARCHAR), CAST(volume_delta AS VARCHAR), "
            "CAST(last_raw AS VARCHAR), CAST(avg_scaled AS VARCHAR), CAST(price AS VARCHAR), "
            "CAST(avg_price AS VARCHAR), CAST(volume AS VARCHAR), CAST(observed_ms AS VARCHAR) "
            "FROM serve.points WHERE " + key_where(spec) + " ORDER BY point_index";
        if (!select_unlocked(sql, r, error)) return false;
        out.reserve(r.rows.size());
        try {
            for (const auto& x : r.rows) {
                StoredPoint p;
                p.point_index = std::stoi(x[0]);
                p.date_num = std::stoll(x[1]);
                p.open_raw = std::stoll(x[2]);
                p.high_raw = std::stoll(x[3]);
                p.low_raw = std::stoll(x[4]);
                p.close_raw = std::stoll(x[5]);
                p.volume_raw = std::stod(x[6]);
                p.amount = std::stod(x[7]);
                p.up_count = std::stoi(x[8]);
                p.down_count = std::stoi(x[9]);
                p.has_counts = x[10] == "true" || x[10] == "1";
                p.price_delta = std::stoll(x[11]);
                p.avg_delta = std::stoll(x[12]);
                p.volume_delta = std::stoll(x[13]);
                p.last_raw = std::stoll(x[14]);
                p.avg_scaled = std::stoll(x[15]);
                p.price = std::stoll(x[16]);
                p.avg_price = std::stoll(x[17]);
                p.volume = std::stoll(x[18]);
                p.observed_ms = std::stoll(x[19]);
                out.push_back(p);
            }
        } catch (const std::exception& e) {
            error = std::string("bad stored point: ") + e.what();
            return false;
        }
        return true;
    }
};

SemanticStore::SemanticStore(std::string parquet_root, std::string state_db,
                             std::string duckdb_dll)
    : impl_(std::make_unique<Impl>()) {
    impl_->root = std::move(parquet_root);
    impl_->state_db = std::move(state_db);
    impl_->d.load_dll(duckdb_dll);
}

SemanticStore::~SemanticStore() {
    if (!impl_) return;
    if (impl_->con && impl_->d.disconnect) impl_->d.disconnect(&impl_->con);
    if (impl_->db && impl_->d.close) impl_->d.close(&impl_->db);
    if (impl_->d.h) FreeLibrary(impl_->d.h);
}

const std::string& SemanticStore::root() const { return impl_->root; }

bool SemanticStore::open(std::string& error) {
    if (!impl_->d.open) {
        error = "DuckDB library was not loaded";
        return false;
    }
    if (impl_->state_db != ":memory:") {
        std::error_code ec;
        auto parent = std::filesystem::path(impl_->state_db).parent_path();
        if (!parent.empty()) std::filesystem::create_directories(parent, ec);
    }
    if (impl_->d.open(impl_->state_db.c_str(), &impl_->db) == DuckDBError) {
        error = "cannot open semantic state DB: " + impl_->state_db;
        return false;
    }
    if (impl_->d.connect(impl_->db, &impl_->con) == DuckDBError) {
        error = "cannot connect semantic state DB";
        return false;
    }
    std::lock_guard<std::recursive_mutex> lk(impl_->mu);
    const char* ddl =
        "CREATE SCHEMA IF NOT EXISTS serve;"
        "CREATE TABLE IF NOT EXISTS serve.snapshots ("
        " kind VARCHAR NOT NULL, market_key VARCHAR NOT NULL, code VARCHAR NOT NULL,"
        " series_key VARCHAR NOT NULL, trade_date VARCHAR NOT NULL,"
        " window_start INTEGER NOT NULL, window_count INTEGER NOT NULL,"
        " row_count INTEGER NOT NULL, header1 BIGINT, header2 BIGINT, header3 BIGINT,"
        " pre_close DOUBLE, observed_ms BIGINT NOT NULL, expires_ms BIGINT NOT NULL,"
        " finalized BOOLEAN NOT NULL,"
        " PRIMARY KEY(kind,market_key,code,series_key,trade_date,window_start,window_count));"
        "CREATE TABLE IF NOT EXISTS serve.points ("
        " kind VARCHAR NOT NULL, market_key VARCHAR NOT NULL, code VARCHAR NOT NULL,"
        " series_key VARCHAR NOT NULL, trade_date VARCHAR NOT NULL,"
        " window_start INTEGER NOT NULL, window_count INTEGER NOT NULL,"
        " point_index INTEGER NOT NULL,"
        " date_num BIGINT, open_raw BIGINT, high_raw BIGINT, low_raw BIGINT, close_raw BIGINT,"
        " volume_raw DOUBLE, amount DOUBLE, up_count INTEGER, down_count INTEGER,"
        " has_counts BOOLEAN, price_delta BIGINT, avg_delta BIGINT, volume_delta BIGINT,"
        " last_raw BIGINT, avg_scaled BIGINT, price BIGINT, avg_price BIGINT, volume BIGINT,"
        " observed_ms BIGINT NOT NULL,"
        " PRIMARY KEY(kind,market_key,code,series_key,trade_date,window_start,window_count,point_index));"
        "CREATE TABLE IF NOT EXISTS serve.documents ("
        " kind VARCHAR NOT NULL, identity VARCHAR NOT NULL, msg_id INTEGER NOT NULL,"
        " document_json VARCHAR NOT NULL, observed_ms BIGINT NOT NULL,"
        " expires_ms BIGINT NOT NULL, finalized BOOLEAN NOT NULL,"
        " PRIMARY KEY(kind,identity));";
    return impl_->exec_unlocked(ddl, error);
}

LookupStatus SemanticStore::lookup(const QuerySpec& spec, std::int64_t now,
                                   SnapshotData& out, std::string& error) {
    std::lock_guard<std::recursive_mutex> lk(impl_->mu);
    bool found = false;
    if (!impl_->read_meta_unlocked(spec, found, out.meta, error)) return LookupStatus::Missing;
    if (!found) return LookupStatus::Missing;

    // A historical request only accepts a finalized snapshot. A live request
    // is never allowed to use its old bytes after the short TTL.
    bool valid_state = spec.historical ? out.meta.finalized : (now < out.meta.expires_ms);
    if (!valid_state) return LookupStatus::Stale;
    if (out.meta.row_count < 0 || out.meta.row_count > 100000) {
        error = "invalid row count in semantic snapshot";
        return LookupStatus::Stale;
    }
    if (!impl_->read_points_unlocked(spec, out.points, error)) return LookupStatus::Stale;
    if (out.points.size() != static_cast<std::size_t>(out.meta.row_count)) {
        error = "semantic snapshot metadata/rows mismatch";
        return LookupStatus::Stale;
    }
    return LookupStatus::Ready;
}

bool SemanticStore::save_snapshot(const QuerySpec& spec, const SnapshotData& data,
                                  std::string& error) {
    std::lock_guard<std::recursive_mutex> lk(impl_->mu);
    if (!impl_->exec_unlocked("BEGIN TRANSACTION", error)) return false;
    const std::string where = key_where(spec);
    auto abort = [&](const std::string& e) {
        std::string ignored;
        impl_->exec_unlocked("ROLLBACK", ignored);
        error = e;
        return false;
    };
    if (!impl_->exec_unlocked("DELETE FROM serve.points WHERE " + where, error))
        return abort(error);
    if (!impl_->exec_unlocked("DELETE FROM serve.snapshots WHERE " + where, error))
        return abort(error);

    std::ostringstream meta;
    meta << "INSERT INTO serve.snapshots VALUES ("
         << sql_quote(kind_name(spec.kind)) << "," << sql_quote(spec.market_key) << ","
         << sql_quote(spec.code) << "," << sql_quote(spec.series_key()) << ","
         << sql_quote(spec.trade_date) << "," << key_start(spec) << "," << key_count(spec) << ","
         << static_cast<int>(data.points.size()) << "," << data.meta.header1 << ","
         << data.meta.header2 << "," << data.meta.header3 << ","
         << sql_number(data.meta.pre_close) << "," << data.meta.observed_ms << ","
         << data.meta.expires_ms << "," << (data.meta.finalized ? "TRUE" : "FALSE") << ")";
    if (!impl_->exec_unlocked(meta.str(), error)) return abort(error);

    if (!data.points.empty()) {
        std::ostringstream ins;
        ins << "INSERT INTO serve.points (kind,market_key,code,series_key,trade_date,"
               "window_start,window_count,point_index,date_num,open_raw,high_raw,low_raw,"
               "close_raw,volume_raw,amount,up_count,down_count,has_counts,price_delta,"
               "avg_delta,volume_delta,last_raw,avg_scaled,price,avg_price,volume,observed_ms) VALUES ";
        for (std::size_t i = 0; i < data.points.size(); ++i) {
            const auto& p = data.points[i];
            if (i) ins << ",";
            ins << "(" << sql_quote(kind_name(spec.kind)) << "," << sql_quote(spec.market_key) << ","
                << sql_quote(spec.code) << "," << sql_quote(spec.series_key()) << ","
                << sql_quote(spec.trade_date) << "," << key_start(spec) << ","
                << key_count(spec) << "," << p.point_index << "," << p.date_num << ","
                << p.open_raw << "," << p.high_raw << "," << p.low_raw << "," << p.close_raw
                << "," << sql_number(p.volume_raw) << "," << sql_number(p.amount) << ","
                << p.up_count << "," << p.down_count << "," << (p.has_counts ? "TRUE" : "FALSE")
                << "," << p.price_delta << "," << p.avg_delta << "," << p.volume_delta
                << "," << p.last_raw << "," << p.avg_scaled << "," << p.price << ","
                << p.avg_price << "," << p.volume << "," << p.observed_ms << ")";
        }
        if (!impl_->exec_unlocked(ins.str(), error)) return abort(error);
    }
    if (!impl_->exec_unlocked("COMMIT", error)) return abort(error);
    return true;
}

LookupStatus SemanticStore::lookup_document(const std::string& kind,
                                            const std::string& identity,
                                            bool historical, std::int64_t now,
                                            std::string& document,
                                            std::string& error,
                                            DocumentMeta* meta) {
    std::lock_guard<std::recursive_mutex> lk(impl_->mu);
    Impl::Result r;
    const std::string sql =
        "SELECT document_json, CAST(observed_ms AS VARCHAR), CAST(expires_ms AS VARCHAR), "
        "CAST(finalized AS VARCHAR) "
        "FROM serve.documents WHERE kind=" + sql_quote(kind) +
        " AND identity=" + sql_quote(identity);
    if (!impl_->select_unlocked(sql, r, error)) return LookupStatus::Missing;
    if (r.rows.empty()) return LookupStatus::Missing;
    bool finalized = r.rows[0][3] == "true" || r.rows[0][3] == "1";
    std::int64_t expires = 0;
    std::int64_t observed = 0;
    try {
        observed = std::stoll(r.rows[0][1]);
        expires = std::stoll(r.rows[0][2]);
    }
    catch (...) { error = "bad document expiry"; return LookupStatus::Stale; }
    bool ready = historical ? finalized : (now < expires);
    if (!ready) return LookupStatus::Stale;
    document = r.rows[0][0];
    if (meta) {
        meta->observed_ms = observed;
        meta->expires_ms = expires;
        meta->finalized = finalized;
    }
    return LookupStatus::Ready;
}

bool SemanticStore::save_document(const std::string& kind, const std::string& identity,
                                  std::uint16_t msg_id, const std::string& document,
                                  std::int64_t observed_ms, std::int64_t expires_ms,
                                  bool finalized, std::string& error) {
    std::lock_guard<std::recursive_mutex> lk(impl_->mu);
    if (!impl_->exec_unlocked("BEGIN TRANSACTION", error)) return false;
    const std::string where = "kind=" + sql_quote(kind) + " AND identity=" + sql_quote(identity);
    if (!impl_->exec_unlocked("DELETE FROM serve.documents WHERE " + where, error)) {
        std::string ignored; impl_->exec_unlocked("ROLLBACK", ignored); return false;
    }
    std::ostringstream ins;
    ins << "INSERT INTO serve.documents(kind,identity,msg_id,document_json,observed_ms,expires_ms,finalized) VALUES("
        << sql_quote(kind) << "," << sql_quote(identity) << "," << msg_id << ","
        << sql_quote(document) << "," << observed_ms << "," << expires_ms << ","
        << (finalized ? "TRUE" : "FALSE") << ")";
    if (!impl_->exec_unlocked(ins.str(), error)) {
        std::string ignored; impl_->exec_unlocked("ROLLBACK", ignored); return false;
    }
    if (!impl_->exec_unlocked("COMMIT", error)) {
        std::string ignored; impl_->exec_unlocked("ROLLBACK", ignored); return false;
    }
    return true;
}

std::size_t SemanticStore::prune_expired(std::int64_t now_ms, std::string& error) {
    std::lock_guard<std::recursive_mutex> lk(impl_->mu);
    Impl::Result sr, dr;
    if (!impl_->select_unlocked(
            "SELECT COUNT(*) FROM serve.snapshots WHERE finalized=FALSE AND expires_ms<=" +
                std::to_string(now_ms),
            sr, error)) {
        return 0;
    }
    if (!impl_->select_unlocked(
            "SELECT COUNT(*) FROM serve.documents WHERE finalized=FALSE AND expires_ms<=" +
                std::to_string(now_ms),
            dr, error)) {
        return 0;
    }
    std::size_t expired_snapshots = 0, expired_documents = 0;
    try {
        expired_snapshots = static_cast<std::size_t>(std::stoull(sr.rows[0][0]));
        expired_documents = static_cast<std::size_t>(std::stoull(dr.rows[0][0]));
    } catch (const std::exception& e) {
        error = std::string("bad prune count: ") + e.what();
        return 0;
    }
    if (expired_snapshots == 0 && expired_documents == 0) return 0;

    if (!impl_->exec_unlocked("BEGIN TRANSACTION", error)) return 0;
    auto abort = [&](const std::string& e) {
        std::string ignored;
        impl_->exec_unlocked("ROLLBACK", ignored);
        error = e;
        return static_cast<std::size_t>(0);
    };
    // Points first, then their snapshot rows.  Only non-finalized rows that
    // are already past their TTL are eligible; historical snapshots are kept.
    const std::string del_points =
        "DELETE FROM serve.points WHERE EXISTS (SELECT 1 FROM serve.snapshots s "
        "WHERE s.kind=serve.points.kind AND s.market_key=serve.points.market_key "
        "AND s.code=serve.points.code AND s.series_key=serve.points.series_key "
        "AND s.trade_date=serve.points.trade_date "
        "AND s.window_start=serve.points.window_start "
        "AND s.window_count=serve.points.window_count "
        "AND s.finalized=FALSE AND s.expires_ms<=" + std::to_string(now_ms) + ")";
    if (!impl_->exec_unlocked(del_points, error)) return abort(error);
    if (!impl_->exec_unlocked(
            "DELETE FROM serve.snapshots WHERE finalized=FALSE AND expires_ms<=" +
                std::to_string(now_ms),
            error))
        return abort(error);
    if (!impl_->exec_unlocked(
            "DELETE FROM serve.documents WHERE finalized=FALSE AND expires_ms<=" +
                std::to_string(now_ms),
            error))
        return abort(error);
    if (!impl_->exec_unlocked("COMMIT", error)) return abort(error);
    return expired_snapshots + expired_documents;
}

bool SemanticStore::set_memory_limit(const std::string& limit, std::string& error) {
    std::lock_guard<std::recursive_mutex> lk(impl_->mu);
    return impl_->exec_unlocked("SET memory_limit = " + sql_quote(limit), error);
}

namespace {

std::string instrument_glob(const std::filesystem::path& root) {
    return forward_slashes((root / "ref" / "instrument" / "*" / "*.parquet").string());
}

std::string instrument_select_columns() {
    return
        "instrument_id, COALESCE(market_key,''), COALESCE(code,''), COALESCE(name,''), "
        "COALESCE(instrument_kind,''), COALESCE(status,''), COALESCE(currency,''), "
        "COALESCE(volume_unit,''), "
        "COALESCE(CAST(TRY_CAST(json_extract_string(attributes, '$.decimal_point') AS INTEGER) "
        "AS VARCHAR), '2')";
}

InstrumentInfo instrument_from_row(const std::vector<std::string>& x) {
    InstrumentInfo info;
    info.instrument_id = x[0];
    info.market_key = x[1];
    info.code = x[2];
    info.name = x[3];
    info.instrument_kind = x[4];
    info.status = x[5];
    info.currency = x[6];
    info.volume_unit = x[7];
    try {
        info.decimal_point = std::stoi(x[8]);
    } catch (...) {
        info.decimal_point = 2;
    }
    if (info.decimal_point < 0 || info.decimal_point > 8) info.decimal_point = 2;
    // The hive partition column can be missing if a caller supplied a flat
    // file; derive the market from the canonical id in that case.
    if (info.market_key.empty()) {
        const std::size_t dot = info.instrument_id.find('.');
        const std::size_t dot2 = info.instrument_id.find('.', dot == std::string::npos ? 0 : dot + 1);
        if (dot2 != std::string::npos) info.market_key = info.instrument_id.substr(0, dot2);
    }
    return info;
}

}  // namespace

bool SemanticStore::lookup_instrument(const std::string& instrument_id,
                                      InstrumentInfo& out, std::string& error) {
    std::lock_guard<std::recursive_mutex> lk(impl_->mu);
    const std::filesystem::path dir = std::filesystem::path(impl_->root) / "ref" / "instrument";
    if (!std::filesystem::exists(dir)) {
        error = "instrument catalog not found: " + dir.string();
        return false;
    }
    Impl::Result r;
    const std::string sql =
        "SELECT " + instrument_select_columns() + " FROM read_parquet(" +
        sql_quote(instrument_glob(impl_->root)) +
        ", hive_partitioning=true, union_by_name=true) WHERE instrument_id=" +
        sql_quote(instrument_id) + " LIMIT 1";
    if (!impl_->select_unlocked(sql, r, error)) return false;
    if (r.rows.empty()) return false;
    out = instrument_from_row(r.rows[0]);
    return true;
}

bool SemanticStore::search_instruments(const std::string& query, const std::string& market_key,
                                       int limit, int offset, std::vector<InstrumentInfo>& out,
                                       int& total, std::string& error) {
    out.clear();
    total = 0;
    std::lock_guard<std::recursive_mutex> lk(impl_->mu);
    const std::filesystem::path dir = std::filesystem::path(impl_->root) / "ref" / "instrument";
    if (!std::filesystem::exists(dir)) {
        error = "instrument catalog not found: " + dir.string();
        return false;
    }
    std::string lower_q = query;
    for (char& c : lower_q) {
        if (c >= 'A' && c <= 'Z') c = static_cast<char>(c - 'A' + 'a');
    }
    std::ostringstream where;
    where << " FROM read_parquet(" << sql_quote(instrument_glob(impl_->root)) <<
        ", hive_partitioning=true, union_by_name=true) WHERE 1=1";
    if (!market_key.empty()) where << " AND market_key=" << sql_quote(market_key);
    if (!lower_q.empty()) {
        const std::string q = sql_quote(lower_q);
        where << " AND (contains(lower(COALESCE(code,'')), " << q <<
            ") OR contains(lower(COALESCE(name,'')), " << q <<
            ") OR contains(lower(COALESCE(instrument_id,'')), " << q << "))";
    }
    Impl::Result count_result;
    if (!impl_->select_unlocked("SELECT COUNT(*)" + where.str(), count_result, error)) return false;
    try {
        total = count_result.rows.empty() ? 0 : std::stoi(count_result.rows[0][0]);
    } catch (...) {
        total = 0;
    }
    Impl::Result r;
    const std::string sql =
        "SELECT " + instrument_select_columns() + where.str() +
        " ORDER BY instrument_id LIMIT " + std::to_string(limit) +
        " OFFSET " + std::to_string(offset);
    if (!impl_->select_unlocked(sql, r, error)) return false;
    out.reserve(r.rows.size());
    for (const auto& row : r.rows) out.push_back(instrument_from_row(row));
    return true;
}

bool SemanticStore::load_canonical_history_orders(const QuerySpec& spec,
                                                   std::vector<StoredPoint>& points,
                                                   double& pre_close, std::string& error) {
    points.clear();
    pre_close = 0.0;
    std::lock_guard<std::recursive_mutex> lk(impl_->mu);

    std::filesystem::path base = std::filesystem::path(impl_->root) / "md";
    std::filesystem::path minute = base / "intraday_minute" /
        ("trade_date=" + spec.trade_date) / "data_0.parquet";
    std::filesystem::path meta = base / "intraday_minute_meta" /
        ("trade_date=" + spec.trade_date) / "data_0.parquet";
    if (!std::filesystem::exists(minute) || !std::filesystem::exists(meta)) {
        error = "canonical intraday partition not present";
        return false;
    }
    const std::string mp = sql_quote(forward_slashes(csv_path(minute)));
    const std::string mp2 = sql_quote(forward_slashes(csv_path(meta)));
    const std::string iid = sql_quote(spec.instrument_id());
    // The upstream HistoryOrders body carries an explicit pre_close float32.
    // It is not always the previous unadjusted daily close (ex-rights days,
    // first listed day, ...), so the canonical meta row persists the exact
    // upstream value and this path requires it.  There is deliberately no
    // silent "previous close" fallback here: a meta partition without it is
    // rejected and the caller falls back to the semantic snapshot / upstream.
    std::ostringstream q;
    q << "SELECT CAST(s.point_index AS VARCHAR), CAST(s.last_price AS VARCHAR), "
         "CAST(s.avg_price AS VARCHAR), CAST(s.volume AS VARCHAR), "
         "CAST(m.first_avg_increment_raw AS VARCHAR), CAST(m.pre_close AS VARCHAR) "
         "FROM read_parquet(" << mp << ", hive_partitioning=true, union_by_name=true) s "
         "INNER JOIN read_parquet(" << mp2 << ", hive_partitioning=true, union_by_name=true) m "
         "ON s.instrument_id=m.instrument_id AND s.trade_date=m.trade_date "
         "AND s.source_protocol=m.source_protocol "
         "WHERE s.instrument_id=" << iid << " AND s.source_protocol='quotation.HistoryOrders' "
         "ORDER BY s.point_index";
    Impl::Result r;
    if (!impl_->select_unlocked(q.str(), r, error)) return false;
    if (r.rows.empty()) {
        error = "canonical HistoryOrders instrument/day not present";
        return false;
    }
    // A complete A-share HistoryOrders day has 240 one-minute points.  A
    // contiguous but truncated backfill must never be served as a complete
    // history day; reject it here (the caller can still use snapshot/upstream).
    if (r.rows.size() != 240) {
        error = "canonical HistoryOrders day is incomplete: expected 240 points, got " +
                std::to_string(r.rows.size());
        return false;
    }

    try {
        points.reserve(r.rows.size());
        std::int64_t prev_last = 0;
        std::int64_t prev_avg_scaled = 0;
        bool have_pre_close = false;
        double canonical_pre_close = 0.0;
        for (std::size_t i = 0; i < r.rows.size(); ++i) {
            const auto& x = r.rows[i];
            int idx = std::stoi(x[0]);
            if (idx != static_cast<int>(i)) {
                error = "canonical minute partition is not contiguous";
                points.clear();
                return false;
            }
            std::int64_t last_cents = std::llround(std::stod(x[1]) * 100.0);
            std::int64_t avg_scaled = std::llround(std::stod(x[2]) * 10000.0);
            std::int64_t volume = std::stoll(x[3]);
            if (x[4].empty()) {
                error = "canonical minute metadata is missing first_avg_increment_raw";
                points.clear();
                return false;
            }
            std::int64_t seed = std::stoll(x[4]);
            if (x[5].empty()) {
                error = "canonical minute metadata is missing upstream pre_close";
                points.clear();
                return false;
            }
            const double pre = std::stod(x[5]);
            if (!std::isfinite(pre)) {
                error = "canonical minute metadata has non-finite pre_close";
                points.clear();
                return false;
            }
            if (!have_pre_close) {
                canonical_pre_close = pre;
                have_pre_close = true;
            } else if (pre != canonical_pre_close) {
                error = "canonical minute metadata has inconsistent pre_close values";
                points.clear();
                return false;
            }
            StoredPoint p;
            p.point_index = idx;
            p.price_delta = (i == 0) ? last_cents : (last_cents - prev_last);
            p.avg_delta = (i == 0) ? seed : (avg_scaled - prev_avg_scaled);
            p.volume_delta = volume;
            p.last_raw = last_cents;
            p.avg_scaled = avg_scaled;
            p.volume = volume;
            p.observed_ms = now_ms();
            points.push_back(p);
            prev_last = last_cents;
            prev_avg_scaled = avg_scaled;
        }
        pre_close = canonical_pre_close;
    } catch (const std::exception& e) {
        points.clear();
        error = std::string("canonical minute values invalid: ") + e.what();
        return false;
    }
    return !points.empty();
}

}  // namespace tdx
