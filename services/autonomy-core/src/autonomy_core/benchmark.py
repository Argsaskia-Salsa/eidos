"""
Dream Cycle v2 Benchmarking & Optimization Suite

Phase 5: Performance benchmarking, optimization, and production hardening.
"""

import asyncio
import logging
import statistics
import time
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any, Optional

import numpy as np

logger = logging.getLogger(__name__)


@dataclass
class BenchmarkConfig:
    """Configuration for benchmarking."""
    # PhiMonitor benchmarks
    phi_iterations: int = 100
    phi_warmup_iterations: int = 10
    
    # ShadowSimulator benchmarks
    shadow_iterations: int = 50
    shadow_max_steps: int = 10
    
    # Dream Cycle benchmarks
    dream_iterations: int = 20
    
    # Stress test
    stress_concurrent_dreams: int = 5
    stress_duration_seconds: int = 60
    
    # Target thresholds (ms)
    phi_target_ms: float = 10.0
    shadow_target_ms: float = 5000.0  # 5 seconds for counterfactual
    dream_target_ms: float = 30000.0  # 30 seconds for full cycle


@dataclass
class BenchmarkResult:
    """Single benchmark measurement."""
    name: str
    iterations: int
    times_ms: list[float]
    mean_ms: float
    median_ms: float
    p95_ms: float
    p99_ms: float
    std_ms: float
    min_ms: float
    max_ms: float
    throughput_per_sec: float
    meets_target: bool
    target_ms: float
    timestamp: datetime


@dataclass
class SystemBenchmarkReport:
    """Complete system benchmark report."""
    phi_monitor: BenchmarkResult
    shadow_simulator: BenchmarkResult
    dream_cycle: BenchmarkResult
    stress_test: Optional[BenchmarkResult]
    overall_pass: bool
    generated_at: datetime
    recommendations: list[str]


class PhiMonitorBenchmarker:
    """Benchmarks PhiMonitor performance."""
    
    def __init__(self, config: BenchmarkConfig):
        self.config = config
        
        # Import here to avoid circular imports
        from autonomy_core.phi_monitor import PhiMonitor
        self.phi_monitor = PhiMonitor()
    
    def generate_test_matrices(self, n: int = 5) -> tuple[np.ndarray, np.ndarray]:
        """Generate random test coupling matrix and node states."""
        # Random symmetric coupling matrix
        coupling = np.random.rand(n, n) * 0.5
        coupling = (coupling + coupling.T) / 2
        np.fill_diagonal(coupling, 0)
        
        # Random node states
        node_states = np.random.rand(n)
        
        return coupling, node_states
    
    async def run_benchmark(self) -> BenchmarkResult:
        """Run PhiMonitor benchmark."""
        logger.info(f"Starting PhiMonitor benchmark ({self.config.phi_iterations} iterations)...")
        
        # Warmup
        for _ in range(self.config.phi_warmup_iterations):
            coupling, node_states = self.generate_test_matrices()
            await self.phi_monitor.compute_phi(coupling, node_states)
        
        # Actual benchmark
        times = []
        for i in range(self.config.phi_iterations):
            coupling, node_states = self.generate_test_matrices()
            
            start = time.perf_counter()
            result = await self.phi_monitor.compute_phi(coupling, node_states)
            elapsed = (time.perf_counter() - start) * 1000
            
            times.append(elapsed)
            
            if (i + 1) % 20 == 0:
                logger.debug(f"  PhiMonitor: {i + 1}/{self.config.phi_iterations} completed")
        
        return self._create_result("PhiMonitor", times, self.config.phi_target_ms)
    
    def _create_result(self, name: str, times: list[float], target_ms: float) -> BenchmarkResult:
        mean_ms = statistics.mean(times)
        median_ms = statistics.median(times)
        p95_ms = np.percentile(times, 95)
        p99_ms = np.percentile(times, 99)
        std_ms = statistics.stdev(times) if len(times) > 1 else 0
        min_ms = min(times)
        max_ms = max(times)
        throughput = 1000 / mean_ms if mean_ms > 0 else 0
        
        return BenchmarkResult(
            name=name,
            iterations=len(times),
            times_ms=times,
            mean_ms=mean_ms,
            median_ms=median_ms,
            p95_ms=p95_ms,
            p99_ms=p99_ms,
            std_ms=std_ms,
            min_ms=min_ms,
            max_ms=max_ms,
            throughput_per_sec=throughput,
            meets_target=bool(p95_ms <= target_ms),  # P95 should meet target
            target_ms=target_ms,
            timestamp=datetime.now(UTC),
        )


