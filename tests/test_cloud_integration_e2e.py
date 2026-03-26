"""
End-to-end tests for Cloud Integration (S3, GCS, HuggingFace) and
GDPR/DSAR/DPIA compliance report generation.

Usage:
    python -m pytest tests/test_cloud_integration_e2e.py -v

These tests use the Flask test client and mock external services
(boto3, urllib) so they can run without real cloud credentials.
"""

import json
import os
import sys
import time
import io
import base64
import tempfile
import pytest
from pathlib import Path
from unittest.mock import patch, MagicMock

# Ensure project root is on sys.path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Pre-import crypto modules to prevent PyO3 re-initialization errors
# when using patch.dict("sys.modules", ...) for boto3 mocking
try:
    import elysium_crypto_v2  # noqa: F401
except ImportError:
    pass


# ─── Fixtures ───────────────────────────────────────────────────────────────

@pytest.fixture(scope="session")
def app_and_db():
    """Create the Flask app with a temporary SQLite database."""
    tmpdir = tempfile.mkdtemp()
    # Force SQLite fallback by NOT setting DATABASE_URL
    os.environ.pop("DATABASE_URL", None)
    os.environ["ELYSIUM_DATASETS_DIR"] = str(Path(tmpdir) / "datasets")
    os.environ.setdefault("JWT_SECRET", "test-secret-key-for-jwt-tokens")
    os.environ["CLOUD_ENCRYPTION_KEY"] = ""  # auto-generate

    # Patch the SQLite path before importing ElysiumDB
    import elysium_db as db_module
    _orig_init = db_module.ElysiumDB.__init__
    test_db_path = str(Path(tmpdir) / "test_e2e.db")

    def _patched_init(self):
        _orig_init(self)
        if self.type == "SQLITE":
            import sqlite3
            self.db_path = test_db_path
            self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
            self.conn.row_factory = self._dict_factory

    db_module.ElysiumDB.__init__ = _patched_init
    db = db_module.ElysiumDB()
    db_module.ElysiumDB.__init__ = _orig_init
    db.init_db()

    from flask import Flask
    app = Flask(__name__)
    app.config["TESTING"] = True
    app.config["SECRET_KEY"] = "test"

    datasets_dir = Path(tmpdir) / "datasets"
    datasets_dir.mkdir(exist_ok=True)

    def log_fn(msg, **kw):
        pass

    # Register cloud account routes
    from routes.cloud_accounts import init_cloud_account_routes
    init_cloud_account_routes(app, db, log_fn, str(datasets_dir))

    # Register privacy routes with compliance reporter
    from services.compliance import ComplianceReporter
    compliance_reporter = ComplianceReporter(db, log_fn=log_fn)

    from routes.privacy import init_privacy_routes
    init_privacy_routes(
        app, db, str(datasets_dir),
        log_fn=log_fn,
        compliance_reporter=compliance_reporter,
    )

    # Create a test user
    test_wallet = "test_wallet_e2e_001"
    test_email = "test@example.com"
    try:
        db.create_or_update_user(email=test_email, wallet_id=test_wallet, password_hash="test")
    except Exception as e:
        print(f"Warning: create user failed: {e}")

    # Create a test job for DPIA
    try:
        db.create_client_job(
            job_id="test-job-001",
            wallet_id=test_wallet,
            model="gpt2",
            dataset="test_dataset.jsonl",
            preset="sft",
            epochs=3,
            batch_size=4,
            learning_rate=2e-5,
            training_params={
                "privacy_level": "high",
                "dp_epsilon": 8.0,
                "pii_scan_done": True,
            },
        )
    except Exception as e:
        print(f"Warning: create job failed: {e}")

    yield app, db, test_wallet, str(datasets_dir), compliance_reporter

    # Cleanup: close DB connection
    try:
        if db.conn:
            db.conn.close()
    except Exception:
        pass


