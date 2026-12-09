/**
 * @file stamped_socket.hpp
 * @brief A UDP socket that reports when each datagram left and arrived, and
 *        which clock said so.
 *
 * Linux can stamp a packet in two places. A **hardware** stamp is taken by the
 * network card as the frame crosses its MAC, on the card's own clock. A
 * **software** stamp is taken by the kernel as the packet passes through the
 * stack, on the system clock. They are different instruments on different
 * clocks, and the only thing they share is the struct they are delivered in.
 *
 * So this class is asked for one or the other and never substitutes. Asked for
 * hardware stamps on an interface that cannot provide them, `enable_stamping`
 * fails with the reason; it does not fall back to software and carry on, which
 * would produce a file of plausible numbers measured by the wrong instrument.
 * Every stamp handed out carries its source, and `wire::OrderPairing` refuses
 * to subtract two that disagree.
 *
 * Transmit stamps do not come back from `send`. The kernel queues them on the
 * socket's error queue once the card (or the stack) has taken them, tagged with
 * a counter that starts at zero when stamping is enabled and advances once per
 * datagram (`SOF_TIMESTAMPING_OPT_ID`). `send()` here returns that counter so
 * the caller can match a stamp to what it sent. Stamping must therefore be
 * enabled before the first send.
 *
 * Linux only. Nothing here depends on the TSC, so it builds on the DPU's Arm
 * cores, where the exchange side is expected to run.
 */

#pragma once

#include "titans/wire/pairing.hpp"

#include <arpa/inet.h>
#include <fcntl.h>
#include <linux/errqueue.h>
#include <linux/net_tstamp.h>
#include <linux/sockios.h>
#include <net/if.h>
#include <netinet/in.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

#include <cerrno>
#include <cstdint>
#include <cstring>
#include <string>

namespace titans {
namespace wire {

class StampedSocket {
public:
    StampedSocket() = default;
    ~StampedSocket() { close(); }
    StampedSocket(const StampedSocket&) = delete;
    StampedSocket& operator=(const StampedSocket&) = delete;

    int fd() const { return fd_; }
    StampSource source() const { return source_; }

