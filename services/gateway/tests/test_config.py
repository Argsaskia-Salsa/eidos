import os
from unittest.mock import patch

from gateway.config import GatewayConfig


class TestGatewayConfig:
    def test_default_values(self):
        with patch.dict(os.environ, {}, clear=True):
            config = GatewayConfig()
            assert config.log_level == "INFO"
            assert config.circuit_breaker_failure_threshold == 5
            assert config.circuit_breaker_recovery_timeout == 60
            assert config.request_timeout == 30.0
            assert config.default_temperature == 0.3
            assert config.default_max_tokens == 2048

    def test_env_override(self):
        with patch.dict(
            os.environ,
            {
                "LOG_LEVEL": "DEBUG",
                "CIRCUIT_BREAKER_FAILURE_THRESHOLD": "3",
                "CIRCUIT_BREAKER_RECOVERY_TIMEOUT": "120",
                "REQUEST_TIMEOUT": "60.0",
                "DEFAULT_TEMPERATURE": "0.5",
                "DEFAULT_MAX_TOKENS": "4096",
                "OPENROUTER_API_KEY": "env-key",
                "LOCAL_LLM_URL": "http://localhost:8080",
            },
            clear=True,
        ):
            config = GatewayConfig()
            assert config.log_level == "DEBUG"
            assert config.circuit_breaker_failure_threshold == 3
            assert config.circuit_breaker_recovery_timeout == 120
            assert config.request_timeout == 60.0
            assert config.default_temperature == 0.5
            assert config.default_max_tokens == 4096
            assert config.openrouter_api_key == "env-key"
            assert config.local_llm_url == "http://localhost:8080"