@pytest.fixture
def client(app_and_db):
    """Flask test client with auth resolved to test user via session.

    The routes use `from services.auth_helpers import resolve_user` inside
    their init function, creating a closure-captured reference. To make auth
    work we set up a Flask session with user_id, which resolve_user checks
    via flask.session['user_id'].
    """
    app, db, wallet_id, datasets_dir, _ = app_and_db

    with app.test_client() as c:
        # Set up authenticated session
        with c.session_transaction() as sess:
            sess["user_id"] = "test@example.com"
        yield c, db, wallet_id, datasets_dir


@pytest.fixture
def compliance(app_and_db):
    """Direct access to the ComplianceReporter."""
    _, _, wallet_id, _, reporter = app_and_db
    return reporter, wallet_id


# ─── Helpers for mocking external HTTP calls ────────────────────────────────

def _make_urlopen_response(data_dict, status=200):
    """Create a mock urllib response object."""
    body = json.dumps(data_dict).encode("utf-8")
    resp = MagicMock()
    resp.read.return_value = body
    resp.status = status
    resp.__enter__ = MagicMock(return_value=resp)
    resp.__exit__ = MagicMock(return_value=False)
    return resp


def _mock_boto3_s3_client(**kwargs):
    """Create a mock boto3 S3 client."""
    mock_client = MagicMock()
    mock_client.list_buckets.return_value = {
        "Buckets": [{"Name": "my-bucket", "CreationDate": "2024-01-01T00:00:00Z"}]
    }
    return mock_client


# ─── Cloud Account Lifecycle Tests ──────────────────────────────────────────

class TestS3AccountLifecycle:
    """Test creating, validating, browsing, importing, and deleting an S3 account."""

    def _mock_boto3(self):
        """Create a mock boto3 module with a working S3 client."""
        mock_boto3 = MagicMock()
        mock_s3 = MagicMock()
        mock_s3.list_buckets.return_value = {"Buckets": []}
        mock_boto3.client.return_value = mock_s3
        return mock_boto3, mock_s3

    def test_create_s3_account(self, client):
        c, db, wallet_id, _ = client
        mock_boto3, _ = self._mock_boto3()
        with patch.dict("sys.modules", {"boto3": mock_boto3}):
            resp = c.post("/api/cloud-accounts", json={
                "provider": "s3",
                "label": "Test S3",
                "access_key_id": "AKIAIOSFODNN7EXAMPLE",
                "secret_access_key": "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
                "region": "us-east-1",
                "bucket": "my-bucket",
            })
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["success"] is True
        assert data["provider"] == "s3"
        assert data["status"] == "active"
        self.__class__.account_id = data["id"]

    def test_validate_s3_account(self, client):
        c, _, wallet_id, _ = client
        account_id = getattr(self.__class__, "account_id", None)
        if not account_id:
            pytest.skip("No S3 account created")
        mock_boto3, _ = self._mock_boto3()
        with patch.dict("sys.modules", {"boto3": mock_boto3}):
            resp = c.post(f"/api/cloud-accounts/{account_id}/validate")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["valid"] is True
        assert data["status"] == "active"

    def test_browse_s3_buckets(self, client):
        c, _, _, _ = client
        account_id = getattr(self.__class__, "account_id", None)
        if not account_id:
            pytest.skip("No S3 account created")
        mock_boto3, mock_s3 = self._mock_boto3()
        mock_s3.list_objects_v2.return_value = {
            "CommonPrefixes": [{"Prefix": "data/"}],
            "Contents": [
                {"Key": "readme.txt", "Size": 1024,
                 "LastModified": MagicMock(isoformat=lambda: "2024-01-01T00:00:00Z")},
            ],
            "IsTruncated": False,
        }
        with patch.dict("sys.modules", {"boto3": mock_boto3}):
            resp = c.get(f"/api/cloud-accounts/{account_id}/browse?prefix=")
        assert resp.status_code == 200
        data = resp.get_json()
        assert "items" in data

    def test_import_from_s3(self, client):
        c, _, wallet_id, datasets_dir = client
        account_id = getattr(self.__class__, "account_id", None)
        if not account_id:
            pytest.skip("No S3 account created")
        dest = Path(datasets_dir) / wallet_id
        dest.mkdir(parents=True, exist_ok=True)

        mock_boto3, mock_s3 = self._mock_boto3()
        def fake_download(bucket, key, path):
            Path(path).write_text("test data")
        mock_s3.download_file.side_effect = fake_download

        with patch.dict("sys.modules", {"boto3": mock_boto3}):
            resp = c.post(f"/api/cloud-accounts/{account_id}/import", json={
                "file_key": "data.csv"
            })
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["success"] is True
        assert data["filename"] == "data.csv"

    def test_delete_s3_account(self, client):
        c, _, _, _ = client
        account_id = getattr(self.__class__, "account_id", None)
        if not account_id:
            pytest.skip("No S3 account created")
        resp = c.delete(f"/api/cloud-accounts/{account_id}")
        assert resp.status_code == 200
        assert resp.get_json()["success"] is True


