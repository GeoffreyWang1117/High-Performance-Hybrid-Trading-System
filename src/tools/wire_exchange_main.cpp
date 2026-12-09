/**
 * @file wire_exchange_main.cpp
 * @brief The exchange side of the wire: replay a tape as datagrams, receive the
 *        orders they cause, and account for every one.
 *
 * docs/HARDWARE.md, phases H1 and H2. This tool sends ticks on an open-loop
 * schedule -- each at its own due time, never waiting for the previous answer
 * -- and stamps two events with the same instrument: a tick leaving and the
 * order that names it arriving. With hardware stamps both come from one network
 * card's clock, outside the system under test, which is the "passive tap" that
 * docs/LATENCY.md said it lacked.
 *
 * WHAT IT PRINTS, AND WHAT IT REFUSES
 *
 *   Always: how many ticks were sent, stamped, answered once, answered twice,
 *   never answered, answered out of order; and how late the generator itself
 *   was against its schedule. Loss is a result, not an error path.
 *
 *   Latency figures only when `wire::FigureGate` allows:
 *     - never on software stamps. Those are taken by this host's own network
 *       stack, and on a loopback run that stack is the path. This is the mode
 *       CI runs, so CI exercises the code and cannot produce a number.
 *     - on hardware stamps only with `--floor FILE`, the tap's own resolution
 *       from a `--floor-run` of this tool on the same card. A cell under three
 *       times that floor is refused.
 *
 * THE GENERATOR IS MEASURED TOO
 *
 *   A replayer that is late delivers a different burst than the one it claims.
 *   Two controls, on two clocks, because one clock cannot give both:
 *     - schedule lateness: CLOCK_MONOTONIC read just before `send`, minus the
 *       due time. Same clock as the schedule, so it is exact about when the
 *       call was made and says nothing about when the frame left. With
 *       `--late-budget-ns` it is a contract term: a run whose p99 lateness
 *       exceeds the budget is void, because the burst it delivered is not the
 *       burst it declared. Without a budget the figure is printed beside the
 *       median scheduled gap and the reader is told it was not gated.
 *     - inter-departure error: the stamped gap between consecutive ticks minus
 *       the scheduled gap. The stamp clock drifts against the schedule clock,
 *       so absolute lateness in it is meaningless over a run; the gap between
 *       two adjacent packets is short enough that drift does not reach it.
 *       Printed under the same gate as the latency figures.
 *
 * EXIT CODES
 *   0  the run stands
 *   1  input or socket error
 *   2  usage, or a stamp source that was asked for and is not available
 *   4  the run is void (see `PairingSummary::void_reason`); counts still printed
 *
 * Nothing here reads the TSC, so this builds on the DPU's Arm cores.
 */

#include "titans/bench/histogram.hpp"
#include "titans/bench/platform.hpp"
#include "titans/context/binance_dataset.hpp"
#include "titans/core/json.hpp"
#include "titans/wire/messages.hpp"
#include "titans/wire/pairing.hpp"
#include "titans/wire/stamped_socket.hpp"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <sstream>
#include <string>
#include <vector>

using namespace titans;
using namespace titans::wire;
using titans::bench::Histogram;
using titans::context::AggTrade;

