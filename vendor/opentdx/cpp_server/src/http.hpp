#pragma once

#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <winsock2.h>

#include <cstddef>
#include <cstdint>
#include <atomic>
#include <condition_variable>
#include <functional>
#include <map>
#include <mutex>
#include <string>
#include <utility>
#include <vector>

namespace tdx {

struct HttpRequest {
    std::string method;
    std::string target;
    std::string path;
    std::string raw_query;
    // Query values are percent-decoded.  HTTP allows repeated keys, so keep
    // every value for list parameters such as `symbol=`.
    std::map<std::string, std::vector<std::string>> query;
    std::map<std::string, std::string> headers;  // names are lowercase
    std::string body;
    std::string remote_addr;
    std::string http_version;

    std::string param(const std::string& name, const std::string& fallback = "") const;
    bool has_param(const std::string& name) const;
    std::vector<std::string> params(const std::string& name) const;
    std::string header(const std::string& name, const std::string& fallback = "") const;
    bool keep_alive() const;
};

struct HttpResponse {
    int status = 200;
    std::string content_type = "application/json; charset=utf-8";
    std::string body;
    std::vector<std::pair<std::string, std::string>> headers;
    bool close_connection = false;

    // When set, the HTTP layer sends a streaming response: all headers,
    // including Content-Type, are written first, then stream_body(socket) is
    // called on the connection thread.  No Content-Length is sent and the
    // connection is closed when the callback returns.
    bool is_stream = false;
    std::function<void(SOCKET)> stream_body;

    void set_header(const std::string& name, const std::string& value);
};

struct HttpCallbacks {
    std::function<void(const HttpRequest&, HttpResponse&)> handler;
};

class HttpServer {
public:
    HttpServer(std::string host, int port, int max_connections);
    ~HttpServer();
    HttpServer(const HttpServer&) = delete;
    HttpServer& operator=(const HttpServer&) = delete;

    // Bind, listen and serve until the process is stopped.  Returns false only
    // when startup (socket/bind/listen) fails.
    bool serve(const HttpCallbacks& callbacks, std::string& error);

    int bound_port() const { return port_; }
    int active_connections() const { return active_.load(); }

private:
    void handle_connection(SOCKET sock, std::string remote, const HttpCallbacks& callbacks);

    std::string host_;
    int port_ = 8080;
    int max_connections_ = 256;
    SOCKET listen_sock_ = INVALID_SOCKET;
    std::atomic<int> active_{0};
    std::mutex slot_mu_;
    std::condition_variable slot_cv_;
};

std::uint64_t unix_ms();
std::string iso8601_shanghai(std::int64_t epoch_ms, bool with_millis = true);
std::string json_escape(const std::string& s);

}  // namespace tdx