class TestGCSAccountLifecycle:
    """Test GCS account with service account JSON credentials."""

    FAKE_SA_JSON = json.dumps({
        "type": "service_account",
        "project_id": "test-project",
        "private_key_id": "key123",
        "private_key": "-----BEGIN RSA PRIVATE KEY-----\nfake\n-----END RSA PRIVATE KEY-----\n",
        "client_email": "test@test-project.iam.gserviceaccount.com",
        "client_id": "123456789",
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token",
    })

    def test_create_gcs_account(self, client):
        c, _, _, _ = client
        # GCS service account validation only checks JSON structure, no HTTP call needed
        resp = c.post("/api/cloud-accounts", json={
            "provider": "gcs",
            "label": "Test GCS",
            "service_account_json": self.FAKE_SA_JSON,
            "project_id": "test-project",
            "bucket": "my-gcs-bucket",
        })
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["success"] is True
        assert data["provider"] == "gcs"
        self.__class__.account_id = data["id"]

    def test_browse_gcs(self, client):
        c, _, _, _ = client
        account_id = getattr(self.__class__, "account_id", None)
        if not account_id:
            pytest.skip("No GCS account created")
        mock_resp = _make_urlopen_response({
            "items": [{"name": "train.jsonl", "size": "2048", "updated": "2024-01-01"}],
            "prefixes": ["data/"],
        })
        with patch("urllib.request.urlopen", return_value=mock_resp):
            resp = c.get(f"/api/cloud-accounts/{account_id}/browse")
        assert resp.status_code == 200
        data = resp.get_json()
        assert "items" in data

    def test_import_from_gcs(self, client):
        c, _, wallet_id, datasets_dir = client
        account_id = getattr(self.__class__, "account_id", None)
        if not account_id:
            pytest.skip("No GCS account created")
        dest = Path(datasets_dir) / wallet_id
        dest.mkdir(parents=True, exist_ok=True)

        # Mock the JWT signing + token exchange + file download.
        # _gcs_service_account_token tries to load the private key and sign a JWT.
        # We mock _gcs_service_account_token result via patching urlopen to return
        # a token response for the JWT exchange, then the actual file.
        # However, the RSA key loading happens before urlopen, so we need to mock
        # the cryptography key loading too.
        from cryptography.hazmat.primitives import serialization

        # Mock the entire GCS auth flow by patching key loading to return a mock key
        mock_key = MagicMock()
        mock_key.sign.return_value = b"fake_signature_bytes_here"

        token_resp = _make_urlopen_response({"access_token": "ya29.test_token"})
        file_resp = MagicMock()
        file_resp.read.side_effect = [b"test gcs data", b""]
        file_resp.__enter__ = MagicMock(return_value=file_resp)
        file_resp.__exit__ = MagicMock(return_value=False)

        with patch.object(serialization, "load_pem_private_key", return_value=mock_key), \
             patch("urllib.request.urlopen", side_effect=[token_resp, file_resp]):
            resp = c.post(f"/api/cloud-accounts/{account_id}/import", json={
                "file_key": "train.jsonl"
            })
        assert resp.status_code == 200
        assert resp.get_json()["success"] is True

    def test_delete_gcs_account(self, client):
        c, _, _, _ = client
        account_id = getattr(self.__class__, "account_id", None)
        if not account_id:
            pytest.skip("No GCS account created")
        resp = c.delete(f"/api/cloud-accounts/{account_id}")
        assert resp.status_code == 200


