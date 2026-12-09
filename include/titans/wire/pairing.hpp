/**
 * @file pairing.hpp
 * @brief Which order answers which tick, what went missing, and when a latency
 *        figure may be printed at all.
 *
 * Three things live here because they are one argument.
 *
 * `SequenceTracker` is the receiving side's account of a numbered stream:
 * how many distinct messages arrived, how many twice, how many after a later
 * one. `OrderPairing` is the exchange side's account of a run: for every tick,
 * the stamp it left with and the stamp its order arrived with. `FigureGate`
 * decides whether the differences between those stamps are a measurement.
 *
 * The rules the gate enforces, each of which is a way a wire latency can be
 * wrong while looking fine:
 *
 *   - **Two stamps from different clocks are not subtracted.** A hardware stamp
 *     is the network card's clock; a software stamp is the system's. A pair
 *     with one of each is counted as `mixed_source` and contributes nothing.
 *   - **Software stamps are not a tap.** They are taken by the host's own
 *     network stack, and on a loopback run that stack is on the measured path
 *     at both ends. A run on software stamps reports its pairing and its loss
 *     and prints no latency. This is what lets CI exercise this code on a
 *     machine with no hardware without CI ever producing a number.
 *   - **Hardware stamps need a floor.** The tap has a resolution, measured by
 *     the same tool with nothing in the path. Without that figure there is no
 *     saying what is resolvable, so no percentile is printed; with it, a cell
 *     under three times the floor is refused, which is the rule
 *     `bench::LatencyFormatter` already applies to the TSC.
 *   - **A negative latency is a broken instrument, not a small number.** It is
 *     counted, and any count above zero voids the run.
 *
 * Loss, duplication and reordering are results here and are always printed.
 * See docs/HARDWARE.md, phases H1 and H2.
 */

#pragma once

#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <string>
#include <vector>

namespace titans {
namespace wire {

enum class StampSource : uint8_t { None = 0, Software = 1, Hardware = 2 };

inline const char* to_string(StampSource s) {
    switch (s) {
        case StampSource::None: return "none";
        case StampSource::Software: return "software";
        case StampSource::Hardware: return "hardware";
    }
    return "?";
}

struct Stamp {
    int64_t ns = 0;
    StampSource source = StampSource::None;
    bool valid() const { return source != StampSource::None; }
};

// ============================================================================
// Receiving side
// ============================================================================

/**
 * @brief Accounts for a stream numbered 0, 1, 2, ... as it arrives.
 *
 * A bitmap rather than a "next expected" counter, because a counter cannot
 * tell a duplicate from a late arrival: both show up as a number lower than
 * expected, and they mean opposite things about loss.
 */
class SequenceTracker {
public:
    enum class Event : uint8_t { InOrder, Reordered, Duplicate };

    Event on(uint64_t seq) {
        if (seq >= seen_.size()) seen_.resize(static_cast<std::size_t>(seq) + 1, false);
        if (seen_[static_cast<std::size_t>(seq)]) {
            ++duplicates_;
            return Event::Duplicate;
        }
        seen_[static_cast<std::size_t>(seq)] = true;
        ++unique_;
        if (any_ && seq < highest_) {
            ++reordered_;
            return Event::Reordered;
        }
        highest_ = seq;
        any_ = true;
        return Event::InOrder;
    }

    uint64_t unique() const { return unique_; }
    uint64_t duplicates() const { return duplicates_; }
    uint64_t reordered() const { return reordered_; }

    /// @brief Sequence numbers below the highest seen that never arrived.
    ///        Says nothing about what was sent after the highest.
    uint64_t missing_below_highest() const {
        return any_ ? (highest_ + 1 - unique_) : 0;
    }

private:
    std::vector<bool> seen_;
    uint64_t unique_ = 0;
    uint64_t duplicates_ = 0;
    uint64_t reordered_ = 0;
    uint64_t highest_ = 0;
    bool any_ = false;
};

// ============================================================================
// Exchange side
// ============================================================================

struct PairingSummary {
    uint64_t ticks_sent = 0;
    uint64_t tx_stamped = 0;        ///< ticks whose departure stamp arrived
    uint64_t orders_received = 0;   ///< every order datagram, good or not
    uint64_t paired = 0;            ///< ticks with a usable (tx, rx) pair
    uint64_t unanswered = 0;        ///< sent, and no order came back
    uint64_t duplicates = 0;        ///< a second order for an answered tick
    uint64_t unknown_tick = 0;      ///< an order naming a tick never sent
    uint64_t reordered = 0;         ///< an order for a tick older than one already answered
    uint64_t unstamped = 0;         ///< answered, but a stamp is missing
    uint64_t mixed_source = 0;      ///< answered, stamps from different clocks
    uint64_t negative = 0;          ///< answered, order stamped before its tick
    uint64_t trader_saw = 0;        ///< highest `ticks_seen` any order reported

