#include "upstream.hpp"

#define WIN32_LEAN_AND_MEAN
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>

#include <miniz.h>

#include <algorithm>
#include <chrono>
#include <cstdio>
#include <cstring>
#include <limits>
#include <sstream>
#include <thread>

namespace tdx {
namespace {

struct SocketLease {
    SOCKET s = INVALID_SOCKET;
    ~SocketLease() { if (s != INVALID_SOCKET) closesocket(s); }
};

std::int64_t steady_now_ms() {
    using namespace std::chrono;
    return duration_cast<milliseconds>(steady_clock::now().time_since_epoch()).count();
}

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

SOCKET connect_tcp(const Target& t, int timeout_ms) {
    addrinfo hints{};
    hints.ai_family = AF_UNSPEC;
    hints.ai_socktype = SOCK_STREAM;
    hints.ai_protocol = IPPROTO_TCP;
    addrinfo* res = nullptr;
    std::string port = std::to_string(t.port);
    if (getaddrinfo(t.host.c_str(), port.c_str(), &hints, &res) != 0) return INVALID_SOCKET;
    SOCKET s = INVALID_SOCKET;
    for (addrinfo* ai = res; ai; ai = ai->ai_next) {
        s = socket(ai->ai_family, ai->ai_socktype, ai->ai_protocol);
        if (s == INVALID_SOCKET) continue;
        DWORD tv = static_cast<DWORD>(timeout_ms);
        setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, reinterpret_cast<const char*>(&tv), sizeof(tv));
        setsockopt(s, SOL_SOCKET, SO_SNDTIMEO, reinterpret_cast<const char*>(&tv), sizeof(tv));
        if (connect(s, ai->ai_addr, static_cast<int>(ai->ai_addrlen)) == 0) break;
        closesocket(s);
        s = INVALID_SOCKET;
    }
    freeaddrinfo(res);
    return s;
}

bool read_frame(SOCKET s, std::uint16_t& msg_id, Bytes& wire, Bytes& body,
                std::string& error) {
    std::uint8_t h[16];
    if (!recv_exact(s, h, 16)) {
        error = "read upstream header failed/timeout";
        return false;
    }
    std::uint16_t zipsz = read_u16(h + 12);
    std::uint16_t unzsz = read_u16(h + 14);
    Bytes raw(zipsz);
    if (zipsz > 0 && !recv_exact(s, raw.data(), zipsz)) {
        error = "read upstream body failed";
        return false;
    }
    wire.clear();
    wire.reserve(16 + raw.size());
    wire.insert(wire.end(), h, h + 16);
    wire.insert(wire.end(), raw.begin(), raw.end());
    if (zipsz != unzsz) {
        if (unzsz == 0) {
            error = "bad uncompressed response length";
            return false;
        }
        body.resize(unzsz);
        mz_ulong dest_len = unzsz;
        int st = mz_uncompress(body.data(), &dest_len, raw.data(), zipsz);
        if (st != MZ_OK || dest_len != unzsz) {
            error = "zlib inflate failed";
            return false;
        }
    } else {
        body = std::move(raw);
    }
    msg_id = read_u16(h + 10);
    return true;
}

}  // namespace

UpstreamGateway::UpstreamGateway() {
    // Reachable members of legacy main_hosts (probed 2026-12-21).
    std_targets = {
        {"110.41.147.114", 7709}, {"110.41.2.72", 7709},
        {"123.60.164.122", 7709}, {"124.70.199.56", 7709},
        {"121.36.225.169", 7709}, {"123.60.70.228", 7709},
        {"123.60.73.44", 7709}, {"124.70.133.119", 7709},
        {"124.71.187.72", 7709}, {"124.71.187.122", 7709},
        {"119.97.185.59", 7709}, {"124.71.9.153", 7709},
        {"123.60.84.66", 7709}, {"116.205.163.254", 7709},
        {"116.205.171.132", 7709}, {"116.205.183.150", 7709},
    };
    // Legacy mac_hosts.
    mac_targets = {
        {"121.36.248.138", 7709},
        {"123.60.47.136", 7709},
        {"121.37.207.165", 7709},
    };
    // Legacy ex_hosts (all 16 reachable in the same probe).
    ex_targets = {
        {"112.74.214.43", 7727},  {"120.25.218.6", 7727},
        {"43.139.173.246", 7727}, {"159.75.90.107", 7727},
        {"106.52.170.195", 7727}, {"175.24.47.69", 7727},
        {"139.9.191.175", 7727},  {"150.158.9.199", 7727},
        {"150.158.20.127", 7727}, {"49.235.119.116", 7727},
        {"49.234.13.160", 7727},  {"116.205.143.214", 7727},
        {"124.71.223.19", 7727},  {"123.60.173.210", 7727},
        {"113.45.175.47", 7727},  {"118.89.69.202", 7727},
    };
}