class TestHFAccountLifecycle:
    """Test HuggingFace account with API token."""

    def test_create_hf_account(self, client):
        c, _, _, _ = client
        mock_resp = _make_urlopen_response({"name": "testuser", "fullname": "Test User"})
        with patch("urllib.request.urlopen", return_value=mock_resp):
            resp = c.post("/api/cloud-accounts", json={
                "provider": "huggingface",
                "label": "Test HuggingFace",
                "token": "hf_testtoken123456789",
            })
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["success"] is True
        assert data["provider"] == "huggingface"
        self.__class__.account_id = data["id"]

    def test_browse_hf_datasets(self, client):
        c, _, _, _ = client
        account_id = getattr(self.__class__, "account_id", None)
        if not account_id:
            pytest.skip("No HF account created")
        # Two urlopen calls: whoami + dataset list
        whoami_resp = _make_urlopen_response({"name": "testuser"})
        datasets_resp = _make_urlopen_response([
            {"id": "testuser/my-dataset", "downloads": 500, "lastModified": "2024-01-01"},
        ])
        with patch("urllib.request.urlopen", side_effect=[whoami_resp, datasets_resp]):
            resp = c.get(f"/api/cloud-accounts/{account_id}/browse?type=datasets")
        assert resp.status_code == 200
        items = resp.get_json()["items"]
        assert len(items) >= 1
        assert items[0]["name"] == "testuser/my-dataset"

    def test_browse_hf_models(self, client):
        c, _, _, _ = client
        account_id = getattr(self.__class__, "account_id", None)
        if not account_id:
            pytest.skip("No HF account created")
        whoami_resp = _make_urlopen_response({"name": "testuser"})
        models_resp = _make_urlopen_response([
            {"id": "testuser/my-model", "downloads": 1000, "lastModified": "2024-01-01"},
        ])
        with patch("urllib.request.urlopen", side_effect=[whoami_resp, models_resp]):
            resp = c.get(f"/api/cloud-accounts/{account_id}/browse?type=models")
        assert resp.status_code == 200
        items = resp.get_json()["items"]
        assert len(items) >= 1

    def test_import_from_hf(self, client):
        c, _, wallet_id, datasets_dir = client
        account_id = getattr(self.__class__, "account_id", None)
        if not account_id:
            pytest.skip("No HF account created")
        dest = Path(datasets_dir) / wallet_id
        dest.mkdir(parents=True, exist_ok=True)

        # Mock the datasets library
        mock_ds = MagicMock()
        mock_ds.__iter__ = MagicMock(return_value=iter([
            {"text": "hello world"},
            {"text": "test data"},
        ]))

        with patch("datasets.load_dataset", return_value=mock_ds):
            resp = c.post(f"/api/cloud-accounts/{account_id}/import", json={
                "file_key": "testuser/my-dataset"
            })
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["success"] is True
        assert data["row_count"] == 2

    def test_delete_hf_account(self, client):
        c, _, _, _ = client
        account_id = getattr(self.__class__, "account_id", None)
        if not account_id:
            pytest.skip("No HF account created")
        resp = c.delete(f"/api/cloud-accounts/{account_id}")
        assert resp.status_code == 200


# ─── OAuth Flow Tests ───────────────────────────────────────────────────────