namespace {

struct Options {
    std::string data_path;
    size_t synthetic = 0;
    size_t max_rows = 100000;
    double speed = 2000.0;
    std::string burst = "uniform";
    std::string dest_ip = "127.0.0.1";
    uint16_t dest_port = 47001;
    uint16_t listen_port = 47002;
    std::string iface;
    bool hardware = false;
    std::string floor_path;
    bool floor_run = false;
    std::string raw_path;
    std::string json_path;
    double max_unpaired = 0.0;
    int linger_ms = 500;
    int64_t late_budget_ns = 0;
    int core = -1;
    size_t test_lose_outbound_every = 0;
};

void usage() {
    std::printf(
        "usage: titans_wire_exchange (--data <aggTrades.csv> | --synthetic N) [options]\n\n"
        "  --rows N              trades to replay from --data (default 100000)\n"
        "  --speed S             tape acceleration (default 2000)\n"
        "  --burst uniform|front how trades sharing a millisecond are placed in it:\n"
        "                        spread evenly (default, the favourable choice) or\n"
        "                        all at its start (the unfavourable bound)\n"
        "  --dest IP:PORT        where ticks go (default 127.0.0.1:47001)\n"
        "  --listen PORT         where orders come back (default 47002)\n"
        "  --hw --iface IF       hardware stamps from IF's card; fails if it cannot\n"
        "  --floor FILE          the tap's floor, from a --floor-run on this card\n"
        "  --floor-run           this run IS the floor: nothing in the path but the\n"
        "                        cable and a hardware reflector\n"
        "  --raw FILE            per-tick stamps, the artifact tables re-derive from\n"
        "  --json FILE           summary\n"
        "  --max-unpaired F      fraction of ticks allowed not to get exactly one\n"
        "                        order before the run is void (default 0)\n"
        "  --late-budget-ns N    void the run if the generator's p99 schedule lateness\n"
        "                        exceeds N (default: reported, not gated)\n"
        "  --linger-ms N         wait for late orders and stamps (default 500)\n"
        "  --core N              pin to a core\n");
}

bool parse(int argc, char** argv, Options& o) {
    for (int i = 1; i < argc; ++i) {
        const std::string a = argv[i];
        auto need = [&](const char* name) -> const char* {
            if (i + 1 >= argc) {
                std::fprintf(stderr, "ERROR: %s needs a value\n", name);
                return nullptr;
            }
            return argv[++i];
        };
        const char* v = nullptr;
        if (a == "--data") { if (!(v = need("--data"))) return false; o.data_path = v; }
        else if (a == "--synthetic") { if (!(v = need("--synthetic"))) return false; o.synthetic = std::strtoull(v, nullptr, 10); }
        else if (a == "--rows") { if (!(v = need("--rows"))) return false; o.max_rows = std::strtoull(v, nullptr, 10); }
        else if (a == "--speed") { if (!(v = need("--speed"))) return false; o.speed = std::strtod(v, nullptr); }
        else if (a == "--burst") { if (!(v = need("--burst"))) return false; o.burst = v; }
        else if (a == "--dest") {
            if (!(v = need("--dest"))) return false;
            const std::string s = v;
            const size_t c = s.rfind(':');
            if (c == std::string::npos) { std::fprintf(stderr, "ERROR: --dest wants IP:PORT\n"); return false; }
            o.dest_ip = s.substr(0, c);
            o.dest_port = static_cast<uint16_t>(std::strtoul(s.c_str() + c + 1, nullptr, 10));
        }
        else if (a == "--listen") { if (!(v = need("--listen"))) return false; o.listen_port = static_cast<uint16_t>(std::strtoul(v, nullptr, 10)); }
        else if (a == "--iface") { if (!(v = need("--iface"))) return false; o.iface = v; }
        else if (a == "--hw") o.hardware = true;
        else if (a == "--floor") { if (!(v = need("--floor"))) return false; o.floor_path = v; }
        else if (a == "--floor-run") o.floor_run = true;
        else if (a == "--raw") { if (!(v = need("--raw"))) return false; o.raw_path = v; }
        else if (a == "--json") { if (!(v = need("--json"))) return false; o.json_path = v; }
        else if (a == "--max-unpaired") { if (!(v = need("--max-unpaired"))) return false; o.max_unpaired = std::strtod(v, nullptr); }
        else if (a == "--late-budget-ns") { if (!(v = need("--late-budget-ns"))) return false; o.late_budget_ns = std::strtoll(v, nullptr, 10); }
        else if (a == "--linger-ms") { if (!(v = need("--linger-ms"))) return false; o.linger_ms = std::atoi(v); }
        else if (a == "--core") { if (!(v = need("--core"))) return false; o.core = std::atoi(v); }
        // Test hook: count a tick as sent without sending it, so the loss
        // accounting can be checked without a lossy network.
        else if (a == "--test-lose-outbound-every") { if (!(v = need(a.c_str()))) return false; o.test_lose_outbound_every = std::strtoull(v, nullptr, 10); }
        else if (a == "-h" || a == "--help") { usage(); std::exit(0); }
        else { std::fprintf(stderr, "ERROR: unknown argument %s\n", a.c_str()); return false; }
    }
    if (o.data_path.empty() == (o.synthetic == 0)) {
        std::fprintf(stderr, "ERROR: give exactly one of --data and --synthetic\n");
        return false;
    }
    if (o.burst != "uniform" && o.burst != "front") {
        std::fprintf(stderr, "ERROR: --burst is uniform or front\n");
        return false;
    }
    if (!(o.speed > 0.0)) { std::fprintf(stderr, "ERROR: --speed must be positive\n"); return false; }
    if (o.floor_run && !o.hardware) {
        std::fprintf(stderr, "ERROR: --floor-run without --hw would record the floor of this\n"
                             "  host's network stack and call it the tap's.\n");
        return false;
    }
    if (o.floor_run && !o.floor_path.empty()) {
        std::fprintf(stderr, "ERROR: --floor-run produces a floor; it does not take one\n");
        return false;
    }
    return true;
}

/**
 * A deterministic stand-in tape, for exercising the wire with no data file.
 * It is not market data and nothing derived from it is a market result; the
 * run says so. About two in five trades share a millisecond with the one
 * before, roughly the clustering of the real tape.
 */
std::vector<AggTrade> synthetic_tape(size_t n) {
    std::vector<AggTrade> out;
    out.reserve(n);
    uint64_t x = 0x9E3779B97F4A7C15ull;
    Timestamp t = 1704672000000;
    for (size_t i = 0; i < n; ++i) {
        x ^= x << 13; x ^= x >> 7; x ^= x << 17;
        if (x % 5 >= 2) t += 1 + static_cast<Timestamp>((x >> 8) % 40);
        AggTrade tr;
        tr.agg_trade_id = i;
        tr.price = 43000.0 + static_cast<double>((x >> 16) % 2000) * 0.01;
        tr.quantity = 0.001 + static_cast<double>((x >> 32) % 500) * 0.0001;
        tr.transact_time_ms = t;
        tr.is_buyer_maker = ((x >> 40) & 1) != 0;
        out.push_back(tr);
    }
    return out;
}

/**
 * Nanosecond offsets from the first trade. The tape stamps to the millisecond
 * and trades cluster inside one; where in the millisecond each is placed is a
 * choice the tape does not make for us. `uniform` is the choice
 * titans_ticktotrade made and called favourable. `front` puts the whole cluster
 * at the start of its millisecond, which is the opposite bound: the real
 * arrivals lie between the two.
 */
std::vector<int64_t> arrival_offsets_ns(const std::vector<AggTrade>& trades, bool uniform,
                                        double speed, size_t* clustered) {
    const size_t n = trades.size();
    std::vector<int64_t> out(n, 0);
    const Timestamp epoch_ms = trades.front().transact_time_ms;
    size_t shared = 0;
    size_t i = 0;
    while (i < n) {
        size_t j = i;
        while (j < n && trades[j].transact_time_ms == trades[i].transact_time_ms) ++j;
        const size_t k = j - i;
        const double base = static_cast<double>(trades[i].transact_time_ms - epoch_ms) * 1e6;
        for (size_t q = 0; q < k; ++q) {
            const double within = uniform ? 1e6 * static_cast<double>(q) / static_cast<double>(k) : 0.0;
            out[i + q] = static_cast<int64_t>(std::llround((base + within) / speed));
        }
        if (k > 1) shared += k - 1;
        i = j;
    }
    if (clustered) *clustered = shared;
    return out;
}

struct Dist {
    uint64_t count = 0;
    double mean = 0, p50 = 0, p90 = 0, p99 = 0, p999 = 0, max = 0;
};

Dist dist_of(const std::vector<int64_t>& v) {
    Dist d;
    Histogram h;
    for (int64_t x : v) h.record(static_cast<uint64_t>(x < 0 ? -x : x));
    d.count = h.count();
    if (d.count == 0) return d;
    d.mean = h.mean();
    d.p50 = static_cast<double>(h.percentile(50));
    d.p90 = static_cast<double>(h.percentile(90));
    d.p99 = static_cast<double>(h.percentile(99));
    d.p999 = static_cast<double>(h.percentile(99.9));
    d.max = static_cast<double>(h.max());
    return d;
}

/// A cell, or a refusal: a figure the tap cannot resolve is not printed.
std::string cell(double ns, const FigureGate& g) {
    if (!g.is_floor_run && ns <= g.resolvable_above_ns()) return "under floor";
    char b[32];
    std::snprintf(b, sizeof(b), "%.0f ns", ns);
    return b;
}

std::string json_dist(const Dist& d) {
    std::ostringstream o;
    o << "{\"count\": " << d.count << ", \"mean_ns\": " << d.mean << ", \"p50_ns\": " << d.p50
      << ", \"p90_ns\": " << d.p90 << ", \"p99_ns\": " << d.p99 << ", \"p99_9_ns\": " << d.p999
      << ", \"max_ns\": " << d.max << "}";
    return o.str();
}

/// Reads `floor.p99_ns` and the interface it was taken on from a floor file.
bool read_floor(const std::string& path, double* p99, std::string* iface, std::string* err) {
    std::ifstream f(path);
    if (!f) { *err = "cannot open " + path; return false; }
    std::stringstream ss;
    ss << f.rdbuf();
    const auto parsed = json::Parser::try_parse(ss.str());
    if (!parsed) { *err = path + " is not JSON"; return false; }
    const json::Value& j = *parsed;
    if (!j.is_object() || !j["is_floor_run"].is_bool() || !j["is_floor_run"].as_bool()) {
        *err = path + " is not the output of a --floor-run";
        return false;
    }
    if (!j["latency"].is_object() || !j["latency"]["p99_ns"].is_number()) {
        *err = path + " carries no latency.p99_ns";
        return false;
    }
    *p99 = j["latency"]["p99_ns"].as_number();
    *iface = j["iface"].is_string() ? j["iface"].as_string() : "";
    if (!(*p99 > 0.0)) { *err = path + " has a non-positive floor"; return false; }
    return true;
}

}  // namespace

