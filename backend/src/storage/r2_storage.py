"""
Cloudflare R2 object storage integration.
S3-compatible API using aioboto3.
"""
import logging
import re
import uuid
from datetime import datetime, timezone
import aioboto3
from botocore.exceptions import ClientError

from src.config.settings import settings

logger = logging.getLogger(__name__)

# Allowed file types
ALLOWED_CONTENT_TYPES = {
    # Images
    "image/jpeg", "image/png", "image/gif", "image/webp", "image/svg+xml",
    # Documents
    "application/pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",  # .docx
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",  # .xlsx
    "text/plain", "text/markdown", "text/csv",
    # Code
    "application/json", "application/x-python", "text/x-python",
}

# Max file size: 50 MB
MAX_FILE_SIZE = 50 * 1024 * 1024


class R2Storage:
    """Cloudflare R2 storage manager."""

    def __init__(self):
        if not settings.r2_enabled:
            self._enabled = False
            return

        self._enabled = True
        self._session = aioboto3.Session()
        self._bucket = settings.zerx_r2_bucket_name

    @property
    def enabled(self) -> bool:
        return self._enabled

    def _get_client(self):
        """Create R2 client context manager."""
        return self._session.client(
            "s3",
            endpoint_url=settings.r2_endpoint,
            aws_access_key_id=settings.zerx_r2_access_key_id,
            aws_secret_access_key=settings.zerx_r2_secret_access_key,
            region_name="auto",  # R2 uses "auto"
        )

    def _build_key(self, user_id: int, filename: str) -> str:
        """
        Generate R2 object key.
        Format: {user_id}/{uuid}_{filename}
        """
        safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", filename)[-100:] or "file"
        return f"{user_id}/{uuid.uuid4().hex}_{safe_name}"

    def _check_owner(self, r2_key: str, user_id: int) -> None:
        if not self._enabled:
            raise RuntimeError("R2 storage is not configured")
        if not r2_key.startswith(f"{user_id}/"):
            raise ValueError("Unauthorized access to file")

    async def check_connection(self) -> bool:
        """HEAD the bucket — verifies credentials, endpoint and bucket exist."""
        if not self._enabled:
            return False
        try:
            async with self._get_client() as s3:
                await s3.head_bucket(Bucket=self._bucket)
            return True
        except Exception as e:
            logger.error("R2 connectivity check failed (bucket %s): %s", self._bucket, e)
            return False

    async def upload_file(
        self,
        file_data: bytes,
        filename: str,
        content_type: str,
        user_id: int,
    ) -> tuple[str, int]:
        """
        Upload a file to R2.
        Returns (r2_key, size_bytes).
        Raises ValueError for invalid files.
        """
        if not self._enabled:
            raise RuntimeError("R2 storage is not configured")

        # Validate content type
        if content_type not in ALLOWED_CONTENT_TYPES:
            raise ValueError(f"File type '{content_type}' not allowed")

        # Validate size
        size = len(file_data)
        if size > MAX_FILE_SIZE:
            raise ValueError(f"File too large ({size} bytes, max {MAX_FILE_SIZE})")

        if size == 0:
            raise ValueError("Empty file not allowed")

        # Generate key
        r2_key = self._build_key(user_id, filename)

        # Upload
        async with self._get_client() as s3:
            try:
                await s3.put_object(
                    Bucket=self._bucket,
                    Key=r2_key,
                    Body=file_data,
                    ContentType=content_type,
                    # S3 metadata must be ASCII — the original filename lives in Postgres.
                    Metadata={
                        "user_id": str(user_id),
                        "uploaded_at": datetime.now(timezone.utc).isoformat(),
                    },
                )
                logger.info("Uploaded file to R2 (user %d, %d bytes)", user_id, size)  # key holds the filename: keep it out of logs
                return r2_key, size
            except ClientError as e:
                logger.error("R2 upload failed: %s", e)
                raise RuntimeError(f"Upload failed: {e}")

    async def download_file(self, r2_key: str, user_id: int) -> tuple[bytes, str]:
        """
        Download a file from R2.
        Returns (file_data, content_type).
        Raises ValueError if key doesn't belong to user.
        """
        self._check_owner(r2_key, user_id)

        async with self._get_client() as s3:
            try:
                response = await s3.get_object(Bucket=self._bucket, Key=r2_key)
                data = await response["Body"].read()
                content_type = response.get("ContentType", "application/octet-stream")
                return data, content_type
            except ClientError as e:
                if e.response.get("Error", {}).get("Code") == "NoSuchKey":
                    raise ValueError("File not found")
                logger.error("R2 download failed: %s", e)
                raise RuntimeError(f"Download failed: {e}")

    async def generate_presigned_url(
        self, r2_key: str, user_id: int, expires_in: int = 3600
    ) -> str:
        """
        Generate a presigned URL for direct download.
        URL expires after `expires_in` seconds (default 1 hour).
        """
        self._check_owner(r2_key, user_id)

        async with self._get_client() as s3:
            try:
                url = await s3.generate_presigned_url(
                    "get_object",
                    Params={"Bucket": self._bucket, "Key": r2_key},
                    ExpiresIn=expires_in,
                )
                return url
            except ClientError as e:
                logger.error("Presigned URL generation failed: %s", e)
                raise RuntimeError(f"URL generation failed: {e}")

    async def delete_file(self, r2_key: str, user_id: int) -> None:
        """Delete a file from R2."""
        self._check_owner(r2_key, user_id)

        async with self._get_client() as s3:
            try:
                await s3.delete_object(Bucket=self._bucket, Key=r2_key)
                logger.info("Deleted file from R2 (user %d)", user_id)
            except ClientError as e:
                logger.error("R2 delete failed: %s", e)
                raise RuntimeError(f"Delete failed: {e}")


# Singleton
r2_storage = R2Storage()
