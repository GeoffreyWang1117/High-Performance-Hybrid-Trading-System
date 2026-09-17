---
name: Bug report
about: A tool crashes, hangs, refuses when it should not, or does not refuse when it should
title: ""
labels: ["bug"]
---

**Tool and exact command**

```
./build/<tool> ...
```

**Exit code**

<!-- Exit codes are semantic here: 5 from titans_lanes, 3 or 4 from
     titans_walkforward, 6 from titans_regression all mean something specific.
     See PROJECT_ENGINEERING_GUIDE.md §15.1 before assuming it is a crash. -->

**Full output**

```
paste here, including the header lines with caveats
```

**What you expected**

**Commit and host**

- `git rev-parse --short HEAD`:
- `uname -r`:
- CPU:
- Invariant TSC? `grep -o 'constant_tsc\|nonstop_tsc' /proc/cpuinfo | sort -u`:
- Did `./build/titans_benchmark` pass its self-check on this host?

**If it hangs:** `titans_engine` catches SIGTERM without exiting, so
`timeout N ./build/titans_engine` never returns. Use `timeout -k 2 N`.
