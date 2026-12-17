"""Boto3 clients pointed at the local Floci emulator."""
import boto3
import requests
from botocore.config import Config

from finops import config

_BOTO_CONFIG = Config(retries={"max_attempts": 2}, connect_timeout=3, read_timeout=15)


def client(service, region=None):
    return boto3.client(
        service,
        endpoint_url=config.FLOCI_ENDPOINT,
        region_name=region or config.AWS_REGION,
        aws_access_key_id=config.AWS_ACCESS_KEY_ID,
        aws_secret_access_key=config.AWS_SECRET_ACCESS_KEY,
        config=_BOTO_CONFIG,
    )


def floci_health():
    """Return Floci's health JSON, or None when it is not running."""
    try:
        with requests.Session() as s:
            s.trust_env = False  # ignore any system proxy, Floci is local
            r = s.get(f"{config.FLOCI_ENDPOINT}/_floci/health", timeout=5)
        r.raise_for_status()
        return r.json()
    except Exception:
        return None


def floci_is_up():
    health = floci_health()
    return bool(health and health.get("status") == "UP")
