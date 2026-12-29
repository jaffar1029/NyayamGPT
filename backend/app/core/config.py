"""
NyayamGPT - Core Configuration Module
=====================================
Centralized configuration management using Pydantic Settings.
All environment variables and application settings are defined here.
"""

from functools import lru_cache
from typing import Literal

from pydantic import Field, AliasChoices
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """
    Application settings loaded from environment variables.
    
    Attributes:
        app_name: Name of the application
        app_version: Current version of the application
        debug: Enable debug mode
        environment: Deployment environment (development, staging, production)
        
        # API Keys
        groq_api_key: Groq API key for LLM operations
        
        # Database
        database_url: PostgreSQL or SQLite connection string
        
        # Vector Store
        vector_db_path: Path to the vector database storage
        vector_store_type: Type of vector store (chroma or faiss)
        
        # Embedding Model
        embedding_model: HuggingFace embedding model name
        
        # Server
        host: Server host address
        port: Server port number
        
        # CORS
        cors_origins: Allowed CORS origins
        
        # RAG Settings
        retrieval_top_k: Number of documents to retrieve
        max_validation_attempts: Maximum validation loop iterations
    """
    
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        hide_input_in_errors=True,
        extra="ignore"
    )
    
    # Application
    app_name: str = Field(default="NyayamGPT", description="Application name")
    app_version: str = Field(default="2.0.0", description="Application version")
    debug: bool = Field(default=False, description="Debug mode")
    environment: Literal["development", "staging", "production"] = Field(
        default="development", 
        description="Deployment environment"
    )
    
    # Only explicitly enabled providers receive prompts.
    llm_provider: Literal["groq", "gemini"] = "groq"
    llm_fallback_provider: Literal["none", "gemini"] = "none"
    llm_timeout_seconds: float = Field(default=30, gt=0, le=120)
    llm_max_tokens: int = Field(default=2048, ge=256, le=8192)
    llm_temperature: float = Field(default=0.1, ge=0, le=2)
    llm_context_chars: int = Field(default=10000, ge=2000, le=30000)
    groq_api_key: str = Field(default="", repr=False)
    groq_model: str = Field(default="openai/gpt-oss-120b", min_length=1)
    gemini_api_key: str = Field(default="", repr=False,
        validation_alias=AliasChoices("GEMINI_API_KEY", "GOOGLE_API_KEY"))
    gemini_model: str = Field(default="gemini-3.1-flash-lite", min_length=1)

    @property
    def llm_models(self) -> dict[str, str]:
        models = {self.llm_provider: self.groq_model if self.llm_provider == "groq" else self.gemini_model}
        if self.llm_fallback_provider == "gemini":
            models["gemini"] = self.gemini_model
        return models

    indian_kanoon_token: str = Field(
        repr=False,
        default="",
        description="Indian Kanoon API token for legal document search"
    )
    
    # JWT / Authentication
    jwt_secret_key: str = Field(
        repr=False,
        default="your-super-secret-key-change-in-production",
        description="Secret key for JWT token signing"
    )
    jwt_algorithm: str = Field(
        default="HS256",
        description="Algorithm for JWT token signing"
    )
    access_token_expire_minutes: int = Field(
        default=30,
        description="Access token expiration time in minutes"
    )
    refresh_token_expire_days: int = Field(
        default=7,
        description="Refresh token expiration time in days"
    )
    
    # Database
    database_url: str = Field(
        repr=False,
        default="sqlite:///./nyayamgpt.db",
        description="Database connection string"
    )
    redis_url: str = Field(
        repr=False,
        default="redis://localhost:6379/0",
        description="Redis connection string"
    )
    
    # Vector Store
    vector_db_path: str = Field(
        default="./data/vectorstore",
        description="Path to vector database"
    )
    vector_store_type: Literal["chroma", "faiss"] = Field(
        default="chroma",
        description="Vector store type"
    )
    
    # Embedding Model
    embedding_model: str = Field(
        default="all-MiniLM-L6-v2",
        description="HuggingFace embedding model"
    )
    embedding_dimension: int = Field(
        default=384,
        description="Embedding vector dimension"
    )
    
    # Server
    host: str = Field(default="0.0.0.0", description="Server host")
    port: int = Field(default=8000, description="Server port")
    
    # CORS
    cors_origins: list[str] = Field(
        default=["http://localhost:3000", "http://localhost:5173"],
        description="Allowed CORS origins"
    )
    
    # RAG Settings
    retrieval_top_k: int = Field(
        default=10,
        description="Number of documents to retrieve"
    )
    max_validation_attempts: int = Field(
        default=1,
        description="Maximum validation loop iterations (reduced from 3 for speed)"
    )
    chunk_size: int = Field(
        default=1000,
        description="Document chunk size for indexing"
    )
    chunk_overlap: int = Field(
        default=200,
        description="Overlap between chunks"
    )
    
    def validate_production(self) -> None:
        if self.environment != "production":
            return
        from urllib.parse import urlsplit
        if self.debug or self.jwt_algorithm != "HS256" or len(self.jwt_secret_key.strip()) < 32 or self.jwt_secret_key == type(self).model_fields["jwt_secret_key"].default:
            raise ValueError("Disable DEBUG and set a strong JWT_SECRET_KEY with HS256")
        if not self.database_url.startswith(("postgres://", "postgresql://", "postgresql+asyncpg://")):
            raise ValueError("Production requires PostgreSQL")
        if not self.cors_origins:
            raise ValueError("Configure CORS_ORIGINS")
        for origin in self.cors_origins:
            parts = urlsplit(origin)
            if parts.scheme != "https" or not parts.hostname or parts.username or "*" in origin or origin != "https://" + parts.netloc:
                raise ValueError("CORS_ORIGINS must contain exact HTTPS origins")
        if not self.groq_api_key.strip() or self.llm_provider != "groq" or self.llm_fallback_provider != "none":
            raise ValueError("Configure Groq without fallback")


@lru_cache()
def get_settings() -> Settings:
    """
    Get cached settings instance.
    
    Returns:
        Settings: Application settings singleton
    """
    return Settings()


# Global settings instance
settings = get_settings()
