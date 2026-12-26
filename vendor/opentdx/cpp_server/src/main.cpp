// opentdxd / tdx_server — unified semantic TDX market data service.
//
// One process, two downstream listeners, one SemanticService/store/upstream:
//   * HTTP JSON + SSE (primary): REST queries for K-lines, intraday, history
//     minutes and the 54 generic protocol documents; multiplexed SSE with
//     snapshot-first state, append-only deltas, heartbeats and retry hints;
//   * TDX-compatible binary socket (legacy clients; --no-socket to disable):
//     the original opentdx downstream protocol on --socket-port.
#include "http.hpp"
#include <winsock2.h>
#include <ws2tcpip.h>
#include <condition_variable>
#include <mutex>

#include "api.hpp"
#include "log.hpp"
#include "service.hpp"
#include "store.hpp"
#include "upstream.hpp"

#include <windows.h>

#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <iostream>
#include <sstream>
#include <string>
#include <thread>
#include <vector>

using namespace tdx;

namespace {

std::string exe_dir() {
    char buf[MAX_PATH];
    DWORD n = GetModuleFileNameA(nullptr, buf, MAX_PATH);
    std::filesystem::path p(std::string(buf, n));
    return p.parent_path().string();
}

std::string find_duckdb_dll(const std::string& explicit_path) {
    if (!explicit_path.empty()) return explicit_path;
    std::vector<std::string> cands = {
        exe_dir() + "\\duckdb.dll",
        exe_dir() + "\\..\\third_party\\duckdb\\duckdb.dll",
        exe_dir() + "\\third_party\\duckdb\\duckdb.dll",
        "duckdb.dll",
        "cpp_server\\third_party\\duckdb\\duckdb.dll",
        "third_party\\duckdb\\duckdb.dll",
    };
    for (auto& c : cands) {
        DWORD attr = GetFileAttributesA(c.c_str());
        if (attr != INVALID_FILE_ATTRIBUTES && !(attr & FILE_ATTRIBUTE_DIRECTORY)) return c;
    }
    return cands[0];
}

std::atomic<bool> g_forward_ephemeral{false};
std::atomic<std::uint64_t> g_req_total{0};
std::atomic<std::uint64_t> g_passthrough{0};
std::atomic<std::uint64_t> g_passthrough_fail{0};
std::atomic<std::uint64_t> g_bytes_out{0};
std::atomic<std::uint64_t> g_conns_active{0};
std::mutex g_conn_slot_mu;
std::condition_variable g_conn_slot_cv;

bool recv_exact(SOCKET s, std::uint8_t* buf, int len) {
    int got = 0;
    while (got < len) {
        int n = recv(s, reinterpret_cast<char*>(buf + got), len - got, 0);
        if (n <= 0) return false;
        got += n;
    }
    return true;
}

bool send_all(SOCKET s, const std::uint8_t* buf, std::size_t len) {
    std::size_t sent = 0;
    while (sent < len) {
        int n = send(s, reinterpret_cast<const char*>(buf + sent),
                     static_cast<int>(len - sent), 0);
        if (n <= 0) return false;
        sent += static_cast<std::size_t>(n);
    }
    return true;
}

Bytes wrap_structured_json(const std::string& json) {
    Bytes wire;
    const char magic[4] = {'T', 'D', 'X', 'J'};
    wire.insert(wire.end(), magic, magic + 4);
    put_u32(wire, static_cast<std::uint32_t>(json.size()));
    wire.insert(wire.end(), json.begin(), json.end());
    return wire;
}

// Native structured transport (Python gateway): the client wraps a normal TDX
// request frame in this envelope and receives the parsed semantic document
// JSON directly (no TDX rebuild + Python reparse).
// Request body: [0x7FFE][original 10-byte request header + body].
Bytes build_structured_reply(const Bytes& body, SemanticService* svc) {
    std::string error;
    std::string json;
    bool ok = false;
    if (body.size() < 2 + 12) {
        error = "structured envelope shorter than original TDX frame";
    } else {
        const Bytes original(body.begin() + 2, body.end());
        const std::uint16_t b1 = read_u16(original.data() + 6);
        const std::uint16_t b2 = read_u16(original.data() + 8);
        const std::size_t declared = b1 ? b1 : b2;
        if (declared < 2 || original.size() < 10 + declared) {
            error = "structured envelope carries a truncated original request";
        } else {
            const std::uint16_t original_msg = read_u16(original.data() + 10);
            const ExtraCodec* codec = find_extra_codec(original_msg);
            if (!codec) {
                error = "structured transport only supports semantic document codecs";
            } else {
                const ServiceReply reply = svc->handle_extra(*codec, original, true);
                if (!reply.ok) {
                    error = reply.error.empty() ? "semantic document failed" : reply.error;
                } else {
                    json = "{\"ok\":true,\"kind\":\"document\",\"msg_id\":";
                    json += std::to_string(original_msg);
                    json += ",\"codec\":";
                    json += json_quote(codec->name);
                    json += ",\"document\":";
                    json += reply.document_json;
                    json += ",\"meta\":{\"from_store\":";
                    json += reply.from_store ? "true" : "false";
                    json += ",\"refreshed\":";
                    json += reply.refreshed ? "true" : "false";
                    json += ",\"finalized\":";
                    json += reply.document_finalized ? "true" : "false";
                    json += ",\"observed_ms\":";
                    json += std::to_string(reply.document_observed_ms);
                    json += ",\"expires_ms\":";
                    json += std::to_string(reply.document_expires_ms);
                    json += ",\"note\":";
                    json += json_quote(reply.note);
                    json += "}}";
                    ok = true;
                }
            }
        }
    }
    if (!ok) {
        json = "{\"ok\":false,\"error\":";
        json += json_quote(error);
        json += "}";
    }
    return wrap_structured_json(json);
}

// High-level semantic RPC: Python sends only method name + typed parameters;
// C++ owns the legacy request-body layout so Python no longer needs protocol
// parser classes or field bitmaps.
bool put_code_field(Bytes& out, const std::string& code, std::size_t width) {
    if (code.size() > width) return false;
    out.insert(out.end(), code.begin(), code.end());
    out.insert(out.end(), width - code.size(), 0);
    return true;
}

Bytes frame_tdx_request(const Bytes& body) {
    Bytes raw;
    raw.reserve(10 + body.size());
    raw.push_back(0x0C);
    put_u32(raw, 0);
    raw.push_back(1);
    put_u16(raw, static_cast<std::uint16_t>(body.size()));
    put_u16(raw, static_cast<std::uint16_t>(body.size()));
    raw.insert(raw.end(), body.begin(), body.end());
    return raw;
}

std::int64_t json_int(const Json* params, const char* key, std::int64_t fallback) {
    if (!params) return fallback;
    const Json* value = params->get(key);
    if (!value) return fallback;
    return value->as_int(fallback);
}

std::string json_str(const Json* params, const char* key, const std::string& fallback = "") {
    if (!params) return fallback;
    const Json* value = params->get(key);
    if (!value || value->type != Json::Type::String) return fallback;
    return value->string;
}

bool build_rpc_bitmap(const Json* params, std::size_t bytes, Bytes& out, std::string& error) {
    out.assign(bytes, 0);
    const Json* fields = params ? params->get("fields") : nullptr;
    if (!fields) return true;
    if (fields->type != Json::Type::Array) {
        error = "fields must be an integer array";
        return false;
    }
    for (const Json& field : fields->array) {
        if (field.type != Json::Type::Int) {
            error = "fields must be an integer array";
            return false;
        }
        const std::int64_t bit = field.integer;
        if (bit < 0 || bit >= static_cast<std::int64_t>(bytes * 8)) {
            error = "field bit out of range for this request";
            return false;
        }
        out[static_cast<std::size_t>(bit / 8)] |=
            static_cast<std::uint8_t>(1u << (bit % 8));
    }
    return true;
}

Bytes build_method_reply(const Bytes& body, SemanticService* svc) {
    std::string error;
    try {
        if (body.size() < 3) {
            error = "method envelope is empty";
        } else {
            Json root;
            const std::string text(reinterpret_cast<const char*>(body.data() + 2),
                                   body.size() - 2);
            if (!json_parse(text, root, error) || root.type != Json::Type::Object) {
                if (error.empty()) error = "method envelope must be a JSON object";
            } else {
                const Json* method_json = root.get("method");
                const Json* params = root.get("params");
                const std::string method = method_json && method_json->type == Json::Type::String
                                               ? method_json->string
                                               : "";
                Bytes req;
                std::string code = json_str(params, "code");
                const std::int64_t market = json_int(params, "market", 0);

                if (method == "stock_kline") {
                    put_u16(req, 0x122E);
                    put_u16(req, static_cast<std::uint16_t>(market));
                    if (!put_code_field(req, code, 22)) {
                        error = "code exceeds 22 bytes";
                    } else {
                        put_u16(req, static_cast<std::uint16_t>(json_int(params, "period", 4)));
                        put_u16(req, static_cast<std::uint16_t>(json_int(params, "times", 1)));
                        put_u32(req, static_cast<std::uint32_t>(json_int(params, "start", 0)));
                        put_u16(req, static_cast<std::uint16_t>(json_int(params, "count", 700)));
                        put_u16(req, static_cast<std::uint16_t>(json_int(params, "adjust", 0)));
                        req.push_back(1);
                        req.push_back(1);
                        req.push_back(0);
                        req.push_back(1);
                        put_u16(req, 0);
                        for (int i = 0; i < 4; ++i) req.push_back(0);
                    }
                } else if (method == "stock_tick_chart") {
                    put_u16(req, 0x122D);
                    put_u16(req, static_cast<std::uint16_t>(market));
                    if (!put_code_field(req, code, 22)) {
                        error = "code exceeds 22 bytes";
                    } else {
                        put_u32(req, static_cast<std::uint32_t>(json_int(params, "ymd", 0)));
                        for (int i = 0; i < 5; ++i) put_u16(req, i == 0 ? 1 : 0);
                    }
                } else if (method == "stock_auction") {
                    put_u16(req, 0x123D);
                    put_u16(req, static_cast<std::uint16_t>(market));
                    if (!put_code_field(req, code, 22)) {
                        error = "code exceeds 22 bytes";
                    } else {
                        put_u32(req, static_cast<std::uint32_t>(json_int(params, "start", 0)));
                        put_u32(req, static_cast<std::uint32_t>(json_int(params, "count", 500)));
                        for (int i = 0; i < 10; ++i) req.push_back(0);
                    }
                } else if (method == "stock_board_list") {
                    put_u16(req, 0x1231);
                    put_u16(req, static_cast<std::uint16_t>(json_int(params, "page_size", 150)));
                    put_u16(req, static_cast<std::uint16_t>(json_int(params, "board_type", 10000)));
                    req.push_back(0);
                    req.push_back(1);
                    put_u16(req, static_cast<std::uint16_t>(json_int(params, "start", 0)));
                    put_u16(req, 1);
                    for (int i = 0; i < 8; ++i) req.push_back(0);
                } else if (method == "stock_board_members") {
                    put_u16(req, 0x122C);
                    put_u32(req, static_cast<std::uint32_t>(json_int(params, "board_code", 0)));
                    for (int i = 0; i < 9; ++i) req.push_back(0);
                    put_u16(req, static_cast<std::uint16_t>(json_int(params, "sort_type", 2)));
                    put_u32(req, static_cast<std::uint32_t>(json_int(params, "start", 0)));
                    put_u16(req, static_cast<std::uint16_t>(json_int(params, "page_size", 80)));
                    req.push_back(static_cast<std::uint8_t>(json_int(params, "sort_order", 0)));
                    req.push_back(0);
                    Bytes bitmap;
                    if (!build_rpc_bitmap(params, 16, bitmap, error)) {
                        req.clear();
                    } else {
                        req.insert(req.end(), bitmap.begin(), bitmap.end());
                        req.push_back(0);
                        req.push_back(static_cast<std::uint8_t>(json_int(params, "exclude_byte", 0)));
                        req.push_back(0);
                        req.push_back(1);  // CTRL_EXTENDED
                    }
                } else if (method == "stock_quotes_fields") {
                    put_u16(req, 0x122B);
                    Bytes bitmap;
                    if (!build_rpc_bitmap(params, 20, bitmap, error)) {
                        req.clear();
                    } else {
                        req.insert(req.end(), bitmap.begin(), bitmap.end());
                        const Json* pairs = params ? params->get("pairs") : nullptr;
                        const std::size_t count = pairs && pairs->type == Json::Type::Array
                                                      ? pairs->array.size()
                                                      : 0;
                        if (count > 0xFFFFu) {
                            error = "too many quote pairs";
                            req.clear();
                        } else {
                            put_u16(req, static_cast<std::uint16_t>(count));
                            for (const Json& pair : pairs->array) {
                                if (pair.type != Json::Type::Array || pair.array.size() != 2 ||
                                    pair.array[0].type != Json::Type::Int ||
                                    pair.array[1].type != Json::Type::String) {
                                    error = "each quote pair must be [market, code]";
                                    req.clear();
                                    break;
                                }
                                put_u16(req, static_cast<std::uint16_t>(pair.array[0].integer));
                                if (!put_code_field(req, pair.array[1].string, 22)) {
                                    error = "code exceeds 22 bytes";
                                    req.clear();
                                    break;
                                }
                            }
                        }
                    }
                } else if (method == "stock_belong_board" || method == "stock_capital_flow") {
                    put_u16(req, 0x1218);
                    put_u16(req, static_cast<std::uint16_t>(market));
                    if (!put_code_field(req, code, 8)) {
                        error = "code exceeds 8 bytes";
                    } else {
                        for (int i = 0; i < 16; ++i) req.push_back(0);
                        put_code_field(req, method == "stock_belong_board"
                                                ? "Stock_GLHQ" : "Stock_ZJLX", 21);
                    }
                } else if (method == "stock_symbol_info") {
                    put_u16(req, 0x122A);
                    put_u16(req, static_cast<std::uint16_t>(market));
                    if (!put_code_field(req, code, 22)) {
                        error = "code exceeds 22 bytes";
                    } else {
                        put_u32(req, 1);
                        for (int i = 0; i < 12; ++i) req.push_back(0);
                    }
                } else {
                    error = "unknown semantic method: " + method;
                }

                if (error.empty() && !req.empty()) {
                    const Bytes raw = frame_tdx_request(req);
                    Bytes inner;
                    put_u16(inner, 0x7FFE);
                    inner.insert(inner.end(), raw.begin(), raw.end());
                    return build_structured_reply(inner, svc);
                }
                if (error.empty()) error = "request body assembly failed";
            }
        }
    } catch (const std::exception& exc) {
        error = std::string("method RPC error: ") + exc.what();
    }
    std::string json = "{\"ok\":false,\"error\":";
    json += json_quote(error);
    json += "}";
    return wrap_structured_json(json);
}

void handle_client(SOCKET sock, SemanticService* svc, UpstreamGateway* gw) {
    sockaddr_in peer{};
    int plen = sizeof(peer);
    getpeername(sock, reinterpret_cast<sockaddr*>(&peer), &plen);
    char ip[64] = "";
    inet_ntop(AF_INET, &peer.sin_addr, ip, sizeof(ip));
    if (!g_quiet.load()) log_line("client connected ", ip, ":", ntohs(peer.sin_port));

    for (;;) {
        std::uint8_t head[10];
        if (!recv_exact(sock, head, 10)) break;
        std::uint32_t customize = read_u32(head, 1);
        std::uint16_t b1 = read_u16(head + 6);
        std::uint16_t b2 = read_u16(head + 8);
        std::uint16_t body_len = b1 ? b1 : b2;
        Bytes body(body_len);
        if (body_len && !recv_exact(sock, body.data(), body_len)) break;
        if (body.size() < 2) continue;
        std::uint16_t msg_id = read_u16(body.data());
        Bytes raw(head, head + 10);
        raw.insert(raw.end(), body.begin(), body.end());
        g_req_total.fetch_add(1);

        if (msg_id == 0x7FFEu) {
            const Bytes wire = build_structured_reply(body, svc);
            g_bytes_out.fetch_add(wire.size());
            if (!send_all(sock, wire.data(), wire.size())) break;
            if (!g_quiet.load()) {
                log_line("STRUCTURED envelope reply_bytes=", wire.size());
            }
            continue;
        }
        if (msg_id == 0x7FFDu) {
            const Bytes wire = build_method_reply(body, svc);
            g_bytes_out.fetch_add(wire.size());
            if (!send_all(sock, wire.data(), wire.size())) break;
            if (!g_quiet.load()) {
                log_line("METHOD RPC reply_bytes=", wire.size());
            }
            continue;
        }

        Bytes out_body;
        std::string note;
        bool ok = false;

        const ExtraCodec* extra_codec = find_extra_codec(msg_id);
        if ((is_supported_msg(msg_id) || extra_codec) && g_forward_ephemeral.load()) {
            // Special bulk-backfill path. The backfill client parses and
            // persists canonical rows itself, so the server must not build a
            // per-request DuckDB snapshot for millions of requests.
            if (gw->enabled) {
                UpstreamReply ur;
                std::string error;
                if (gw->fetch(raw, msg_id, ur, error)) {
                    out_body = std::move(ur.body);
                    note = "bulk ephemeral proxy (client parses/persists; not cached)";
                    ok = true;
                } else {
                    log_line("BULK PROXY FAIL msg=0x", std::hex, msg_id, std::dec,
                             " err=", error);
                }
            }
        } else if (is_supported_msg(msg_id)) {
            QuerySpec spec;
            std::string error;
            if (!decode_query(raw, now_ms(), spec, error)) {
                log_line("REJECT msg=0x", std::hex, msg_id, std::dec, " err=", error);
            } else {
                ServiceReply reply = svc->handle(spec, raw);
                if (reply.ok) {
                    out_body = std::move(reply.body);
                    note = reply.note;
                    ok = true;
                    if (!g_quiet.load()) {
                        log_line("REQ msg=0x", std::hex, msg_id, std::dec,
                                 " -> ", note, " body=", out_body.size());
                    }
                } else {
                    log_line("SEMANTIC FAIL msg=0x", std::hex, msg_id, std::dec,
                             " err=", reply.error);
                }
            }
        } else if (extra_codec) {
            ServiceReply reply = svc->handle_extra(*extra_codec, raw);
            if (reply.ok) {
                out_body = std::move(reply.body);
                note = reply.note;
                ok = true;
                if (!g_quiet.load()) {
                    log_line("REQ msg=0x", std::hex, msg_id, std::dec,
                             " [", extra_codec->name, "] -> ", note,
                             " body=", out_body.size());
                }
            } else {
                log_line("PROTOCOL DOC FAIL msg=0x", std::hex, msg_id, std::dec,
                         " err=", reply.error);
            }
        } else {
            // Unsupported protocols are intentionally NOT cached: a changed or
            // time-sensitive message must never be answered with old bytes.
            ++g_passthrough;
            if (gw->enabled) {
                UpstreamReply ur;
                std::string error;
                if (gw->fetch(raw, msg_id, ur, error)) {
                    out_body = std::move(ur.body);
                    note = "pass-through (not cached, protocol has no semantic codec)";
                    ok = true;
                    if (!g_quiet.load()) {
                        log_line("REQ msg=0x", std::hex, msg_id, std::dec,
                                 " -> ", note);
                    }
                } else {
                    ++g_passthrough_fail;
                    log_line("PASSTHROUGH FAIL msg=0x", std::hex, msg_id, std::dec,
                             " err=", error);
                }
            }
        }

        if (!ok) out_body.clear();
        Bytes wire = build_wire_response(customize, msg_id, out_body);
        if (wire.empty()) {
            log_line("response body too large for 16-bit length msg=0x", std::hex, msg_id, std::dec);
            wire = build_wire_response(customize, msg_id, Bytes{});
        }
        g_bytes_out.fetch_add(wire.size());
        if (!send_all(sock, wire.data(), wire.size())) break;
    }
    closesocket(sock);
    {
        std::lock_guard<std::mutex> lk(g_conn_slot_mu);
        g_conns_active.fetch_sub(1);
    }
    g_conn_slot_cv.notify_one();
    if (!g_quiet.load()) log_line("client disconnected ", ip);
}

void print_help() {
    std::cout <<
        "opentdxd / tdx_server — unified semantic TDX service (HTTP JSON + SSE; TDX-compatible socket)\n"
        "Usage: tdx_server.exe [options]\n"
        "\n"
        "Core options:\n"
        "  --host 127.0.0.1              bind address (use 0.0.0.0 only behind your own auth/proxy)\n"
        "  --port 8080                   HTTP port (alias --http-port)\n"
        "  --socket-port 17777           TDX-compatible binary socket port (legacy clients; --no-socket to disable)\n"
        "  --no-http                     disable the HTTP/SSE listener (TDX socket only; no localhost web API)\n"
        "  --parquet-root <dir>          canonical Parquet warehouse (default data\\warehouse\\2026_12_parquet)\n"
        "  --state-db <duckdb>           semantic state DB (default <parquet-root>\\..\\2026_12_semantic.duckdb)\n"
        "  --duckdb-dll <path>           override DuckDB DLL discovery\n"
        "  --max-connections 256         maximum concurrent connections per downstream listener\n"
        "  --duckdb-memory-limit 1GB     DuckDB memory_limit for the semantic state DB\n"
        "  --state-prune-interval-sec 60 prune expired non-finalized state every N seconds (0=off)\n"
        "  --quiet                       disable per-request logs\n"
        "  --stats-interval-sec N        print periodic counters\n"
        "\n"
        "Semantic freshness (same tiers as the old socket service):\n"
        "  --realtime-ttl-sec 3          live quote/series TTL\n"
        "  --reference-ttl-sec 300       lists/counts/boards reference TTL\n"
        "  --reference-long-ttl-sec 3600 company/F10 long TTL\n"
        "\n"
        "SSE stream defaults (per-connection interval_ms can be within the min/max):\n"
        "  --sse-interval-ms 1000        default refresh cadence for watched symbols\n"
        "  --sse-min-interval-ms 250     minimum accepted interval_ms\n"
        "  --sse-max-interval-ms 60000   maximum accepted interval_ms\n"
        "  --sse-heartbeat-ms 15000      SSE comment heartbeat interval (keeps proxies from idling out)\n"
        "  --sse-retry-ms 3000           EventSource retry hint\n"
        "  --sse-max-symbols 20          symbols multiplexed on one SSE connection\n"
        "  --sse-max-clients 64          concurrent SSE streams (separate from HTTP connection cap)\n"
        "  --feedback-file <path>        append-only JSONL for POST /api/v1/feedback\n"
        "\n"
        "Upstream TDX sources (outbound binary protocol only):\n"
        "  --upstream-std h:p[,h:p...]   replace default std candidates (16 reachable defaults);\n"
        "  --upstream-mac h:p[,h:p...]   replace default mac candidates (3 defaults);\n"
        "  --upstream-ex h:p[,h:p...]    replace default ex candidates (16 defaults);\n"
        "                                 repeat or comma-append; first use clears that family's defaults\n"
        "  --upstream-timeout-ms 5000    upstream read timeout\n"
        "  --upstream-pool-size 4        sessions per endpoint (total = pool_size * endpoints)\n"
        "  --upstream-min-interval-ms 100  per-endpoint start pacing (0=off)\n"
        "  --upstream-failure-cooldown-ms 30000  failed-endpoint cooldown base (linear, max 8x)\n"
        "  --upstream-max-attempts 2     different endpoints tried per fetch\n"
        "  --no-upstream                 offline: serve stored/finalized data only; misses return 503\n"
        "  --forward-ephemeral           socket only: proxy fresh bodies; client parses/persists, no state cache\n"
        "\n"
        "Examples:\n"
        "  tdx_server.exe --parquet-root data\\warehouse\\2026_12_parquet --port 8080\n"
        "  curl http://127.0.0.1:8080/api/v1/klines/CN.SH.600000?period=1d&count=5\n"
        "  curl -N 'http://127.0.0.1:8080/api/v1/stream?topic=intraday&symbols=CN.SH.600000,CN.SZ.000001'\n"
        "See doc/http_api.md for the complete HTTP/SSE contract.\n";
}

}  // namespace

