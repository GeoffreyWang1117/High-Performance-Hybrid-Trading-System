# Titans Troubleshooting Guide

Most of this file predates the fast/slow lane rebuild and is about the LLM
research framework. **Start with the section below**, which covers the tools
every current result comes from. The full failure-mode catalogue, with exit
codes, is `PROJECT_ENGINEERING_GUIDE.md` §15.

## Start here: the current tools

Diagnose in this order. Each step invalidates everything after it.

```bash
./build/tests/titans_tests     # 1. expect "Passed: 20, Failed: 0"
./build/titans_benchmark       # 2. must exit 0, or no timing on this host means anything
```

| Symptom | Cause | Fix |
|---|---|---|
| `titans_benchmark` exits non-zero | The harness failed its own calibration: no invariant TSC, a virtualised clocksource, or a non-x86-64 host | `grep -o 'constant_tsc\|nonstop_tsc' /proc/cpuinfo \| sort -u` must print both; `cat /sys/devices/system/clocksource/clocksource0/current_clocksource` should be `tsc` |
| `ctest` takes ~11 minutes | GoogleTest is installed, and `gtest_discover_tests` turns the suite's own stdout into 234 test entries that each re-run everything | Run `./build/tests/titans_tests` directly |
| `titans_dataset` exits 1 on a day you expected to pass | Almost always `--max-rows`. The drift correction is a sample mean, so a prefix leaks: aggressor-side AUC 0.5012 on a full day, 0.6979 on 20k rows | Audit the whole session. If a full session still fails, it genuinely leaks; 3 of the 28 committed days do |
| `titans_walkforward` exits 3 | A fold's training data reaches past its test day's first trade. Duplicate or overlapping days | Do not reorder arguments to "fix" it; days are sorted by timestamp on purpose. Remove the overlapping file |
| `titans_walkforward` exits 4 | The policy took the same action on every trade | Usually an empty calibrator (threshold 0) or an extreme `--quantile` |
| `titans_lanes --advisory decision` exits **0** | This is the failure. Shipping a decision must breach its freshness SLO (exit 5) | The freshness contract stopped being enforced; see `lanes/freshness.hpp` |
| `titans_regression` exits 6 on a series you just built | Probably the host: 20 back-to-back runs on a busy machine contain real level shifts | Gate against the committed baseline in `results/benchmark_history/local/` |
| `titans_context_cost` exits 4 | The serving stack truncated the prompt silently | Raise `--num-ctx` or lower `--contexts` |
| `titans_context_cost` or `titans_llm_experiment` exits 3 | The model answered the same thing regardless of input | Do not read the deltas. Use a more capable model |
| `timeout N ./build/titans_engine` never returns | The engine catches SIGTERM and does not exit | `timeout -k 2 N`, or `pkill -KILL -f titans_engine` |
| `git status` shows modified files under `results/` after `reproduce.sh` | `--with-data` and `--with-walkforward` still rewrite two tracked artifacts | Check the diff before committing; see `PROJECT_ENGINEERING_GUIDE.md` §21 |
| `reproduce.sh` prints `skip` for the figure gate | `generate_figures.py` cannot import on this host (usually `seaborn`) | Install it, or accept that this host cannot verify that refusal |

## Quick Diagnostics (LLM framework)

```bash
# Check LLM backends -- this REFUSES and exits 1 when none is reachable
./build/titans_llm_experiment --backend vllm --port 8000

# Check GPU availability
nvidia-smi
```

---

## Build Issues

### CMake Error: Could not find CUDA

**Problem:**
```
CMake Error: CUDA compiler not found
```

**Solutions:**

1. Install CUDA Toolkit:
```bash
# Ubuntu/Debian
sudo apt install nvidia-cuda-toolkit

# Or download from NVIDIA
wget https://developer.download.nvidia.com/compute/cuda/repos/...
```

2. Disable CUDA (CPU-only build):
```bash
cmake .. -DTITANS_ENABLE_CUDA=OFF
```

3. Set CUDA path:
```bash
export CUDA_HOME=/usr/local/cuda
export PATH=$CUDA_HOME/bin:$PATH
cmake ..
```

### Linker Error: undefined reference to pthread

**Problem:**
```
undefined reference to `pthread_create`
```

**Solution:**
```bash
cmake .. -DCMAKE_CXX_FLAGS="-pthread"
# Or ensure Threads::Threads is linked
```

### Compiler Error: C++20 features not supported

**Problem:**
```
error: 'std::format' was not declared
```

**Solution:**
```bash
# Use GCC 10+ or Clang 10+
export CXX=g++-11
cmake ..

# Or install newer compiler
sudo apt install g++-11
```

---

## Runtime Issues

### Ollama Not Available

**Problem:**
```
✗ No LLM backend available!
```

**Solutions:**

