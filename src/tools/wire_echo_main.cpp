/**
 * @file wire_echo_main.cpp
 * @brief The trading side's stand-in: one order back for every tick received.
 *
 * This is not the engine. It does no book update, no signal and no risk check;
 * it decodes a tick, encodes an order naming it, and sends that to whoever sent
 * the tick. It exists so that the exchange side's pairing and loss accounting
 * can be exercised end to end before the real pipeline is put behind a socket
 * (docs/HARDWARE.md, H3), and so that when that pipeline arrives there is a
 * row to compare it with: the same wire with nothing behind it.
 *
 * It keeps its own account of the tick stream -- distinct, duplicated,
 * reordered, missing -- and reports the running count in every order
 * (`ticks_seen`), which is what lets the exchange side tell loss on the way out
 * from loss on the way back.
 *
 * `--drop-every N` withholds every Nth order. It is a test hook: it plants a
 * known loss so that a check can assert the exchange side reports exactly it.
 *
 * Exits 0 after `--idle-exit-ms` without traffic once at least one tick has
 * arrived, or on SIGINT/SIGTERM. Exit 1 on a socket error, 2 on usage.
 */

#include "titans/wire/messages.hpp"
#include "titans/wire/pairing.hpp"
#include "titans/wire/stamped_socket.hpp"

#include <poll.h>

#include <atomic>
#include <csignal>
#include <cstdio>
#include <cstdlib>
#include <string>

using namespace titans::wire;

namespace {

std::atomic<bool> g_stop{false};
void on_signal(int) { g_stop.store(true); }

}  // namespace

int main(int argc, char** argv) {
    uint16_t port = 47001;
    uint64_t drop_every = 0;
    int idle_exit_ms = 2000;
    for (int i = 1; i < argc; ++i) {
        const std::string a = argv[i];
        if (a == "--port" && i + 1 < argc) port = static_cast<uint16_t>(std::strtoul(argv[++i], nullptr, 10));
        else if (a == "--drop-every" && i + 1 < argc) drop_every = std::strtoull(argv[++i], nullptr, 10);
        else if (a == "--idle-exit-ms" && i + 1 < argc) idle_exit_ms = std::atoi(argv[++i]);
        else {
            std::fprintf(stderr,
                "usage: titans_wire_echo [--port P] [--idle-exit-ms N] [--drop-every N]\n"
                "  One order back for every tick. Not the engine: no book, signal or risk.\n");
            return a == "-h" || a == "--help" ? 0 : 2;
        }
    }

    std::signal(SIGINT, on_signal);
    std::signal(SIGTERM, on_signal);

    StampedSocket sock;
    std::string err;
    if (!sock.open(port, &err)) {
        std::fprintf(stderr, "ERROR: %s\n", err.c_str());
        return 1;
    }
    std::printf("WIRE ECHO listening on udp/%u\n", port);
    std::fflush(stdout);

    SequenceTracker ticks;
    uint64_t orders_sent = 0, withheld = 0, undecodable = 0, send_failures = 0;
    int64_t last_rx = 0;

    while (!g_stop.load()) {
        pollfd p{sock.fd(), POLLIN, 0};
        const int r = ::poll(&p, 1, 50);
        if (r <= 0) {
            if (last_rx != 0 && monotonic_ns() - last_rx > static_cast<int64_t>(idle_exit_ms) * 1'000'000) break;
            continue;
        }
        for (;;) {
            unsigned char buf[256];
            sockaddr_in from{};
            const ssize_t len = sock.recv(buf, sizeof(buf), nullptr, &from);
            if (len < 0) break;
            last_rx = monotonic_ns();
            TickMsg tm;
            if (decode_tick(buf, static_cast<size_t>(len), tm) != DecodeStatus::Ok) {
                ++undecodable;
                continue;
            }
            // A duplicated tick is counted and not answered again: answering it
            // would turn one fault on the way out into a second on the way back.
            if (ticks.on(tm.seq) == SequenceTracker::Event::Duplicate) continue;
            if (drop_every && ticks.unique() % drop_every == 0) {
                ++withheld;
                continue;
            }
            OrderMsg om;
            om.h.flags = tm.h.flags;
            om.tick_seq = tm.seq;
            om.order_seq = orders_sent;
            om.ticks_seen = ticks.unique();
            om.price_e8 = tm.price_e8;
            om.qty_e8 = tm.qty_e8;
            if (sock.send_to(&om, sizeof(om), from)) ++orders_sent;
            else ++send_failures;
        }
    }

    auto ull = [](uint64_t v) { return static_cast<unsigned long long>(v); };
    std::printf("  ticks received (distinct) %llu\n", ull(ticks.unique()));
    std::printf("  duplicated                %llu\n", ull(ticks.duplicates()));
    std::printf("  reordered                 %llu\n", ull(ticks.reordered()));
    std::printf("  missing below the highest %llu\n", ull(ticks.missing_below_highest()));
    std::printf("  orders sent               %llu\n", ull(orders_sent));
    std::printf("  send failures             %llu\n", ull(send_failures));
    std::printf("  undecodable datagrams     %llu\n", ull(undecodable));
    if (drop_every) std::printf("  [test hook] orders withheld %llu\n", ull(withheld));
    return 0;
}