    /// @brief Open a non-blocking UDP socket bound to @p port (0 = any).
    bool open(uint16_t port, std::string* err) {
        fd_ = ::socket(AF_INET, SOCK_DGRAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
        if (fd_ < 0) return fail(err, "socket");
        const int one = 1;
        ::setsockopt(fd_, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
        const int buf = 8 << 20;   // best effort; the kernel clamps it
        ::setsockopt(fd_, SOL_SOCKET, SO_RCVBUF, &buf, sizeof(buf));
        ::setsockopt(fd_, SOL_SOCKET, SO_SNDBUF, &buf, sizeof(buf));
        sockaddr_in a{};
        a.sin_family = AF_INET;
        a.sin_addr.s_addr = htonl(INADDR_ANY);
        a.sin_port = htons(port);
        if (::bind(fd_, reinterpret_cast<sockaddr*>(&a), sizeof(a)) != 0) return fail(err, "bind");
        return true;
    }

    bool connect_to(const std::string& ip, uint16_t port, std::string* err) {
        sockaddr_in a{};
        a.sin_family = AF_INET;
        a.sin_port = htons(port);
        if (::inet_pton(AF_INET, ip.c_str(), &a.sin_addr) != 1) {
            if (err) *err = "not an IPv4 address: " + ip;
            return false;
        }
        if (::connect(fd_, reinterpret_cast<sockaddr*>(&a), sizeof(a)) != 0) return fail(err, "connect");
        return true;
    }

    /**
     * @brief Turn stamping on, from exactly one source.
     *
     * @param want    Hardware or Software. Not a preference: the source that
     *                will be used, or the call fails.
     * @param ifname  The interface whose card should stamp. Required for
     *                hardware and ignored for software.
     */
    bool enable_stamping(StampSource want, const std::string& ifname, std::string* err) {
        unsigned flags = SOF_TIMESTAMPING_OPT_ID | SOF_TIMESTAMPING_OPT_TSONLY;
        if (want == StampSource::Hardware) {
            if (ifname.empty()) {
                if (err) *err = "hardware stamps need an interface name";
                return false;
            }
            hwtstamp_config cfg{};
            cfg.tx_type = HWTSTAMP_TX_ON;
            cfg.rx_filter = HWTSTAMP_FILTER_ALL;
            ifreq ifr{};
            std::strncpy(ifr.ifr_name, ifname.c_str(), IFNAMSIZ - 1);
            ifr.ifr_data = reinterpret_cast<char*>(&cfg);
            if (::ioctl(fd_, SIOCSHWTSTAMP, &ifr) != 0) {
                if (err) {
                    *err = "cannot enable hardware timestamping on " + ifname + ": " +
                           std::strerror(errno) +
                           ". It needs CAP_NET_ADMIN and a card and driver that stamp "
                           "all received packets. Not falling back to software stamps.";
                }
                return false;
            }
            flags |= SOF_TIMESTAMPING_TX_HARDWARE | SOF_TIMESTAMPING_RX_HARDWARE |
                     SOF_TIMESTAMPING_RAW_HARDWARE;
        } else if (want == StampSource::Software) {
            flags |= SOF_TIMESTAMPING_TX_SOFTWARE | SOF_TIMESTAMPING_RX_SOFTWARE |
                     SOF_TIMESTAMPING_SOFTWARE;
        } else {
            if (err) *err = "a stamp source must be chosen";
            return false;
        }
        if (::setsockopt(fd_, SOL_SOCKET, SO_TIMESTAMPING, &flags, sizeof(flags)) != 0) {
            return fail(err, "setsockopt(SO_TIMESTAMPING)");
        }
        source_ = want;
        next_id_ = 0;
        return true;
    }

    /**
     * @brief Send one datagram on the connected socket.
     * @return the id its transmit stamp will carry, or -1 if it was not sent.
     */
    int64_t send(const void* buf, std::size_t len) {
        const ssize_t n = ::send(fd_, buf, len, 0);
        if (n != static_cast<ssize_t>(len)) return -1;
        return static_cast<int64_t>(next_id_++);
    }

    /// @brief Reply to a specific peer (the trading side answers whoever sent).
    bool send_to(const void* buf, std::size_t len, const sockaddr_in& to) {
        const ssize_t n = ::sendto(fd_, buf, len, 0,
                                   reinterpret_cast<const sockaddr*>(&to), sizeof(to));
        return n == static_cast<ssize_t>(len);
    }

    /**
     * @brief Receive one datagram and the stamp it arrived with.
     * @return its length, or -1 when nothing is waiting.
     *
     * @p rx comes back with source None when the kernel attached no stamp from
     * the source this socket was configured for. It is never filled from the
     * other source.
     */
    ssize_t recv(void* buf, std::size_t cap, Stamp* rx, sockaddr_in* from = nullptr) {
        char control[256];
        iovec iov{buf, cap};
        msghdr msg{};
        sockaddr_in peer{};
        msg.msg_name = &peer;
        msg.msg_namelen = sizeof(peer);
        msg.msg_iov = &iov;
        msg.msg_iovlen = 1;
        msg.msg_control = control;
        msg.msg_controllen = sizeof(control);
        const ssize_t n = ::recvmsg(fd_, &msg, 0);
        if (n < 0) return -1;
        if (from) *from = peer;
        if (rx) *rx = stamp_from(msg);
        return n;
    }

    /**
     * @brief Take one transmit stamp off the error queue, if one is waiting.
     * @param id  receives the counter `send()` returned for that datagram
     */
    bool read_tx_stamp(uint32_t* id, Stamp* tx) {
        char control[256];
        char payload[64];
        iovec iov{payload, sizeof(payload)};
        msghdr msg{};
        msg.msg_iov = &iov;
        msg.msg_iovlen = 1;
        msg.msg_control = control;
        msg.msg_controllen = sizeof(control);
        if (::recvmsg(fd_, &msg, MSG_ERRQUEUE) < 0) return false;

        bool have_id = false;
        for (cmsghdr* c = CMSG_FIRSTHDR(&msg); c; c = CMSG_NXTHDR(&msg, c)) {
            if (c->cmsg_level == SOL_IP && c->cmsg_type == IP_RECVERR) {
                sock_extended_err ee;
                std::memcpy(&ee, CMSG_DATA(c), sizeof(ee));
                if (ee.ee_origin == SO_EE_ORIGIN_TIMESTAMPING && ee.ee_info == SCM_TSTAMP_SND) {
                    *id = ee.ee_data;
                    have_id = true;
                }
            }
        }
        if (!have_id) return false;   // some other error-queue message
        *tx = stamp_from(msg);
        return tx->valid();
    }

    void close() {
        if (fd_ >= 0) ::close(fd_);
        fd_ = -1;
    }

private:
    Stamp stamp_from(const msghdr& msg) const {
        Stamp out;
        for (cmsghdr* c = CMSG_FIRSTHDR(const_cast<msghdr*>(&msg)); c;
             c = CMSG_NXTHDR(const_cast<msghdr*>(&msg), c)) {
            if (c->cmsg_level != SOL_SOCKET || c->cmsg_type != SCM_TIMESTAMPING) continue;
            scm_timestamping ts;
            std::memcpy(&ts, CMSG_DATA(c), sizeof(ts));
            // ts[0] is the software stamp, ts[2] the raw hardware stamp.
            const timespec& t = (source_ == StampSource::Hardware) ? ts.ts[2] : ts.ts[0];
            if (t.tv_sec != 0 || t.tv_nsec != 0) {
                out.ns = static_cast<int64_t>(t.tv_sec) * 1000000000LL + t.tv_nsec;
                out.source = source_;
            }
        }
        return out;
    }

    bool fail(std::string* err, const char* what) {
        if (err) *err = std::string(what) + ": " + std::strerror(errno);
        return false;
    }

    int fd_ = -1;
    StampSource source_ = StampSource::None;
    uint32_t next_id_ = 0;
};

/// @brief CLOCK_MONOTONIC in nanoseconds: the schedule's clock, on any CPU.
inline int64_t monotonic_ns() {
    timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return static_cast<int64_t>(t.tv_sec) * 1000000000LL + t.tv_nsec;
}

}  // namespace wire
}  // namespace titans
