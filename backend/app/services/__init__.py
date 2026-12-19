"""Real storage and AWS service integrations.

Implemented (Phases 2–4):
- storage_base.py        (Common StorageProvider interface, frame helpers & exceptions)
- local_storage.py       (Explicit local development/testing disk storage)
- s3_service.py          (Real Amazon S3 provider via boto3 + presigned URLs)
- storage_factory.py     (Provider selection driven strictly by STORAGE_MODE)
- transcribe_service.py  (Real Amazon Transcribe async jobs & verbatim segment parsing)
- bedrock_service.py     (Real Amazon Bedrock Converse multimodal service & strict validation)
"""
