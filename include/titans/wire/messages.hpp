/**
 * @file messages.hpp
 * @brief The two datagrams that cross the wire: a tick and an order.
 *
 * Both are fixed-size and carry a sequence number, and that is the design.
 * `docs/HARDWARE.md` measures tick-to-trade as the difference between two
 * hardware stamps taken on the exchange side: one when a tick leaves, one when
 * the order it caused arrives. That difference exists only if the arriving
 * order can name the tick that caused it, so the order echoes the tick's
 * sequence number and nothing about the pairing is inferred from timing.
 *
 * An order also carries `ticks_seen`, the number of ticks the trading side had
 * received when it sent this order. Without it the exchange can count ticks
 * that got no order but cannot say which direction lost the packet. With it, a
 * shortfall in `ticks_seen` is loss on the way out and the remainder is loss on
 * the way back.
 *
 * Prices and quantities are fixed-point at 1e-8, the precision Binance prints.
 * A double on the wire would work and would make a bit-exact comparison against
 * an RTL implementation (H6) depend on two float implementations agreeing.
 *
 * Decoding never trusts the buffer: every failure is a named status and no
 * field of the output is read until the status is Ok.
 */

#pragma once

#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstring>

namespace titans {
namespace wire {

// Fields are copied in host order. Both machines this runs on are
// little-endian; a big-endian build must fail here, not on the wire.
static_assert(__BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__,
              "wire/messages.hpp assumes a little-endian host");

constexpr uint32_t kMagic = 0x31544954u;   // "TIT1" as bytes on the wire
constexpr uint16_t kVersion = 1;
constexpr double kFixedScale = 1e8;

enum class MsgType : uint8_t { Tick = 1, Order = 2 };

/// @brief Bit 0 of `flags`: on a tick, the buyer was the maker (an aggressive
///        sell); on an order, the order is a sell.
constexpr uint8_t kFlagSell = 0x01;

struct Header {
    uint32_t magic = kMagic;
    uint16_t version = kVersion;
    uint8_t type = 0;
    uint8_t flags = 0;
};
static_assert(sizeof(Header) == 8, "wire header layout");

struct TickMsg {
    Header h{kMagic, kVersion, static_cast<uint8_t>(MsgType::Tick), 0};
    uint64_t seq = 0;               ///< generator sequence, from 0, +1 per tick
    int64_t exchange_time_ms = 0;   ///< the tape's own stamp
    int64_t due_ns = 0;             ///< scheduled departure, ns from run start
    int64_t price_e8 = 0;
    int64_t qty_e8 = 0;
};
static_assert(sizeof(TickMsg) == 48, "tick layout");

struct OrderMsg {
    Header h{kMagic, kVersion, static_cast<uint8_t>(MsgType::Order), 0};
    uint64_t tick_seq = 0;     ///< the tick this order answers
    uint64_t order_seq = 0;    ///< trading-side sequence, from 0
    uint64_t ticks_seen = 0;   ///< ticks received by the trading side so far
    int64_t price_e8 = 0;
    int64_t qty_e8 = 0;
};
static_assert(sizeof(OrderMsg) == 48, "order layout");

enum class DecodeStatus : uint8_t {
    Ok = 0,
    TooShort,
    BadMagic,
    BadVersion,
    BadType,
    WrongLength,
};

inline const char* to_string(DecodeStatus s) {
    switch (s) {
        case DecodeStatus::Ok: return "ok";
        case DecodeStatus::TooShort: return "too short";
        case DecodeStatus::BadMagic: return "bad magic";
        case DecodeStatus::BadVersion: return "bad version";
        case DecodeStatus::BadType: return "wrong message type";
        case DecodeStatus::WrongLength: return "wrong length";
    }
    return "?";
}

inline int64_t to_fixed(double v) { return std::llround(v * kFixedScale); }
inline double from_fixed(int64_t v) { return static_cast<double>(v) / kFixedScale; }

namespace detail {

template <typename Msg>
inline DecodeStatus decode(const void* buf, std::size_t len, MsgType want, Msg& out) {
    if (len < sizeof(Header)) return DecodeStatus::TooShort;
    Header h;
    std::memcpy(&h, buf, sizeof(h));
    if (h.magic != kMagic) return DecodeStatus::BadMagic;
    if (h.version != kVersion) return DecodeStatus::BadVersion;
    if (h.type != static_cast<uint8_t>(want)) return DecodeStatus::BadType;
    // Exact, not "at least": a longer datagram is a different protocol, and
    // accepting its prefix would read someone else's bytes as ours.
    if (len != sizeof(Msg)) return DecodeStatus::WrongLength;
    std::memcpy(&out, buf, sizeof(Msg));
    return DecodeStatus::Ok;
}

}  // namespace detail

inline DecodeStatus decode_tick(const void* buf, std::size_t len, TickMsg& out) {
    return detail::decode(buf, len, MsgType::Tick, out);
}

inline DecodeStatus decode_order(const void* buf, std::size_t len, OrderMsg& out) {
    return detail::decode(buf, len, MsgType::Order, out);
}

}  // namespace wire
}  // namespace titans