    /**
     * @brief Upper bound on ticks lost on the way out.
     *
     * Exact when the trading side answers every tick and the last order
     * arrives. Otherwise it also counts ticks that arrived after the last
     * order did, so it is a bound and is printed as one.
     */
    uint64_t lost_outbound_at_most() const {
        return ticks_sent > trader_saw ? ticks_sent - trader_saw : 0;
    }

    /// @brief Fraction of sent ticks that did not produce exactly one order.
    double unpaired_fraction() const {
        if (ticks_sent == 0) return 1.0;
        return static_cast<double>(unanswered + duplicates + unknown_tick) /
               static_cast<double>(ticks_sent);
    }

    /**
     * @brief Why this run's figures must not be used, or empty.
     *
     * A run is void when the instrument contradicted itself (a negative
     * latency, stamps from two clocks) or when more went missing than the
     * caller declared tolerable. A void run still prints every count: what
     * went missing is the finding.
     */
    std::string void_reason(double max_unpaired_fraction) const {
        char buf[200];
        if (ticks_sent == 0) return "no tick was sent";
        if (negative > 0) {
            std::snprintf(buf, sizeof(buf),
                          "%llu order(s) were stamped before the tick they answer",
                          static_cast<unsigned long long>(negative));
            return buf;
        }
        if (mixed_source > 0) {
            std::snprintf(buf, sizeof(buf),
                          "%llu pair(s) have stamps from two different clocks",
                          static_cast<unsigned long long>(mixed_source));
            return buf;
        }
        if (unpaired_fraction() > max_unpaired_fraction) {
            std::snprintf(buf, sizeof(buf),
                          "%.4f%% of ticks did not get exactly one order (limit %.4f%%)",
                          100.0 * unpaired_fraction(), 100.0 * max_unpaired_fraction);
            return buf;
        }
        return {};
    }
};

/**
 * @brief Per-tick record of departure and of the answering order's arrival.
 *
 * Both stamps are stored and the subtraction is done at the end. A hardware
 * transmit stamp comes back through the socket's error queue some time after
 * the send, and on a fast path the order can arrive first; a design that
 * computed the latency when the order arrived would drop exactly the fastest
 * round trips.
 */
class OrderPairing {
public:
    explicit OrderPairing(std::size_t n_ticks)
        : due_ns_(n_ticks, 0), tx_(n_ticks), rx_(n_ticks), state_(n_ticks, 0) {}

    std::size_t capacity() const { return state_.size(); }

    void tick_sent(uint64_t seq, int64_t due_ns) {
        if (seq >= state_.size()) return;
        state_[seq] |= kSent;
        due_ns_[seq] = due_ns;
        ++summary_.ticks_sent;
    }

    void tick_stamp(uint64_t seq, Stamp tx) {
        if (seq >= state_.size() || !tx.valid()) return;
        if (!(state_[seq] & kTxStamped)) ++summary_.tx_stamped;
        state_[seq] |= kTxStamped;
        tx_[seq] = tx;
    }

    void order(uint64_t tick_seq, Stamp rx, uint64_t ticks_seen) {
        ++summary_.orders_received;
        if (ticks_seen > summary_.trader_saw) summary_.trader_saw = ticks_seen;
        if (tick_seq >= state_.size() || !(state_[tick_seq] & kSent)) {
            ++summary_.unknown_tick;
            return;
        }
        if (state_[tick_seq] & kAnswered) {
            ++summary_.duplicates;
            return;
        }
        state_[tick_seq] |= kAnswered;
        rx_[tick_seq] = rx;
        if (any_answered_ && tick_seq < highest_answered_) ++summary_.reordered;
        if (!any_answered_ || tick_seq > highest_answered_) highest_answered_ = tick_seq;
        any_answered_ = true;
    }

