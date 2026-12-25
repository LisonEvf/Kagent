#pragma once

#include <atomic>
#include <cstdint>
#include <ctime>
#include <iostream>
#include <mutex>
#include <string>

namespace tdx {

inline std::mutex g_log_mutex;
inline std::atomic<bool> g_quiet{false};

inline std::string clock_hms() {
    std::time_t tt = std::time(nullptr);
    std::tm tm{};
    localtime_s(&tm, &tt);
    char b[32];
    std::strftime(b, sizeof(b), "%H:%M:%S", &tm);
    return b;
}

template <typename... Args>
void log_line(Args&&... args) {
    std::lock_guard<std::mutex> lk(g_log_mutex);
    std::cout << "[" << clock_hms() << "] ";
    ((std::cout << args), ...);
    std::cout << std::endl;
}

}  // namespace tdx