class ShadowSimulatorBenchmarker:
    """Benchmarks ShadowSimulator performance."""
    
    def __init__(self, config: BenchmarkConfig):
        self.config = config
        
        from autonomy_core.simulation.shadow_simulator import ShadowSimulator, SimulationConfig
        self.shadow_simulator = ShadowSimulator(SimulationConfig())
    
    def generate_test_state(self) -> dict:
        """Generate test initial state."""
        return {
            "prers_scores": {
                "architectural_clarity": np.random.rand(),
                "risk_calibration": np.random.rand(),
                "long_term_coherence": np.random.rand(),
                "exploratory_A_W": np.random.rand(),
                "tactical_A_W": np.random.rand(),
                "ethical_A_O": np.random.rand(),
                "pattern_A_W": np.random.rand(),
            },
            "active_couplings": {
                "tactical_A_W": np.random.rand(),
                "ethical_A_O": np.random.rand(),
                "exploratory_A_W": np.random.rand(),
            },
            "valence": np.random.uniform(-1, 1),
            "arousal": np.random.rand(),
        }
    
    def generate_perturbation(self) -> dict:
        """Generate test perturbation."""
        return {
            "voice_activation": {v: np.random.choice([True, False]) for v in ["tatsuya", "miyuki", "erika", "mikihiko", "pixie"]},
            "prers_shifts": {k: np.random.uniform(-0.2, 0.2) for k in ["exploratory_A_W", "tactical_A_W"]},
        }
    
    async def run_benchmark(self) -> BenchmarkResult:
        """Run ShadowSimulator benchmark."""
        logger.info(f"Starting ShadowSimulator benchmark ({self.config.shadow_iterations} iterations)...")
        
        times = []
        for i in range(self.config.shadow_iterations):
            initial_state = self.generate_test_state()
            perturbation = self.generate_perturbation()
            
            start = time.perf_counter()
            result = await self.shadow_simulator.run_counterfactual(
                initial_state=initial_state,
                perturbation=perturbation,
                max_steps=self.config.shadow_max_steps,
            )
            elapsed = (time.perf_counter() - start) * 1000
            
            times.append(elapsed)
            
            if (i + 1) % 10 == 0:
                logger.debug(f"  ShadowSimulator: {i + 1}/{self.config.shadow_iterations} completed")
        
        return self._create_result("ShadowSimulator", times, self.config.shadow_target_ms)
    
    def _create_result(self, name: str, times: list[float], target_ms: float) -> BenchmarkResult:
        mean_ms = statistics.mean(times)
        median_ms = statistics.median(times)
        p95_ms = np.percentile(times, 95)
        p99_ms = np.percentile(times, 99)
        std_ms = statistics.stdev(times) if len(times) > 1 else 0
        min_ms = min(times)
        max_ms = max(times)
        throughput = 1000 / mean_ms if mean_ms > 0 else 0
        
        return BenchmarkResult(
            name=name,
            iterations=len(times),
            times_ms=times,
            mean_ms=mean_ms,
            median_ms=median_ms,
            p95_ms=p95_ms,
            p99_ms=p99_ms,
            std_ms=std_ms,
            min_ms=min_ms,
            max_ms=max_ms,
            throughput_per_sec=throughput,
            meets_target=bool(p95_ms <= target_ms),
            target_ms=target_ms,
            timestamp=datetime.now(UTC),
        )


class DreamCycleBenchmarker:
    """Benchmarks full Dream Cycle v2."""
    
    def __init__(self, config: BenchmarkConfig):
        self.config = config
        
        from identity.dream import DreamCycle
        from identity.config import IdentityConfig
        self.dream_cycle = DreamCycle(IdentityConfig())
    
    async def run_benchmark(self) -> BenchmarkResult:
        """Run Dream Cycle benchmark."""
        logger.info(f"Starting Dream Cycle benchmark ({self.config.dream_iterations} iterations)...")
        
        times = []
        for i in range(self.config.dream_iterations):
            start = time.perf_counter()
            try:
                result = await self.dream_cycle.run_dream_cycle()
            except Exception as e:
                logger.warning(f"Dream cycle {i} failed: {e}")
            elapsed = (time.perf_counter() - start) * 1000
            
            times.append(elapsed)
            
            logger.debug(f"  DreamCycle: {i + 1}/{self.config.dream_iterations} completed ({elapsed:.1f}ms)")
        
        return self._create_result("DreamCycle", times, self.config.dream_target_ms)
    
    def _create_result(self, name: str, times: list[float], target_ms: float) -> BenchmarkResult:
        mean_ms = statistics.mean(times)
        median_ms = statistics.median(times)
        p95_ms = np.percentile(times, 95)
        p99_ms = np.percentile(times, 99)
        std_ms = statistics.stdev(times) if len(times) > 1 else 0
        min_ms = min(times)
        max_ms = max(times)
        throughput = 1000 / mean_ms if mean_ms > 0 else 0
        
        return BenchmarkResult(
            name=name,
            iterations=len(times),
            times_ms=times,
            mean_ms=mean_ms,
            median_ms=median_ms,
            p95_ms=p95_ms,
            p99_ms=p99_ms,
            std_ms=std_ms,
            min_ms=min_ms,
            max_ms=max_ms,
            throughput_per_sec=throughput,
            meets_target=bool(p95_ms <= target_ms),
            target_ms=target_ms,
            timestamp=datetime.now(UTC),
        )