    /**
     * @brief Close the run: classify every tick and collect usable latencies.
     * @param latencies_ns  receives `rx - tx` for each usable pair, in tick order
     */
    PairingSummary finish(std::vector<int64_t>* latencies_ns = nullptr) const {
        PairingSummary s = summary_;
        if (latencies_ns) latencies_ns->clear();
        for (std::size_t i = 0; i < state_.size(); ++i) {
            if (!(state_[i] & kSent)) continue;
            if (!(state_[i] & kAnswered)) { ++s.unanswered; continue; }
            if (!tx_[i].valid() || !rx_[i].valid()) { ++s.unstamped; continue; }
            if (tx_[i].source != rx_[i].source) { ++s.mixed_source; continue; }
            const int64_t d = rx_[i].ns - tx_[i].ns;
            if (d < 0) { ++s.negative; continue; }
            ++s.paired;
            if (latencies_ns) latencies_ns->push_back(d);
        }
        return s;
    }

    /// @brief Scheduled and stamped departure of consecutive stamped ticks,
    ///        as `(tx[i]-tx[i-1]) - (due[i]-due[i-1])`, for the generator control.
    std::vector<int64_t> interdeparture_errors_ns() const {
        std::vector<int64_t> out;
        bool have_prev = false;
        std::size_t prev = 0;
        for (std::size_t i = 0; i < state_.size(); ++i) {
            if (!(state_[i] & kTxStamped)) { have_prev = false; continue; }
            if (have_prev && tx_[i].source == tx_[prev].source) {
                out.push_back((tx_[i].ns - tx_[prev].ns) - (due_ns_[i] - due_ns_[prev]));
            }
            prev = i;
            have_prev = true;
        }
        return out;
    }

    /**
     * @brief The raw record, one line per sent tick.
     *
     * This file is the artifact. Every table printed from a run has to be
     * re-derivable from it, so that a hardware result nobody can re-measure can
     * still be re-computed (docs/HARDWARE.md, H7). Missing stamps are empty
     * fields, never zeros.
     */
    void write_raw(std::FILE* f) const {
        std::fprintf(f, "seq,due_ns,tx_ns,tx_source,rx_ns,rx_source\n");
        for (std::size_t i = 0; i < state_.size(); ++i) {
            if (!(state_[i] & kSent)) continue;
            std::fprintf(f, "%zu,%lld,", i, static_cast<long long>(due_ns_[i]));
            if (tx_[i].valid()) {
                std::fprintf(f, "%lld,%s,", static_cast<long long>(tx_[i].ns), to_string(tx_[i].source));
            } else {
                std::fprintf(f, ",,");
            }
            if ((state_[i] & kAnswered) && rx_[i].valid()) {
                std::fprintf(f, "%lld,%s\n", static_cast<long long>(rx_[i].ns), to_string(rx_[i].source));
            } else {
                std::fprintf(f, ",\n");
            }
        }
    }

private:
    static constexpr uint8_t kSent = 1, kTxStamped = 2, kAnswered = 4;

    std::vector<int64_t> due_ns_;
    std::vector<Stamp> tx_;
    std::vector<Stamp> rx_;
    std::vector<uint8_t> state_;
    PairingSummary summary_;
    uint64_t highest_answered_ = 0;
    bool any_answered_ = false;
};

// ============================================================================
// Whether a latency may be printed
// ============================================================================

/**
 * @brief Decides whether a run's stamp differences are a measurement.
 *
 * `floor_p99_ns` is the p99 of the tap with nothing in the path, from a run of
 * the same tool in floor mode on the same card. Zero means none was supplied.
 * A floor run is the one case that prints without a floor, because it is the
 * floor.
 */
struct FigureGate {
    StampSource source = StampSource::None;
    double floor_p99_ns = 0.0;
    bool is_floor_run = false;

    /// @brief Empty when figures may be printed; otherwise the reason they may not.
    std::string refusal() const {
        switch (source) {
            case StampSource::None:
                return "no stamps were taken";
            case StampSource::Software:
                return "the stamps are software stamps, taken by this host's own "
                       "network stack. That stack is part of what a wire latency "
                       "has to exclude, so no figure is printed. Pairing and loss "
                       "above are valid.";
            case StampSource::Hardware:
                break;
        }
        if (!is_floor_run && !(floor_p99_ns > 0.0)) {
            return "no tap floor was supplied (--floor). Without the tap's own "
                   "resolution there is no saying which of these figures it can "
                   "resolve, so none is printed.";
        }
        return {};
    }

    bool allows_figures() const { return refusal().empty(); }

    /// @brief A figure at or under this is the tap, not the system.
    double resolvable_above_ns() const { return 3.0 * floor_p99_ns; }
};

}  // namespace wire
}  // namespace titans
