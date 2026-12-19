"""Real storage and AWS service integrations.

Implemented (Phase 2):
- storage_base.py      (Common StorageProvider interface & exceptions)
- local_storage.py     (Explicit local development/testing disk storage)
- s3_service.py        (Real Amazon S3 provider via boto3 + presigned URLs)
- storage_factory.py   (Provider selection driven strictly by STORAGE_MODE)

Planned (Phases 3–4):
- transcribe_service.py  (Amazon Transcribe job submission, polling, timestamped parsing)
- bedrock_service.py     (Amazon Bedrock multimodal invocation via boto3)
"""