class StressTestRunner:
    """Runs concurrent stress tests."""
    
    def __init__(self, config: BenchmarkConfig):
        self.config = config
        
        from identity.dream import DreamCycle
        from identity.config import IdentityConfig
        self.dream_cycle_factory = lambda: DreamCycle(IdentityConfig())
    
    async def run_stress_test(self) -> BenchmarkResult:
        """Run concurrent dream cycles stress test."""
        logger.info(f"Starting stress test ({self.config.stress_concurrent_dreams} concurrent, {self.config.stress_duration_seconds}s)...")
        
        async def run_dream_cycles(duration: float, results: list):
            """Run dream cycles for specified duration."""
            dream = self.dream_cycle_factory()
            start_time = time.time()
            count = 0
            
            while time.time() - start_time < duration:
                cycle_start = time.perf_counter()
                try:
                    await dream.run_dream_cycle()
                    count += 1
                except Exception as e:
                    logger.debug(f"Stress test cycle failed: {e}")
                elapsed = (time.perf_counter() - cycle_start) * 1000
                results.append(elapsed)
                
                # Small delay to prevent overwhelming
                await asyncio.sleep(0.01)
            
            return count
        
        all_times = []
        tasks = [
            run_dream_cycles(self.config.stress_duration_seconds, all_times)
            for _ in range(self.config.stress_concurrent_dreams)
        ]
        
        start = time.perf_counter()
        counts = await asyncio.gather(*tasks)
        total_time = (time.perf_counter() - start) * 1000
        
        total_cycles = sum(counts)
        logger.info(f"Stress test completed: {total_cycles} cycles in {total_time:.1f}ms across {self.config.stress_concurrent_dreams} workers")
        
        if not all_times:
            return BenchmarkResult(
                name="StressTest",
                iterations=0,
                times_ms=[],
                mean_ms=0, median_ms=0, p95_ms=0, p99_ms=0, std_ms=0,
                min_ms=0, max_ms=0, throughput_per_sec=0,
                meets_target=False, target_ms=0,
                timestamp=datetime.now(UTC),
            )
        
        mean_ms = statistics.mean(all_times)
        median_ms = statistics.median(all_times)
        p95_ms = np.percentile(all_times, 95)
        p99_ms = np.percentile(all_times, 99)
        std_ms = statistics.stdev(all_times) if len(all_times) > 1 else 0
        min_ms = min(all_times)
        max_ms = max(all_times)
        throughput = total_cycles / (total_time / 1000) if total_time > 0 else 0
        
        # Stress test passes if no errors and reasonable throughput
        meets_target = len(all_times) == total_cycles and throughput > 0.1
        
        return BenchmarkResult(
            name="StressTest",
            iterations=len(all_times),
            times_ms=all_times,
            mean_ms=mean_ms,
            median_ms=median_ms,
            p95_ms=p95_ms,
            p99_ms=p99_ms,
            std_ms=std_ms,
            min_ms=min_ms,
            max_ms=max_ms,
            throughput_per_sec=throughput,
            meets_target=meets_target,
            target_ms=0,  # No specific target for stress test
            timestamp=datetime.now(UTC),
        )