bool parse_target(const std::string& s, Target& out) {
    auto pos = s.rfind(':');
    if (pos == std::string::npos || pos == 0 || pos + 1 >= s.size()) return false;
    try {
        out.host = s.substr(0, pos);
        out.port = std::stoi(s.substr(pos + 1));
    } catch (...) {
        return false;
    }
    return out.port > 0 && out.port < 65536;
}

std::string target_string(const Target& t) {
    return t.host + ":" + std::to_string(t.port);
}

UpstreamGateway::Family UpstreamGateway::family_for(std::uint16_t msg) const {
    if (msg >= 0x23f0 && msg <= 0x25ff) return Family::Ex;
    if (msg >= 0x1200 && msg <= 0x12ff) return Family::Mac;
    return Family::Std;
}

UpstreamGateway::FamilyState& UpstreamGateway::family_state(Family f) {
    if (f == Family::Ex) return ex_family_;
    if (f == Family::Mac) return mac_family_;
    return std_family_;
}

const UpstreamGateway::FamilyState& UpstreamGateway::family_state(Family f) const {
    if (f == Family::Ex) return ex_family_;
    if (f == Family::Mac) return mac_family_;
    return std_family_;
}

const Bytes& UpstreamGateway::login_for(Family f) const {
    return f == Family::Ex ? ex_login_req_ : std_login_req_;
}

bool UpstreamGateway::initialize() {
    WSADATA wsa{};
    if (WSAStartup(MAKEWORD(2, 2), &wsa) != 0) {
        std::fprintf(stderr, "WSAStartup failed\n");
        return false;
    }
    winsock_ready_ = true;
    std_login_req_ = from_hex("0c0000000001030003000d0001");
    ex_login_req_ = from_hex(
        "010000000001520052005424e5bb1c2fafe525941f32c6e5d53dfb415b734cc9cdbf0ac92021bfdd1eb06d22d008884c1611cb1378f6abd824d899d21f32c6e5d53dfb411f32c6e5d53dfb41a9325ac935dc0837335a16e4ce17c1bb");
    if (std_targets.empty()) std_targets.push_back({"110.41.147.114", 7709});
    if (mac_targets.empty()) mac_targets.push_back({"121.36.248.138", 7709});
    if (ex_targets.empty()) ex_targets.push_back({"112.74.214.43", 7727});
    init_family(std_family_, std_targets, pool_size);
    init_family(mac_family_, mac_targets, pool_size);
    init_family(ex_family_, ex_targets, pool_size);
    return true;
}

void UpstreamGateway::init_family(FamilyState& fs, const std::vector<Target>& targets,
                                  int slots) {
    if (slots < 1) slots = 1;
    fs = FamilyState{};
    fs.endpoints.reserve(targets.size());
    for (const Target& t : targets) {
        EndpointState e;
        e.target = t;
        e.slots.assign(static_cast<std::size_t>(slots), Session{t, kInvalidSocket});
        e.busy.assign(static_cast<std::size_t>(slots), 0);
        fs.endpoints.push_back(std::move(e));
    }
}

bool UpstreamGateway::exchange(Session& sess, const Bytes& login, const Bytes& req,
                               Bytes& body, Bytes& wire, std::string& error) {
    for (int attempt = 0; attempt < 2; ++attempt) {
        SOCKET s = reinterpret_cast<SOCKET>(sess.sock);
        if (s == INVALID_SOCKET) {
            s = connect_tcp(sess.target, timeout_ms);
            if (s == INVALID_SOCKET) {
                error = "connect failed";
                continue;
            }
            if (!login.empty()) {
                if (!send_all(s, login.data(), login.size())) {
                    closesocket(s);
                    error = "login send failed";
                    continue;
                }
                std::uint16_t lm = 0;
                Bytes lw, lb;
                std::string le;
                if (!read_frame(s, lm, lw, lb, le)) {
                    closesocket(s);
                    error = "login response: " + le;
                    continue;
                }
            }
            sess.sock = static_cast<std::uintptr_t>(s);
        }
        if (send_all(s, req.data(), req.size())) {
            std::uint16_t rm = 0;
            error.clear();
            if (read_frame(s, rm, wire, body, error)) return true;
        } else {
            error = "upstream send failed";
        }
        closesocket(s);
        sess.sock = kInvalidSocket;
    }
    return false;
}

