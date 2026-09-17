---
name: Result discrepancy
about: A number in a document does not match an artifact, or a tool prints something different
title: "result: "
labels: ["result-discrepancy"]
---

This is the defect this repository has shipped most often: a document that
disagrees with the thing it describes. Thank you for checking.

**Where the number is quoted**

<!-- File and section, e.g. README.md "Measured performance", docs/SUBSET.md
     "Does warm starting help". Paste the sentence or table row. -->

**What it says**

**What you found instead, and where**

<!-- One of:
     - a committed artifact under results/ (give the path and the field)
     - output of a tool you ran (give the exact command) -->

**Command and full output**

```
paste here
```

**Commit**

<!-- git rev-parse --short HEAD -->

**If this is a timing number:** paste the `machine` block from the JSON, or the
first lines of the tool's output (TSC, noise floor, caveats). Absolute latency
is expected to differ across hosts; the ordering and order of magnitude are not.