int main(int argc, char** argv) {
    std::string parquet_root = "data\\warehouse\\2026_12_parquet";
    std::string state_db;
    std::string host = "127.0.0.1";
    int port = 8080;
    std::string dll_path;
    bool upstream_enabled = true;
    int stats_interval_sec = 0;
    double realtime_ttl_sec = 3.0;
    double reference_ttl_sec = 300.0;
    double reference_long_ttl_sec = 3600.0;
    double state_prune_interval_sec = 60.0;
    int max_connections = 256;
    std::string duckdb_memory_limit = "1GB";
    int upstream_timeout_ms = 5000;
    int upstream_pool_size = 4;
    int upstream_min_interval_ms = 100;
    int upstream_failure_cooldown_ms = 30000;
    int upstream_max_attempts = 2;
    bool std_targets_overridden = false;
    bool mac_targets_overridden = false;
    bool ex_targets_overridden = false;
    int sse_interval_ms = 1000;
    int sse_min_interval_ms = 250;
    int sse_max_interval_ms = 60000;
    int sse_heartbeat_ms = 15000;
    int sse_retry_ms = 3000;
    int sse_max_symbols = 20;
    int sse_max_clients = 64;
    std::string feedback_file = "data\\feedback\\requirements.jsonl";
    int socket_port = 17777;
    bool socket_enabled = true;
    bool http_enabled = true;
    bool forward_ephemeral = false;
    UpstreamGateway gw;

    auto append_upstream = [](std::vector<Target>& list, bool& overridden,
                              const std::string& value) -> bool {
        if (!overridden) {
            list.clear();
            overridden = true;
        }
        std::stringstream ss(value);
        std::string item;
        bool any = false;
        while (std::getline(ss, item, ',')) {
            const std::size_t first = item.find_first_not_of(" \t");
            const std::size_t last = item.find_last_not_of(" \t");
            if (first == std::string::npos) continue;
            item = item.substr(first, last - first + 1);
            Target t;
            if (!parse_target(item, t)) return false;
            list.push_back(t);
            any = true;
        }
        return any;
    };

    for (int i = 1; i < argc; ++i) {
        std::string a = argv[i];
        auto next = [&](std::string& dst) {
            if (i + 1 < argc) dst = argv[++i];
        };
        auto next_int = [&](int& dst) {
            std::string v;
            next(v);
            if (!v.empty()) dst = std::stoi(v);
        };
        auto next_double = [&](double& dst) {
            std::string v;
            next(v);
            if (!v.empty()) dst = std::stod(v);
        };
        if (a == "--parquet-root") next(parquet_root);
        else if (a == "--state-db") next(state_db);
        else if (a == "--host") next(host);
        else if (a == "--port" || a == "--http-port") next_int(port);
        else if (a == "--socket-port") next_int(socket_port);
        else if (a == "--no-socket") socket_enabled = false;
        else if (a == "--no-http") http_enabled = false;
        else if (a == "--forward-ephemeral") forward_ephemeral = true;
        else if (a == "--duckdb-dll") next(dll_path);
        else if (a == "--no-upstream") upstream_enabled = false;
        else if (a == "--quiet") g_quiet.store(true);
        else if (a == "--stats-interval-sec") next_int(stats_interval_sec);
        else if (a == "--realtime-ttl-sec") next_double(realtime_ttl_sec);
        else if (a == "--reference-ttl-sec") next_double(reference_ttl_sec);
        else if (a == "--reference-long-ttl-sec") next_double(reference_long_ttl_sec);
        else if (a == "--state-prune-interval-sec") next_double(state_prune_interval_sec);
        else if (a == "--max-connections") next_int(max_connections);
        else if (a == "--duckdb-memory-limit") next(duckdb_memory_limit);
        else if (a == "--sse-interval-ms") next_int(sse_interval_ms);
        else if (a == "--sse-min-interval-ms") next_int(sse_min_interval_ms);
        else if (a == "--sse-max-interval-ms") next_int(sse_max_interval_ms);
        else if (a == "--sse-heartbeat-ms") next_int(sse_heartbeat_ms);
        else if (a == "--sse-retry-ms") next_int(sse_retry_ms);
        else if (a == "--sse-max-symbols") next_int(sse_max_symbols);
        else if (a == "--sse-max-clients") next_int(sse_max_clients);
        else if (a == "--feedback-file") next(feedback_file);
        else if (a == "--upstream-std" || a == "--upstream-mac" || a == "--upstream-ex") {
            std::string v;
            next(v);
            bool appended = false;
            if (a == "--upstream-std") appended = append_upstream(gw.std_targets, std_targets_overridden, v);
            else if (a == "--upstream-mac") appended = append_upstream(gw.mac_targets, mac_targets_overridden, v);
            else appended = append_upstream(gw.ex_targets, ex_targets_overridden, v);
            if (!appended) {
                std::cerr << "Bad upstream target: " << v << "\n";
                return 2;
            }
        }
        else if (a == "--upstream-timeout-ms") next_int(upstream_timeout_ms);
        else if (a == "--upstream-pool-size") next_int(upstream_pool_size);
        else if (a == "--upstream-min-interval-ms") next_int(upstream_min_interval_ms);
        else if (a == "--upstream-failure-cooldown-ms") next_int(upstream_failure_cooldown_ms);
        else if (a == "--upstream-max-attempts") next_int(upstream_max_attempts);
        else if (a == "--help" || a == "-h") {
            print_help();
            return 0;
        }
        else {
            std::cerr << "Unknown argument: " << a << "\n";
            return 2;
        }
    }

    if (realtime_ttl_sec < 0.01) realtime_ttl_sec = 0.01;
    if (reference_ttl_sec < 0.01) reference_ttl_sec = 0.01;
    if (reference_long_ttl_sec < 0.01) reference_long_ttl_sec = 0.01;
    if (state_prune_interval_sec < 0.01 && state_prune_interval_sec != 0.0)
        state_prune_interval_sec = 0.01;
    if (max_connections < 1) max_connections = 1;
    if (max_connections > 65536) max_connections = 65536;
    if (upstream_pool_size < 1) upstream_pool_size = 1;
    if (upstream_pool_size > 32) upstream_pool_size = 32;
    if (upstream_min_interval_ms < 0) upstream_min_interval_ms = 0;
    if (upstream_failure_cooldown_ms < 0) upstream_failure_cooldown_ms = 0;
    if (upstream_max_attempts < 1) upstream_max_attempts = 1;
    if (upstream_max_attempts > 32) upstream_max_attempts = 32;
    if (sse_min_interval_ms < 50) sse_min_interval_ms = 50;
    if (sse_max_interval_ms < sse_min_interval_ms) sse_max_interval_ms = sse_min_interval_ms;
    if (sse_interval_ms < sse_min_interval_ms) sse_interval_ms = sse_min_interval_ms;
    if (sse_interval_ms > sse_max_interval_ms) sse_interval_ms = sse_max_interval_ms;
    if (sse_heartbeat_ms < 100) sse_heartbeat_ms = 100;
    if (sse_retry_ms < 100) sse_retry_ms = 100;
    if (sse_retry_ms > 600000) sse_retry_ms = 600000;
    if (sse_max_symbols < 1) sse_max_symbols = 1;
    if (sse_max_symbols > 500) sse_max_symbols = 500;
    if (sse_max_clients < 1) sse_max_clients = 1;
    if (sse_max_clients > 5000) sse_max_clients = 5000;
    if (!socket_enabled && !http_enabled) {
        std::cerr << "Both listeners are disabled (--no-http and --no-socket)\n";
        return 2;
    }
    if (http_enabled && (port < 1 || port > 65535)) {
        std::cerr << "Bad port: " << port << "\n";
        return 2;
    }
    if (socket_enabled && (socket_port < 1 || socket_port > 65535)) {
        std::cerr << "Bad socket port: " << socket_port << "\n";
        return 2;
    }

    std::filesystem::path root_abs = std::filesystem::absolute(parquet_root);
    parquet_root = root_abs.string();
    if (state_db.empty()) {
        state_db = (root_abs.parent_path() / "2026_12_semantic.duckdb").string();
    }

    std::string resolved_dll = find_duckdb_dll(dll_path);
    SemanticStore store(parquet_root, state_db, resolved_dll);
    std::string error;
    if (!store.open(error)) {
        std::cerr << "Semantic store open failed: " << error << "\n";
        return 2;
    }
    if (!duckdb_memory_limit.empty()) {
        if (!store.set_memory_limit(duckdb_memory_limit, error)) {
            std::cerr << "Semantic store memory_limit failed: " << error << "\n";
            return 2;
        }
    }

    gw.enabled = upstream_enabled;
    g_forward_ephemeral.store(forward_ephemeral);
    gw.timeout_ms = upstream_timeout_ms;
    gw.pool_size = upstream_pool_size;
    gw.min_interval_ms = upstream_min_interval_ms;
    gw.failure_cooldown_ms = upstream_failure_cooldown_ms;
    gw.max_attempts = upstream_max_attempts;
    if (!gw.initialize()) return 2;
    SemanticService svc(store, gw,
                        static_cast<std::int64_t>(realtime_ttl_sec * 1000.0),
                        static_cast<std::int64_t>(reference_ttl_sec * 1000.0),
                        static_cast<std::int64_t>(reference_long_ttl_sec * 1000.0));

    // ---- TDX-compatible binary socket listener (legacy downstream) ----
    // Both listeners share the same SemanticService/store/state DB/upstream
    // gateway.  HTTP/SSE is the primary interface; the socket adapter is
    // enabled by default for old clients and can be disabled with --no-socket.
    if (socket_enabled) {
        SOCKET ls = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
        if (ls == INVALID_SOCKET) {
            std::cerr << "socket failed\n";
            return 2;
        }
        int yes = 1;
        setsockopt(ls, SOL_SOCKET, SO_REUSEADDR, reinterpret_cast<char*>(&yes), sizeof(yes));
        sockaddr_in saddr{};
        saddr.sin_family = AF_INET;
        saddr.sin_port = htons(static_cast<unsigned short>(socket_port));
        if (inet_pton(AF_INET, host.c_str(), &saddr.sin_addr) != 1) {
            std::cerr << "bad socket host: " << host << "\n";
            closesocket(ls);
            return 2;
        }
        if (bind(ls, reinterpret_cast<sockaddr*>(&saddr), sizeof(saddr)) == SOCKET_ERROR) {
            std::cerr << "socket bind failed on " << host << ":" << socket_port
                      << " error=" << WSAGetLastError() << "\n";
            closesocket(ls);
            return 2;
        }
        if (listen(ls, SOMAXCONN) == SOCKET_ERROR) {
            std::cerr << "socket listen failed\n";
            closesocket(ls);
            return 2;
        }
        log_line("TDX-compatible binary socket listener on ", host, ":", socket_port);
        std::thread([ls, &svc, &gw, max_connections]() {
            for (;;) {
                SOCKET c = accept(ls, nullptr, nullptr);
                if (c == INVALID_SOCKET) {
                    if (WSAGetLastError() == WSAEINTR) break;
                    continue;
                }
                {
                    std::unique_lock<std::mutex> lk(g_conn_slot_mu);
                    g_conn_slot_cv.wait(lk, [max_connections] {
                        return g_conns_active.load() < static_cast<std::uint64_t>(max_connections);
                    });
                    g_conns_active.fetch_add(1);
                }
                std::thread(handle_client, c, &svc, &gw).detach();
            }
            closesocket(ls);
        }).detach();
    } else {
        log_line("TDX-compatible binary socket listener disabled (--no-socket)");
    }

    const std::int64_t started_ms = static_cast<std::int64_t>(unix_ms());
    ApiConfig api_config;
    api_config.upstream_enabled = upstream_enabled;
    api_config.realtime_ttl_ms = static_cast<std::int64_t>(realtime_ttl_sec * 1000.0);
    api_config.reference_ttl_ms = static_cast<std::int64_t>(reference_ttl_sec * 1000.0);
    api_config.reference_long_ttl_ms = static_cast<std::int64_t>(reference_long_ttl_sec * 1000.0);
    api_config.sse_interval_ms = sse_interval_ms;
    api_config.sse_min_interval_ms = sse_min_interval_ms;
    api_config.sse_max_interval_ms = sse_max_interval_ms;
    api_config.sse_heartbeat_ms = sse_heartbeat_ms;
    api_config.sse_retry_ms = sse_retry_ms;
    api_config.sse_max_symbols = sse_max_symbols;
    api_config.sse_max_clients = sse_max_clients;
    api_config.parquet_root = parquet_root;
    api_config.state_db = state_db;
    api_config.feedback_file = feedback_file;
    Api api(store, svc, gw, api_config, started_ms);

    if (http_enabled) {
        log_line("streamTDX HTTP + SSE service configured for ", host, ":", port);
    } else {
        log_line("HTTP/SSE listener disabled (--no-http); TDX socket only");
    }
    log_line("  state DB: ", state_db, " ; parquet root: ", parquet_root);
    log_line("  live/reference/reference_long TTL ms: ",
             static_cast<long long>(api_config.realtime_ttl_ms), "/",
             static_cast<long long>(api_config.reference_ttl_ms), "/",
             static_cast<long long>(api_config.reference_long_ttl_ms),
             " ; upstream: ", upstream_enabled ? "ON" : "OFF");
    log_line("  SSE interval ms: ", sse_interval_ms, " (", sse_min_interval_ms, "..",
             sse_max_interval_ms, ") ; heartbeat ms: ", sse_heartbeat_ms,
             " ; max SSE clients: ", sse_max_clients, " ; max symbols/stream: ",
             sse_max_symbols);
    log_line("  semantic protocols: 4 numeric-series + ", extra_codec_ids().size(),
             " structured-document codecs; downstream transport: HTTP/JSON + SSE + TDX socket");
    log_line("  upstream targets: std=", gw.std_targets.size(), " mac=", gw.mac_targets.size(),
             " ex=", gw.ex_targets.size(), " ; pool per endpoint=", gw.pool_size,
             " ; min interval ms=", gw.min_interval_ms,
             " ; failure cooldown ms=", gw.failure_cooldown_ms,
             " ; max attempts=", gw.max_attempts);
    if (http_enabled) {
        log_line("  GET http://", host, ":", port, "/api/v1/meta for capabilities");
    }
    log_line("  TDX-compatible socket: ", socket_enabled ? "on" : "off", " host=", host, " port=", socket_port);

    if (stats_interval_sec > 0) {
        std::thread([&api, &svc, &gw, stats_interval_sec, upstream_enabled]() {
            std::uint64_t prev_req = 0;
            for (;;) {
                std::this_thread::sleep_for(std::chrono::seconds(stats_interval_sec));
                const std::uint64_t req = api.requests_total.load();
                log_line("STATS http_req=", req, " (+", req - prev_req, ") sse_active=",
                         api.sse_connections_active.load(), " sse_events=",
                         api.sse_events_sent.load(), " semantic_hit=",
                         svc.semantic_hits.load(), " miss=", svc.semantic_misses.load(),
                         " refresh_ok=", svc.refresh_ok.load(), " refresh_fail=",
                         svc.refresh_fail.load(), " parse_fail=", svc.parse_fail.load(),
                         " upstream=", upstream_enabled ? "on" : "off",
                         " upstream_retry=", gw.retry_count.load());
                prev_req = req;
            }
        }).detach();
    }

    if (state_prune_interval_sec > 0.0) {
        std::thread([&store, state_prune_interval_sec]() {
            for (;;) {
                std::this_thread::sleep_for(std::chrono::duration<double>(state_prune_interval_sec));
                std::string prune_error;
                const std::size_t removed = store.prune_expired(now_ms(), prune_error);
                if (removed > 0 && !g_quiet.load()) {
                    log_line("PRUNE expired non-finalized rows: ", removed);
                }
                if (!prune_error.empty()) log_line("PRUNE FAILED: ", prune_error);
            }
        }).detach();
    }

    if (http_enabled) {
        HttpServer server(host, port, max_connections);
        api.http_active_probe = [&server] { return server.active_connections(); };
        HttpCallbacks callbacks;
        callbacks.handler = [&api](const HttpRequest& req, HttpResponse& resp) {
            api.handle(req, resp);
        };
        std::string serve_error;
        if (!server.serve(callbacks, serve_error)) {
            std::cerr << "HTTP server failed: " << serve_error << "\n";
            gw.close();
            return 2;
        }
    } else {
        // keep the process alive for the detached socket accept thread
        for (;;) std::this_thread::sleep_for(std::chrono::hours(24));
    }
    gw.close();
    return 0;
}
