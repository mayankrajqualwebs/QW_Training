# Storage Adapter

The backend re-exports `StorageService` and `storage_service` through `backend/app/services/storage/__init__.py`.

Configure an independent S3 bucket and credentials in `backend/.env`:
- `AWS_REGION`
- `AWS_S3_BUCKET`
- `AWS_PROFILE`

Do not reuse the Main Document Management S3 bucket or credentials.