1. Start Ollama:
```bash
ollama serve
```

2. Check if running:
```bash
curl http://localhost:11434/api/tags
```

3. Pull a model:
```bash
ollama pull llama3.1:8b
```

4. Check port:
```cpp
OllamaConfig config;
config.port = 11434;  // Default port
```

### vLLM Connection Refused

**Problem:**
```
HTTP error: Connection refused
```

**Solutions:**

1. Start vLLM server:
```bash
python -m vllm.entrypoints.openai.api_server \
    --model meta-llama/Llama-3.1-8B-Instruct \
    --port 8000
```

2. Check binding:
```bash
netstat -tlnp | grep 8000
```

3. Update config:
```cpp
VLLMConfig config;
config.host = "0.0.0.0";  // If running in container
config.port = 8000;
```

### LLM Timeout

**Problem:**
```
Receive timeout
```

**Solutions:**

1. Increase timeout:
```cpp
OllamaConfig config;
config.timeout_ms = 300000;  // 5 minutes
```

2. Use smaller model:
```bash
ollama pull llama3.1:8b  # Instead of 70b
```

3. Check GPU memory:
```bash
nvidia-smi
# If OOM, use quantized model
ollama pull llama3.1:8b-q4_0
```

### JSON Parse Error

**Problem:**
```
Failed to parse JSON response
```

**Solutions:**

1. Read the raw response. `titans_llm_experiment` stores every one in its
   results JSON:
```bash
python3 -c "import json,sys; d=json.load(open(sys.argv[1])); \
  [print(t['parse_ok'], t['raw'][:200]) for t in d['arms'][0]['trials'][:5]]" \
  results/llm/<your run>.json
```
   There is no log level to raise: `core/debug.hpp`'s `Logger` is not wired into
   any binary.

3. Request JSON format:
```cpp
request.response_format = "json";
```

---

## GPU Issues

### nvidia-smi Not Found

**Problem:**
```
nvidia-smi: command not found
```

**Solutions:**

1. Install NVIDIA driver:
```bash
ubuntu-drivers autoinstall
# Or
sudo apt install nvidia-driver-535
```

2. Reboot:
```bash
sudo reboot
```

3. Verify:
```bash
nvidia-smi
```

### CUDA Out of Memory

**Problem:**
```
CUDA error: out of memory
```

**Solutions:**

1. Check current usage:
```bash
nvidia-smi
```

2. Kill other processes:
```bash
fuser -v /dev/nvidia*
kill <pid>
```

3. Use smaller batch size:
```cpp
config.batch_size = 4;  // Reduce from 16
```

4. Use quantized model:
```bash
ollama pull llama3.1:8b-q4_0  # 4-bit quantization
```

### GPU Not Detected in Code

**Problem:**
```cpp
GPUQuery::is_nvidia_available()  // returns false
```

**Solutions:**

1. Check permissions:
```bash
ls -la /dev/nvidia*
sudo usermod -aG video $USER
# Log out and back in
```

2. Check nvidia-smi works:
```bash
nvidia-smi --query-gpu=name --format=csv
```

3. Check library path:
```bash
export LD_LIBRARY_PATH=/usr/local/cuda/lib64:$LD_LIBRARY_PATH
```

---

## Experiment Issues

### Low Accuracy

**Symptoms:**
- Accuracy below 60%
- High contamination delta

**Diagnosis:**
Every trial is already in the results JSON, prediction and truth side by side
(`arms[].trials[]` carries `truth`, `pred`, `confidence`, `parse_ok`, `raw`).
Check `majority_share` on each arm first: at or above 0.95 the model is
answering the same thing regardless of input, and **no delta is interpretable**.
Two models have already failed exactly this way; see `results/llm/`.

**Solutions:**

1. Verify ground truth:
```cpp
// Check anomaly rate
int anomalies = 0;
for (const auto& e : events) {
    if (e.is_anomaly) anomalies++;
}
LOG_INFO(LogCategory::Experiment,
    "Anomaly rate: " + std::to_string(100.0 * anomalies / events.size()) + "%");
```

2. Reduce contamination:
```cpp
config.contamination_rate = 0.05;  // Start low
```

3. Check context method:
```cpp
// Try without context
config.method = ContextMethod::NoHistory;
```

### Results Not Reproducible

**Symptoms:**
- Different results on each run
- Variance higher than expected

**Solutions:**

1. Fix random seed:
```cpp
config.seed = 42;  // Fixed seed
```

2. Check all random sources:
```cpp
// Model temperature
request.temperature = 0.0;  // Deterministic

// Injector seed
ContaminationInjector injector(config.seed);
```

3. Multiple runs:
```cpp
grid_config.seeds_per_config = 10;  // More samples
```

### Experiment Hangs

**Symptoms:**
- Progress stops
- No error message

