#include "http.hpp"
#include "log.hpp"

#include <ws2tcpip.h>

#include <algorithm>
#include <cctype>
#include <chrono>
#include <cstdio>
#include <ctime>
#include <cstring>
#include <stdexcept>
#include <thread>

namespace tdx {
namespace {

std::string lower_ascii(std::string s) {
    for (char& c : s) {
        if (c >= 'A' && c <= 'Z') c = static_cast<char>(c - 'A' + 'a');
    }
    return s;
}

std::string trim_ascii(const std::string& s) {
    std::size_t a = 0, b = s.size();
    while (a < b && (s[a] == ' ' || s[a] == '\t' || s[a] == '\r' || s[a] == '\n')) ++a;
    while (b > a && (s[b - 1] == ' ' || s[b - 1] == '\t' || s[b - 1] == '\r' || s[b - 1] == '\n')) --b;
    return s.substr(a, b - a);
}

int hex_value(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

bool url_decode(const std::string& in, bool plus_as_space, std::string& out) {
    out.clear();
    out.reserve(in.size());
    for (std::size_t i = 0; i < in.size(); ++i) {
        const char c = in[i];
        if (c == '%') {
            if (i + 2 >= in.size()) return false;
            const int a = hex_value(in[i + 1]);
            const int b = hex_value(in[i + 2]);
            if (a < 0 || b < 0) return false;
            out.push_back(static_cast<char>((a << 4) | b));
            i += 2;
        } else if (plus_as_space && c == '+') {
            out.push_back(' ');
        } else {
            out.push_back(c);
        }
    }
    return true;
}

void split_query(const std::string& raw, std::map<std::string, std::vector<std::string>>& out) {
    std::size_t pos = 0;
    while (pos <= raw.size()) {
        std::size_t amp = raw.find('&', pos);
        if (amp == std::string::npos) amp = raw.size();
        if (amp > pos) {
            const std::string pair = raw.substr(pos, amp - pos);
            const std::size_t eq = pair.find('=');
            const std::string key_raw = eq == std::string::npos ? pair : pair.substr(0, eq);
            const std::string val_raw = eq == std::string::npos ? std::string() : pair.substr(eq + 1);
            std::string key, val;
            if (url_decode(key_raw, true, key) && url_decode(val_raw, true, val) && !key.empty()) {
                out[key].push_back(val);
            }
        }
        if (amp == raw.size()) break;
        pos = amp + 1;
    }
}

bool send_all(SOCKET s, const char* data, std::size_t n) {
    std::size_t sent = 0;
    while (sent < n) {
        const int k = send(s, data + sent, static_cast<int>(n - sent), 0);
        if (k <= 0) return false;
        sent += static_cast<std::size_t>(k);
    }
    return true;
}

bool starts_with_ci(const std::string& s, const std::string& prefix) {
    if (s.size() < prefix.size()) return false;
    for (std::size_t i = 0; i < prefix.size(); ++i) {
        if (std::tolower(static_cast<unsigned char>(s[i])) !=
            std::tolower(static_cast<unsigned char>(prefix[i])))
            return false;
    }
    return true;
}

const char* reason_phrase(int status) {
    switch (status) {
        case 200: return "OK";
        case 201: return "Created";
        case 204: return "No Content";
        case 206: return "Partial Content";
        case 400: return "Bad Request";
        case 404: return "Not Found";
        case 405: return "Method Not Allowed";
        case 408: return "Request Timeout";
        case 411: return "Length Required";
        case 413: return "Payload Too Large";
        case 415: return "Unsupported Media Type";
        case 422: return "Unprocessable Entity";
        case 429: return "Too Many Requests";
        case 431: return "Request Header Fields Too Large";
        case 500: return "Internal Server Error";
        case 501: return "Not Implemented";
        case 502: return "Bad Gateway";
        case 503: return "Service Unavailable";
        case 504: return "Gateway Timeout";
        default: return "OK";
    }
}

std::string http_date() {
    static const char* wd[] = {"Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"};
    static const char* mo[] = {"Jan", "Feb", "Mar", "Apr", "May", "Jun",
                               "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"};
    std::time_t tt = std::time(nullptr);
    std::tm tm{};
    gmtime_s(&tm, &tt);
    char b[64];
    std::snprintf(b, sizeof(b), "%s, %02d %s %04d %02d:%02d:%02d GMT",
                  wd[tm.tm_wday], tm.tm_mday, mo[tm.tm_mon], tm.tm_year + 1900,
                  tm.tm_hour, tm.tm_min, tm.tm_sec);
    return b;
}

bool has_header_name(const HttpResponse& resp, const std::string& lower_name) {
    for (const auto& kv : resp.headers) {
        if (lower_ascii(kv.first) == lower_name) return true;
    }
    return false;
}

std::string build_header_block(int status, const HttpResponse& resp, bool keep_alive,
                               bool is_stream, const std::string& body_length) {
    std::string out = "HTTP/1.1 " + std::to_string(status) + " " +
                      reason_phrase(status) + "\r\n";
    out += "Date: " + http_date() + "\r\n";
    out += "Server: streamTDX\r\n";
    out += "Content-Type: " + resp.content_type + "\r\n";
    if (!has_header_name(resp, "cache-control")) {
        out += is_stream ? "Cache-Control: no-cache, no-transform\r\n"
                         : "Cache-Control: no-store\r\n";
    }
    if (!is_stream) {
        out += "Content-Length: " + body_length + "\r\n";
    } else {
        out += "Connection: close\r\n";
        out += "X-Accel-Buffering: no\r\n";
    }
    out += "Access-Control-Allow-Origin: *\r\n";
    out += "Access-Control-Allow-Methods: GET, POST, HEAD, OPTIONS\r\n";
    out += "Access-Control-Allow-Headers: Content-Type, Last-Event-ID\r\n";
    out += "Access-Control-Max-Age: 600\r\n";
    out += "X-Content-Type-Options: nosniff\r\n";
    if (!is_stream) {
        out += std::string("Connection: ") + (keep_alive ? "keep-alive" : "close") + "\r\n";
    }
    for (const auto& kv : resp.headers) {
        const std::string ln = lower_ascii(kv.first);
        if (ln == "content-length" || ln == "content-type" || ln == "connection" ||
            ln == "date" || ln == "server" || ln == "cache-control" ||
            ln == "access-control-allow-origin" || ln == "x-accel-buffering") {
            continue;
        }
        out += kv.first + ": " + kv.second + "\r\n";
    }
    if (has_header_name(resp, "cache-control")) {
        for (const auto& kv : resp.headers) {
            if (lower_ascii(kv.first) == "cache-control") {
                out += "Cache-Control: " + kv.second + "\r\n";
                break;
            }
        }
    }
    out += "\r\n";
    return out;
}

bool write_response(SOCKET s, const HttpRequest* req, const HttpResponse& resp) {
    const bool is_head = req && req->method == "HEAD";
    const bool keep_alive = req &&
        resp.status >= 200 && req->keep_alive() && !resp.close_connection && !resp.is_stream;
    const std::string head = build_header_block(resp.status, resp, keep_alive, resp.is_stream,
                                                std::to_string(resp.body.size()));
    const bool head_sent = send_all(s, head.data(), head.size());
    if (resp.is_stream) {
        // Always enter the streaming callback so its RAII active-client
        // counter is released, even if the response header write failed.
        if (resp.stream_body) resp.stream_body(s);
        return false;
    }
    if (!head_sent) return false;
    if (!is_head && !resp.body.empty()) {
        if (!send_all(s, resp.body.data(), resp.body.size())) return false;
    }
    return keep_alive;
}

void send_minimal_error(SOCKET s, int status, const std::string& code, const std::string& message) {
    HttpResponse resp;
    resp.status = status;
    resp.body = "{\"error\":{\"code\":\"" + json_escape(code) + "\",\"message\":\"" +
                json_escape(message) + "\"}}";
    resp.close_connection = true;
    write_response(s, nullptr, resp);
}

struct ParsedHead {
    HttpRequest req;
    std::string error;
    int status = 400;
};

bool parse_head(const std::string& block, ParsedHead& out) {
    const std::size_t line_end = block.find("\r\n");
    const std::string first = line_end == std::string::npos ? block : block.substr(0, line_end);
    const std::size_t sp1 = first.find(' ');
    const std::size_t sp2 = sp1 == std::string::npos ? std::string::npos : first.find(' ', sp1 + 1);
    if (sp1 == std::string::npos || sp2 == std::string::npos) {
        out.status = 400;
        out.error = "malformed HTTP request line";
        return false;
    }
    out.req.method = first.substr(0, sp1);
    out.req.target = first.substr(sp1 + 1, sp2 - sp1 - 1);
    out.req.http_version = trim_ascii(first.substr(sp2 + 1));
    if (out.req.method.empty() || out.req.target.empty()) {
        out.status = 400;
        out.error = "empty HTTP method or target";
        return false;
    }
    std::size_t pos = line_end == std::string::npos ? block.size() : line_end + 2;
    while (pos < block.size()) {
        const std::size_t eol = block.find("\r\n", pos);
        const std::size_t end = eol == std::string::npos ? block.size() : eol;
        if (end == pos) break;
        const std::string line = block.substr(pos, end - pos);
        const std::size_t colon = line.find(':');
        if (colon == std::string::npos) {
            out.status = 400;
            out.error = "malformed HTTP header line";
            return false;
        }
        const std::string name = lower_ascii(trim_ascii(line.substr(0, colon)));
        const std::string value = trim_ascii(line.substr(colon + 1));
        auto it = out.req.headers.find(name);
        if (it == out.req.headers.end()) out.req.headers[name] = value;
        else it->second += ", " + value;
        if (eol == std::string::npos) break;
        pos = eol + 2;
    }

    std::string target = out.req.target;
    // Tolerate absolute-form request targets (http://host/path?query).
    const std::size_t scheme = target.find("://");
    if (scheme != std::string::npos) {
        const std::size_t slash = target.find('/', scheme + 3);
        target = slash == std::string::npos ? "/" : target.substr(slash);
    }
    const std::size_t qm = target.find('?');
    const std::string raw_path = qm == std::string::npos ? target : target.substr(0, qm);
    out.req.raw_query = qm == std::string::npos ? std::string() : target.substr(qm + 1);
    if (!url_decode(raw_path, false, out.req.path)) {
        out.status = 400;
        out.error = "invalid percent-encoding in path";
        return false;
    }
    split_query(out.req.raw_query, out.req.query);
    return true;
}

}  // namespace

std::uint64_t unix_ms() {
    using namespace std::chrono;
    return static_cast<std::uint64_t>(
        duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count());
}

std::string iso8601_shanghai(std::int64_t epoch_ms, bool with_millis) {
    const std::int64_t seconds = epoch_ms / 1000 + 8 * 3600;
    std::time_t tt = static_cast<std::time_t>(seconds);
    std::tm tm{};
    gmtime_s(&tm, &tt);
    char b[48];
    std::snprintf(b, sizeof(b), "%04d-%02d-%02dT%02d:%02d:%02d",
                  tm.tm_year + 1900, tm.tm_mon + 1, tm.tm_mday,
                  tm.tm_hour, tm.tm_min, tm.tm_sec);
    std::string out = b;
    if (with_millis) {
        std::int64_t ms = epoch_ms % 1000;
        if (ms < 0) ms += 1000;
        char m[8];
        std::snprintf(m, sizeof(m), ".%03d", static_cast<int>(ms));
        out += m;
    }
    out += "+08:00";
    return out;
}

std::string json_escape(const std::string& s) {
    static const char* hex = "0123456789abcdef";
    std::string out;
    out.reserve(s.size() + 8);
    for (unsigned char c : s) {
        switch (c) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            case '\b': out += "\\b"; break;
            case '\f': out += "\\f"; break;
            default:
                if (c < 0x20) {
                    out += "\\u00";
                    out += hex[(c >> 4) & 15];
                    out += hex[c & 15];
                } else {
                    out.push_back(static_cast<char>(c));
                }
        }
    }
    return out;
}

std::string HttpRequest::param(const std::string& name, const std::string& fallback) const {
    auto it = query.find(name);
    if (it == query.end() || it->second.empty()) return fallback;
    return it->second.front();
}

bool HttpRequest::has_param(const std::string& name) const {
    auto it = query.find(name);
    return it != query.end() && !it->second.empty();
}

std::vector<std::string> HttpRequest::params(const std::string& name) const {
    auto it = query.find(name);
    if (it == query.end()) return {};
    return it->second;
}

std::string HttpRequest::header(const std::string& name, const std::string& fallback) const {
    auto it = headers.find(lower_ascii(name));
    return it == headers.end() ? fallback : it->second;
}

bool HttpRequest::keep_alive() const {
    const std::string c = lower_ascii(header("connection"));
    if (c.find("close") != std::string::npos) return false;
    if (http_version == "HTTP/1.0") return c.find("keep-alive") != std::string::npos;
    return true;
}

void HttpResponse::set_header(const std::string& name, const std::string& value) {
    const std::string lname = lower_ascii(name);
    for (auto& kv : headers) {
        if (lower_ascii(kv.first) == lname) {
            kv.second = value;
            return;
        }
    }
    headers.emplace_back(name, value);
}

HttpServer::HttpServer(std::string host, int port, int max_connections)
    : host_(std::move(host)), port_(port), max_connections_(max_connections) {}

HttpServer::~HttpServer() {
    if (listen_sock_ != INVALID_SOCKET) closesocket(listen_sock_);
}

bool HttpServer::serve(const HttpCallbacks& callbacks, std::string& error) {
    SOCKET ls = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (ls == INVALID_SOCKET) {
        error = "socket(AF_INET) failed: " + std::to_string(WSAGetLastError());
        return false;
    }
    int yes = 1;
    setsockopt(ls, SOL_SOCKET, SO_REUSEADDR, reinterpret_cast<char*>(&yes), sizeof(yes));

    sockaddr_in addr{};
    addr.sin_family = AF_INET;
    addr.sin_port = htons(static_cast<unsigned short>(port_));
    if (inet_pton(AF_INET, host_.c_str(), &addr.sin_addr) != 1) {
        addrinfo hints{};
        hints.ai_family = AF_INET;
        hints.ai_socktype = SOCK_STREAM;
        hints.ai_flags = AI_PASSIVE;
        addrinfo* res = nullptr;
        if (getaddrinfo(host_.c_str(), nullptr, &hints, &res) != 0 || !res) {
            error = "bad host: " + host_;
            closesocket(ls);
            return false;
        }
        addr.sin_addr = reinterpret_cast<sockaddr_in*>(res->ai_addr)->sin_addr;
        freeaddrinfo(res);
    }
    if (bind(ls, reinterpret_cast<sockaddr*>(&addr), sizeof(addr)) == SOCKET_ERROR) {
        error = "bind failed on " + host_ + ":" + std::to_string(port_) +
                " error=" + std::to_string(WSAGetLastError());
        closesocket(ls);
        return false;
    }
    if (listen(ls, SOMAXCONN) == SOCKET_ERROR) {
        error = "listen failed: " + std::to_string(WSAGetLastError());
        closesocket(ls);
        return false;
    }
    listen_sock_ = ls;
    log_line("HTTP service listening on ", host_, ":", port_);

    for (;;) {
        sockaddr_in peer{};
        int peer_len = sizeof(peer);
        SOCKET c = accept(ls, reinterpret_cast<sockaddr*>(&peer), &peer_len);
        if (c == INVALID_SOCKET) {
            if (!g_quiet.load()) log_line("accept failed: ", WSAGetLastError());
            continue;
        }
        char ip[64] = "";
        inet_ntop(AF_INET, &peer.sin_addr, ip, sizeof(ip));
        {
            std::unique_lock<std::mutex> lk(slot_mu_);
            slot_cv_.wait(lk, [this] { return active_.load() < max_connections_; });
            active_.fetch_add(1);
        }
        std::thread([this, c, ip_str = std::string(ip), callbacks] {
            handle_connection(c, ip_str, callbacks);
            active_.fetch_sub(1);
            slot_cv_.notify_one();
        }).detach();
    }
    return true;
}

void HttpServer::handle_connection(SOCKET sock, std::string remote,
                                  const HttpCallbacks& callbacks) {
    DWORD recv_timeout = 15000;
    DWORD send_timeout = 12000;
    setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO,
               reinterpret_cast<const char*>(&recv_timeout), sizeof(recv_timeout));
    setsockopt(sock, SOL_SOCKET, SO_SNDTIMEO,
               reinterpret_cast<const char*>(&send_timeout), sizeof(send_timeout));

