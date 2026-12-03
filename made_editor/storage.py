"""Armazenamento de arquivos no Cloudflare R2 (API compatível com S3)."""
from __future__ import annotations

import json
import math
import os
from functools import lru_cache
from pathlib import Path

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

PART_SIZE = 16 * 1024 * 1024  # 16 MB por parte no upload


@lru_cache(maxsize=1)
def client():
    env = lambda k: os.environ[k].strip()  # noqa: E731 - ignora espaços colados por engano
    endpoint = os.environ.get("S3_ENDPOINT") or f"https://{env('R2_ACCOUNT_ID')}.r2.cloudflarestorage.com"
    return boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=env("R2_ACCESS_KEY_ID"),
        aws_secret_access_key=env("R2_SECRET_ACCESS_KEY"),
        region_name=os.environ.get("S3_REGION", "auto"),
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )


def bucket() -> str:
    return os.environ["R2_BUCKET"].strip()


# ---------- JSON ----------
def put_json(key: str, data) -> None:
    client().put_object(Bucket=bucket(), Key=key, Body=json.dumps(data, ensure_ascii=False).encode(),
                        ContentType="application/json")


def get_json(key: str, default=None):
    try:
        body = client().get_object(Bucket=bucket(), Key=key)["Body"].read()
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
            return default
        raise
    return json.loads(body)


# ---------- arquivos ----------
def download(key: str, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    client().download_file(bucket(), key, str(dest))
    return dest


def upload(path: Path, key: str, content_type: str | None = None) -> None:
    extra = {"ContentType": content_type} if content_type else {}
    client().upload_file(str(path), bucket(), key, ExtraArgs=extra)


def exists(key: str) -> bool:
    try:
        client().head_object(Bucket=bucket(), Key=key)
        return True
    except ClientError:
        return False


def list_keys(prefix: str) -> list[dict]:
    out, token = [], None
    while True:
        kw = {"Bucket": bucket(), "Prefix": prefix}
        if token:
            kw["ContinuationToken"] = token
        resp = client().list_objects_v2(**kw)
        out += [{"key": o["Key"], "size": o["Size"], "modified": o["LastModified"].isoformat()}
                for o in resp.get("Contents", [])]
        if not resp.get("IsTruncated"):
            return out
        token = resp["NextContinuationToken"]


def list_prefixes(prefix: str) -> list[str]:
    out, token = [], None
    while True:
        kw = {"Bucket": bucket(), "Prefix": prefix, "Delimiter": "/"}
        if token:
            kw["ContinuationToken"] = token
        resp = client().list_objects_v2(**kw)
        out += [p["Prefix"] for p in resp.get("CommonPrefixes", [])]
        if not resp.get("IsTruncated"):
            return out
        token = resp["NextContinuationToken"]


def delete(key: str) -> None:
    client().delete_object(Bucket=bucket(), Key=key)


def url_for(key: str, expires: int = 6 * 3600, download_name: str | None = None) -> str:
    params = {"Bucket": bucket(), "Key": key}
    if download_name:
        params["ResponseContentDisposition"] = f'attachment; filename="{download_name}"'
    return client().generate_presigned_url("get_object", Params=params, ExpiresIn=expires)


# ---------- upload direto do navegador, em partes ----------
def start_multipart(key: str, size: int, content_type: str) -> dict:
    resp = client().create_multipart_upload(Bucket=bucket(), Key=key, ContentType=content_type)
    upload_id = resp["UploadId"]
    parts = max(1, math.ceil(size / PART_SIZE))
    urls = [client().generate_presigned_url(
        "upload_part", Params={"Bucket": bucket(), "Key": key, "UploadId": upload_id, "PartNumber": n},
        ExpiresIn=24 * 3600) for n in range(1, parts + 1)]
    return {"key": key, "upload_id": upload_id, "part_size": PART_SIZE, "urls": urls}


def complete_multipart(key: str, upload_id: str, parts: list[dict]) -> None:
    client().complete_multipart_upload(
        Bucket=bucket(), Key=key, UploadId=upload_id,
        MultipartUpload={"Parts": sorted(({"PartNumber": int(p["PartNumber"]), "ETag": p["ETag"]} for p in parts),
                                         key=lambda p: p["PartNumber"])})


def abort_multipart(key: str, upload_id: str) -> None:
    client().abort_multipart_upload(Bucket=bucket(), Key=key, UploadId=upload_id)