class TestOAuthFlows:
    """Test OAuth initiation and callback flows."""

    def test_oauth_authorize_hf_no_client_id(self, client):
        c, _, _, _ = client
        with patch.dict(os.environ, {"HUGGINGFACE_CLIENT_ID": ""}, clear=False):
            resp = c.get("/api/oauth/authorize/huggingface?token=elk_fake")
            assert resp.status_code == 500

    def test_oauth_authorize_unknown_provider(self, client):
        c, _, _, _ = client
        resp = c.get("/api/oauth/authorize/dropbox")
        assert resp.status_code == 400

    def test_oauth_callback_missing_code(self, client):
        c, _, _, _ = client
        resp = c.get("/api/oauth/callback/huggingface")
        assert resp.status_code == 400

    def test_oauth_callback_invalid_state(self, client):
        c, _, _, _ = client
        resp = c.get("/api/oauth/callback/huggingface?code=abc&state=invalid")
        assert resp.status_code == 400

    def test_oauth_callback_error_parameter(self, client):
        c, _, _, _ = client
        resp = c.get("/api/oauth/callback/huggingface?error=access_denied&error_description=User+denied")
        assert resp.status_code == 400
        assert b"User denied" in resp.data


# ─── Credential Encryption Tests ────────────────────────────────────────────

class TestCredentialEncryption:
    """Verify that credentials are encrypted and decrypted correctly."""

    def test_encrypt_decrypt_roundtrip(self, app_and_db):
        _, _, wallet_id, _, _ = app_and_db
        from elysium_crypto_v2 import ChaCha20Cipher
        cipher = ChaCha20Cipher.generate()

        original_creds = {"token": "hf_secret123", "username": "testuser"}
        plaintext = json.dumps(original_creds).encode("utf-8")
        encrypted = cipher.encrypt(plaintext, wallet_id.encode("utf-8"))
        encoded = base64.b64encode(encrypted).decode("utf-8")

        decoded = base64.b64decode(encoded)
        decrypted = cipher.decrypt(decoded, wallet_id.encode("utf-8"))
        result = json.loads(decrypted.decode("utf-8"))

        assert result == original_creds

    def test_wrong_wallet_fails_decrypt(self, app_and_db):
        _, _, wallet_id, _, _ = app_and_db
        from elysium_crypto_v2 import ChaCha20Cipher
        cipher = ChaCha20Cipher.generate()

        plaintext = json.dumps({"token": "secret"}).encode("utf-8")
        encrypted = cipher.encrypt(plaintext, wallet_id.encode("utf-8"))

        with pytest.raises(Exception):
            cipher.decrypt(encrypted, b"wrong_wallet_id")


# ─── GDPR Report Tests ─────────────────────────────────────────────────────

class TestGDPRReport:
    """Test GDPR Article 30 report generation."""

    def test_generate_gdpr_record_via_api(self, client):
        c, _, _, _ = client
        resp = c.get("/api/v1/compliance/gdpr-report")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["report_type"] == "gdpr_article_30"
        assert "controller" in data
        assert "data_subject" in data
        assert "purposes_of_processing" in data
        assert "security_measures" in data
        assert data["controller"]["name"] == "Elysium AI Platform"

    def test_gdpr_record_has_real_user_data(self, compliance):
        reporter, wallet_id = compliance
        record = reporter.generate_gdpr_record(wallet_id)
        assert record["data_subject"]["wallet_id"] == wallet_id
        assert record["generated_at"] is not None
        assert isinstance(record["total_jobs"], int)

    def test_gdpr_record_includes_privacy_levels(self, compliance):
        reporter, wallet_id = compliance
        record = reporter.generate_gdpr_record(wallet_id)
        assert "privacy_levels_used" in record
        assert isinstance(record["privacy_levels_used"], dict)


# ─── DSAR Tests ─────────────────────────────────────────────────────────────

class TestDSAR:
    """Test Data Subject Access Request export."""

    def test_generate_dsar_via_api(self, client):
        c, _, _, _ = client
        resp = c.get("/api/v1/compliance/dsar")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["report_type"] == "dsar_response"
        assert "data_subject" in data
        assert "personal_data_held" in data
        assert "right_to_erasure" in data
        assert "right_to_portability" in data

    def test_dsar_exports_all_user_data(self, compliance):
        reporter, wallet_id = compliance
        dsar = reporter.generate_dsar(wallet_id)
        subject = dsar["data_subject"]
        assert subject["wallet_id"] == wallet_id
        held = dsar["personal_data_held"]
        assert "profile" in held
        assert "jobs" in held
        assert "audit_log_entries" in held

    def test_dsar_includes_erasure_info(self, compliance):
        reporter, wallet_id = compliance
        dsar = reporter.generate_dsar(wallet_id)
        erasure = dsar["right_to_erasure"]
        assert len(erasure["erasable"]) > 0
        assert len(erasure["non_erasable"]) > 0

    def test_dsar_includes_portability(self, compliance):
        reporter, wallet_id = compliance
        dsar = reporter.generate_dsar(wallet_id)
        portability = dsar["right_to_portability"]
        assert "JSON" in portability["formats"]


