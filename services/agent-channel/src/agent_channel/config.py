from pydantic_settings import BaseSettings
from typing import Optional

class AgentChannelConfig(BaseSettings):
    port: int = 8769
    host: str = "0.0.0.0"
    log_level: str = "INFO"
    
    class Config:
        env_prefix = "AGENT_CHANNEL_"
        env_file = ".env"

config = AgentChannelConfig()