**Diagnosis:**
```cpp
// Add timeout
config.timeout_ms = 60000;  // 1 minute

// Add progress logging
LOG_INFO(LogCategory::Experiment,
    "Processing event " + std::to_string(i) + "/" + std::to_string(n));
```

**Solutions:**

1. Check LLM backend:
```bash
curl http://localhost:11434/api/tags
```

2. Reduce workload:
```cpp
config.num_events = 100;  // Start small
```

3. Add watchdog:
```cpp
std::thread watchdog([&]() {
    std::this_thread::sleep_for(std::chrono::minutes(10));
    if (still_running) {
        LOG_ERROR(LogCategory::Experiment, "Watchdog timeout!");
        std::abort();
    }
});
```

---

## Performance Issues

### Slow Experiments

**Symptoms:**
- < 1 event/second
- High latency

**Diagnosis:**
```cpp
TITANS_PROFILE_FUNCTION();
// Check profiler report
Profiler::instance().print_report();
```

**Solutions:**

1. Use faster model:
```cpp
request.model = "llama3.1:8b";  // Not 70b
```

2. Reduce context:
```cpp
config.method = ContextMethod::FixedWindow;
// Or reduce window size
FixedWindowContext ctx(50);  // Not 100
```

3. Batch requests:
```cpp
auto responses = backend->complete_batch(requests, 4);
```

4. Parallel workers:
```cpp
LocalDistributedRunner runner(8);  // More workers
```

### High Memory Usage

**Symptoms:**
- Memory grows over time
- OOM errors

**Diagnosis:**
Use the AddressSanitizer build CI runs; `core/debug.hpp`'s `MemoryTracker` is
not wired into any binary.
```bash
cmake -B build-asan -DCMAKE_BUILD_TYPE=RelWithDebInfo -DTITANS_ENABLE_CUDA=OFF \
      -DCMAKE_CXX_FLAGS="-fsanitize=address,undefined -fno-omit-frame-pointer -g -O1"
cmake --build build-asan -j"$(nproc)" && ./build-asan/tests/titans_tests
```

**Solutions:**

1. Track allocations:
```cpp
TITANS_TRACK_ALLOC("history", history.size() * sizeof(Event));
```

2. Clear history:
```cpp
if (history.size() > 10000) {
    history.erase(history.begin(), history.begin() + 5000);
}
```

3. Use selective forgetting:
```cpp
ForgettingCriteria criteria;
criteria.max_age = 60000000000LL;  // 60 seconds
auto retained = forgetter.apply(history, now, criteria);
```

---

## Network Issues

### HTTP Connection Failed

**Problem:**
```
Connection failed: Connection refused
```

**Solutions:**

1. Check service is running:
```bash
curl -v http://localhost:11434/
```

2. Check firewall:
```bash
sudo ufw status
sudo ufw allow 11434
```

3. Check binding:
```bash
# In Ollama
OLLAMA_HOST=0.0.0.0 ollama serve
```

### DNS Resolution Failed

**Problem:**
```
DNS resolution failed: Name or service not known
```

**Solutions:**

1. Use IP address:
```cpp
config.host = "127.0.0.1";  // Instead of "localhost"
```

2. Check DNS:
```bash
nslookup localhost
cat /etc/hosts
```

---

## Data Issues

### Data File Not Found

**Problem:**
```
Failed to open: data/lobster.csv
```

**Solutions:**

1. Check path:
```cpp
// Use absolute path
source->open("/absolute/path/to/data.csv");
```

2. Check permissions:
```bash
ls -la data/
chmod 644 data/*.csv
```

### Invalid Data Format

**Problem:**
```
Parse error at line 42
```

**Solutions:**

1. Check file format:
```bash
head -5 data/file.csv
```

2. Check encoding:
```bash
file data/file.csv
# Convert if needed
iconv -f ISO-8859-1 -t UTF-8 file.csv > file_utf8.csv
```

3. Check line endings:
```bash
cat -A data/file.csv | head
# Convert DOS to Unix
dos2unix data/file.csv
```

---

## Getting Help

1. **Capture the tool's own output and exit code.** There is no log file; each
   tool reports to stdout, and its exit code is semantic.
```bash
./build/<tool> <args> > run.txt 2>&1; echo "exit $?" >> run.txt
```

2. **Collect system info:**
```bash
uname -a
nvidia-smi
cmake --version
g++ --version
```

3. **Create minimal reproduction:**
```cpp
// Simplest failing case
int main() {
    auto backend = LLMBackendFactory::create_ollama();
    std::cout << backend->is_available() << std::endl;
    return 0;
}
```

4. **Open an issue** using the template that fits. If a number in a document
   disagrees with a file under `results/`, use the *result discrepancy* template:
   that is the class of defect this repository has shipped most often.