# ─── DPIA Tests ─────────────────────────────────────────────────────────────

class TestDPIA:
    """Test Data Protection Impact Assessment."""

    def test_generate_dpia_via_api(self, client):
        c, _, _, _ = client
        resp = c.get("/api/v1/compliance/dpia/test-job-001")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["report_type"] == "dpia"
        assert data["job_id"] == "test-job-001"
        assert "risk_rating" in data
        assert "safeguards" in data

    def test_dpia_reflects_privacy_level(self, compliance):
        reporter, _ = compliance
        dpia = reporter.generate_dpia("test-job-001")
        assert dpia["risks_to_data_subjects"]["privacy_level"] == "high"
        assert dpia["risks_to_data_subjects"]["dp_enabled"] is True
        assert dpia["risk_rating"] == "medium"

    def test_dpia_missing_job(self, compliance):
        reporter, _ = compliance
        dpia = reporter.generate_dpia("nonexistent-job")
        assert "error" in dpia

    def test_dpia_includes_safeguards(self, compliance):
        reporter, _ = compliance
        dpia = reporter.generate_dpia("test-job-001")
        safeguards = dpia["safeguards"]
        assert any("mTLS" in s for s in safeguards)
        assert any("ChaCha20" in s for s in safeguards)
        assert any("Differential privacy" in s for s in safeguards)


# ─── Cloud List & Wallet Isolation ──────────────────────────────────────────

class TestWalletIsolation:
    """Verify that users can only access their own cloud accounts."""

    def test_list_accounts(self, client):
        c, db, wallet_id, _ = client
        # Create an account first
        mock_resp = _make_urlopen_response({"name": "testuser"})
        with patch("urllib.request.urlopen", return_value=mock_resp):
            c.post("/api/cloud-accounts", json={
                "provider": "huggingface",
                "label": "My HF",
                "token": "hf_mytoken",
            })

        resp = c.get("/api/cloud-accounts")
        assert resp.status_code == 200
        accounts = resp.get_json()["accounts"]
        assert len(accounts) >= 1
        for acc in accounts:
            db_account = db.get_cloud_account(acc["id"], wallet_id)
            assert db_account is not None

    def test_access_nonexistent_account_fails(self, client):
        c, _, _, _ = client
        resp = c.get("/api/cloud-accounts/999999/browse")
        assert resp.status_code == 404


# ─── Input Validation ───────────────────────────────────────────────────────

class TestInputValidation:
    """Test validation of inputs to cloud account endpoints."""

    def test_invalid_provider_rejected(self, client):
        c, _, _, _ = client
        resp = c.post("/api/cloud-accounts", json={
            "provider": "dropbox",
            "label": "Bad Provider",
            "token": "abc",
        })
        assert resp.status_code == 400

    def test_missing_label_rejected(self, client):
        c, _, _, _ = client
        resp = c.post("/api/cloud-accounts", json={
            "provider": "huggingface",
            "label": "",
            "token": "hf_abc",
        })
        assert resp.status_code == 400

    def test_s3_missing_keys_rejected(self, client):
        c, _, _, _ = client
        resp = c.post("/api/cloud-accounts", json={
            "provider": "s3",
            "label": "Bad S3",
            "access_key_id": "",
            "secret_access_key": "",
        })
        assert resp.status_code == 400

    def test_gcs_missing_sa_json_rejected(self, client):
        c, _, _, _ = client
        resp = c.post("/api/cloud-accounts", json={
            "provider": "gcs",
            "label": "Bad GCS",
            "service_account_json": "",
        })
        assert resp.status_code == 400

    def test_import_empty_file_key_rejected(self, client):
        c, _, _, _ = client
        resp = c.post("/api/cloud-accounts/1/import", json={"file_key": ""})
        assert resp.status_code in (400, 404)

    def test_import_invalid_filename_rejected(self, client):
        c, _, _, _ = client
        resp = c.post("/api/cloud-accounts/1/import", json={"file_key": "../../etc/passwd"})
        assert resp.status_code in (400, 404)


