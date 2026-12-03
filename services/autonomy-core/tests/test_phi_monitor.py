"""
Tests for PhiMonitor - Exact Φ 3.0 computation.

Note: The current implementation uses a simplified heuristic for φ computation.
Full IIT 3.0 implementation with proper TPM and EMD is a follow-up task.
"""

import pytest
import numpy as np
import asyncio

from autonomy_core.phi_monitor import PhiMonitor, PhiCalculator, compute_exact_phi, PhiResult


class TestPhiCalculator:
    """Test PhiCalculator class with current heuristic implementation."""

    def test_disconnected_system(self):
        """Disconnected system should have Φ = 0."""
        coupling = np.zeros((5, 5))
        node_states = np.array([0.5, 0.5, 0.5, 0.5, 0.5])
        
        result = compute_exact_phi(coupling, node_states)
        
        assert result['phi'] == 0.0
        assert result['mice'] == []

    def test_feedforward_chain(self):
        """Feedforward chain should have Φ = 0 (no recurrent integration)."""
        coupling = np.zeros((5, 5))
        for i in range(4):
            coupling[i+1, i] = 1.0
        
        node_states = np.array([0.5, 0.5, 0.5, 0.5, 0.5])
        result = compute_exact_phi(coupling, node_states)
        
        assert result['phi'] == 0.0

    def test_phi_structure(self):
        """Result should have correct structure."""
        coupling = np.zeros((5, 5))
        for i in range(5):
            coupling[(i+1)%5, i] = 1.0
        
        node_states = np.array([0.7, 0.3, 0.8, 0.2, 0.6])
        result = compute_exact_phi(coupling, node_states)
        
        # Check structure
        assert 'phi' in result
        assert 'mice' in result
        assert 'computation_time_ms' in result
        assert 'subsets_evaluated' in result
        assert 'partitions_evaluated' in result
        assert isinstance(result['mice'], list)
        assert result['computation_time_ms'] >= 0
        assert result['subsets_evaluated'] == 26  # 31 subsets - 5 singletons
        assert result['partitions_evaluated'] > 0


class TestPhiMonitor:
    """Test PhiMonitor integration."""

    def test_phi_monitor_instantiation(self):
        """PhiMonitor can be instantiated."""
        monitor = PhiMonitor()
        assert monitor is not None
        assert hasattr(monitor, 'calculator')

    def test_compute_phi_returns_phi_result(self):
        """compute_phi returns PhiResult-like dict."""
        monitor = PhiMonitor()
        
        coupling = np.zeros((5, 5))
        for i in range(5):
            coupling[(i+1)%5, i] = 1.0
        
        node_states = np.array([0.7, 0.3, 0.8, 0.2, 0.6])
        
        result = asyncio.run(monitor.compute_phi(
            coupling_matrix=coupling,
            node_states=node_states,
        ))
        
        # Should return dict with PhiResult structure
        assert isinstance(result, dict)
        assert 'phi' in result
        assert 'mice' in result
        assert 'computation_time_ms' in result
        assert 'subsets_evaluated' in result
        assert 'partitions_evaluated' in result
        assert isinstance(result['phi'], float)
        assert isinstance(result['mice'], list)

    def test_phi_performance(self):
        """Φ computation should be under 10ms."""
        import time
        
        monitor = PhiMonitor()
        coupling = np.zeros((5, 5))
        for i in range(5):
            coupling[(i+1)%5, i] = 1.0
        node_states = np.array([0.7, 0.3, 0.8, 0.2, 0.6])
        
        start = time.perf_counter()
        for _ in range(10):
            asyncio.run(monitor.compute_phi(coupling, np.array([0.7, 0.3, 0.8, 0.2, 0.6])))
        elapsed = (time.perf_counter() - start) / 10 * 1000
        
        # Should be well under 10ms
        assert elapsed < 10, f"Φ computation too slow: {elapsed:.2f}ms"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])