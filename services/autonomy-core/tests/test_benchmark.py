"""
Tests for Benchmark Suite.
"""

import pytest
import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

from autonomy_core.benchmark import (
    BenchmarkConfig,
    BenchmarkResult,
    SystemBenchmarkReport,
    PhiMonitorBenchmarker,
    ShadowSimulatorBenchmarker,
    DreamCycleBenchmarker,
    StressTestRunner,
    BenchmarkSuite,
    run_benchmarks,
)


class TestBenchmarkConfig:
    """Tests for BenchmarkConfig."""
    
    def test_default_config(self):
        """Test default configuration values."""
        config = BenchmarkConfig()
        assert config.phi_iterations == 100
        assert config.phi_warmup_iterations == 10
        assert config.shadow_iterations == 50
        assert config.shadow_max_steps == 10
        assert config.dream_iterations == 20
        assert config.stress_concurrent_dreams == 5
        assert config.stress_duration_seconds == 60
        assert config.phi_target_ms == 10.0
        assert config.shadow_target_ms == 5000.0
        assert config.dream_target_ms == 30000.0


class TestBenchmarkResult:
    """Tests for BenchmarkResult."""
    
    def test_result_creation(self):
        """Test creating a benchmark result."""
        from datetime import datetime, UTC
        result = BenchmarkResult(
            name="Test",
            iterations=10,
            times_ms=[1.0, 2.0, 3.0, 4.0, 5.0] * 2,
            mean_ms=3.0,
            median_ms=3.0,
            p95_ms=4.8,
            p99_ms=5.0,
            std_ms=1.58,
            min_ms=1.0,
            max_ms=5.0,
            throughput_per_sec=333.33,
            meets_target=True,
            target_ms=10.0,
            timestamp=datetime.now(UTC),
        )
        assert result.name == "Test"
        assert result.iterations == 10
        assert result.meets_target is True


class TestPhiMonitorBenchmarker:
    """Tests for PhiMonitorBenchmarker."""
    
    @pytest.mark.asyncio
    async def test_run_benchmark(self):
        """Test PhiMonitor benchmark execution."""
        config = BenchmarkConfig(phi_iterations=5, phi_warmup_iterations=2)
        
        with patch('autonomy_core.phi_monitor.PhiMonitor') as mock_phi:
            mock_instance = AsyncMock()
            mock_instance.compute_phi.return_value = {"phi": 0.5, "mice": [], "computation_time_ms": 2.0}
            mock_phi.return_value = mock_instance
            
            benchmarker = PhiMonitorBenchmarker(config)
            result = await benchmarker.run_benchmark()
            
            assert isinstance(result, BenchmarkResult)
            assert result.name == "PhiMonitor"
            assert result.iterations == 5
            assert result.mean_ms > 0
            assert mock_instance.compute_phi.call_count == 7  # 2 warmup + 5 benchmark


class TestShadowSimulatorBenchmarker:
    """Tests for ShadowSimulatorBenchmarker."""
    
    @pytest.mark.asyncio
    async def test_run_benchmark(self):
        """Test ShadowSimulator benchmark execution."""
        config = BenchmarkConfig(shadow_iterations=3, shadow_max_steps=2)
        
        with patch('autonomy_core.simulation.shadow_simulator.ShadowSimulator') as mock_shadow:
            mock_instance = AsyncMock()
            mock_instance.run_counterfactual.return_value = {
                "trajectory": [{}],
                "terminated_reason": "completed",
                "llm_calls_made": 0
            }
            mock_shadow.return_value = mock_instance
            
            benchmarker = ShadowSimulatorBenchmarker(config)
            result = await benchmarker.run_benchmark()
            
            assert isinstance(result, BenchmarkResult)
            assert result.name == "ShadowSimulator"
            assert result.iterations == 3


