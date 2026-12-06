"""Private, content-addressed S3 storage; credentials from environment."""
import os
import hashlib
import re
from pathlib import Path
from datetime import datetime, date
from zoneinfo import ZoneInfo

class ProductionStorage:
    def __init__(self, client=None, bucket=None):
        self.bucket = bucket or os.environ["YS_MARKETING_S3_BUCKET"]
        if client is None:
            import boto3
            endpoint = os.environ["YS_MARKETING_S3_ENDPOINT"]
            if not endpoint.startswith("https://"):
                raise ValueError("HTTPS required")
            client = boto3.client("s3", endpoint_url=endpoint)
        self.client = client

    def store(self, job_id, name, data, content_type, production_date):
        if not re.fullmatch(r"[a-f0-9]{64}", job_id):
            raise ValueError("Invalid job ID")
        if name not in ("photo.jpg", "photo.png", "video.mp4", "copy.txt"):
            raise ValueError("Invalid artifact name")
        digest = hashlib.sha256(data).hexdigest()
        day = date.fromisoformat(production_date).isoformat()
        key = f"marketing/growth-v2/{day}/{job_id}/{digest}/{day}_{name}"
        self.client.put_object(Bucket=self.bucket, Key=key, Body=data,
                               ContentType=content_type, Metadata={"sha256": digest, "production-date": day})
        response = self.client.get_object(Bucket=self.bucket, Key=key)
        body = response["Body"]
        try:
            actual = hashlib.sha256(body.read()).hexdigest()
        finally:
            body.close()
        if actual != digest:
            raise IOError("S3 checksum mismatch")
        return key

    def store_package(self, job_id, photo, video, copy, production_date=None):
        production_date = production_date or datetime.now(ZoneInfo('Europe/Moscow')).date().isoformat()
        p = Path(photo)
        suffix = p.suffix.lower()
        if suffix not in (".jpg", ".jpeg", ".png") or Path(video).suffix.lower() != ".mp4":
            raise ValueError("Unsupported media")
        name = "photo.png" if suffix == ".png" else "photo.jpg"
        return {
            "photo": self.store(job_id, name, p.read_bytes(), "image/png" if suffix == ".png" else "image/jpeg", production_date),
            "video": self.store(job_id, "video.mp4", Path(video).read_bytes(), "video/mp4", production_date),
            "copy": self.store(job_id, "copy.txt", copy.encode("utf-8"), "text/plain; charset=utf-8", production_date),
        }
