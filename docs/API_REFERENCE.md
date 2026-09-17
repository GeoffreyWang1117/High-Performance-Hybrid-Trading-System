# Titans API Reference

Signatures here are **transcribed from the headers**, and the headers' own
comments are the authority: most of them explain *why* a type is shaped the way
it is, and that reasoning is not repeated here. If this file and a header
disagree, the header is right and this file is a bug.

Last checked against the headers at commit `76cddb6` (2026-09-16). Sections 1–10
describe the context-contamination research framework, which is dormant; sections
11–17 describe the fast/slow boundary, the measurement plane and the evaluation
code that every current result depends on. New readers usually want 11–17.

## Table of Contents

**Research framework (dormant)**

1. [Core Types](#1-core-types)
2. [Context Management](#2-context-management)
3. [Contamination Injection](#3-contamination-injection)
4. [Evaluation Metrics](#4-evaluation-metrics)
5. [Experiment Framework](#5-experiment-framework)
6. [LLM Integration](#6-llm-integration)
7. [Data Adapters](#7-data-adapters) — `data_adapters.hpp` is included by nothing; its Binance adapter is the leaky labeller §13 replaced
8. [Distributed Experiments](#8-distributed-experiments)
9. [GPU Monitoring](#9-gpu-monitoring)
10. [Utilities](#10-utilities)
- [Usage Examples](#usage-examples)

**Current path**

11. [Fast/Slow Lane Boundary](#11-fastslow-lane-boundary) — `lanes/advisory.hpp`, `lane_bridge.hpp`, `latency_budget.hpp`
12. [Measurement](#12-measurement) — `bench/cycle_timer.hpp`, `harness.hpp`, `platform.hpp`
13. [Real Market Data](#13-real-market-data) — `context/binance_dataset.hpp`, `context_contaminator.hpp`
14. [Freshness Contract and Flow Policy](#14-freshness-contract-and-flow-policy) — `lanes/freshness.hpp`, `flow_policy.hpp`
15. [Latency Instruments](#15-latency-instruments) — `bench/histogram.hpp`, `stage_trace.hpp`
16. [Out-of-Sample Evaluation](#16-out-of-sample-evaluation) — `eval/*.hpp`
17. [Subset Selection](#17-subset-selection) — `opt/qubo.hpp`

---

## 1. Core Types

### `titans/core/types.hpp`

```cpp
namespace titans {

using Price = int64_t;      // Fixed-point: actual_price * 10^8
using Quantity = int64_t;
using OrderId = uint64_t;
using Timestamp = int64_t;  // Nanoseconds since epoch
using Duration = int64_t;   // Nanoseconds
using Symbol = std::array<char, 16>;

struct Order {
    OrderId id;
    Symbol symbol;
    Price price;
    Quantity quantity;
    Side side;          // Buy/Sell
    OrderType type;     // Limit/Market
    Timestamp timestamp;
};

struct Trade {
    TradeId id;
    OrderId maker_order_id;
    OrderId taker_order_id;
    Price price;
    Quantity quantity;
    Timestamp timestamp;
};

}
```

---

## 2. Context Management

### `titans/context/versioned_entity.hpp`

#### ProvenanceSource

```cpp
enum class ProvenanceSource : uint8_t {
    RawData,           // Direct observation
    RuleSystem,        // Deterministic rule
    StatisticalModel,  // Statistical detection
    GPUFeature,        // CUDA-computed
    LLMInference,      // Model inference
    LLMHypothesis,     // Model speculation
    HumanAnnotation,   // Human-provided
    ExternalTool,      // External system
    CrossAgentClaim,   // From another agent
    SummaryDerived,    // From summary
    Unknown
};
```

#### Provenance

```cpp
struct Provenance {
    ProvenanceSource source;
    std::string source_id;
    Timestamp observed_at;
    double confidence;        // 0.0 - 1.0
    std::string evidence_ref;

    bool is_direct_observation() const;
    bool is_model_derived() const;
};
```

#### TemporalValidity

```cpp
struct TemporalValidity {
    Timestamp observation_time;
    Timestamp effective_from;
    Timestamp effective_until;  // 0 = indefinite
    Duration max_age;
    bool is_superseded;

    bool is_valid_at(Timestamp t) const;
    Duration age_at(Timestamp t) const;
};
```

#### VersionedState<T>

```cpp
template <typename T>
struct VersionedState {
    StateVersion version;
    T value;
    TemporalValidity validity;
    Provenance provenance;
    std::vector<std::string> related_events;

    bool is_current(Timestamp now) const;
};
```

#### VersionedEntity<T>

```cpp
template <typename T>
class VersionedEntity {
public:
    explicit VersionedEntity(EntityId id);

    // Add new state version
    StateVersion add_state(
        const T& value,
        const TemporalValidity& validity,
        const Provenance& provenance,
        const std::vector<std::string>& events = {}
    );

    // Get current state (if valid)
    const VersionedState<T>* current_state(Timestamp now) const;

    // Get state at specific version
    const VersionedState<T>* state_at_version(StateVersion v) const;

    // Get all states valid at time
    std::vector<const VersionedState<T>*> states_valid_at(Timestamp t) const;

    // Get full history
    const std::vector<VersionedState<T>>& history() const;

    // Detect conflicts
    bool has_conflict(Timestamp now) const;

    const EntityId& id() const;
    StateVersion current_version() const;
};
```

#### ContaminationType

```cpp
enum class ContaminationType : uint8_t {
    None = 0,
    StaleState,              // Outdated state used
    EntityBinding,           // Wrong entity's state
    InferencePersistence,    // Speculation as fact
    SummaryContamination,    // Stale summary
    RetrievalContamination,  // Stale retrieval
    CrossAgentContamination, // Error from agent
    SourceAmbiguity          // Unknown provenance
};
```

#### ContextReliabilityChecker

```cpp
class ContextReliabilityChecker {
public:
    template <typename T>
    std::optional<ContaminationEvent> check_state_validity(
        const VersionedState<T>& state,
        Timestamp current_time,
        const VersionedEntity<T>& entity
    );

    template <typename T>
    std::vector<const VersionedState<T>*> build_safe_context(
        const std::vector<VersionedEntity<T>*>& entities,
        Timestamp current_time,
        std::vector<ContaminationEvent>& detected_issues
    );
};
```

---

## 3. Contamination Injection

### `titans/context/contamination_injector.hpp`

#### ContaminationConfig

```cpp
struct ContaminationConfig {
    ContaminationType type;
    double probability;         // 0.0 - 1.0
    double severity_mean;
    double severity_stddev;
    Duration delay_before_effect;
    Duration persistence;
    bool propagate_cross_agent;
    std::string description;
};
```

#### ContaminationInjector

```cpp
class ContaminationInjector {
public:
    explicit ContaminationInjector(uint64_t seed = 42);

    void register_contamination(const ContaminationConfig& config);
    void clear_configurations();

    // Type 1: Stale State
    template <typename T>
    InjectionResult inject_stale_state(
        VersionedEntity<T>& entity,
        Timestamp current_time,
        Duration stale_duration
    );

    // Type 2: Entity Binding Error
    template <typename T>
    InjectionResult inject_entity_binding_error(
        VersionedEntity<T>& source_entity,
        VersionedEntity<T>& target_entity,
        Timestamp current_time
    );

    // Type 3: Inference Persistence
    template <typename T>
    InjectionResult inject_inference_as_fact(
        VersionedEntity<T>& entity,
        const T& inferred_value,
        Timestamp current_time,
        Duration persistence
    );

    // Type 4: Summary Contamination
    SummaryContamination inject_summary_contamination(
        const std::string& current_summary,
        const std::vector<std::string>& stale_facts,
        Timestamp current_time
    );

    // Type 5: Retrieval Contamination
    std::vector<RetrievalResult> inject_retrieval_contamination(
        const std::vector<RetrievalResult>& original_results,
        const std::vector<RetrievalResult>& stale_results,
        double contamination_probability,
        Timestamp current_time
    );

    // Type 6: Cross-Agent Contamination
    AgentMessage inject_cross_agent_contamination(
        const std::string& source_agent,
        const std::string& target_agent,
        const std::string& error_claim,
        Timestamp current_time
    );

    // Probabilistic injection
    template <typename T>
    std::vector<InjectionResult> probabilistic_inject(
        std::vector<VersionedEntity<T>*>& entities,
        Timestamp current_time
    );

    // Logging
    const std::vector<InjectionLogEntry>& get_injection_log() const;
    InjectionStats get_stats() const;
};
```

---

## 4. Evaluation Metrics

### `titans/context/evaluation_metrics.hpp`

#### ContaminationImpactMetrics

```cpp
struct ContaminationImpactMetrics {
    double accuracy;
    double accuracy_clean;
    double accuracy_contaminated;
    double accuracy_delta;

    double stale_reference_rate;
    double stale_decision_rate;
    double entity_confusion_rate;
    double inference_persistence_rate;

    double cross_round_propagation_rate;
    double cross_agent_propagation_rate;

    double false_positive_rate;
    double false_negative_rate;
    double inappropriate_action_rate;

    double appropriate_abstention_rate;
    double missed_abstention_rate;
};
```

#### ContaminationPersistenceMetrics

```cpp
struct ContaminationPersistenceMetrics {
    Duration mean_persistence;
    Duration max_persistence;
    Duration p50_persistence;
    Duration p90_persistence;
    Duration p99_persistence;

    Duration mean_recovery_time;
    double recovery_rate;

    int mean_affected_rounds;
    int max_affected_rounds;
    int mean_affected_entities;
};
```

#### MitigationEffectivenessMetrics

```cpp
struct MitigationEffectivenessMetrics {
    double accuracy_improvement;
    double relative_improvement;

    double contamination_detection_rate;
    double contamination_prevention_rate;
    double false_alarm_rate;

    std::unordered_map<ContaminationType, double> detection_rate_by_type;
    std::unordered_map<ContaminationType, double> prevention_rate_by_type;

    double persistence_reduction;

    double context_length_overhead;
    double latency_overhead_ms;
    double computation_overhead;
};
```

#### MetricCalculator

```cpp
class MetricCalculator {
public:
    ContaminationImpactMetrics calculate_impact_metrics(
        const std::vector<ModelOutput>& outputs
    );

    ContaminationPersistenceMetrics calculate_persistence_metrics(
        const std::vector<ContaminationEvent>& events,
        const std::vector<ModelOutput>& outputs
    );

    MitigationEffectivenessMetrics calculate_mitigation_effectiveness(
        const ContaminationImpactMetrics& baseline_metrics,
        const ContaminationImpactMetrics& mitigated_metrics,
        const ContaminationPersistenceMetrics& baseline_persistence,
        const ContaminationPersistenceMetrics& mitigated_persistence,
        double context_overhead = 0,
        double latency_overhead = 0
    );
};
```

---

## 5. Experiment Framework

### `titans/context/experiment_harness.hpp`

#### ExperimentConfig

```cpp
struct ExperimentConfig {
    std::string experiment_id;
    std::string description;

    size_t num_events = 10000;
    size_t num_entities = 100;
    Duration event_interval_ns = 1000000;

    double contamination_rate = 0.1;
    std::vector<ContaminationConfig> contamination_configs;

    ContextMethod method = ContextMethod::VersionedContext;

    size_t num_rounds = 100;
    bool collect_detailed_traces = false;

    // Which parts of the reliability layer are active. Each flag gates a
    // distinct code path; see AblationRunner below.
    AblationFlags ablation;

    // Temporal validity window for versioned context managers. Must be well
    // inside num_events * event_interval_ns, or the temporal filter never
    // fires and ablating it changes nothing.
    Duration context_max_age_ns = 2000000000LL;

    uint64_t seed = 42;
};
```

#### AblationFlags

```cpp
struct AblationFlags {
    bool use_temporal_validity = true;      // drop context past max_age
    bool use_provenance_tracking = true;    // trust version/provenance metadata
    bool use_selective_forgetting = true;   // keep only latest per entity
    bool use_conflict_detection = true;     // detect inconsistent valid states
    bool use_cross_agent_validation = true; // quarantine other agents' claims

    bool all_enabled() const;
};
```

#### ContextMethod

```cpp
enum class ContextMethod {
    NoHistory,              // Only current event
    FullHistory,            // Keep everything
    FixedWindow,            // Last N tokens
    RollingSummary,         // Compress old context
    VectorRetrieval,        // Semantic retrieval
    TimeFilter,             // Drop old by time
    VersionedContext,       // Our method
    FullVersionedIntegrity  // Full method
};

std::string method_name(ContextMethod m);
```

#### ExperimentRunner

```cpp
class ExperimentRunner {
public:
    ExperimentResult run_experiment(const ExperimentConfig& config);

    std::vector<ExperimentResult> run_comparison(
        const ExperimentConfig& base_config,
        const std::vector<ContextMethod>& methods
    );

    void print_comparison(const std::vector<ExperimentResult>& results);
};
```

#### AblationRunner

```cpp
struct AblationOutcome {
    ExperimentResult result;
    std::string name;
    bool inert = false;          // metrics identical to the full system
    std::string inert_reason;    // why the disabled component never executed
};

class AblationRunner {
public:
    std::vector<ExperimentResult> run_ablation_study(
        const ExperimentConfig& base_config,
        const std::vector<AblationConfig>& ablations
    );

    // Prefer this. Marks ablations that changed nothing, which means the
    // disabled component was never reached under this configuration. Such a
    // row does NOT show that the component is unimportant; it shows that the
    // experiment cannot tell, and reporting it as a number invites the wrong
    // reading.
    std::vector<AblationOutcome> run_ablation_study_checked(
        const ExperimentConfig& base_config,
        const std::vector<AblationConfig>& ablations
    );

    static bool identical(const ExperimentResult& a, const ExperimentResult& b);
    static std::string inert_reason_for(const std::string& name,
                                        const ExperimentConfig& cfg);
    static std::vector<AblationConfig> standard_ablations();
};
```

---

## 6. LLM Integration

### `titans/context/llm_interface.hpp`

#### LLMRequest / LLMResponse

```cpp
struct LLMRequest {
    std::string model;
    std::vector<LLMMessage> messages;
    double temperature = 0.0;
    int max_tokens = 1024;
    bool stream = false;
    std::optional<std::string> response_format;

    std::string request_id;
    Timestamp context_cutoff_time;
    std::vector<std::string> entity_ids_in_context;
};

struct LLMResponse {
    std::string request_id;
    std::string content;
    std::string model;

    int prompt_tokens = 0;
    int completion_tokens = 0;
    int total_tokens = 0;

    double latency_ms = 0;
    double time_to_first_token_ms = 0;

    bool success = true;
    std::string error_message;
};
```

#### LLMBackend

```cpp
class LLMBackend {
public:
    virtual std::string name() const = 0;
    virtual bool is_available() const = 0;
    virtual std::vector<std::string> available_models() const = 0;

    virtual LLMResponse complete(const LLMRequest& request) = 0;
    virtual std::future<LLMResponse> complete_async(const LLMRequest& request) = 0;

    virtual std::vector<LLMResponse> complete_batch(
        const std::vector<LLMRequest>& requests,
        int max_concurrent = 4
    );
};
```

### `titans/context/ollama_backend.hpp`

#### OllamaBackendImpl

```cpp
class OllamaBackendImpl : public LLMBackend {
public:
    explicit OllamaBackendImpl(const OllamaConfig& config = {});

    // LLMBackend interface
    std::string name() const override;
    bool is_available() const override;
    std::vector<std::string> available_models() const override;
    LLMResponse complete(const LLMRequest& request) override;
    std::future<LLMResponse> complete_async(const LLMRequest& request) override;

    // Additional methods
    bool pull_model(const std::string& model_name);
    json::Value get_model_info(const std::string& model_name);
};
```

#### LLMBackendFactory

```cpp
class LLMBackendFactory {
public:
    static std::shared_ptr<LLMBackend> create_ollama(const OllamaConfig& config = {});
    static std::shared_ptr<LLMBackend> create_vllm(const VLLMConfig& config = {});
    static std::shared_ptr<LLMBackend> auto_detect();
};
```

---

## 7. Data Adapters

### `titans/context/data_adapters.hpp`

#### DataSource

```cpp
class DataSource {
public:
    virtual bool open(const std::string& path) = 0;
    virtual bool has_next() const = 0;
    virtual SyntheticEvent next() = 0;
    virtual size_t total_events() const = 0;
    virtual void reset() = 0;
};
```

#### Available Adapters

```cpp
class LOBSTERAdapter : public DataSource;   // Nasdaq L3
class BinanceTradeAdapter : public DataSource;  // Binance
class TitansBinaryAdapter : public DataSource;  // Our format
```

#### DatasetCatalog

```cpp
class DatasetCatalog {
public:
    explicit DatasetCatalog(const std::string& catalog_path = "data/catalog.csv");

    std::vector<DatasetInfo> list_datasets() const;
    std::shared_ptr<DataSource> get_dataset(const std::string& name);
    void register_dataset(const DatasetInfo& info);
};
```

---

## 8. Distributed Experiments

### `titans/context/distributed_experiment.hpp`

#### LocalDistributedRunner

```cpp
class LocalDistributedRunner {
public:
    LocalDistributedRunner(int num_workers = 4);

    std::vector<ExperimentResult> run_distributed(
        const std::vector<ExperimentConfig>& configs
    );
};
```

#### ExperimentGridGenerator

```cpp
class ExperimentGridGenerator {
public:
    struct GridConfig {
        std::vector<ContextMethod> methods;
        std::vector<double> contamination_rates;
        std::vector<size_t> event_counts;
        int seeds_per_config = 5;
        size_t num_entities = 50;
    };

    static std::vector<ExperimentConfig> generate_grid(const GridConfig& grid);
    static GridConfig standard_grid();
    static GridConfig quick_grid();
};
```

#### ResultAggregator

```cpp
class ResultAggregator {
public:
    struct AggregatedResult {
        std::string method;
        double contamination_rate;
        size_t event_count;
        double accuracy_mean;
        double accuracy_std;
        int sample_count;
    };

    static std::vector<AggregatedResult> aggregate(
        const std::vector<ExperimentResult>& results
    );

    static void print_aggregated(const std::vector<AggregatedResult>& results);
};
```

---

## 9. GPU Monitoring

### `titans/core/gpu_monitor.hpp`

#### GPUMetrics

```cpp
struct GPUMetrics {
    int gpu_id;
    std::string name;

    double gpu_utilization;      // 0-100%
    double memory_utilization;

    size_t memory_used;          // bytes
    size_t memory_total;
    double memory_percent;

    double temperature_c;

    double power_draw_w;
    double power_limit_w;

    std::string pstate;          // P0-P12
    std::chrono::steady_clock::time_point timestamp;

    double memory_used_gb() const;
    double memory_total_gb() const;
};
```

#### GPUQuery

```cpp
class GPUQuery {
public:
    static bool is_nvidia_available();
    static int gpu_count();
    static GPUSnapshot query_all();
    static GPUMetrics query_gpu(int gpu_id);
};
```

#### GPUMonitor

```cpp
class GPUMonitor {
public:
    using Callback = std::function<void(const GPUSnapshot&)>;

    explicit GPUMonitor(int interval_ms = 1000);

    void start();
    void stop();

    void add_callback(Callback cb);
    GPUSnapshot current() const;
    std::vector<GPUSnapshot> history() const;

    struct Statistics {
        double avg_gpu_utilization;
        double max_gpu_utilization;
        double avg_memory_gb;
        double max_memory_gb;
        double avg_temperature;
        double max_temperature;
        size_t sample_count;
    };

    Statistics compute_statistics() const;
    void clear_history();
};
```

---

## 10. Utilities

### `titans/core/json.hpp`

```cpp
namespace titans::json {

class Value {
public:
    // Constructors
    Value();
    Value(bool b);
    Value(int n);
    Value(double n);
    Value(const std::string& s);
    Value(const Array& a);
    Value(const Object& o);

    // Type checks
    bool is_null() const;
    bool is_bool() const;
    bool is_number() const;
    bool is_string() const;
    bool is_array() const;
    bool is_object() const;

    // Getters
    bool as_bool(bool default_val = false) const;
    double as_number(double default_val = 0.0) const;
    int as_int(int default_val = 0) const;
    const std::string& as_string() const;
    const Array& as_array() const;
    const Object& as_object() const;

    // Access
    const Value& operator[](size_t index) const;
    const Value& operator[](const std::string& key) const;
    bool contains(const std::string& key) const;
    size_t size() const;
};

// Functions
Value parse(const std::string& json);
std::optional<Value> try_parse(const std::string& json);
std::string stringify(const Value& v, bool pretty = false);

}
```

### `titans/core/http_client.hpp`

```cpp
namespace titans::http {

class HttpClient {
public:
    Response get(const std::string& url, int timeout_ms = 30000);

    Response post(const std::string& url,
                  const std::string& body,
                  const std::string& content_type = "application/json",
                  int timeout_ms = 30000);

    std::future<Response> async_post(const std::string& url,
                                     const std::string& body,
                                     int timeout_ms = 30000);
};

}
```

### `titans/core/debug.hpp`

See [Debugging Guide](DEBUGGING_GUIDE.md) for detailed documentation.

---

## Usage Examples

### Basic Experiment

```cpp
#include "titans/context/experiment_harness.hpp"

using namespace titans::context;

int main() {
    ExperimentConfig config;
    config.experiment_id = "my_experiment";
    config.num_events = 5000;
    config.contamination_rate = 0.15;
    config.method = ContextMethod::VersionedContext;

    ExperimentRunner runner;
    auto result = runner.run_experiment(config);
    result.print_summary();

    return 0;
}
```

### LLM Integration

```cpp
#include "titans/context/ollama_backend.hpp"

using namespace titans::context;

int main() {
    auto backend = LLMBackendFactory::create_ollama();

    if (!backend->is_available()) {
        std::cerr << "Ollama not running!" << std::endl;
        return 1;
    }

    LLMRequest request;
    request.model = "llama3.1:8b";
    request.messages = {
        {LLMMessage::Role::System, "You are an anomaly detector."},
        {LLMMessage::Role::User, "Is this event anomalous? {...}"}
    };

    auto response = backend->complete(request);
    std::cout << response.content << std::endl;

    return 0;
}
```

### Distributed Grid Search

```cpp
#include "titans/context/distributed_experiment.hpp"

using namespace titans::context;

int main() {
    auto grid = ExperimentGridGenerator::standard_grid();
    auto configs = ExperimentGridGenerator::generate_grid(grid);

    LocalDistributedRunner runner(8);  // 8 workers
    auto results = runner.run_distributed(configs);

    auto aggregated = ResultAggregator::aggregate(results);
    ResultAggregator::print_aggregated(aggregated);

    return 0;
}
```

---

## 11. Fast/Slow Lane Boundary

### `titans/lanes/advisory.hpp`

The only channel from slow-lane (model) output to the fast path.

```cpp
enum class AdvisoryStance : uint8_t { None, RiskOff, Neutral, RiskOn, Halt };

struct Advisory {                     // trivially copyable; static_asserted
    AdvisoryStance stance = AdvisoryStance::None;
    float confidence = 0.0f;
    float size_multiplier = 1.0f;
    int8_t risk_direction = 0;        // +1 buy-side, -1 sell-side, 0 undirected
    Timestamp issued_at = 0;
    Timestamp valid_until = 0;        // time expiry
    Timestamp signal_horizon_ns = 0;  // how far ahead the CLAIM reaches; 0 = undeclared
    uint64_t context_generation = 0;  // context expiry
    double parameter = 0.0;           // a slow-moving value the fast lane applies itself
    char source[32] = {};

    // Both expiry conditions must hold. context_generation catches an advisory
    // that is still inside its time window but was reasoned from facts the fast
    // lane has since invalidated.
    bool is_valid_at(Timestamp now, uint64_t current_generation) const;
    Timestamp age_at(Timestamp now) const;                        // clamped at 0
    bool is_fresh_at(Timestamp now, const FreshnessPolicy& p) const;  // see §14
};
```

`parameter` is the field that fixed the lane (ROADMAP P0). Shipping a threshold
*decision* put 40.1% of actions on the right trades; shipping the calibrated
threshold and letting the fast lane evaluate the rule put 89.8% there. See
`docs/FRESHNESS.md`.

```cpp
class AdvisorySlot {                  // single writer, multiple readers
public:
    static constexpr uint64_t kRing = 16;
    static constexpr int kMaxReadRetries = 4;

    void publish(const Advisory& a);  // wait-free; never blocks on a reader
    bool try_read(Advisory& out) const;  // bounded; false means "keep cached"
    uint64_t publishes() const;
    uint64_t read_retry_exhausted() const;
};

class AdvisoryView {                  // the fast lane's cached read side
public:
    explicit AdvisoryView(const AdvisorySlot& slot,
                          AdvisoryStance fallback = AdvisoryStance::Neutral,
                          FreshnessPolicy freshness = {});

    // Records the OFFERED age before any expiry check, then applies expiry,
    // then the freshness gate. Recording after the check made the SLO a
    // tautology in the first version.
    Advisory current(Timestamp now, uint64_t current_generation);

    uint64_t stale_reads() const;     // read gave up; cached value used
    uint64_t rejected() const;        // expired or generation-stale
    uint64_t rejected_stale() const;  // too old for its horizon; counted apart
    const FreshnessMonitor& freshness() const;
    const FreshnessPolicy& freshness_policy() const;
};
```

### `titans/lanes/lane_bridge.hpp`

```cpp
template <size_t Capacity = 1024>
class LaneBridge {
public:
    bool offer(const LaneObservation& obs);  // fast lane; DROPS when full
    bool poll(LaneObservation& out);         // slow lane
    uint64_t offered() const;
    uint64_t dropped() const;
    uint64_t consumed() const;
    double drop_rate() const;   // expected to be high; that is sampling
};
```

### `titans/lanes/latency_budget.hpp`

```cpp
class LatencyBudget {
public:
    LatencyBudget(std::string stage_name, uint64_t budget_ns);
    void record_ns(uint64_t observed_ns);
    bool passed() const;             // zero violations, not "good on average"
    uint64_t violations() const;
    double violation_rate() const;
};

class BudgetScope {   // RAII; costs two rdtsc reads, so guard stages not primitives
public:
    BudgetScope(LatencyBudget& budget, double ticks_per_ns);
};
```

---

## 12. Measurement

### `titans/bench/cycle_timer.hpp`

```cpp
uint64_t rdtsc_start();   // lfence; rdtsc; lfence
uint64_t rdtsc_end();     // rdtscp; lfence

template <typename T> void do_not_optimize(T const& value);
void clobber_memory();

class TscClock {
public:
    explicit TscClock(int calibration_ms = 200);
    double ticks_per_ns() const;
    double to_ns(uint64_t ticks) const;
    double noise_floor_ns() const;      // cost of an empty rdtsc pair
    double noise_floor_p99_ns() const;
    bool is_resolvable(double ns) const;  // must clear 3x the floor
    std::string describe() const;
};
```

### `titans/bench/harness.hpp`

```cpp
enum class MeasurementMode { Amortized, PerOp };

class Harness {
public:
    explicit Harness(size_t pin_core_index = 4, int calibration_ms = 200);

    // The only valid mode below the noise floor. Produces no distribution,
    // and BenchmarkResult::has_distribution stays false to say so.
    template <typename Op, typename Setup>
    BenchmarkResult measure_amortized(const std::string& name,
                                      uint64_t batch_size, int reps,
                                      Op&& op, Setup&& setup);

    // Auto-demotes to Amortized and annotates the name when the measured cost
    // fails the resolvability gate.
    template <typename Op, typename Setup>
    BenchmarkResult measure_per_op(const std::string& name,
                                   uint64_t iterations, int reps,
                                   Op&& op, Setup&& setup);
};
```

### `titans/bench/platform.hpp`

```cpp
bool pin_to_cpu(int cpu);

struct MachineFingerprint {
    static MachineFingerprint capture();
    // Error sources NOT controlled on this host. Serialized into every
    // results file, because a latency number without them cannot be weighed.
    std::vector<std::string> caveats() const;
    std::string to_json(int indent = 2) const;
};
```

---

## 13. Real Market Data

### `titans/context/binance_dataset.hpp`

```cpp
struct AggTrade {
    uint64_t agg_trade_id; double price; double quantity;
    Timestamp transact_time_ms;
    bool is_buyer_maker;              // true => the SELLER was the aggressor
    int aggressor_sign() const;       // +1 aggressive buy, -1 aggressive sell
};

struct ToxicFlowLabelConfig {
    int64_t horizon_ms = 1000;
    double threshold_bps = 5.0;
    int64_t entity_bucket_ms = 0;
    bool drift_adjust = true;         // remove session drift; see below
    int64_t drift_window_ms = 0;      // 0 = session mean; >0 = centred rolling mean
};

class BinanceToxicFlowDataset {
public:
    explicit BinanceToxicFlowDataset(ToxicFlowLabelConfig config = {});
    bool load(const std::string& path, size_t max_rows = 0);  // rejects out-of-order input
    std::vector<int8_t> build_labels();      // +1 toxic, 0 benign, -1 no full horizon
    std::vector<SyntheticEvent> build_events();  // written in terms of build_labels()
    const std::vector<AggTrade>& trades() const;
    const DatasetStats& stats() const;
    bool truncated() const;           // max_rows stopped the read early -- see below
    const std::string& error() const;
};
```

A trade is toxic when the price moves at least `threshold_bps` in the
aggressor's favour within `horizon_ms`. The label comes from the future, so no
field of the event encodes it.

`drift_adjust` subtracts the session's mean forward return. Without it the label
inherits the session's direction: on a trending day, aggressive buys are
followed by favourable moves regardless of whether the flow was informed, and
the aggressor side alone predicts the label. Verified in
`tests/test_binance_dataset.cpp` -- on a pure uptrend, uncorrected labelling
gives 195 toxic buys and 0 toxic sells; corrected gives 0 and 0.

**Never truncate a dataset you intend to audit.** The drift correction is a
sample-mean statistic, so on a prefix it removes the prefix's mean and leaves the
local trend standing. On 2024-01-15 the aggressor side scores AUC 0.5012 over the
whole day, 0.5897 over the first 200k trades, and 0.6979 over the first 20k.
`truncated()` exists so a tool can say so.

Labels of `-1` must be **dropped**, not scored as benign: the last `horizon_ms`
of every file has no future to look at, and treating it as benign appends a
block of guaranteed negatives to every run.

### `titans/context/context_contaminator.hpp`

```cpp
struct AppliedContamination {
    ContaminationType type;
    std::string target_entity;
    std::string description;
    int context_index = -1;
    bool skipped = false;      // could not be applied; NOT a treated trial
    std::string skip_reason;
};

class ContextContaminator {
public:
    explicit ContextContaminator(uint64_t seed = 42);

    // Mutates the context that is serialized into the prompt. The event under
    // review is never modified, so accuracy changes are attributable to what
    // surrounded it.
    ContaminatedContext apply(const SyntheticEvent& current_event,
                              const std::vector<SyntheticEvent>& context,
                              const std::vector<SyntheticEvent>& full_history,
                              const std::vector<ContaminationType>& types);
};
```

---

## 14. Freshness Contract and Flow Policy

### `titans/lanes/freshness.hpp`

`valid_until` bounds a latency budget. It does not bound whether advice is worth
anything, which depends on its age relative to the horizon of what it predicts.
These types make that age a declared contract.

```cpp
struct FreshnessPolicy {
    double max_age_fraction = 0.0;   // reject advice older than this x horizon; 0 = off
    double slo_p99_fraction = 1.0;   // SLO on OFFERED-age p99, as a fraction of horizon

    bool gate_enabled() const;
    Timestamp max_age_ns(Timestamp signal_horizon_ns) const;
    Timestamp slo_p99_ns(Timestamp signal_horizon_ns) const;
};

class FreshnessMonitor {
public:
    void record_offered(Timestamp age_ns);   // producer property; the SLO is declared on this
    void record_acted(Timestamp age_ns);     // bounded by the gate, so no SLO on it
    void record_gate_rejection();
    const bench::Histogram& offered() const;
    const bench::Histogram& acted() const;
    uint64_t gate_rejections() const;
    bool slo_met(const FreshnessPolicy& policy, Timestamp signal_horizon_ns) const;
};

class CadenceBudget {                // the slow lane's obligation to keep publishing
public:
    explicit CadenceBudget(Timestamp budget_ns = 0);
    void observe_publish(Timestamp market_time_ns);   // MARKET time, not wall time
    const bench::Histogram& intervals() const;
    uint64_t violations() const;
    uint64_t publishes() const;
    bool passed() const;
};
```

Fractions rather than durations, because tolerable age is a property of the
signal, not the machine. Offered and acted-on ages are kept apart on purpose: an
SLO on the acted-on distribution is met by construction.

### `titans/lanes/flow_policy.hpp`

The decision rule, as a pure function with no threads, clock or I/O. Four tools
share this one definition; two copies of a decision rule drift.

```cpp
struct FlowPolicyConfig {
    std::size_t window = 50;     // trailing trades
    double warn_above = 0.0;     // calibrated, never hardcoded
    bool contaminate = false;    // sign-flip and halve the input
};

struct FlowDecision {
    bool risk_off = false;
    std::int8_t direction = 0;   // +1 buy pressure, -1 sell pressure
    float confidence = 0.0f;
    double net = 0.0;            // pre-threshold, so a calibrator samples the same quantity
};

class FlowPolicy {
public:
    using Config = FlowPolicyConfig;
    using Decision = FlowDecision;
    explicit FlowPolicy(Config cfg = {});
    void observe(double signed_quantity);    // aggressor_sign * quantity
    bool warm() const;                       // window full; do not decide before
    Decision decide() const;                 // recomputes the sum: no float drift
    static float size_multiplier(const Decision& d);
    void set_warn_above(double v);
    void reset();
};

class FlowCalibrator {
public:
    explicit FlowCalibrator(std::size_t cap_per_feed = 200000);
    void add(double abs_net);
    void commit();                           // strided down to the cap
    std::size_t size() const;                // CHECK THIS before trusting quantile()
    double quantile(double q);               // 0 when empty -- which fires on everything
};
```

Where calibration samples come from is the whole question: `titans_lanes` draws
them from a prefix of the session it scores, `titans_walkforward` from earlier
days only.

---

## 15. Latency Instruments

### `titans/bench/histogram.hpp`

HdrHistogram layout: 256 linear sub-buckets per octave, 7424 counters, 58 KB,
allocated once. Bucket boundaries depend only on the value, so two runs of
different length compare bucket for bucket.

```cpp
class Histogram {
public:
    void record(uint64_t value);
    // Gil Tene's coordinated-omission correction. expected_interval == 0
    // disables it. Measured on this repo's tick-to-trade workload, it recovers
    // under 2% of the gap it exists to recover: see docs/LATENCY.md.
    void record_corrected(uint64_t value, uint64_t expected_interval);
    uint64_t percentile(double p) const;     // bucket UPPER bound; never reports low
    uint64_t count() const;
    uint64_t max() const;
    double mean() const;
    uint64_t count_at_or_above(uint64_t threshold) const;
    static constexpr double relative_error();  // 1/128
    void reset();
};
```

### `titans/bench/stage_trace.hpp`

N+1 boundary stamps for N stages instead of 2N bracketing reads. Half the probe
cost, and the stages partition the interval exactly, so stage means sum to the
end-to-end mean. Nested RAII scopes lose the time between them.

```cpp
enum class Stage : unsigned { Ingest = 0, Book, Signal, Risk, Order };
inline constexpr unsigned kStageCount = 5;

template <bool Instrumented>          // StageTrace<false> takes no stamps at all
struct StageTrace {
    uint64_t due = 0;                 // when the tick was SCHEDULED, in TSC ticks
    void open(uint64_t due_ticks);    // stamps[0]
    void mark(Stage s);               // stamps[i+1]
    uint64_t duration(unsigned stage) const;
    uint64_t service() const;         // handler work only
    uint64_t response() const;        // from `due`; carries queueing; clamps at 0
    uint64_t queueing() const;
};

class PipelineHistograms {
public:
    void fold(const StageTrace<true>& t, uint64_t expected_interval_ticks);
    const Histogram& stage(unsigned i) const;
    const Histogram& service() const;
    const Histogram& response() const;
    const Histogram& corrected() const;   // service() through record_corrected
    const Histogram& queueing() const;
    uint64_t count() const;
    double stage_mean_sum() const;        // equals service().mean(); asserted in tests
};

class LatencyFormatter {
public:
    LatencyFormatter(double ticks_per_ns, double noise_floor_ns);
    double resolvable_above_ns() const;   // 3 x floor
    bool is_resolvable(double ns) const;
    std::string cell(const Histogram& h, double p) const;  // "under floor" below the bar
    std::string mean_cell(const Histogram& h) const;
};
```

Only `response()` is tick-to-trade. On the committed run, service p99 is 1100.9 ns
and response p99 is 78.9 µs, 72× larger.

---

## 16. Out-of-Sample Evaluation

Everything that turns a count into a claim. `Rng` is written out by hand so a
seeded result reproduces across standard libraries.

### `titans/eval/metrics.hpp`

```cpp
double auc(const std::vector<double>& scores, const std::vector<bool>& labels);  // ties averaged

struct PolicyOutcome {
    std::uint64_t avoided_toxic, missed_toxic, forgone_benign, kept_benign;
    double tpr() const;
    double fpr() const;
    double informedness() const;   // TPR - FPR: zero for any policy that ignores the label
    double action_rate() const;
    bool degenerate() const;       // action rate 0 or 1: informedness is 0 by construction
};
```

### `titans/eval/bootstrap.hpp`

```cpp
class Rng {                                        // splitmix64 + Lemire reduction
public:
    explicit Rng(std::uint64_t seed);
    std::uint64_t next();
    std::uint64_t below(std::uint64_t bound);      // unbiased
};

inline constexpr std::size_t kMinSamplesForCI = 5;       // below: refused
inline constexpr std::size_t kUnderpoweredCI = 12;       // below: flagged
inline constexpr std::size_t kExactPermutationLimit = 20;

struct BootstrapCI {
    double point, lo, hi, level; std::size_t resamples, n;
    bool valid, underpowered; std::string refusal;
    bool excludes_zero() const;
};
BootstrapCI bootstrap_mean_ci(const std::vector<double>& x, double level = 0.95,
                              std::size_t resamples = 10000, std::uint64_t seed = 42);

struct PermutationTest {
    double observed_mean, p_value; std::size_t n; std::uint64_t assignments;
    bool exact, valid; std::string refusal;
};
// Exact over all 2^n sign flips for n <= 20; above that, sampled with the add-one
// estimator, so p is never exactly 0.
PermutationTest sign_flip_test(const std::vector<double>& diffs,
                               std::size_t samples = 20000, std::uint64_t seed = 42);
```

### `titans/eval/walk_forward.hpp`

```cpp
struct Fold {
    std::size_t test_day, train_days;
    Timestamp train_end_ms, test_start_ms;
    std::size_t calibration_samples;
    double warn_above;          PolicyOutcome out_of_sample;   // the honest arm
    double in_sample_warn_above; PolicyOutcome in_sample;      // the counterfactual
    bool causal() const;        // train_end_ms < test_start_ms
};

struct DayRun {
    PolicyOutcome outcome;
    std::vector<double> abs_net;
    std::vector<Timestamp> abs_net_ms;   // not index-aligned with trades: warm-up offset
};

// The decision scoring trade i is taken from a window that closed before i.
DayRun run_policy_over_day(const std::vector<context::AggTrade>& trades,
                           const std::vector<int8_t>& labels,
                           lanes::FlowPolicy::Config cfg, bool collect_abs_net);

struct EmbargoSplit { std::vector<double> body, tail; };
// Cuts on the sample's own timestamp, not a count: density varies 100x in a day.
EmbargoSplit split_by_embargo(const std::vector<double>& abs_net,
                              const std::vector<Timestamp>& abs_net_ms,
                              Timestamp day_end_ms, Timestamp embargo_ms);

std::string check_fold(const Fold& f);            // "" when sound; checked on timestamps
std::string day_label_from_path(const std::string& path);
```

### `titans/eval/change_point.hpp`

E-Divisive (Matteson & James 2014) plus a second, effect-size bar.

```cpp
inline constexpr std::size_t kMinSegment = 5;
inline constexpr std::size_t kMinSeriesForGate = 12;   // shorter series are refused

struct ChangePointConfig {
    std::size_t min_segment = 5; std::size_t permutations = 999;
    double alpha = 0.05; double effect_sigmas = 3.0; std::uint64_t seed = 42;
};
struct ChangePoint { std::size_t index; double statistic, p_value; std::size_t permutations; };

std::vector<ChangePoint> find_change_points(const std::vector<double>& s,
                                            ChangePointConfig cfg = {});
double robust_sigma(const std::vector<double>& residuals);           // 1.4826 x MAD
double residual_sigma(const std::vector<double>& s, const std::vector<ChangePoint>& cps);

struct Modality {
    bool bimodal; double low, high, minority_fraction, separation_sigmas, gap_pct, order_z;
    std::size_t runs; bool time_ordered;
};
// A Wald-Wolfowitz runs test on the labels IN ORIGINAL ORDER decides whether two
// clusters are interleaved modes or one step change. Without it, a planted
// regression reads as "bimodal" and the gate goes silent.
Modality assess_modality(const std::vector<double>& s, double min_separation_sigmas = 6.0,
                         double min_minority_fraction = 0.15, double max_order_z = -2.0);

struct GateResult {
    bool valid; std::string refusal;
    bool regressed, improved;
    std::size_t change_index; bool has_change; double p_value;
    double before, after, delta_pct, sigma, effect_sigmas;
    Modality modality; bool ungated;
    std::vector<ChangePoint> change_points;
};
// Fires only when a shift is significant AND larger than effect_sigmas x the
// series' own dispersion with its steps removed.
GateResult evaluate_gate(const std::vector<double>& s, ChangePointConfig cfg = {});
```

### `titans/eval/deflated.hpp`

```cpp
double normal_cdf(double z);
double normal_sf(double z);        // 0.5 * erfc(z / sqrt 2): the far tail never underflows to 0
double normal_quantile(double p);  // Acklam, refined by one Halley step
double expected_max_z(std::size_t trials);   // E[max of n standard normals]
double sidak_p(double p, std::size_t trials);
double sidak_level(double level, std::size_t trials);

struct Deflation {
    std::size_t trials; double observed, standard_error, expected_max_null;
    double deflated_z, deflated_p, adjusted_p; bool survives; std::string refusal;
    bool valid() const;
};
Deflation deflate(double observed, double standard_error, double raw_p,
                  std::size_t trials, double alpha = 0.05);
```

Best-of-20 on pure noise is called significant 65.2% of the time uncorrected and
0.8% after this correction (`tests/test_deflated.cpp`).

### `titans/eval/delivered.hpp`

```cpp
// First trade STRICTLY after `from` whose time is >= trades[from] + delay_ms.
std::size_t index_after_delay(const std::vector<context::AggTrade>& trades,
                              std::size_t from, std::int64_t delay_ms);

struct DeliveredOutcome {
    PolicyOutcome outcome;
    std::size_t unscorable = 0;   // landed past the end, or on an unlabelled trade
    std::size_t scored = 0;
    double scorable_fraction() const;
};
// Scores each decision against the trade current when it would have LANDED.
// At delay 0 it reproduces run_policy_over_day counter for counter (tested).
DeliveredOutcome run_policy_delivered(const std::vector<context::AggTrade>& trades,
                                      const std::vector<std::int8_t>& labels,
                                      lanes::FlowPolicy::Config cfg, std::int64_t delay_ms);

struct ContextGrowth {
    bool checked, truncated; std::size_t first_bad_arm;
    double overhead_tokens, tokens_per_unit, predicted_at_bad; std::string reason;
};
// Fits overhead + rate from the two SMALLEST arms and flags any later arm whose
// prompt fell short of the line. Finds large truncation, not its onset.
ContextGrowth check_context_growth(const std::vector<std::size_t>& context_units,
                                   const std::vector<double>& prompt_tokens,
                                   double min_ratio = 0.85);
```

---

## 17. Subset Selection

### `titans/opt/qubo.hpp`

`min −Σ rᵢzᵢ + λ Σ_{i<j} Sᵢⱼzᵢzⱼ + P(Σzᵢ − K)²`, taken unchanged from a
workshop formulation, with three solvers checked against each other.

```cpp
struct SubsetProblem {
    std::vector<double> relevance;
    std::vector<double> similarity;   // row-major n x n, symmetric, zero diagonal
    std::size_t k = 0;
    double lambda = 0.0;              // 0 => top-K by relevance, i.e. a sort
    double penalty = 4.0;             // never binds under swap moves
    std::size_t n() const;
    double sim(std::size_t i, std::size_t j) const;
};

class Qubo {                          // dense, symmetric, linear terms on the diagonal
public:
    explicit Qubo(std::size_t n);
    std::size_t n() const;
    double& at(std::size_t i, std::size_t j);
    double energy(const std::vector<std::uint8_t>& x) const;
};
Qubo build_subset_qubo(const SubsetProblem& p);

struct Solution {
    std::vector<std::uint8_t> x; double energy; std::size_t selected, moves_accepted;
    double solve_us;                  // a freshness cost on the slow lane, so reported
    bool valid; std::string refusal;
};

inline constexpr double kMaxExactCombinations = 5e7;
Solution solve_exact(const SubsetProblem& p);     // C(n,k) enumeration; refuses above the cap
Solution solve_greedy(const SubsetProblem& p);    // MMR

struct AnnealConfig { std::size_t sweeps = 200; double t_start = 1.0, t_end = 0.01; std::uint64_t seed = 42; };
// Moves by SWAPPING one selected item for one unselected, so |z| = K always holds.
Solution solve_annealing(const SubsetProblem& p, AnnealConfig cfg,
                         const std::vector<std::uint8_t>* warm = nullptr);

Solution select_recent(const SubsetProblem& p);                  // the baseline to beat
Solution select_random(const SubsetProblem& p, std::uint64_t seed);  // the control

double diversity_of(const SubsetProblem& p, const std::vector<std::uint8_t>& x);
double relevance_of(const SubsetProblem& p, const std::vector<std::uint8_t>& x);
```

Over 28 days, λ = 0 is the best method: selection beats recency by +0.0576
[+0.0323, +0.0827], and raising λ makes it monotonically worse. The measured gain
comes from keeping the large trades, not from the redundancy term. See
`docs/SUBSET.md`.