int main(int argc, char** argv) {
    Options opts;
    if (!parse(argc, argv, opts)) { usage(); return 2; }

    if (opts.core >= 0 && !bench::pin_to_cpu(opts.core)) {
        std::fprintf(stderr, "warning: could not pin to core %d\n", opts.core);
    }

    // ------------------------------------------------------------------ tape
    std::vector<AggTrade> trades;
    if (opts.synthetic > 0) {
        trades = synthetic_tape(opts.synthetic);
    } else {
        context::BinanceToxicFlowDataset ds;
        if (!ds.load(opts.data_path, opts.max_rows)) {
            std::fprintf(stderr, "ERROR: %s\n", ds.error().c_str());
            return 1;
        }
        trades = ds.trades();
    }
    const size_t n = trades.size();
    if (n < 2) { std::fprintf(stderr, "ERROR: %zu trades is too few\n", n); return 1; }

    size_t clustered = 0;
    const std::vector<int64_t> due = arrival_offsets_ns(trades, opts.burst == "uniform", opts.speed, &clustered);

    // ---------------------------------------------------------------- floor
    FigureGate gate;
    gate.is_floor_run = opts.floor_run;
    std::string floor_iface;
    if (!opts.floor_path.empty()) {
        std::string err;
        if (!read_floor(opts.floor_path, &gate.floor_p99_ns, &floor_iface, &err)) {
            std::fprintf(stderr, "ERROR: %s\n", err.c_str());
            return 1;
        }
        if (floor_iface != opts.iface) {
            std::fprintf(stderr,
                "ERROR: the floor in %s was taken on interface '%s' and this run uses '%s'.\n"
                "  A floor describes one card; it is not transferable.\n",
                opts.floor_path.c_str(), floor_iface.c_str(), opts.iface.c_str());
            return 2;
        }
    }

    // --------------------------------------------------------------- socket
    StampedSocket sock;
    std::string err;
    if (!sock.open(opts.listen_port, &err) || !sock.connect_to(opts.dest_ip, opts.dest_port, &err)) {
        std::fprintf(stderr, "ERROR: %s\n", err.c_str());
        return 1;
    }
    const StampSource want = opts.hardware ? StampSource::Hardware : StampSource::Software;
    if (!sock.enable_stamping(want, opts.iface, &err)) {
        std::fprintf(stderr, "ERROR: %s\n", err.c_str());
        return 2;
    }
    gate.source = sock.source();

    std::printf("WIRE EXCHANGE\n");
    std::printf("  tape        %s, %zu ticks, %.1f s of market at %.0fx = %.2f s of wall time\n",
                opts.synthetic ? "SYNTHETIC (not market data)" : opts.data_path.c_str(), n,
                static_cast<double>(trades.back().transact_time_ms - trades.front().transact_time_ms) / 1e3,
                opts.speed, static_cast<double>(due.back()) / 1e9);
    std::printf("  burst       %s; %.1f%% of ticks share a millisecond with the one before\n",
                opts.burst.c_str(), 100.0 * static_cast<double>(clustered) / static_cast<double>(n));
    std::printf("  to          %s:%u, orders back on port %u\n", opts.dest_ip.c_str(),
                opts.dest_port, opts.listen_port);
    std::printf("  stamps      %s%s%s\n", to_string(gate.source),
                opts.iface.empty() ? "" : " on ", opts.iface.c_str());

    // ------------------------------------------------------------------ run
    OrderPairing pairing(n);
    std::vector<uint64_t> id_to_seq;
    id_to_seq.reserve(n);
    std::vector<int64_t> lateness;
    lateness.reserve(n);
    uint64_t send_failures = 0, undecodable = 0, deliberately_unsent = 0;

    auto service = [&]() -> bool {
        bool any = false;
        unsigned char buf[256];
        Stamp st;
        for (int k = 0; k < 64; ++k) {
            const ssize_t len = sock.recv(buf, sizeof(buf), &st);
            if (len < 0) break;
            any = true;
            OrderMsg om;
            if (decode_order(buf, static_cast<size_t>(len), om) != DecodeStatus::Ok) {
                ++undecodable;
                continue;
            }
            pairing.order(om.tick_seq, st, om.ticks_seen);
        }
        uint32_t id = 0;
        for (int k = 0; k < 64; ++k) {
            if (!sock.read_tx_stamp(&id, &st)) break;
            any = true;
            if (id < id_to_seq.size()) pairing.tick_stamp(id_to_seq[id], st);
        }
        return any;
    };

    const int64_t start = monotonic_ns() + 50'000'000;
    for (size_t i = 0; i < n; ++i) {
        const int64_t due_abs = start + due[i];
        int64_t now = monotonic_ns();
        while (now < due_abs) {
            service();
            now = monotonic_ns();
        }
        TickMsg tm;
        tm.h.flags = trades[i].is_buyer_maker ? kFlagSell : 0;
        tm.seq = i;
        tm.exchange_time_ms = trades[i].transact_time_ms;
        tm.due_ns = due[i];
        tm.price_e8 = to_fixed(trades[i].price);
        tm.qty_e8 = to_fixed(trades[i].quantity);

        if (opts.test_lose_outbound_every && (i + 1) % opts.test_lose_outbound_every == 0) {
            pairing.tick_sent(i, due[i]);
            ++deliberately_unsent;
            continue;
        }
        const int64_t before = monotonic_ns();
        const int64_t id = sock.send(&tm, sizeof(tm));
        if (id < 0) {
            ++send_failures;
            continue;
        }
        lateness.push_back(before - due_abs);
        if (static_cast<uint64_t>(id) != id_to_seq.size()) {
            std::fprintf(stderr, "ERROR: transmit-stamp id %lld is not the %zu-th send\n",
                         static_cast<long long>(id), id_to_seq.size());
            return 1;
        }
        id_to_seq.push_back(i);
        pairing.tick_sent(i, due[i]);
        if ((i & 15) == 15) service();
    }

    // Late orders and late stamps. Stop early once nothing has arrived for a
    // tenth of the linger, so a clean run does not wait out the whole of it.
    const int64_t linger_ns = static_cast<int64_t>(opts.linger_ms) * 1'000'000;
    const int64_t t_end = monotonic_ns() + linger_ns;
    int64_t last_activity = monotonic_ns();
    while (monotonic_ns() < t_end) {
        if (service()) last_activity = monotonic_ns();
        else if (monotonic_ns() - last_activity > linger_ns / 10) break;
    }

    // --------------------------------------------------------------- report
    std::vector<int64_t> lat;
    const PairingSummary s = pairing.finish(&lat);
    const Dist late = dist_of(lateness);
    std::string void_reason = s.void_reason(opts.max_unpaired);

    // The schedule's own scale: half the gaps between consecutive due times are
    // shorter than this. A generator later than that is not delivering the
    // arrival pattern it claims to.
    std::vector<int64_t> gaps;
    gaps.reserve(n - 1);
    for (size_t i = 1; i < n; ++i) gaps.push_back(due[i] - due[i - 1]);
    std::nth_element(gaps.begin(), gaps.begin() + static_cast<std::ptrdiff_t>(gaps.size() / 2), gaps.end());
    const int64_t median_gap_ns = gaps[gaps.size() / 2];
    const bool late_breach = opts.late_budget_ns > 0 && late.p99 > static_cast<double>(opts.late_budget_ns);
    if (void_reason.empty() && late_breach) {
        char b[200];
        std::snprintf(b, sizeof(b),
                      "the generator did not keep its schedule: p99 lateness %.0f ns against a budget of %lld ns",
                      late.p99, static_cast<long long>(opts.late_budget_ns));
        void_reason = b;
    }
    const std::string refusal = gate.refusal();

    auto ull = [](uint64_t v) { return static_cast<unsigned long long>(v); };
    std::printf("\nPAIRING\n");
    std::printf("  ticks sent            %10llu\n", ull(s.ticks_sent));
    std::printf("  departure stamped     %10llu\n", ull(s.tx_stamped));
    std::printf("  orders received       %10llu\n", ull(s.orders_received));
    std::printf("  paired                %10llu\n", ull(s.paired));
    std::printf("  unanswered            %10llu   of which at most %llu lost on the way out\n",
                ull(s.unanswered), ull(std::min(s.unanswered, s.lost_outbound_at_most())));
    std::printf("  answered twice        %10llu\n", ull(s.duplicates));
    std::printf("  order for unsent tick %10llu\n", ull(s.unknown_tick));
    std::printf("  answered out of order %10llu\n", ull(s.reordered));
    std::printf("  answered, no stamp    %10llu\n", ull(s.unstamped));
    std::printf("  stamps from 2 clocks  %10llu\n", ull(s.mixed_source));
    std::printf("  order before its tick %10llu\n", ull(s.negative));
    std::printf("  send failures         %10llu\n", ull(send_failures));
    std::printf("  undecodable datagrams %10llu\n", ull(undecodable));
    if (deliberately_unsent) {
        std::printf("  [test hook] %llu ticks were counted as sent and not sent\n", ull(deliberately_unsent));
    }

    std::printf("\nGENERATOR (control)\n");
    std::printf("  schedule lateness, CLOCK_MONOTONIC read before send():\n");
    std::printf("    p50 %.0f ns   p99 %.0f ns   p99.9 %.0f ns   max %.0f ns\n",
                late.p50, late.p99, late.p999, late.max);
    std::printf("  This is when send() was called, not when the frame left.\n");
    std::printf("  median scheduled gap between ticks: %lld ns\n", static_cast<long long>(median_gap_ns));
    if (opts.late_budget_ns > 0) {
        std::printf("  budget: p99 lateness <= %lld ns ... %s\n", static_cast<long long>(opts.late_budget_ns),
                    late_breach ? "BREACH" : "met");
    } else {
        std::printf("  NOT GATED: no --late-budget-ns was declared.%s\n",
                    late.p99 > static_cast<double>(median_gap_ns)
                        ? " The p99 lateness exceeds the median\n"
                          "  scheduled gap, so the arrival pattern delivered is not the one scheduled."
                        : "");
    }

    std::printf("\nLATENCY, tick leaving to its order arriving\n");
    Dist ld, idd;
    if (!refusal.empty()) {
        std::printf("  NO FIGURE: %s\n", refusal.c_str());
    } else if (!void_reason.empty()) {
        std::printf("  NO FIGURE: the run is void (%s).\n", void_reason.c_str());
    } else {
        ld = dist_of(lat);
        idd = dist_of(pairing.interdeparture_errors_ns());
        if (gate.is_floor_run) {
            std::printf("  THIS IS A FLOOR RUN: the figures below are the tap's own resolution.\n");
        } else {
            std::printf("  tap floor p99 %.0f ns; a cell at or under %.0f ns is refused\n",
                        gate.floor_p99_ns, gate.resolvable_above_ns());
        }
        std::printf("  p50 %s   p90 %s   p99 %s   p99.9 %s   (n=%llu)\n",
                    cell(ld.p50, gate).c_str(), cell(ld.p90, gate).c_str(),
                    cell(ld.p99, gate).c_str(), cell(ld.p999, gate).c_str(), ull(ld.count));
        std::printf("  generator inter-departure error |stamped gap - scheduled gap|:\n");
        std::printf("    p50 %s   p99 %s   p99.9 %s\n", cell(idd.p50, gate).c_str(),
                    cell(idd.p99, gate).c_str(), cell(idd.p999, gate).c_str());
    }

    if (!opts.raw_path.empty()) {
        std::FILE* f = std::fopen(opts.raw_path.c_str(), "w");
        if (!f) { std::fprintf(stderr, "ERROR: cannot write %s\n", opts.raw_path.c_str()); return 1; }
        pairing.write_raw(f);
        std::fclose(f);
        std::printf("\n  raw stamps -> %s\n", opts.raw_path.c_str());
    }

    if (!opts.json_path.empty()) {
        bench::MachineFingerprint fp = bench::MachineFingerprint::capture();
        fp.pinned_cpu = opts.core;
        std::ofstream o(opts.json_path);
        if (!o) { std::fprintf(stderr, "ERROR: cannot write %s\n", opts.json_path.c_str()); return 1; }
        o << "{\n";
        o << "  \"schema\": \"titans.wire_exchange.v1\",\n";
        o << "  \"host\": {\"hostname\": \"" << fp.hostname << "\", \"cpu_model\": \"" << fp.cpu_model
          << "\", \"kernel\": \"" << fp.kernel << "\", \"compiler\": \"" << fp.compiler
          << "\", \"build_flags\": \"" << fp.build_flags << "\", \"pinned_cpu\": " << fp.pinned_cpu << "},\n";
        o << "  \"tape\": \"" << (opts.synthetic ? "synthetic" : opts.data_path) << "\",\n";
        o << "  \"is_market_data\": " << (opts.synthetic ? "false" : "true") << ",\n";
        o << "  \"speed\": " << opts.speed << ",\n";
        o << "  \"burst\": \"" << opts.burst << "\",\n";
        o << "  \"iface\": \"" << opts.iface << "\",\n";
        o << "  \"stamp_source\": \"" << to_string(gate.source) << "\",\n";
        o << "  \"is_floor_run\": " << (gate.is_floor_run ? "true" : "false") << ",\n";
        o << "  \"floor_p99_ns\": " << gate.floor_p99_ns << ",\n";
        o << "  \"pairing\": {\"ticks_sent\": " << s.ticks_sent << ", \"tx_stamped\": " << s.tx_stamped
          << ", \"orders_received\": " << s.orders_received << ", \"paired\": " << s.paired
          << ", \"unanswered\": " << s.unanswered << ", \"lost_outbound_at_most\": "
          << std::min(s.unanswered, s.lost_outbound_at_most()) << ", \"duplicates\": " << s.duplicates
          << ", \"unknown_tick\": " << s.unknown_tick << ", \"reordered\": " << s.reordered
          << ", \"unstamped\": " << s.unstamped << ", \"mixed_source\": " << s.mixed_source
          << ", \"negative\": " << s.negative << ", \"send_failures\": " << send_failures
          << ", \"undecodable\": " << undecodable << "},\n";
        o << "  \"generator_schedule_lateness\": " << json_dist(late) << ",\n";
        o << "  \"median_scheduled_gap_ns\": " << median_gap_ns << ",\n";
        o << "  \"late_budget_ns\": " << opts.late_budget_ns << ",\n";
        o << "  \"void_reason\": \"" << void_reason << "\",\n";
        o << "  \"figures_refused_because\": \"" << refusal << "\"";
        // A refused or void run writes no latency object at all. A zero would
        // be read as a measurement by the first script that loads this file.
        if (refusal.empty() && void_reason.empty()) {
            o << ",\n  \"latency\": " << json_dist(ld);
            o << ",\n  \"generator_interdeparture_error\": " << json_dist(idd);
        }
        o << "\n}\n";
        std::printf("  summary    -> %s\n", opts.json_path.c_str());
    }

    std::printf("\nVERDICT\n");
    if (!void_reason.empty()) {
        std::printf("  VOID: %s.\n", void_reason.c_str());
        return 4;
    }
    if (opts.late_budget_ns <= 0) {
        std::printf("  (generator lateness was reported and not gated)\n");
    }
    if (s.unpaired_fraction() > 0.0) {
        std::printf("  the run stands: %.4f%% of ticks did not get exactly one order, inside the\n"
                    "  declared tolerance of %.4f%%.\n",
                    100.0 * s.unpaired_fraction(), 100.0 * opts.max_unpaired);
    } else {
        std::printf("  every tick sent got exactly one order.\n");
    }
    return 0;
}