    std::string pending;
    pending.reserve(4096);
    char chunk[8192];

    while (true) {
        std::size_t header_end = pending.find("\r\n\r\n");
        while (header_end == std::string::npos) {
            if (pending.size() > 65536) {
                send_minimal_error(sock, 431, "request_header_too_large",
                                   "HTTP request headers exceed 64 KiB");
                closesocket(sock);
                return;
            }
            const int n = recv(sock, chunk, sizeof(chunk), 0);
            if (n <= 0) {
                closesocket(sock);
                return;
            }
            pending.append(chunk, static_cast<std::size_t>(n));
            header_end = pending.find("\r\n\r\n");
        }

        const std::string header_block = pending.substr(0, header_end);
        pending.erase(0, header_end + 4);

        ParsedHead parsed;
        parsed.req.remote_addr = remote;
        if (!parse_head(header_block, parsed)) {
            send_minimal_error(sock, parsed.status, "bad_request", parsed.error);
            closesocket(sock);
            return;
        }
        HttpRequest& req = parsed.req;

        std::size_t content_length = 0;
        const std::string cl = req.header("content-length");
        if (!cl.empty()) {
            try {
                if (cl.size() > 12) throw std::out_of_range("too large");
                content_length = static_cast<std::size_t>(std::stoull(cl));
            } catch (...) {
                send_minimal_error(sock, 400, "invalid_content_length",
                                   "Content-Length is not a valid non-negative integer");
                closesocket(sock);
                return;
            }
        }
        if (!req.header("transfer-encoding").empty()) {
            send_minimal_error(sock, 501, "chunked_request_unsupported",
                               "chunked request bodies are not supported; send Content-Length");
            closesocket(sock);
            return;
        }
        if (content_length > 2u * 1024u * 1024u) {
            send_minimal_error(sock, 413, "request_body_too_large",
                               "request body exceeds 2 MiB");
            closesocket(sock);
            return;
        }
        if (content_length > 0 && starts_with_ci(req.header("expect"), "100-continue")) {
            const char* cont = "HTTP/1.1 100 Continue\r\n\r\n";
            if (!send_all(sock, cont, std::strlen(cont))) {
                closesocket(sock);
                return;
            }
        }
        while (pending.size() < content_length) {
            const int n = recv(sock, chunk, sizeof(chunk), 0);
            if (n <= 0) {
                send_minimal_error(sock, 400, "incomplete_request_body",
                                   "connection closed before Content-Length bytes arrived");
                closesocket(sock);
                return;
            }
            pending.append(chunk, static_cast<std::size_t>(n));
        }
        if (content_length > 0) {
            req.body = pending.substr(0, content_length);
            pending.erase(0, content_length);
        }

        HttpResponse resp;
        try {
            if (callbacks.handler) callbacks.handler(req, resp);
            else {
                resp.status = 500;
                resp.body = "{\"error\":{\"code\":\"no_handler\",\"message\":\"no handler\"}}";
            }
        } catch (const std::exception& e) {
            resp = HttpResponse{};
            resp.status = 500;
            resp.body = "{\"error\":{\"code\":\"internal_error\",\"message\":\"" +
                        json_escape(e.what()) + "\"}}";
        } catch (...) {
            resp = HttpResponse{};
            resp.status = 500;
            resp.body = "{\"error\":{\"code\":\"internal_error\",\"message\":\"unexpected exception\"}}";
        }

        if (resp.is_stream) {
            // The streaming callback owns the socket once headers are sent.
            write_response(sock, &req, resp);
            closesocket(sock);
            return;
        }

        if (!g_quiet.load()) {
            log_line(req.remote_addr, " ", req.method, " ", req.path,
                     req.raw_query.empty() ? "" : "?" + req.raw_query,
                     " -> ", resp.status);
        }
        const bool keep = write_response(sock, &req, resp);
        if (!keep) {
            closesocket(sock);
            return;
        }
    }
}

}  // namespace tdx
