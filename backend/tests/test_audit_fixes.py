import asyncio
import base64
import io
import json
import os
import socket
import sys
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import BackgroundTasks, HTTPException, Request, Response
from PIL import Image, features
from sqlalchemy.exc import IntegrityError

os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+asyncpg://test:test@localhost:5432/test",
)
os.environ["MOCK_AI_MODE"] = "true"

from app.api import tryon as tryon_api
from app.core.config import Settings, settings
from app.providers.base import ProviderError
from app.schemas.tryon import fit_type_from_label
from app.services.cache import (
    build_cache_key_hash,
    lookup_cache_entry,
    store_cache_entry,
)
from app.services.retention import cleanup_expired_result_files
from app.services.storage import (
    LocalStorageService,
    S3StorageService,
    reset_storage_service,
)


def test_fit_type_mapping_matches_database_check_values() -> None:
    assert fit_type_from_label("Regular Fit") == "normal"
    assert fit_type_from_label("Slim Fit") == "slim"
    assert fit_type_from_label("Oversize") == "oversize"


def test_auto_delete_default_and_legacy_config_alias() -> None:
    test_db_url = "postgresql+asyncpg://test:test@localhost/test"
    default = Settings(_env_file=None, DATABASE_URL=test_db_url)
    legacy = Settings(
        _env_file=None,
        DATABASE_URL=test_db_url,
        IMAGE_RETENTION_MINUTES=30,
    )
    assert default.AUTO_DELETE_MINUTES == 15, "AUTO_DELETE_MINUTES default should be 15"
    assert legacy.AUTO_DELETE_MINUTES == 30, "legacy environment alias should be honored"


def test_cache_key_changes_for_every_component() -> None:
    values = {
        "store_id": uuid.uuid4(),
        "variant_id": uuid.uuid4(),
        "model_source": "user_upload",
        "selected_size": "M",
        "garment_category": "top",
        "fit_style": "Regular Fit",
        "measurement_tag": "sh:45.0",
        "img_hash": "a" * 64,
    }
    base = build_cache_key_hash(**values)
    changes = {
        "store_id": uuid.uuid4(),
        "variant_id": uuid.uuid4(),
        "model_source": "preset_lk_model",
        "selected_size": "L",
        "garment_category": "bottom",
        "fit_style": "Slim Fit",
        "measurement_tag": "hip:95.0",
        "img_hash": "b" * 64,
    }
    for key, value in changes.items():
        changed = {**values, key: value}
        assert build_cache_key_hash(**changed) != base, key


class _CacheConflictSession:
    def __init__(self) -> None:
        self.statement = None
        self.added = None

    def add(self, entry) -> None:
        self.added = entry

    async def commit(self) -> None:
        raise IntegrityError("insert", {}, RuntimeError("unique conflict"))

    async def rollback(self) -> None:
        return None

    async def execute(self, statement):
        self.statement = statement
        return SimpleNamespace(first=lambda: None)


def test_cache_conflict_fallback_scopes_store_id() -> None:
    db = _CacheConflictSession()
    asyncio.run(
        store_cache_entry(
            db,
            store_id=uuid.uuid4(),
            variant_id=uuid.uuid4(),
            cache_key_hash="a" * 64,
            result_storage_key="https://example.test/result.jpg",
        )
    )
    assert "cache_entries.store_id" in str(db.statement)
    assert "cache_entries.cache_key_hash" in str(db.statement)


def test_origin_lock_fails_closed_unless_explicitly_bypassed() -> None:
    assert not tryon_api._is_origin_allowed([], "https://shop.test", None)
    assert tryon_api._is_origin_allowed(
        [], "https://shop.test", None, allow_empty=True
    )
    assert tryon_api._is_origin_allowed(
        ["localhost:5500"], "http://localhost:5500", None
    )
    assert not tryon_api._is_origin_allowed(
        ["localhost:5500"], "http://localhost:5501", None
    )


def _dns_answer(ip: str):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 443))]