class BenchmarkSuite:
    """Orchestrates all benchmarks."""
    
    def __init__(self, config: Optional[BenchmarkConfig] = None) -> None:
        self.config = config or BenchmarkConfig()
        self.phi_benchmarker = PhiMonitorBenchmarker(self.config)
        self.shadow_benchmarker = ShadowSimulatorBenchmarker(self.config)
        self.dream_benchmarker = DreamCycleBenchmarker(self.config)
        self.stress_runner = StressTestRunner(self.config)
    
    async def run_all_benchmarks(self, include_stress: bool = True) -> SystemBenchmarkReport:
        """Run complete benchmark suite."""
        logger.info("=== Starting Full Benchmark Suite ===")
        
        # Run benchmarks
        phi_result = await self.phi_benchmarker.run_benchmark()
        shadow_result = await self.shadow_benchmarker.run_benchmark()
        dream_result = await self.dream_benchmarker.run_benchmark()
        
        stress_result = None
        if include_stress:
            stress_result = await self.stress_runner.run_stress_test()
        
        # Overall pass
        overall_pass = (
            phi_result.meets_target and
            shadow_result.meets_target and
            dream_result.meets_target and
            (stress_result is None or stress_result.meets_target)
        )
        
        # Generate recommendations
        recommendations = self._generate_recommendations(
            phi_result, shadow_result, dream_result, stress_result, overall_pass
        )
        
        return SystemBenchmarkReport(
            phi_monitor=phi_result,
            shadow_simulator=shadow_result,
            dream_cycle=dream_result,
            stress_test=stress_result,
            overall_pass=overall_pass,
            generated_at=datetime.now(UTC),
            recommendations=recommendations,
        )
    
    def _generate_recommendations(
        self,
        phi: BenchmarkResult,
        shadow: BenchmarkResult,
        dream: BenchmarkResult,
        stress: Optional[BenchmarkResult],
        overall_pass: bool,
    ) -> list[str]:
        """Generate optimization recommendations."""
        recs = []
        
        if not phi.meets_target:
            recs.append(
                f"PhiMonitor P95 ({phi.p95_ms:.1f}ms) exceeds target ({phi.target_ms}ms). "
                f"Consider: caching partitions, numba JIT, or reducing precision."
            )
        else:
            recs.append(f"PhiMonitor: OK (P95={phi.p95_ms:.1f}ms, target={phi.target_ms}ms)")
        
        if not shadow.meets_target:
            recs.append(
                f"ShadowSimulator P95 ({shadow.p95_ms:.1f}ms) exceeds target ({shadow.target_ms}ms). "
                f"Consider: reducing max_steps, optimizing LLM mock, parallel execution."
            )
        else:
            recs.append(f"ShadowSimulator: OK (P95={shadow.p95_ms:.1f}ms, target={shadow.target_ms}ms)")
        
        if not dream.meets_target:
            recs.append(
                f"DreamCycle P95 ({dream.p95_ms:.1f}ms) exceeds target ({dream.target_ms}ms). "
                f"Consider: async hindsight calls, parallel phase execution, caching."
            )
        else:
            recs.append(f"DreamCycle: OK (P95={dream.p95_ms:.1f}ms, target={dream.target_ms}ms)")
        
        if stress and not stress.meets_target:
            recs.append(f"StressTest: FAILED - throughput={stress.throughput_per_sec:.2f}/s")
        elif stress:
            recs.append(f"StressTest: OK - throughput={stress.throughput_per_sec:.2f} cycles/s")
        
        if overall_pass:
            recs.insert(0, "✅ ALL BENCHMARKS PASSED - System meets performance targets")
        else:
            recs.insert(0, "❌ SOME BENCHMARKS FAILED - Review recommendations above")
        
        return recs


async def run_benchmarks(config: Optional[BenchmarkConfig] = None, include_stress: bool = True) -> SystemBenchmarkReport:
    """Convenience function to run all benchmarks."""
    suite = BenchmarkSuite(config)
    return await suite.run_all_benchmarks(include_stress=include_stress)


def print_report(report: SystemBenchmarkReport) -> None:
    """Pretty print benchmark report."""
    print("\n" + "=" * 60)
    print("SYSTEM BENCHMARK REPORT")
    print("=" * 60)
    print(f"Generated: {report.generated_at.isoformat()}")
    print(f"Overall: {'✅ PASS' if report.overall_pass else '❌ FAIL'}")
    print()
    
    for name, result in [
        ("PhiMonitor", report.phi_monitor),
        ("ShadowSimulator", report.shadow_simulator),
        ("DreamCycle", report.dream_cycle),
        ("StressTest", report.stress_test),
    ]:
        if result is None:
            print(f"{name}: SKIPPED")
            continue
        
        status = "✅" if result.meets_target else "❌"
        print(f"{name} {status}")
        print(f"  Iterations: {result.iterations}")
        print(f"  Mean: {result.mean_ms:.2f}ms | Median: {result.median_ms:.2f}ms")
        print(f"  P95: {result.p95_ms:.2f}ms | P99: {result.p99_ms:.2f}ms")
        print(f"  Std: {result.std_ms:.2f}ms | Range: {result.min_ms:.2f}-{result.max_ms:.2f}ms")
        print(f"  Throughput: {result.throughput_per_sec:.2f}/sec")
        print(f"  Target: {result.target_ms:.1f}ms")
        print()
    
    print("RECOMMENDATIONS:")
    for rec in report.recommendations:
        print(f"  {rec}")
    print("=" * 60)


if __name__ == "__main__":
    async def main():
        config = BenchmarkConfig(
            phi_iterations=50,
            shadow_iterations=20,
            dream_iterations=10,
        )
        report = await run_benchmarks(config, include_stress=False)
        print_report(report)
    
    asyncio.run(main())