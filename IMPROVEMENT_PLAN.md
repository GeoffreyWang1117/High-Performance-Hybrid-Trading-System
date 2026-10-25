# Titans 改进方案

> **核对记录（2026-10-25，对照代码）。** 本方案由 2026-10-13 的全 portfolio 扫描生成，
> 写作时读了 README 与元数据，没有读 `docs/` 和 `tests/`。按本仓库的规则——文档与代码
> 冲突时以代码为准，并指明冲突——逐条核对如下。原文在分隔线下按原样保留，未改一字。
>
> - **P1「0 个测试文件」不成立。** `tests/test_*.cpp` 共 20 个，用的正是 `test_` 前缀；
>   `build/tests/titans_tests` 20/20 通过，CI 的每个 job 都运行它。扫描用的 `find` 模式
>   本应匹配这些文件；为何漏掉，仓库里没有足够证据判断。
> - **P2「报尾延迟而非均值」已是现状。** `rdtsc` 加实测噪声底，HdrHistogram，分辨不出的
>   百分位拒报为 `under floor`，service / response / corrected 三种延迟分开报。
>   见 `docs/LATENCY.md`、`include/titans/bench/`。
> - **P3「明写 LLM 到底决定什么」已是现状。** 慢车道送的是 `Advisory::parameter`——
>   "ship the parameter, not the decision"——不是下单决策。见 `docs/FRESHNESS.md` P0、
>   `include/titans/lanes/advisory.hpp`。
> - **P0「`reproduce.sh` 未进 CI」部分成立。** 整段脚本不在 CI 里；但它承载的诚实门禁
>   （三条拒绝、README 表格对照产物、回归门的三种行为）自 `76cddb6` 起每次 push 都在
>   CI 运行。nightly 全量跑的建议与 `docs/ROADMAP.md` P11 重叠，未做。
> - **「不要做的事」三条**与本仓库立场一致，保留。
>
> 这份方案本身就是本仓库反复抓到的那类缺陷的一个实例：文字与它描述的东西对不上。
> 留下它，是因为它对项目**定位**的判断是对的，而且这个核对记录比删掉它更有用。

---

**生成**: 2026-10-13 · **当前**: public，42 commits，C++20，33K 行，有 CI + Docker + LICENSE
**定位**: 面试讲故事价值最高的一个。不是因为技术最难，而是因为**它的 README 是你所有
项目里唯一一份把「可核查性」做成产品特性的文档** —— 三个结果是 refusal，故意留着。

---

## 0. 这个项目最该被保护的东西

> "A trading system that publishes latency figures without stating how they were
> measured is not making a claim that can be checked."

这句话加上「三个 refusal 故意保留」，是你整个 portfolio 里最有辨识度的一段文字。
它和你的 PhD 叙事（Verify-AI / 可验证系统）是同一套价值观，而且是在一个
**和论文无关的工程项目**上独立体现出来的——这比在论文里说一遍更有说服力。

**所以本方案的第一条是：不要稀释它。** 下面所有改动都不得降低这份文档的
测量纪律。任何新数字进 README，必须同时进 `scripts/reproduce.sh`。

---

## P0 —— 让 reproduce.sh 成为 CI 的一部分

现在 `scripts/reproduce.sh` 存在，README 说它「re-derives every number below,
exits with the failure count」。但 `.github/workflows/ci.yml` 是否真的跑它？

如果没跑，那么 README 里的数字和仓库状态之间**没有强制关系** ——
它们只是在某个时刻对过一次。这正是你在 VerifyAgent 上刚踩到的那类问题
（README 写 73/73，工件是 29/29，没有任何机制让这两个数字保持一致）。

### 改法
CI 分两档：
- **每次 push**：构建 + 单元测试 + `reproduce.sh --smoke`（只验证管线通，不测性能）
- **nightly 或 tag**：完整 `reproduce.sh`，并把输出的机器状态（CPU 型号、
  governor、isolcpus、THP 设置）作为 artifact 存档

性能数字不能在共享 CI runner 上 gating —— 噪声底比信号大。但**管线必须天天通**，
否则半年后你会发现它早就跑不了了。

---

## P1 —— 0 个测试文件

实查：`find` 下 `*_test.*` / `test_*` 文件数 = **0**。33,384 行 C++20，
53 个 .cpp + 45 个 .hpp，没有一个按惯例命名的测试文件。

（可能测试是内嵌的或用了别的命名；若如此，这条改为「命名约定不可发现」，
仍需修 —— 一个外人看不出测试在哪的仓，等于没有测试。）

一个 nanosecond-scale fast path 没有测试，风险不在正确性，在于**你不能重构它**。
而「不能重构」对一个要长期当简历项目展示的仓是致命的。

### 优先级最高的测试类型
不是单元测试，是**不变量测试**：
- 快路径与慢车道的边界：任何慢车道调用都不得出现在快路径的调用图里
  （你已经有 `code-audit` skill 做这类可达性约束，正是为此设计的）
- 环形缓冲 / 无锁结构的线性一致性：用 `loom` 的 C++ 等价物或压力测试 + TSAN
- 价格/数量的定点运算不溢出：这类最适合 **property-based testing**

---

## P2 —— 延迟测量的统计口径

现在的 refusal 机制已经是对的方向。再往前一步：报告延迟时给
**p50 / p99 / p99.9 + 样本数 + 测量方法（rdtsc? clock_gettime? 哪个时钟源）**，
而不是均值。交易系统的均值延迟没有意义，尾延迟才是。

如果某个数字的样本量不足以估 p99.9，那就**明确拒绝给出 p99.9** ——
这和你已有的三个 refusal 是同一套逻辑，是在扩展它而不是违反它。

---

## P3 —— LLM 慢车道的边界说明

「nanosecond-scale fast path + LLM-scale slow lane 之间有硬边界」是设计亮点，
但读者会立刻问：**LLM 在这里到底决定什么？** 如果答案是「调参/策略选择而非
下单决策」，那就明写——否则会被当成又一个「给交易系统套个 LLM」的项目，
而这恰恰是你用那条硬边界在刻意区分的东西。

---

## 不要做的事
- 不要加实盘接入。它会把项目性质从「可核查的工程演示」变成「需要免责声明的东西」。
- 不要把 refusal 换成估算值。那三个 refusal 是这个仓最值钱的部分。
- 不要为了简历好看去报告更低的延迟数字。