def test_garment_url_validator_rejects_http_and_private_addresses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(HTTPException):
        tryon_api._validate_garment_image_url("http://images.example/item.jpg")

    monkeypatch.setattr(
        tryon_api.socket,
        "getaddrinfo",
        lambda *args, **kwargs: _dns_answer("127.0.0.1"),
    )
    with pytest.raises(HTTPException):
        tryon_api._validate_garment_image_url("https://images.example/item.jpg")

    monkeypatch.setattr(
        tryon_api.socket,
        "getaddrinfo",
        lambda *args, **kwargs: _dns_answer("10.0.0.4"),
    )
    with pytest.raises(HTTPException):
        tryon_api._validate_garment_image_url("https://images.example/item.jpg")


def test_garment_fetch_rejects_redirects(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        tryon_api.socket,
        "getaddrinfo",
        lambda *args, **kwargs: _dns_answer("8.8.8.8"),
    )
    captured = {}

    class _RedirectResponse:
        status_code = 302

        def __init__(self) -> None:
            self.headers = {"location": "https://elsewhere.example/image.jpg"}
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        def raise_for_status(self):
            raise AssertionError("redirect must be rejected before status handling")

        async def aiter_bytes(self):
            yield b""

    class _Client:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        def stream(self, method, url):
            assert method == "GET"
            assert url.endswith("image.jpg")
            return _RedirectResponse()

    monkeypatch.setattr(tryon_api.httpx, "AsyncClient", _Client)
    with pytest.raises(HTTPException, match="redirects are not allowed"):
        asyncio.run(tryon_api._fetch_garment_image("https://images.example/image.jpg"))
    assert captured["follow_redirects"] is False
    assert captured["timeout"].connect == 15.0


def test_garment_fetch_maps_dns_timeout_to_safe_client_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _timed_out(*_args, **_kwargs):
        raise TimeoutError

    monkeypatch.setattr(tryon_api.asyncio, "to_thread", _timed_out)
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(tryon_api._fetch_garment_image("https://images.example/image.jpg"))
    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == "Garment image host could not be validated."


def test_expired_result_cleanup_deletes_only_old_files(tmp_path: Path) -> None:
    now = 2_000_000_000.0
    old_file = tmp_path / "old.jpg"
    current_file = tmp_path / "current.jpg"
    unrelated_file = tmp_path / "notes.txt"
    old_file.write_bytes(b"old")
    current_file.write_bytes(b"new")
    unrelated_file.write_bytes(b"keep")
    os.utime(old_file, (now - 3600, now - 3600))
    os.utime(current_file, (now, now))
    os.utime(unrelated_file, (now - 3600, now - 3600))

    deleted = cleanup_expired_result_files(tmp_path, 15, now=now)
    assert deleted == 1
    assert not old_file.exists()
    assert current_file.exists()
    assert unrelated_file.exists()


class _StaleCacheSession:
    def __init__(self, row) -> None:
        self.row = row
        self.statements = []
        self.commits = 0

    async def execute(self, statement):
        self.statements.append(statement)
        if len(self.statements) == 1:
            return SimpleNamespace(first=lambda: self.row)
        return SimpleNamespace(first=lambda: None)

    async def commit(self):
        self.commits += 1


def test_missing_local_cache_file_is_deleted_and_missed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "RESULTS_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "PUBLIC_BASE_URL", "http://127.0.0.1:8000")
    cache_id = uuid.uuid4()
    store_id = uuid.uuid4()
    db = _StaleCacheSession(
        (cache_id, "https://example.test/other.jpg", None, 1)
    )
    # A path served by this API is identified by the configured API host.
    db.row = (
        cache_id,
        "stores/missing-store/missing.jpg",
        None,
        1,
        datetime.now(UTC) + timedelta(minutes=10),
    )
    reset_storage_service()
    found = asyncio.run(
        lookup_cache_entry(db, store_id=store_id, cache_key_hash="a" * 64)
    )
    assert found is None
    assert db.commits == 1
    assert len(db.statements) == 2
    assert "cache_entries.store_id" in str(db.statements[1])


