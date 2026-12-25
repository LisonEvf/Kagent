#pragma once

#include "protocol.hpp"

#include <atomic>
#include <condition_variable>
#include <cstdint>
#include <cstddef>
#include <mutex>
#include <string>
#include <vector>

namespace tdx {

struct Target {
    std::string host;
    int port = 0;
};

bool parse_target(const std::string& s, Target& out);
std::string target_string(const Target& t);

struct UpstreamReply {
    std::uint16_t msg_id = 0;
    Bytes body;  // decompressed business payload (no 16-byte frame header)
    Bytes wire;  // exact upstream frame, retained only for optional diagnostics/audit
};

class UpstreamGateway {
public:
    UpstreamGateway();

    bool enabled = true;
    int timeout_ms = 5000;
    // Per-endpoint concurrent session cap.  Total capacity per family is
    // pool_size * number of configured endpoints.
    int pool_size = 4;
    // Per-endpoint start-to-start pacing: at most one request per endpoint
    // every min_interval_ms (0 disables pacing).
    int min_interval_ms = 100;
    // An endpoint that fails is skipped for this long; repeated failures
    // increase the cooldown linearly (capped at 8x).
    int failure_cooldown_ms = 30000;
    // Maximum number of different endpoints tried for one downstream fetch.
    int max_attempts = 2;

    // Defaults are the reachable members of the legacy client host lists
    // (probed 2026-12-21).  A --upstream-<family> CLI option replaces the
    // whole default list for that family; repeats/config commas append.
    std::vector<Target> std_targets;
    std::vector<Target> mac_targets;
    std::vector<Target> ex_targets;

    bool initialize();
    void close();
    bool fetch(const Bytes& raw_request, std::uint16_t expected_msg,
               UpstreamReply& out, std::string& error);

    std::atomic<std::uint64_t> retry_count{0};

private:
    enum class Family { Std, Mac, Ex };

    struct Session {
        Target target;
        std::uintptr_t sock = static_cast<std::uintptr_t>(~0);
    };

    struct EndpointState {
        Target target;
        std::vector<Session> slots;
        std::vector<unsigned char> busy;
        std::int64_t next_allowed_ms = 0;    // steady_clock milliseconds
        std::int64_t cooldown_until_ms = 0;  // steady_clock milliseconds
        int consecutive_failures = 0;
    };

    struct FamilyState {
        std::vector<EndpointState> endpoints;
        std::size_t cursor = 0;
    };

    FamilyState std_family_, mac_family_, ex_family_;
    Bytes std_login_req_, ex_login_req_;
    bool winsock_ready_ = false;
    std::mutex mu_;
    std::condition_variable cv_;

    static constexpr std::uintptr_t kInvalidSocket = static_cast<std::uintptr_t>(~0);

    Family family_for(std::uint16_t msg) const;
    FamilyState& family_state(Family f);
    const FamilyState& family_state(Family f) const;
    const Bytes& login_for(Family f) const;
    void init_family(FamilyState& fs, const std::vector<Target>& targets, int slots);
    bool exchange(Session& s, const Bytes& login, const Bytes& req,
                  Bytes& body, Bytes& wire, std::string& error);
};

}  // namespace tdx
