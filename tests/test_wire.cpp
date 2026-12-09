/**
 * @file test_wire.cpp
 * @brief The wire's accounting, tested where it can be tested without a wire.
 *
 * Nothing here opens a socket. What is asserted is the logic that decides
 * which order answers which tick, what is counted as missing, and when a
 * latency may be printed -- the parts that have to be right before any card is
 * plugged in, because afterwards a wrong one produces a plausible number.
 *
 * The load-bearing tests are the refusals:
 *   - two stamps from different clocks are never subtracted;
 *   - an order stamped before its tick voids the run;
 *   - software stamps never yield a figure, with or without a floor;
 *   - hardware stamps yield none until a floor is supplied.
 * Each has been checked the other way round: the defect was planted in
 * pairing.hpp and the test named for it failed. The loopback run in
 * scripts/wire_loopback_check.sh covers the sockets.
 */

#include "titans/bench/platform.hpp"
#include "titans/wire/messages.hpp"
#include "titans/wire/pairing.hpp"

#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

using namespace titans;
using namespace titans::wire;

namespace {

#define EXPECT(cond)                                                          \
    do {                                                                      \
        if (!(cond)) {                                                        \
            std::fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond); \
            return false;                                                     \
        }                                                                     \
    } while (0)

Stamp hw(int64_t ns) { return Stamp{ns, StampSource::Hardware}; }
Stamp sw(int64_t ns) { return Stamp{ns, StampSource::Software}; }

// ============================================================================
// Messages
// ============================================================================

bool test_messages_round_trip_exactly() {
    TickMsg t;
    t.h.flags = kFlagSell;
    t.seq = 123456789012ull;
    t.exchange_time_ms = 1704672000123;
    t.due_ns = 987654321;
    t.price_e8 = to_fixed(43929.01);
    t.qty_e8 = to_fixed(0.00054);
    unsigned char buf[sizeof(TickMsg)];
    std::memcpy(buf, &t, sizeof(t));

    TickMsg back;
    EXPECT(decode_tick(buf, sizeof(buf), back) == DecodeStatus::Ok);
    EXPECT(std::memcmp(&t, &back, sizeof(t)) == 0);
    // The tape prints eight decimals and the fixed point must keep all of them.
    EXPECT(t.price_e8 == 4392901000000ll);
    EXPECT(t.qty_e8 == 54000ll);
    EXPECT(from_fixed(t.price_e8) == 43929.01);
    return true;
}

bool test_decoding_names_every_way_a_buffer_is_wrong() {
    TickMsg t;
    unsigned char buf[sizeof(TickMsg) + 8] = {};
    std::memcpy(buf, &t, sizeof(t));
    TickMsg out;
    OrderMsg oout;

    EXPECT(decode_tick(buf, 4, out) == DecodeStatus::TooShort);
    EXPECT(decode_tick(buf, sizeof(TickMsg) - 1, out) == DecodeStatus::WrongLength);
    // Longer is refused too: a prefix of someone else's datagram is not ours.
    EXPECT(decode_tick(buf, sizeof(TickMsg) + 8, out) == DecodeStatus::WrongLength);
    // A tick is not an order, though the two are the same size.
    EXPECT(decode_order(buf, sizeof(OrderMsg), oout) == DecodeStatus::BadType);

    unsigned char bad[sizeof(TickMsg)];
    std::memcpy(bad, buf, sizeof(bad));
    bad[0] ^= 0xFF;
    EXPECT(decode_tick(bad, sizeof(bad), out) == DecodeStatus::BadMagic);
    std::memcpy(bad, buf, sizeof(bad));
    bad[4] = 2;
    EXPECT(decode_tick(bad, sizeof(bad), out) == DecodeStatus::BadVersion);
    return true;
}

// ============================================================================
// Receiving side
// ============================================================================

