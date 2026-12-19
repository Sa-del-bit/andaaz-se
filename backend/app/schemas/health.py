from pydantic import BaseModel


class HealthResponse(BaseModel):
    status: str
    service: str
    environment: str
    database_backend: str


class ConfigReadinessResponse(BaseModel):
    aws_region: str
    aws_credentials_source: str
    storage_mode: str
    local_storage_dir_ready: bool
    s3_bucket_configured: bool
    transcribe_ready: bool
    bedrock_model_configured: bool
    bedrock_ready: bool
    strands_available: bool
    opencv_available: bool
    transcribe_language_code: str
    transcribe_language_options: list[str]
    identify_language: bool
