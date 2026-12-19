"""Real AWS service integrations (Phases 2–4).

Planned modules:
- s3_service.py          (Amazon S3 upload, key management, presigned playback URLs)
- transcribe_service.py  (Amazon Transcribe job submission, polling, timestamped parsing)
- bedrock_service.py     (Amazon Bedrock multimodal invocation via boto3)

No mock or fake AWS implementations belong in this package.
"""
