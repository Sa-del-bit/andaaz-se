"""Real storage and AWS service integrations.

Implemented (Phases 2–3):
- storage_base.py        (Common StorageProvider interface & exceptions)
- local_storage.py       (Explicit local development/testing disk storage)
- s3_service.py          (Real Amazon S3 provider via boto3 + presigned URLs)
- storage_factory.py     (Provider selection driven strictly by STORAGE_MODE)
- transcribe_service.py  (Real Amazon Transcribe async jobs & verbatim segment parsing)

Planned (Phase 4):
- bedrock_service.py     (Amazon Bedrock multimodal invocation via boto3)
"""