def test_storage_upload_signed_url_expiry_and_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "ENVIRONMENT", "development")
    monkeypatch.setattr(settings, "RESULTS_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "PUBLIC_BASE_URL", "http://127.0.0.1:8000")
    monkeypatch.setattr(settings, "STORAGE_URL_SIGNING_KEY", "test-storage-key")
    storage = LocalStorageService(tmp_path)
    store_id, log_id = uuid.uuid4(), uuid.uuid4()
    key = storage.upload_result(b"generated image", "image/jpeg", store_id, log_id)
    signed = storage.get_signed_url(key, 120)
    expires = int(signed.split("expires=", 1)[1].split("&", 1)[0])
    signature = signed.split("signature=", 1)[1]
    assert storage.object_exists(key)
    assert storage.verify_signed_request(key, expires, signature)
    assert not storage.verify_signed_request(key, expires - 1000, signature)
    deleted = storage.purge_expired(time.time() + 1)
    assert deleted == 1
    assert not storage.object_exists(key)


def test_s3_storage_adapter_uses_mock_client_for_upload_sign_and_expiry_cleanup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime.now(UTC)

    class _NotFound(Exception):
        def __init__(self) -> None:
            self.response = {"ResponseMetadata": {"HTTPStatusCode": 404}}

    class _Paginator:
        def __init__(self, client) -> None:
            self.client = client

        def paginate(self, *, Bucket, Prefix):
            assert Bucket == "test-bucket"
            assert Prefix == "stores/"
            yield {
                "Contents": [
                    {"Key": key, "LastModified": modified}
                    for key, modified in self.client.objects.items()
                ]
            }

    class _Client:
        def __init__(self) -> None:
            self.objects = {}
            self.expiry = None

        def put_object(self, *, Bucket, Key, Body, ContentType):
            assert Bucket == "test-bucket"
            assert ContentType == "image/jpeg"
            self.objects[Key] = now

        def generate_presigned_url(self, _operation, *, Params, ExpiresIn):
            self.expiry = ExpiresIn
            return f"https://signed.example/{Params['Key']}"

        def head_object(self, *, Bucket, Key):
            if Key not in self.objects:
                raise _NotFound

        def delete_object(self, *, Bucket, Key):
            self.objects.pop(Key, None)

        def get_paginator(self, _name):
            return _Paginator(self)

    client = _Client()
    monkeypatch.setattr(settings, "S3_BUCKET", "test-bucket")
    monkeypatch.setattr(settings, "S3_ACCESS_KEY_ID", "test-access")
    monkeypatch.setattr(settings, "S3_SECRET_ACCESS_KEY", "test-secret")
    monkeypatch.setitem(sys.modules, "boto3", SimpleNamespace(client=lambda *_args, **_kwargs: client))
    storage = S3StorageService()
    key = storage.upload_result(b"generated", "image/jpeg", uuid.uuid4(), uuid.uuid4())
    assert storage.object_exists(key)
    assert storage.get_signed_url(key, 120).startswith("https://signed.example/")
    assert client.expiry == 120
    client.objects["stores/old/expired.jpg"] = now - timedelta(minutes=20)
    assert storage.purge_expired(now - timedelta(minutes=15)) == 1
    assert not storage.object_exists("stores/old/expired.jpg")
    assert storage.object_exists(key)


def test_settings_repr_omits_credentials() -> None:
    configured = Settings(
        DATABASE_URL="postgresql+asyncpg://user:db-secret@localhost:5432/test",
        GEMINI_API_KEY="gemini-test-secret",
        FASHN_API_KEY="fashn-test-secret",
        S3_SECRET_ACCESS_KEY="s3-test-secret",
        SHOPIFY_API_SECRET="shopify-test-secret",
    )
    rendered = repr(configured)
    for secret in (
        "db-secret",
        "gemini-test-secret",
        "fashn-test-secret",
        "s3-test-secret",
        "shopify-test-secret",
    ):
        assert secret not in rendered


@pytest.mark.parametrize(
    "provider_error,error_code",
    [
        (json.JSONDecodeError("bad provider json", "", 0), "PROVIDER_INTERNAL_ERROR"),
        (OSError("disk unavailable"), "PROVIDER_INTERNAL_ERROR"),
    ],
)
def test_unexpected_provider_exception_refunds_reserved_credit(
    provider_error: Exception,
    error_code: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store_id = uuid.uuid4()
    log_id = uuid.uuid4()
    calls = {"refund": 0, "alert": 0}
    store = SimpleNamespace(
        id=store_id,
        allowed_domains=["shop.test"],
    )

    class _Db:
        async def scalar(self, _statement):
            return store

    class _BrokenProvider:
        async def generate(self, _request):
            raise provider_error

    async def fake_reserve(*_args, **_kwargs):
        return SimpleNamespace(
            log=SimpleNamespace(id=log_id),
            balance_after=8,
            replayed=False,
        )

    async def fake_refund(*_args, **kwargs):
        calls["refund"] += 1
        assert kwargs["error_code"] == error_code
        return 9

    async def fake_spend_check(*_args, **_kwargs):
        return 0

    async def fake_alert(*_args, **_kwargs):
        calls["alert"] += 1

    monkeypatch.setattr(settings, "MOCK_AI_MODE", True)
    monkeypatch.setattr(settings, "ASYNC_TRYON_JOBS", False)
    monkeypatch.setattr(settings, "TURNSTILE_ENABLED", False)
    monkeypatch.setattr(settings, "RESULTS_DIR", str(tmp_path))
    monkeypatch.setattr(tryon_api, "check_daily_spend_cap", fake_spend_check)
    monkeypatch.setattr(tryon_api, "reserve_credit", fake_reserve)
    monkeypatch.setattr(tryon_api, "refund_credit", fake_refund)
    monkeypatch.setattr(tryon_api, "send_error_alert", fake_alert)
    monkeypatch.setattr(tryon_api, "get_provider", lambda *_args, **_kwargs: _BrokenProvider())

    from app.schemas.tryon import TryOnRequest

    payload = TryOnRequest(
        session_fingerprint="c" * 64,
        idempotency_key="audit-test-123",
    )
    response = asyncio.run(
        tryon_api.create_tryon(
            payload,
            Request({"type": "http", "headers": [], "client": ("127.0.0.1", 1234)}),
            _Db(),
            "test-publishable-key",
            BackgroundTasks(),
            Response(),
            "https://shop.test",
            None,
        )
    )
    assert response.status == "failed"
    assert response.error_code == error_code
    assert response.credits_remaining == 9
    assert calls == {"refund": 1, "alert": 1}


def test_gemini_invalid_json_is_a_safe_provider_error(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.providers import gemini

    class _Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def read(self):
            return b"not-json"

    monkeypatch.setattr(gemini.urllib.request, "urlopen", lambda *_args, **_kwargs: _Response())
    with pytest.raises(ProviderError) as error:
        gemini._post_gemini(api_key="unused-test-key", model="test", payload={}, timeout=1)
    assert error.value.error_code == "GEMINI_INVALID_RESPONSE"
    assert "not-json" not in str(error.value)


def test_avif_is_converted_to_jpeg_when_installed_pillow_supports_it() -> None:
    if not features.check("avif"):
        pytest.skip("installed Pillow build does not include AVIF")
    import numpy as np

    pixels = np.random.default_rng(11).integers(20, 230, (320, 320, 3), dtype="uint8")
    source = Image.fromarray(pixels, "RGB")
    encoded = io.BytesIO()
    source.save(encoded, format="AVIF")
    payload = f"data:image/avif;base64,{base64.b64encode(encoded.getvalue()).decode()}"
    converted, mime, _digest = tryon_api._decode_and_validate_image(payload, "image")
    with Image.open(io.BytesIO(converted)) as output:
        assert output.format == "JPEG"
    assert mime == "image/jpeg"