# ─── Compliance Report Export Format ────────────────────────────────────────

class TestComplianceExportFormats:
    """Test that compliance reports can be exported in multiple formats."""

    def test_export_json(self, compliance):
        reporter, wallet_id = compliance
        record = reporter.generate_gdpr_record(wallet_id)
        exported = reporter.export_report(record, fmt="json")
        parsed = json.loads(exported)
        assert parsed["report_type"] == "gdpr_article_30"

    def test_export_text(self, compliance):
        reporter, wallet_id = compliance
        record = reporter.generate_gdpr_record(wallet_id)
        exported = reporter.export_report(record, fmt="text")
        assert "Report Type" in exported
        assert "Controller" in exported

    def test_export_html(self, compliance):
        reporter, wallet_id = compliance
        record = reporter.generate_gdpr_record(wallet_id)
        exported = reporter.export_report(record, fmt="html")
        assert "<!DOCTYPE html>" in exported
        assert "Gdpr Article 30" in exported

    def test_export_unsupported_format_raises(self, compliance):
        reporter, wallet_id = compliance
        record = reporter.generate_gdpr_record(wallet_id)
        with pytest.raises(ValueError, match="Unsupported export format"):
            reporter.export_report(record, fmt="pdf")


# ─── Privacy Summary (Dashboard Widget) ────────────────────────────────────

class TestPrivacySummary:
    """Test the compliance summary endpoint used by the dashboard."""

    def test_privacy_summary_via_api(self, client):
        c, _, _, _ = client
        resp = c.get("/api/v1/privacy/summary")
        assert resp.status_code == 200
        data = resp.get_json()
        assert "compliance_score" in data
        assert "datasets_with_pii_scan" in data
        assert "active_retention_policies" in data
        assert "deletion_proofs_verified" in data
        assert isinstance(data["compliance_score"], (int, float))

    def test_compliance_score_range(self, compliance):
        reporter, wallet_id = compliance
        summary = reporter.get_compliance_summary(wallet_id)
        assert 0 <= summary["compliance_score"] <= 100


# ─── Integration: Cloud → Dataset Available ────────────────────────────────

class TestCloudToDatasetIntegration:
    """Test that an imported cloud file becomes available as a dataset."""

    def test_hf_import_creates_dataset_file(self, client):
        c, db, wallet_id, datasets_dir = client
        # Create HF account
        whoami = _make_urlopen_response({"name": "testuser"})
        with patch("urllib.request.urlopen", return_value=whoami):
            resp = c.post("/api/cloud-accounts", json={
                "provider": "huggingface",
                "label": "Import Test HF",
                "token": "hf_importtest",
            })
        account_id = resp.get_json()["id"]

        # Mock the HF datasets library for import
        mock_ds = MagicMock()
        mock_ds.__iter__ = MagicMock(return_value=iter([
            {"text": "hello world"},
            {"text": "second row"},
        ]))

        with patch("datasets.load_dataset", return_value=mock_ds):
            resp = c.post(f"/api/cloud-accounts/{account_id}/import", json={
                "file_key": "testuser/dataset"
            })
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["success"] is True
        assert data["row_count"] == 2

        # Verify JSONL file was created in user directory
        user_dir = Path(datasets_dir) / wallet_id
        jsonl_files = list(user_dir.glob("*.jsonl"))
        assert len(jsonl_files) >= 1
        content = jsonl_files[0].read_text(encoding="utf-8")
        assert "hello world" in content
