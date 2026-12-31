import os

from minio import Minio
from dotenv import load_dotenv

load_dotenv()

S3_ENDPOINT = os.getenv("S3_ENDPOINT") or os.getenv("ENDPOINT")
S3_ACCESS_KEY = os.getenv("S3_ACCESS_KEY") or os.getenv("ACCESS_KEY")
S3_SECRET_KEY = os.getenv("S3_SECRET_KEY") or os.getenv("SECRET_KEY")


S3_CONFIG = {
    "endpoint": S3_ENDPOINT,
    "access_key": S3_ACCESS_KEY,
    "secret_key": S3_SECRET_KEY,
    "secure": False
}

s3_client = Minio(
    endpoint=S3_CONFIG["endpoint"],
    access_key=S3_CONFIG["access_key"],
    secret_key=S3_CONFIG["secret_key"],
    secure=S3_CONFIG["secure"],
)