class TestDreamCycleBenchmarker:
    """Tests for DreamCycleBenchmarker."""
    
    @pytest.mark.asyncio
    async def test_run_benchmark(self):
        """Test DreamCycle benchmark execution."""
        config = BenchmarkConfig(dream_iterations=2)
        
        with patch('identity.dream.DreamCycle') as mock_dream:
            mock_instance = AsyncMock()
            mock_instance.run_dream_cycle.return_value = MagicMock()
            mock_dream.return_value = mock_instance
            
            benchmarker = DreamCycleBenchmarker(config)
            result = await benchmarker.run_benchmark()
            
            assert isinstance(result, BenchmarkResult)
            assert result.name == "DreamCycle"
            assert result.iterations == 2


class TestStressTestRunner:
    """Tests for StressTestRunner."""
    
    @pytest.mark.asyncio
    async def test_run_stress_test(self):
        """Test stress test execution."""
        config = BenchmarkConfig(stress_concurrent_dreams=2, stress_duration_seconds=1)
        
        with patch('identity.dream.DreamCycle') as mock_dream:
            mock_instance = AsyncMock()
            mock_instance.run_dream_cycle.return_value = MagicMock()
            mock_dream.return_value = mock_instance
            
            runner = StressTestRunner(config)
            result = await runner.run_stress_test()
            
            assert isinstance(result, BenchmarkResult)
            assert result.name == "StressTest"
            assert result.iterations >= 0


class TestBenchmarkSuite:
    """Tests for BenchmarkSuite."""
    
    @pytest.mark.asyncio
    async def test_run_all_benchmarks(self):
        """Test running all benchmarks."""
        config = BenchmarkConfig(
            phi_iterations=3,
            phi_warmup_iterations=1,
            shadow_iterations=2,
            shadow_max_steps=1,
            dream_iterations=1,
        )
        
        with patch('autonomy_core.phi_monitor.PhiMonitor') as mock_phi, \
             patch('autonomy_core.simulation.shadow_simulator.ShadowSimulator') as mock_shadow, \
             patch('identity.dream.DreamCycle') as mock_dream:
            
            # Setup mocks
            mock_phi_instance = AsyncMock()
            mock_phi_instance.compute_phi.return_value = {"phi": 0.5, "mice": [], "computation_time_ms": 2.0}
            mock_phi.return_value = mock_phi_instance
            
            mock_shadow_instance = AsyncMock()
            mock_shadow_instance.run_counterfactual.return_value = {
                "trajectory": [{}],
                "terminated_reason": "completed",
                "llm_calls_made": 0
            }
            mock_shadow.return_value = mock_shadow_instance
            
            mock_dream_instance = AsyncMock()
            mock_dream_instance.run_dream_cycle.return_value = MagicMock()
            mock_dream.return_value = mock_dream_instance
            
            suite = BenchmarkSuite(config)
            report = await suite.run_all_benchmarks(include_stress=False)
            
            assert isinstance(report, SystemBenchmarkReport)
            assert report.phi_monitor is not None
            assert report.shadow_simulator is not None
            assert report.dream_cycle is not None
            assert report.stress_test is None
            assert isinstance(report.overall_pass, bool)
            assert len(report.recommendations) > 0


class TestRunBenchmarksFunction:
    """Tests for run_benchmarks convenience function."""
    
    @pytest.mark.asyncio
    async def test_run_benchmarks(self):
        """Test convenience function."""
        config = BenchmarkConfig(phi_iterations=2, phi_warmup_iterations=1)
        
        with patch('autonomy_core.benchmark.BenchmarkSuite') as mock_suite_class:
            mock_suite = AsyncMock()
            mock_report = MagicMock(spec=SystemBenchmarkReport)
            mock_suite.run_all_benchmarks.return_value = mock_report
            mock_suite_class.return_value = mock_suite
            
            report = await run_benchmarks(config, include_stress=False)
            
            assert report == mock_report
            mock_suite.run_all_benchmarks.assert_called_once_with(include_stress=False)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])