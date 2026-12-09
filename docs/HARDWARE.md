# Hardware phase

Opened 2026-12-09. **Nothing in this document is a measurement.** The software
that needs no card is written and is listed under
[What exists before any card](#what-exists-before-any-card). It records what
hardware exists, what is known about it and from whom, where the work will run,
and the order of the work. No hardware result exists yet, and the first one will
go in its own document with its own artifact.

Every statement about a device below carries one of three marks, because a
vendor page, the owner's word and a reading taken from the device are three
different kinds of evidence and this repository has been wrong before by
treating prose as an observation.

| mark | meaning |
|---|---|
| **[owner]** | stated by the owner of the hardware; not read from the device |
| **[vendor]** | from NVIDIA's public documentation for that part number |
| **[open]** | not known; has to be read from the device or the board |

Nothing is marked *observed* because no device has been powered on for this
project. H0 below replaces marks with readings.


## Why this phase exists

`docs/ROADMAP.md` lists kernel bypass under "Explicitly not doing" with a stated
condition: *"This system has no live feed and replays from disk, so there is no
wire to bypass."* Two network cards joined by a cable are a wire. The condition
has changed; the conclusion has to be re-derived rather than carried over.

What the existing measurements say is missing, and only hardware can supply:

- **Two of the five tick-to-trade stages are not real.** `ingest` reads a
  pre-loaded CSV and `order` builds a struct nobody sends; both come back "under
  floor" in `docs/LATENCY.md`. The 420.3 ns end-to-end figure is a handler, not
  a wire-to-wire time.
- **The probe is measured only by itself.** LATENCY.md: "A hardware tap keeps
  the instrument off the critical path. Without one the honest substitute is to
  measure what the probe costs." The probe came to 139.7 ns on a 242.3 ns path.
  A network card on the *other* end of the cable, stamping packets in hardware,
  is a tap, and it can check that figure from outside.
- **`service` and `response` differ by 72× and nothing stops a reader quoting
  the smaller.** An external tap cannot see service time at all. It observes
  response, which is the one that should be quoted.
- **The lane boundary is a thread boundary.** A DPU is a separate computer on
  the card. The boundary can be made physical and the freshness contract
  re-measured across a real link and two clocks.


## Inventory

### Mellanox Innova-2 Flex, 25GbE — one card

| | | |
|---|---|---|
| Variant | 25GbE | **[owner]** |
| Part number | MNV303212A-ADLT is the 25GbE dual-SFP28 part; whether this card is the -ADLT, -ADIT or -ADAT suffix | **[open]** |
| Network | ConnectX-5, 2× SFP28, 10/25 Gb/s | **[vendor]** |
| FPGA | Xilinx Kintex UltraScale+ XCKU15P-2FFVE1517 | **[vendor]** |
| FPGA to network ports | **none directly**: "The FPGA does not have direct access to this interface" (Interfaces page) | **[vendor]** |
| FPGA to host | behind the ConnectX-5's embedded PCIe switch | **[vendor]** |
| Firmware, FPGA image currently in flash | | **[open]** |

The fifth row decides what the FPGA can be used for and is the first thing H0
has to confirm against the card in hand. If it holds, the FPGA is a **look-aside
accelerator reached over PCIe**, not a bump in the wire: a packet cannot enter
the FPGA from the cable and leave it for the cable without passing through the
host. The software path it would be offloading costs 420 ns end to end. A PCIe
round trip is expected to cost more than that — an expectation, stated before
measuring, and H6 exists to measure it.

### NVIDIA BlueField-2, 25GbE, `-AECOT` — one card

| | | |
|---|---|---|
| Variant | 25GbE, suffix AECOT | **[owner]** |
| Full part number | MBF2H332A-AECOT matches that description; the prefix (H332A vs another 25GbE family) | **[open]** |
| Network | ConnectX-6 Dx, 2× SFP56 (accepts SFP28 cables) | **[vendor]** |
| Processor | 8× Cortex-A72, 16 GB DDR4, 64 GB eMMC | **[vendor]** |
| Host interface | PCIe Gen4 x8 | **[vendor]** |
| Crypto | enabled | **[vendor]** |
| **Secure Boot** | **enabled** — AECOT is the crypto-and-secure-boot suffix; AEEOT is crypto without it | **[vendor]** |
| 1GbE out-of-band port | listed for the family; ambiguous for this suffix in the table read | **[open]** |
| Installed BFB / DOCA version, firmware | | **[open]** |

Two consequences worth knowing before the card is powered:

- **Secure Boot constrains what runs on the Arm side.** NVIDIA's signed BFB
  images boot. An unsigned kernel or an out-of-tree kernel module will not load
  until a key is enrolled or Secure Boot is turned off in the card's UEFI.
  Userspace work — DPDK, DOCA applications, the feed generator — is unaffected.
  Kernel command-line changes are unaffected.
- **Support window.** NVIDIA's documentation says the October 2027 DOCA release
  is the last to support BlueField-2. Pin to an LTS branch (2.9.x or 3.2.x) and
  record which.

### Both cards

- **Cooling.** Both are passively cooled and designed for a server's front-to-
  back airflow. In a desktop case they need a fan pointed at them. This is the
  most likely cause of an unexplained link drop or a throttled run, and a
  throttled run looks like a slow system. Card temperature goes in the run
  fingerprint (`mget_temp`, or the hwmon node the mlx5 driver exposes).
- **Cabling.** SFP28 on one side, SFP56 on the other: two ordinary 25G SFP28
  passive DACs, port 0 to port 0 and port 1 to port 1. No breakout or adapter
  is needed. FEC must agree on both ends; record what was negotiated.
- **Slot width.** Both are x8 cards. In an x4-electrical slot they train at x4,
  which is enough for 25GbE and halves the FPGA's PCIe bandwidth. Record the
  negotiated width (`lspci -vv`, `LnkSta`) — it is part of the fingerprint.


## Hosts

| | role | state |
|---|---|---|
| **GW-X570-Taichi** — Ryzen 9 5950X, 2× RTX 3090 | Development, Vivado builds, analysis, the LLM slow lane. **No card goes here**: both GPUs stay and there is no free PCIe slot. Onboard I211 only. | in use; every committed number so far is from this host |
| **Target A** — B660M board, i5-12600, RX 7900 XTX | Primary hardware host. | **[owner]**; not yet online, date unknown |
| **Target B** — a second machine | Second hardware host. | **[owner]** that it exists; specification **[open]** |

Things to settle on Target A before a card goes in, all **[open]**:

- Which PCIe slots the board has and which are free with the 7900 XTX fitted. A
  micro-ATX B660 board commonly has one CPU-attached x16 slot and one
  chipset-attached slot that is x16-long and x4-electrical, and a three-slot GPU
  can cover the second. The board's manual settles it.
- Whether the GPU can come out. The i5-12600 has integrated graphics; running
  the host headless or on the iGPU frees the CPU-attached slot, which is the
  only one that gives a card eight lanes and a direct path to the CPU.
- The i5-12600 is understood to have six performance cores and no efficiency
  cores, which would make core pinning simple. `scripts/bootstrap_host.sh`
  reports E-cores if there are any.
- Memory. A KU15P build wants roughly 32 GB or more; if Target A has less,
  bitstreams are built on the X570 host and copied over.


## Working remotely, and moving the project

The 5950X host cannot hold the cards, so the project runs in two places from now
on. Moving it is cheap, and the reasons are worth stating because they are the
measurement discipline paying off:

- **The repository is the whole state.** Source, results, manifests and docs are
  in git. Market data (2.8 GB) is not, and does not need copying: every day has
  a tracked manifest and `fetch_binance.py` re-downloads it and verifies the
  archive hash.
- **Binaries do not travel.** Release builds are `-march=native`. A `build/`
  copied from the Ryzen to an Alder Lake host is the wrong binary even if it
  runs. Build on the host that will run it.
- **Numbers do not travel either.** `results/benchmark_history/local` is this
  Ryzen's baseline. On another host `titans_regression` against it compares two
  machines and gates nothing. Each host builds its own series.

### Bringing up a host

```bash
git clone https://github.com/GeoffreyWang1117/High-Performance-Hybrid-Trading-System.git
cd High-Performance-Hybrid-Trading-System
scripts/bootstrap_host.sh                 # platform, toolchain, build, tests, self-calibration
python3 python/data/fetch_binance.py --symbol BTCUSDT --dates 2024-01-08:2024-02-04
scripts/bootstrap_host.sh --no-build --data
scripts/bench_series.sh results/benchmark_history/$(hostname) 30   # this host's own baseline
```

`bootstrap_host.sh` exits with the number of failed checks and refuses to call a
host ready if the platform cannot support the timing plane, the tests fail, the
benchmark cannot resolve its own clock, a data file is not the length its
manifest says, or the regression baseline belongs to a different CPU. On a fresh
host the last check fails by design until the fourth command has been run and
`BASELINE_DIR` points at the result.

The script says "not ready" on aarch64, which includes the BlueField-2's own
processor: `bench/cycle_timer.hpp` exists only for x86-64. The DPU's Arm cores
can generate a feed and receive orders, with the card stamping packets in
hardware. They cannot produce a latency figure with this repository's tools, and
whether the repository builds there at all is **[open]**.

### Two ways to work, and which to use when

| | how | use for |
|---|---|---|
| **Develop here, run there** | edit and commit on the X570 host, `git pull` on the target, run under `tmux` over SSH, commit artifacts on the target, push | the default; keeps one editing environment and makes every run a commit |
| **Develop there** | a full checkout and editor session on the target | bring-up, driver and firmware work, anything interactive with the card |

Either way, **artifacts are committed from the host that measured them**, so the
fingerprint in the file and the commit agree about where the number came from.

### Rules for a machine nobody is standing next to

- The management interface and the experiment ports are different interfaces,
  and no experiment script touches the first.
- The experiment links are point-to-point with static addresses and no route to
  anything else.
- A risky network change is preceded by a scheduled rollback (`at now + 10 min`)
  that is cancelled once the change is confirmed.
- **BlueField-2 recovery** is through `rshim` from its host: the card's console
  and a full BFB reinstall are both reachable as long as the host is up.
- **Innova-2 recovery** is the factory image in flash, and JTAG if that fails. A
  JTAG adapter left plugged into the host, with `hw_server` running there, turns
  a physical recovery into a remote one.
- A changed FPGA image or kernel command line can need a cold start. A
  switchable outlet and "power on after AC loss" in the firmware setup make that
  possible remotely.
- **No self-hosted CI runner on this public repository.** A pull request from
  anyone would execute on the hardware host. A timer on the host that pulls
  `main` and runs the series does the same job without that exposure.
- Done once, in person, before the machine is left alone: firmware updates, the
  first kernel command-line change, the first FPGA flash, cable and FEC checks,
  and a rehearsal of each recovery path above.


## Topology

```
   Target A                                   Target B
 ┌──────────────────────┐                  ┌──────────────────────────┐
 │ Innova-2             │   25G DAC  p0    │ BlueField-2              │
 │  ConnectX-5  p0 ─────┼──────────────────┼─ p0  ConnectX-6 Dx       │
 │              p1 ─────┼──────────────────┼─ p1    │                 │
 │  KU15P (PCIe only)   │   25G DAC  p1    │       Arm, 8× A72        │
 └──────────────────────┘                  └──────────────────────────┘
```

Which card goes in which host is not fixed until the slots are known. With one
host online, both cards can share it: the BlueField-2's Arm side is a separate
computer, so there are still two endpoints and a cable between them.

**The measurement.** The side playing the exchange stamps each tick as it leaves
and each order as it arrives, on the same network card and therefore the same
clock. Tick-to-trade is the difference of two readings of one clock, taken
outside the system under test. No clock synchronisation between machines is
involved, and no instrument runs on the measured path.

| configuration | system under test | exchange and tap | phases |
|---|---|---|---|
| 1 | x86 host behind the Innova-2's ConnectX-5 | BlueField-2 | H1–H4 |
| 2 | x86 host behind the BlueField-2 | the other host's ConnectX-5 | H5 |

Changing the host under test changes every number. Configuration 2 opens by
re-running the H3 baseline on its own host with the DPU forwarding and doing
nothing else; that row is the control for everything in H5.


## The phases

In order. Each says what would make it done; none is done.

**H0 — Inventory and remote operations.** Replace every **[open]** above with a
reading. Rehearse each recovery path. The item ROADMAP Q3 left open — latency
files recording `build_flags: "unrecorded"` and `tsc_ghz: 0` — is closed
(2026-12-09; it was four fields), so a second machine will not produce files
with the same holes. Extend
the machine fingerprint with the network card: model, driver, firmware,
timestamping capability, coalescing, ring sizes, FEC, negotiated PCIe width,
temperature.
*Done when* this document has no **[open]** rows, `bootstrap_host.sh` passes on
each x86 host, and a deliberately bad FPGA image has been recovered from
remotely.

**H1 — The tap, and its floor.** A tool that reads hardware transmit and receive
stamps and writes the raw pairs. Then the control: port 0 cabled to port 1 on
the same card, giving the distribution of "stamp at send to stamp at receive"
with nothing in between. That distribution is the tap's resolution, the wire
equivalent of the 20 ns single-shot floor, and the existing rule applies: a cell
below three times the floor is refused.
*Done when* the floor is a committed artifact with p50/p99/p99.9, a test asserts
the refusal, and loopback with software stamps exercises the same code in CI
without claiming a number. (The last two are done; see below. Loopback and not a
`veth` pair, because a `veth` pair needs root and adds nothing the assertions
use.)

Two things about the floor are **[open]** and decide how it is taken:

- *Do the two ports of one card share a clock?* The plan above stamps a frame
  leaving port 0 and arriving on port 1. If each port has its own hardware
  clock, that difference is an offset between two clocks and not a floor.
- If they do not, the floor has to leave and return through the same port. That
  needs something on the far end that sends the frame back without a CPU
  touching it — a hairpin rule offloaded to the other card's embedded switch is
  the candidate. A software reflector would put a network stack inside the
  floor.

**H2 — A feed on the wire.** A fixed-size tick message carrying a sequence
number; an order message echoing the sequence number that triggered it; an
open-loop replayer using the absolute due times `titans_ticktotrade` already
schedules against; a sink that pairs orders to ticks and counts loss and
reordering. The replayer's own lateness is read from the hardware transmit stamp
and reported as a control beside the result, as the host floor is now. Burst
shape inside a millisecond becomes a parameter — LATENCY.md spreads each
millisecond evenly and says that is the favourable choice.
*Done when* a looped-back run pairs every order, a dropped packet is reported
rather than absorbed, and the generator's lateness has a distribution.

**H3 — The kernel path, as a baseline.** The five stages behind ordinary UDP
sockets. Wire-to-wire response, the 125×–64000× sweep, a run-to-run table.
Probed and unprobed builds measured from outside, against the 139.7 ns the
probe reported about itself. A tuning ladder, one row per step: defaults, busy
polling, interrupt affinity, coalescing off, isolated cores.
*Prediction, written before any run:* the network stack will cost microseconds
per direction and the 420 ns handler will be a small fraction of the total, so
"the book stage is 40%" stops being the interesting fact.
*Done when* five independent runs are committed, every figure clears both the
tap floor and the generator floor, and the prediction is printed beside the
result whichever way it went.

**H4 — Bypass.** In order of how much code each costs: `libvma`/`libxlio` by
preload, AF_XDP, DPDK. Each re-runs H3 whole. ROADMAP's "worth 20–45 µs" is a
quoted figure; this replaces it with a measured one. It also re-asks LATENCY.md's
central finding on a real wire — that the coordinated-omission correction
recovers under 2% of a tail caused by bursts.
*Done when* the four paths are in one table from committed artifacts and the
"Explicitly not doing" entry is rewritten as a result.

**H5 — The DPU.** Configuration 2. (a) A pre-trade gate on the card's embedded
switch — a rate limit and a kill switch in hardware-offloaded rules that the
strategy host cannot route around — and its cost, with and without. (b) The slow
lane's advisory publisher across a real link, with `valid_until` now spanning
two clocks, so the synchronisation error becomes a term in advisory age;
FRESHNESS.md's 89.8% agreement re-measured under it. (c) The card as a recorder
the host cannot edit.
*Done when* the gate's cost has an interval, a test shows a host process cannot
bypass it, and the cross-machine age distribution sits beside the single-machine
one.

**H6 — The FPGA, last and time-boxed.** Bring-up over JTAG and PCIe. Then the
number everything else depends on: the PCIe round-trip distribution. Offload
pays only for work that costs more on the CPU than the round trip, and per-tick
book + signal + risk is about 365 ns, so the expected result for the fast path
is a loss. Candidates that might clear the bar are batched: windowed feature
computation, beside the CUDA kernels already here, and the slow lane's subset
selection if its solve time is a material share of advisory age. RTL is checked
against the C++ model on the same tape under simulation, in CI, with no card.
*Time box:* five weeks. If nothing clears the break-even by then, the
break-even is the result and the phase closes.
*If H0 finds the FPGA does reach the network ports on this card,* this phase
becomes in-line tick-to-trade and moves ahead of H5.

**H7 — Close.** Hardware results cannot be re-run by `scripts/reproduce.sh`.
Their raw stamp files are committed, every table is re-derived from them on each
push, and the numbers join `scripts/check_claims.py`'s manifest. Each is
labelled as re-derivable from its raw data and not re-measurable without the
hardware.


## What exists before any card

Written and tested on the development host, 2026-12-09. None of it has run on
the hardware, and none of it has produced a latency.

| | |
|---|---|
| `include/titans/wire/messages.hpp` | Fixed-size tick and order datagrams. The order names the tick it answers and reports how many ticks its sender has seen. |
| `include/titans/wire/stamped_socket.hpp` | A UDP socket that returns each datagram's departure and arrival stamp with its source. Asked for hardware stamps it cannot get, it fails; it does not fall back. |
| `include/titans/wire/pairing.hpp` | Which order answers which tick; loss, duplicates and reordering as separate counts; and `FigureGate`, which decides whether a latency may be printed. |
| `titans_wire_exchange` | The exchange side: open-loop replay, pairing, the generator's own lateness, the raw stamp file. Has `--hw`, `--floor-run` and `--floor`, none of which has been exercised on a card. |
| `titans_wire_echo` | One order per tick, nothing behind it. The stand-in until H3 puts the pipeline behind a socket, and afterwards the row to compare it with. |
| `tests/test_wire.cpp` | Fourteen cases. Six of the refusals were also checked by planting the defect and watching the named test fail. |
| `scripts/wire_loopback_check.sh` | Both tools over `lo`: a clean run, and five planted faults each reported at its exact count. Run by CI, by the ASan job, and by `reproduce.sh`. |

**What the gate refuses.** A latency from software stamps, always: on loopback
the host's network stack is the whole path. A latency from hardware stamps
without a floor file. A cell under three times the floor. A pair whose two
stamps came from different clocks. Any run in which an order is stamped before
its tick.

**What the hardware path has not shown.** `SIOCSHWTSTAMP`, the raw hardware
field of the stamp, and transmit stamps returning from a real card's error queue
are written from the kernel's documentation and have been run only as far as
being refused on `lo`. Expect the first session on a card to find something.

**What the loopback runs did show, without a number.** The generator is the
first thing to fail. Through a kernel socket, one `send` costs on the order of
the gap between ticks at high replay speeds, so at the 2000× `titans_ticktotrade`
uses the generator falls behind its own schedule and the arrival pattern
delivered is not the one declared. The tool reports schedule lateness on every
run and voids the run when a declared budget is exceeded. No figure is quoted
here because the development host was heavily loaded when this was seen; the
consequence for H2 does not depend on one: either the wire runs at a much lower
speed than the in-memory replay, or the generator needs a path that does not
make a system call per tick. Which, is a question for the first quiet host.


## Rules carried over

The same ones, restated because new hardware is where they get dropped.

- Every figure sits beside the floor of the instrument that produced it, and a
  figure under the floor is refused.
- A run is one observation. Spread across runs is reported, and a single run is
  not a headline.
- A prediction is written before the run and stays in the document afterwards.
- Loss, reordering and generator lateness are results, not error paths.
- A number names its host. A figure from one machine is never set beside a
  figure from another as if one variable had changed.


## Sources

- NVIDIA, Innova-2 Flex Open Adapter Card — [Interfaces](https://docs.nvidia.com/networking/display/Innova2Flex/Interfaces), [Introduction](https://docs.nvidia.com/networking/display/innova2flex/user+manual+introduction), [Using the FPGA](https://docs.nvidia.com/networking/display/innova2flex/using+the+fpga+on+the+adapter+card)
- NVIDIA, BlueField-2 Ethernet DPU User Guide — [Specifications](https://docs.nvidia.com/networking/display/BlueField2DPUENUG/Specifications), [Introduction](https://docs.nvidia.com/networking/display/BlueField2DPUENUG/Introduction)
- NVIDIA, DOCA — [Customer Affecting Changes](https://docs.nvidia.com/doca/sdk/Customer-Affecting-Changes/index.html), [LTS releases](https://www.nvidia.com/en-us/networking/products/lts-releases/)

Read 2026-12-08 and 2026-12-09 through a search summary, not from the pages
themselves. H0 re-reads each against the part number on the card.