bool test_tracker_tells_a_duplicate_from_a_late_arrival() {
    // 0 1 3 2 2 5: 2 arrives late, then again; 4 never arrives.
    SequenceTracker tr;
    EXPECT(tr.on(0) == SequenceTracker::Event::InOrder);
    EXPECT(tr.on(1) == SequenceTracker::Event::InOrder);
    EXPECT(tr.on(3) == SequenceTracker::Event::InOrder);
    EXPECT(tr.on(2) == SequenceTracker::Event::Reordered);
    EXPECT(tr.on(2) == SequenceTracker::Event::Duplicate);
    EXPECT(tr.on(5) == SequenceTracker::Event::InOrder);
    EXPECT(tr.unique() == 5);
    EXPECT(tr.duplicates() == 1);
    EXPECT(tr.reordered() == 1);
    // A "next expected" counter would have called the late 2 a duplicate and
    // reported two missing. One is missing.
    EXPECT(tr.missing_below_highest() == 1);
    return true;
}

// ============================================================================
// Exchange side
// ============================================================================

bool test_a_clean_run_pairs_everything() {
    OrderPairing p(4);
    for (uint64_t i = 0; i < 4; ++i) {
        p.tick_sent(i, static_cast<int64_t>(i) * 1000);
        p.tick_stamp(i, hw(10'000 + static_cast<int64_t>(i) * 1000));
        p.order(i, hw(10'000 + static_cast<int64_t>(i) * 1000 + 700 + static_cast<int64_t>(i)), i + 1);
    }
    std::vector<int64_t> lat;
    const PairingSummary s = p.finish(&lat);
    EXPECT(s.ticks_sent == 4 && s.paired == 4 && s.unanswered == 0);
    EXPECT(s.duplicates == 0 && s.unknown_tick == 0 && s.reordered == 0);
    EXPECT(lat.size() == 4 && lat[0] == 700 && lat[3] == 703);
    EXPECT(s.void_reason(0.0).empty());
    return true;
}

bool test_an_order_that_beats_its_transmit_stamp_is_still_paired() {
    // The card's transmit stamp returns through the error queue after the
    // send. On a fast path the order is read first. Computing the latency at
    // order arrival would silently drop exactly these, the fastest round trips.
    OrderPairing p(1);
    p.tick_sent(0, 0);
    p.order(0, hw(5'300), 1);
    p.tick_stamp(0, hw(5'000));
    std::vector<int64_t> lat;
    const PairingSummary s = p.finish(&lat);
    EXPECT(s.paired == 1 && s.unstamped == 0);
    EXPECT(lat.size() == 1 && lat[0] == 300);
    return true;
}

bool test_loss_is_counted_and_attributed() {
    // 10 ticks. Tick 3 never reaches the trader (lost out). Tick 7 reaches it
    // and its order is lost (lost back). The trader answers the other eight.
    OrderPairing p(10);
    uint64_t seen = 0;
    for (uint64_t i = 0; i < 10; ++i) {
        p.tick_sent(i, 0);
        p.tick_stamp(i, hw(1000 * static_cast<int64_t>(i)));
        if (i == 3) continue;
        ++seen;
        if (i == 7) continue;
        p.order(i, hw(1000 * static_cast<int64_t>(i) + 50), seen);
    }
    const PairingSummary s = p.finish();
    EXPECT(s.ticks_sent == 10);
    EXPECT(s.unanswered == 2);
    EXPECT(s.paired == 8);
    // The trader saw nine, so at most one of the two was lost on the way out.
    EXPECT(s.trader_saw == 9);
    EXPECT(s.lost_outbound_at_most() == 1);
    EXPECT(!s.void_reason(0.0).empty());
    EXPECT(!s.void_reason(0.19).empty());
    EXPECT(s.void_reason(0.2).empty());
    return true;
}

bool test_duplicates_strays_and_reordering_are_separate_counts() {
    OrderPairing p(4);
    for (uint64_t i = 0; i < 4; ++i) {
        p.tick_sent(i, 0);
        p.tick_stamp(i, hw(100 * static_cast<int64_t>(i)));
    }
    p.order(0, hw(1000), 1);
    p.order(2, hw(1200), 3);
    p.order(1, hw(1300), 3);   // answers an older tick after a newer one
    p.order(1, hw(1400), 3);   // and again
    p.order(9, hw(1500), 3);   // names a tick that was never sent
    p.order(3, hw(1600), 4);
    const PairingSummary s = p.finish();
    EXPECT(s.orders_received == 6);
    EXPECT(s.paired == 4);
    EXPECT(s.reordered == 1);
    EXPECT(s.duplicates == 1);
    EXPECT(s.unknown_tick == 1);
    // The first order for tick 1 stands; the duplicate must not overwrite it.
    std::vector<int64_t> lat;
    p.finish(&lat);
    EXPECT(lat[1] == 1300 - 100);
    // Duplicates and strays void a run exactly as loss does.
    EXPECT(!s.void_reason(0.0).empty());
    return true;
}

bool test_stamps_from_two_clocks_are_never_subtracted() {
    // A hardware departure and a software arrival are two instruments. Their
    // difference is the offset between a card's clock and the system's, which
    // is typically decades of nanoseconds and would look like a latency.
    OrderPairing p(2);
    p.tick_sent(0, 0);
    p.tick_stamp(0, hw(1'000));
    p.order(0, sw(1'700'000'000'000'000'000), 1);
    p.tick_sent(1, 0);
    p.tick_stamp(1, hw(2'000));
    p.order(1, hw(2'400), 2);
    std::vector<int64_t> lat;
    const PairingSummary s = p.finish(&lat);
    EXPECT(s.mixed_source == 1);
    EXPECT(s.paired == 1);
    EXPECT(lat.size() == 1 && lat[0] == 400);
    EXPECT(s.void_reason(1.0).find("two different clocks") != std::string::npos);
    return true;
}

bool test_an_order_before_its_tick_voids_the_run() {
    OrderPairing p(1);
    p.tick_sent(0, 0);
    p.tick_stamp(0, hw(9'000));
    p.order(0, hw(8'999), 1);
    std::vector<int64_t> lat;
    const PairingSummary s = p.finish(&lat);
    EXPECT(s.negative == 1 && s.paired == 0 && lat.empty());
    // No tolerance for missing packets excuses a broken instrument.
    EXPECT(s.void_reason(1.0).find("stamped before") != std::string::npos);
    return true;
}

bool test_a_missing_stamp_is_not_a_zero() {
    OrderPairing p(2);
    p.tick_sent(0, 0);
    p.order(0, hw(500), 1);          // no departure stamp ever arrived
    p.tick_sent(1, 0);
    p.tick_stamp(1, hw(600));
    p.order(1, Stamp{}, 2);          // order arrived with no stamp attached
    std::vector<int64_t> lat;
    const PairingSummary s = p.finish(&lat);
    // Had the absent stamp been read as zero, tick 0 would report a 500 ns
    // round trip that nobody measured.
    EXPECT(s.unstamped == 2 && s.paired == 0 && lat.empty());
    return true;
}

bool test_interdeparture_error_is_the_gap_not_the_offset() {
    // Stamps run on a clock offset by a large constant from the schedule and
    // each tick leaves 40 ns late relative to the one before. Only the gap is
    // comparable across the two clocks.
    OrderPairing p(3);
    const int64_t offset = 1'000'000'000'000ll;
    for (uint64_t i = 0; i < 3; ++i) {
        p.tick_sent(i, static_cast<int64_t>(i) * 500);
        p.tick_stamp(i, hw(offset + static_cast<int64_t>(i) * 540));
    }
    const std::vector<int64_t> e = p.interdeparture_errors_ns();
    EXPECT(e.size() == 2 && e[0] == 40 && e[1] == 40);
    return true;
}

// ============================================================================
// Whether a figure may be printed
// ============================================================================

bool test_software_stamps_never_yield_a_figure() {
    FigureGate g;
    g.source = StampSource::Software;
    EXPECT(!g.allows_figures());
    // Not with a floor either: a floor describes a card, and these stamps did
    // not come from one.
    g.floor_p99_ns = 25.0;
    EXPECT(!g.allows_figures());
    g.is_floor_run = true;
    EXPECT(!g.allows_figures());
    EXPECT(g.refusal().find("software stamps") != std::string::npos);

    FigureGate none;
    EXPECT(!none.allows_figures());
    return true;
}

bool test_hardware_stamps_need_a_floor_and_a_floor_run_is_one() {
    FigureGate g;
    g.source = StampSource::Hardware;
    EXPECT(!g.allows_figures());
    EXPECT(g.refusal().find("no tap floor") != std::string::npos);

    g.floor_p99_ns = 25.0;
    EXPECT(g.allows_figures());
    EXPECT(g.resolvable_above_ns() == 75.0);

    FigureGate floor_run;
    floor_run.source = StampSource::Hardware;
    floor_run.is_floor_run = true;
    EXPECT(floor_run.allows_figures());
    return true;
}

// ============================================================================
// The fingerprint every results file carries (ROADMAP Q3)
// ============================================================================

bool test_a_fingerprint_reports_its_own_holes() {
    bench::MachineFingerprint fp = bench::MachineFingerprint::capture();
    // The build records its flags for every target now, this one included.
    EXPECT(fp.build_flags != "unrecorded");
    EXPECT(!fp.build_flags.empty());

    // capture() cannot know the clock. Until a tool fills these in they are
    // holes, and a tool that writes them anyway is what Q3 was about.
    std::vector<std::string> holes = fp.missing();
    EXPECT(holes.size() == 2 && holes[0] == "tsc_ghz" && holes[1] == "noise_floor_ns");

    fp.tsc_ghz = 3.4;
    fp.noise_floor_ns = 20.0;
    EXPECT(fp.missing().empty());
    // An unpinned run is a true record, not a hole.
    EXPECT(fp.pinned_cpu == -1);

    fp.build_flags = "unrecorded";
    holes = fp.missing();
    EXPECT(holes.size() == 1 && holes[0] == "build_flags");
    return true;
}

struct Case {
    const char* name;
    bool (*fn)();
};

const Case kCases[] = {
    {"messages round-trip exactly", test_messages_round_trip_exactly},
    {"decoding names every way a buffer is wrong", test_decoding_names_every_way_a_buffer_is_wrong},
    {"tracker tells a duplicate from a late arrival", test_tracker_tells_a_duplicate_from_a_late_arrival},
    {"a clean run pairs everything", test_a_clean_run_pairs_everything},
    {"an order that beats its transmit stamp is paired", test_an_order_that_beats_its_transmit_stamp_is_still_paired},
    {"loss is counted and attributed", test_loss_is_counted_and_attributed},
    {"duplicates, strays and reordering are separate", test_duplicates_strays_and_reordering_are_separate_counts},
    {"stamps from two clocks are never subtracted", test_stamps_from_two_clocks_are_never_subtracted},
    {"an order before its tick voids the run", test_an_order_before_its_tick_voids_the_run},
    {"a missing stamp is not a zero", test_a_missing_stamp_is_not_a_zero},
    {"inter-departure error is the gap, not the offset", test_interdeparture_error_is_the_gap_not_the_offset},
    {"software stamps never yield a figure", test_software_stamps_never_yield_a_figure},
    {"hardware stamps need a floor", test_hardware_stamps_need_a_floor_and_a_floor_run_is_one},
    {"a fingerprint reports its own holes", test_a_fingerprint_reports_its_own_holes},
};

}  // namespace

bool run_wire_tests() {
    bool all = true;
    for (const auto& c : kCases) {
        const bool ok = c.fn();
        std::printf("  [%s] %s\n", ok ? "pass" : "FAIL", c.name);
        if (!ok) all = false;
    }
    return all;
}