bool UpstreamGateway::fetch(const Bytes& raw_request, std::uint16_t expected_msg,
                            UpstreamReply& out, std::string& error) {
    if (!enabled) {
        error = "upstream disabled";
        return false;
    }
    if (!winsock_ready_) {
        error = "upstream gateway not initialized";
        return false;
    }
    if (raw_request.size() < 5) {
        error = "request too short";
        return false;
    }
    Bytes req = raw_request;
    // customize is a per-call correlation id, not part of the upstream query.
    for (std::size_t i = 1; i < 5; ++i) req[i] = 0;

    Family fam = family_for(expected_msg);
    FamilyState& fs = family_state(fam);
    const Bytes& login = login_for(fam);
    const std::size_t endpoint_count = fs.endpoints.size();
    if (endpoint_count == 0) {
        error = "no upstream endpoint configured";
        return false;
    }
    const int attempt_limit =
        std::max(1, std::min(max_attempts, static_cast<int>(endpoint_count)));
    std::string last_error = "no upstream endpoint available";

    for (int attempt = 0; attempt < attempt_limit; ++attempt) {
        EndpointState* ep = nullptr;
        int slot = -1;
        {
            // Dynamic scheduling: choose the least-busy endpoint among those
            // that are healthy and allowed by the per-endpoint pacer.  Ties
            // rotate with the family cursor.  We reserve a session slot and a
            // pacing start time while holding the scheduler lock, then do the
            // blocking socket exchange without the lock.
            std::unique_lock<std::mutex> lk(mu_);
            for (;;) {
                const std::int64_t now = steady_now_ms();
                std::size_t chosen = endpoint_count;
                int least_busy = std::numeric_limits<int>::max();
                std::int64_t wait_ms = -1;
                bool any_not_cooling = false;
                for (std::size_t step = 0; step < endpoint_count; ++step) {
                    const std::size_t i = (fs.cursor + step) % endpoint_count;
                    EndpointState& e = fs.endpoints[i];
                    if (e.cooldown_until_ms > now) continue;
                    any_not_cooling = true;
                    if (e.next_allowed_ms > now) {
                        const std::int64_t w = e.next_allowed_ms - now;
                        if (wait_ms < 0 || w < wait_ms) wait_ms = w;
                        continue;
                    }
                    int busy = 0;
                    for (unsigned char b : e.busy) busy += b ? 1 : 0;
                    if (busy >= static_cast<int>(e.busy.size())) continue;
                    if (busy < least_busy) {
                        least_busy = busy;
                        chosen = i;
                        if (busy == 0) break;  // first zero after cursor wins
                    }
                }
                if (chosen < endpoint_count) {
                    EndpointState& e = fs.endpoints[chosen];
                    int free_slot = -1;
                    for (std::size_t s = 0; s < e.busy.size(); ++s) {
                        if (!e.busy[s]) {
                            free_slot = static_cast<int>(s);
                            break;
                        }
                    }
                    if (free_slot >= 0) {
                        e.busy[static_cast<std::size_t>(free_slot)] = 1;
                        e.next_allowed_ms =
                            std::max(now, e.next_allowed_ms) +
                            static_cast<std::int64_t>(std::max(0, min_interval_ms));
                        fs.cursor = (chosen + 1) % endpoint_count;
                        ep = &e;
                        slot = free_slot;
                        break;
                    }
                }
                if (!any_not_cooling) {
                    last_error = "all upstream endpoints are cooling down";
                    break;
                }
                if (wait_ms >= 0) {
                    cv_.wait_for(lk, std::chrono::milliseconds(wait_ms));
                } else {
                    cv_.wait(lk);  // all endpoints have full session pools
                }
            }
        }
        if (ep == nullptr) {
            error = last_error;
            return false;
        }

        error.clear();
        bool ok = exchange(ep->slots[static_cast<std::size_t>(slot)], login, req,
                           out.body, out.wire, error);
        if (ok) {
            if (out.wire.size() < 16) {
                error = "upstream returned short frame";
                ok = false;
            } else {
                out.msg_id = read_u16(out.wire.data() + 10);
                if (expected_msg != 0 && out.msg_id != expected_msg) {
                    error = "upstream response msg_id mismatch";
                    ok = false;
                    SOCKET s = reinterpret_cast<SOCKET>(ep->slots[slot].sock);
                    if (s != INVALID_SOCKET) closesocket(s);
                    ep->slots[slot].sock = kInvalidSocket;
                }
            }
        }
        {
            std::lock_guard<std::mutex> lk(mu_);
            ep->busy[static_cast<std::size_t>(slot)] = 0;
            if (ok) {
                ep->consecutive_failures = 0;
            } else {
                ep->consecutive_failures =
                    std::min(ep->consecutive_failures + 1, 1000000);
                const int multiplier = std::min(ep->consecutive_failures, 8);
                ep->cooldown_until_ms =
                    steady_now_ms() +
                    static_cast<std::int64_t>(std::max(0, failure_cooldown_ms)) *
                        multiplier;
            }
        }
        cv_.notify_all();
        if (ok) return true;
        last_error = error;
        ++retry_count;
    }
    error = last_error;
    return false;
}

void UpstreamGateway::close() {
    if (winsock_ready_) {
        WSACleanup();
        winsock_ready_ = false;
    }
}

}  // namespace tdx
