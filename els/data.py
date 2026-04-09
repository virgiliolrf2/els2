# Els Data Module - Multi-Source Dataset Loading
"""
Flexible data loading from HuggingFace Hub, local files, S3, HTTP, Parquet,
Google Cloud Storage, Azure Blob, PostgreSQL, MongoDB, Delta Lake, and SFTP.
Supports column mapping, automatic format detection, and unified credentials.
"""

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Optional, Dict, Any, List, Union


# ---------------------------------------------------------------------------
# Unified Credential Resolution
# ---------------------------------------------------------------------------

def _mask_secret(value: str) -> str:
    """Mask a secret value for safe logging."""
    if not value or len(value) <= 6:
        return "***"
    return value[:3] + "***" + value[-3:]


def _resolve_credentials(source_type: str, **kwargs) -> Dict[str, Any]:
    """
    Resolve credentials for a given source type.

    Priority:
        1. Explicit kwargs
        2. Environment variables (provider-specific)
        3. ~/.elysium/credentials.json (optional fallback)
    """
    creds: Dict[str, Any] = {}

    # Provider-specific env var mappings
    env_maps = {
        "gcs": {
            "gcs_credentials": "GOOGLE_APPLICATION_CREDENTIALS",
            "gcs_project": "GCLOUD_PROJECT",
        },
        "azure": {
            "azure_connection_string": "AZURE_STORAGE_CONNECTION_STRING",
            "azure_account_key": "AZURE_STORAGE_ACCOUNT_KEY",
            "azure_account_name": "AZURE_STORAGE_ACCOUNT_NAME",
        },
        "huggingface": {
            "token": "HF_TOKEN",
        },
        "postgres": {},   # credentials come from URI
        "mongodb": {},     # credentials come from URI
        "sftp": {
            "sftp_key_path": "ELYSIUM_SFTP_KEY_PATH",
        },
        "s3": {
            "aws_access_key_id": "AWS_ACCESS_KEY_ID",
            "aws_secret_access_key": "AWS_SECRET_ACCESS_KEY",
        },
        "delta": {},
    }

    mapping = env_maps.get(source_type, {})

    # Step 1: explicit kwargs
    for key, env_var in mapping.items():
        if kwargs.get(key):
            creds[key] = kwargs[key]
        elif os.environ.get(env_var):
            creds[key] = os.environ[env_var]

    # Step 2: fallback to credentials file
    creds_file = Path.home() / ".elysium" / "credentials.json"
    if creds_file.exists():
        try:
            with open(creds_file, "r") as f:
                file_creds = json.load(f)
            provider_creds = file_creds.get(source_type, {})
            for key in mapping:
                if key not in creds and key in provider_creds:
                    creds[key] = provider_creds[key]
        except Exception:
            pass

    # Log resolved keys (never values)
    if creds:
        safe_keys = ", ".join(creds.keys())
        print(f"[ELS] 🔑 Credentials resolved for {source_type}: [{safe_keys}]")

    return creds


# ---------------------------------------------------------------------------
# Data Source Router
# ---------------------------------------------------------------------------

class DataSourceRouter:
    """
    Auto-detects data source type and routes to appropriate loader.

    Supported formats:
        - HuggingFace Hub: "username/dataset_name"
        - Local JSON/JSONL: "./data.json" or "./data.jsonl"
        - S3: "s3://bucket/path/data.json"
        - HTTP(S): "https://example.com/data.jsonl"
        - Parquet: "./data.parquet"
        - Google Cloud Storage: "gs://bucket/path/file.json"
        - Azure Blob: "az://container/blob" or "https://*.blob.core.windows.net/..."
        - PostgreSQL: "postgres://..." or "postgresql://..."
        - MongoDB: "mongodb://..."
        - Delta Lake: path ending in .delta or format="delta"
        - SFTP: "sftp://host/path/file.json"
    """

    @staticmethod
    def detect_source(path: str) -> str:
        """Detect the source type from path."""
        path_lower = path.lower().strip()

        # --- Cloud / Protocol-based ---
        if path_lower.startswith("gs://"):
            return "gcs"
        elif path_lower.startswith("az://"):
            return "azure"
        elif ".blob.core.windows.net" in path_lower:
            return "azure"
        elif path_lower.startswith("s3://"):
            return "s3"
        elif path_lower.startswith("sftp://"):
            return "sftp"

        # --- Databases ---
        elif path_lower.startswith(("postgres://", "postgresql://")):
            return "postgres"
        elif path_lower.startswith("mongodb://") or path_lower.startswith("mongodb+srv://"):
            return "mongodb"

        # --- Delta Lake ---
        elif path_lower.endswith(".delta") or path_lower.endswith(".delta/"):
            return "delta"

        # --- HTTP (check after Azure blob URL) ---
        elif path_lower.startswith(("http://", "https://")):
            if "huggingface.co/datasets/" in path_lower:
                return "huggingface"
            return "http"

        # --- Embedded HuggingFace URL in local path ---
        elif "huggingface.co/datasets/" in path_lower:
            return "huggingface"

        # --- Local files ---
        elif path_lower.endswith(".parquet"):
            return "parquet"
        elif path_lower.endswith((".json", ".jsonl")):
            return "json"
        elif path_lower.endswith((".csv", ".tsv")):
            return "csv"
        elif "/" in path and not os.path.exists(path):
            # Likely a HuggingFace dataset ID (e.g. "tatsu-lab/alpaca")
            return "huggingface"
        elif os.path.exists(path):
            if path_lower.endswith((".json", ".jsonl")):
                return "json"
            elif path_lower.endswith(".parquet"):
                return "parquet"
            elif path_lower.endswith((".csv", ".tsv")):
                return "csv"
            elif os.path.isdir(path):
                return "directory"
            else:
                return "unknown"
        else:
            # Default to HuggingFace
            return "huggingface"

    @staticmethod
    def _extract_hf_dataset_id(url: str) -> str:
        """Extract HuggingFace dataset ID from a URL like https://huggingface.co/datasets/Org/Name.

        Handles:
            - https://huggingface.co/datasets/tatsu-lab/alpaca
            - https://huggingface.co/datasets/Salesforce/wikitext
            - https://huggingface.co/datasets/wikitext  (single-name)
            - https://huggingface.co/datasets/imdb/viewer/plain_text/train
            - Embedded paths: /home/.../https:/huggingface.co/datasets/Org/Name
        """
        # Try org/name first (most common)
        match = re.search(r'huggingface\.co/datasets/([^/\s?#]+/[^/\s?#]+)', url)
        if match:
            # Strip trailing path segments like /viewer, /tree, etc.
            dataset_id = match.group(1)
            # Remove known HF UI paths that could be captured
            for suffix in ['/viewer', '/tree', '/blob', '/resolve', '/raw', '/discussions']:
                if dataset_id.endswith(suffix.lstrip('/')):
                    dataset_id = dataset_id[:dataset_id.rfind('/')]
                    break
            return dataset_id

        # Try single-name datasets (e.g. wikitext, imdb, ag_news)
        match = re.search(r'huggingface\.co/datasets/([^/\s?#]+)', url)
        if match:
            return match.group(1)

        return url

    @staticmethod
    def load(path: str, **kwargs) -> Any:
        """Load data from detected source."""
        # Allow overriding detected type via kwarg
        source_type = kwargs.pop("source_type", None) or DataSourceRouter.detect_source(path)

        # Delta can also be triggered by format kwarg
        if kwargs.get("format") == "delta":
            source_type = "delta"

        print(f"[ELS] 📦 Detected source type: {source_type}")

        if source_type == "huggingface":
            if path.lower().startswith(("http://", "https://")) or "huggingface.co/datasets/" in path.lower():
                path = DataSourceRouter._extract_hf_dataset_id(path)
                print(f"[ELS] 🔗 Extracted HF dataset ID: {path}")
            return _load_huggingface(path, **kwargs)
        elif source_type == "s3":
            return _load_s3(path, **kwargs)
        elif source_type == "http":
            return _load_http(path, **kwargs)
        elif source_type == "json":
            return _load_json(path, **kwargs)
        elif source_type == "csv":
            return _load_csv(path, **kwargs)
        elif source_type == "parquet":
            return _load_parquet(path, **kwargs)
        elif source_type == "directory":
            return _load_directory(path, **kwargs)
        elif source_type == "gcs":
            return _load_gcs(path, **kwargs)
        elif source_type == "azure":
            return _load_azure(path, **kwargs)
        elif source_type == "postgres":
            return _load_postgres(path, **kwargs)
        elif source_type == "mongodb":
            return _load_mongodb(path, **kwargs)
        elif source_type == "delta":
            return _load_delta(path, **kwargs)
        elif source_type == "sftp":
            return _load_sftp(path, **kwargs)
        else:
            raise ValueError(f"Unknown source type for path: {path}")


# ---------------------------------------------------------------------------
# Helper: parse downloaded content based on file extension
# ---------------------------------------------------------------------------

def _parse_content_by_extension(content: Union[str, bytes], key: str) -> Any:
    """Parse downloaded content based on file extension. Returns a Dataset.

    Supports: .parquet, .csv, .tsv, .json, .jsonl
    """
    from datasets import Dataset, load_dataset
    import io

    key_lower = key.lower()

    if key_lower.endswith(".parquet"):
        with tempfile.NamedTemporaryFile(suffix=".parquet", delete=False) as tmp:
            tmp.write(content if isinstance(content, bytes) else content.encode("utf-8"))
            tmp_path = tmp.name
        try:
            ds = load_dataset("parquet", data_files=tmp_path)
            if "train" in ds:
                ds = ds["train"]
            return ds
        finally:
            os.unlink(tmp_path)

    elif key_lower.endswith((".csv", ".tsv")):
        suffix = ".tsv" if key_lower.endswith(".tsv") else ".csv"
        raw = content if isinstance(content, bytes) else content.encode("utf-8")
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
            tmp.write(raw)
            tmp_path = tmp.name
        try:
            sep = "\t" if suffix == ".tsv" else ","
            ds = load_dataset("csv", data_files=tmp_path, delimiter=sep)
            if "train" in ds:
                ds = ds["train"]
            return ds
        finally:
            os.unlink(tmp_path)

    else:
        # Text-based: JSON or JSONL
        text = content if isinstance(content, str) else content.decode("utf-8")
        if key_lower.endswith(".jsonl"):
            data = [json.loads(line) for line in text.split("\n") if line.strip()]
        else:
            data = json.loads(text)
            if not isinstance(data, list):
                data = [data]
        return Dataset.from_list(data)


# ---------------------------------------------------------------------------
# Existing Loaders (updated)
# ---------------------------------------------------------------------------

def _load_huggingface(path: str, split: str = "train", **kwargs) -> Any:
    """Load dataset from HuggingFace Hub (supports token auth for private/gated datasets)."""
    from datasets import load_dataset

    name = kwargs.pop('name', None)

    # Resolve HF token
    creds = _resolve_credentials("huggingface", **kwargs)
    token = kwargs.pop("token", None) or kwargs.pop("hf_token", None) or creds.get("token")

    # Auto-detect config if not provided
    if name is None:
        try:
            from datasets import get_dataset_config_names
            config_kwargs = {"token": token} if token else {}
            configs = get_dataset_config_names(path, **config_kwargs)
            if configs and len(configs) > 0:
                name = configs[0]
                print(f"[ELS] ℹ️ Auto-selected dataset config: {name}")
        except Exception:
            pass

    load_kwargs = {k: v for k, v in kwargs.items() if k not in (
        "gcs_credentials", "gcs_project", "azure_connection_string",
        "azure_account_key", "azure_account_name", "sftp_key_path",
        "credentials",
    )}
    if token:
        load_kwargs["token"] = token

    print(f"[ELS] 🤗 Loading from HuggingFace: {path}" + (f" (config: {name})" if name else ""))
    dataset = load_dataset(path, name, split=split, **load_kwargs)
    print(f"[ELS] ✅ Loaded {len(dataset)} samples")
    return dataset


def _load_json(path: str, **kwargs) -> Any:
    """Load dataset from local JSON/JSONL file."""
    from datasets import Dataset

    print(f"[ELS] 📄 Loading from JSON: {path}")

    with open(path, 'r', encoding='utf-8') as f:
        if path.endswith(".jsonl"):
            data = [json.loads(line) for line in f if line.strip()]
        else:
            data = json.load(f)
            if isinstance(data, dict):
                if all(isinstance(v, list) for v in data.values()):
                    pass  # Already in correct format
                else:
                    data = [data]
            elif not isinstance(data, list):
                data = [data]

    dataset = Dataset.from_list(data) if isinstance(data, list) else Dataset.from_dict(data)
    print(f"[ELS] ✅ Loaded {len(dataset)} samples")
    return dataset


def _load_csv(path: str, **kwargs) -> Any:
    """Load dataset from CSV/TSV file."""
    from datasets import load_dataset

    print(f"[ELS] 📊 Loading from CSV: {path}")

    # Detect separator
    sep = kwargs.pop("sep", kwargs.pop("delimiter", None))
    if sep is None and path.lower().endswith(".tsv"):
        sep = "\t"

    load_kwargs = {}
    if sep:
        load_kwargs["delimiter"] = sep

    dataset = load_dataset("csv", data_files=path, **load_kwargs)

    if "train" in dataset:
        dataset = dataset["train"]

    print(f"[ELS] ✅ Loaded {len(dataset)} samples")
    return dataset


def _load_parquet(path: str, **kwargs) -> Any:
    """Load dataset from Parquet file."""
    from datasets import load_dataset

    print(f"[ELS] 📊 Loading from Parquet: {path}")
    dataset = load_dataset("parquet", data_files=path, **kwargs)

    if "train" in dataset:
        dataset = dataset["train"]

    print(f"[ELS] ✅ Loaded {len(dataset)} samples")
    return dataset


def _load_s3(path: str, **kwargs) -> Any:
    """Load dataset from S3/MinIO."""
    print(f"[ELS] ☁️ Loading from S3: {path}")

    try:
        import boto3
        from datasets import Dataset

        creds = _resolve_credentials("s3", **kwargs)

        # Parse S3 URI
        path_parts = path.replace("s3://", "").split("/", 1)
        bucket = path_parts[0]
        key = path_parts[1] if len(path_parts) > 1 else ""

        s3 = boto3.client(
            's3',
            endpoint_url=kwargs.get('endpoint_url'),
            aws_access_key_id=kwargs.get('aws_access_key_id') or creds.get('aws_access_key_id'),
            aws_secret_access_key=kwargs.get('aws_secret_access_key') or creds.get('aws_secret_access_key'),
        )

        response = s3.get_object(Bucket=bucket, Key=key)
        raw_bytes = response['Body'].read()

        dataset = _parse_content_by_extension(raw_bytes, key)
        print(f"[ELS] ✅ Loaded {len(dataset)} samples from S3")
        return dataset

    except ImportError:
        print("[ELS] ⚠️ boto3 not installed. Install with: pip install boto3")
        raise
    except Exception as e:
        print(f"[ELS] ❌ S3 load failed: {e}")
        raise


def _load_http(url: str, **kwargs) -> Any:
    """Load dataset from HTTP/HTTPS URL.

    Supports: JSON, JSONL, CSV, TSV, Parquet (auto-detected from URL extension).
    """
    import requests

    print(f"[ELS] 🌐 Loading from URL: {url}")

    response = requests.get(url, timeout=120, stream=True)
    response.raise_for_status()

    # Detect format from URL or content-type
    url_lower = url.lower().split('?')[0]  # strip query params

    if url_lower.endswith(('.parquet', '.csv', '.tsv')):
        raw_bytes = response.content
        dataset = _parse_content_by_extension(raw_bytes, url_lower)
    elif url_lower.endswith('.jsonl'):
        content = response.text
        data = [json.loads(line) for line in content.split('\n') if line.strip()]
        from datasets import Dataset
        dataset = Dataset.from_list(data)
    else:
        # Try to detect from content-type header
        content_type = response.headers.get('content-type', '').lower()
        content = response.text

        if 'text/csv' in content_type or 'text/tab-separated' in content_type:
            suffix = ".tsv" if 'tab-separated' in content_type else ".csv"
            dataset = _parse_content_by_extension(content.encode('utf-8'), f"data{suffix}")
        elif 'application/octet-stream' in content_type or 'parquet' in content_type:
            dataset = _parse_content_by_extension(response.content, "data.parquet")
        else:
            # Default: try JSON/JSONL
            from datasets import Dataset
            try:
                data = json.loads(content)
                if not isinstance(data, list):
                    data = [data]
            except json.JSONDecodeError:
                # Maybe JSONL
                data = [json.loads(line) for line in content.split('\n') if line.strip()]
            dataset = Dataset.from_list(data)

    print(f"[ELS] ✅ Loaded {len(dataset)} samples from URL")
    return dataset


def _load_directory(path: str, **kwargs) -> Any:
    """Load all data files from a directory (JSON, JSONL, CSV, Parquet)."""
    from datasets import Dataset, load_dataset, concatenate_datasets
    import csv

    print(f"[ELS] 📁 Loading from directory: {path}")

    dir_path = Path(path)
    datasets = []

    # JSON / JSONL files
    json_data = []
    for json_file in sorted(dir_path.glob("*.json")) + list(sorted(dir_path.glob("*.jsonl"))):
        with open(json_file, 'r', encoding='utf-8') as f:
            if json_file.suffix == ".jsonl":
                json_data.extend([json.loads(line) for line in f if line.strip()])
            else:
                content = json.load(f)
                if isinstance(content, list):
                    json_data.extend(content)
                else:
                    json_data.append(content)
    if json_data:
        datasets.append(Dataset.from_list(json_data))

    # CSV files
    csv_files = sorted(dir_path.glob("*.csv")) + list(sorted(dir_path.glob("*.tsv")))
    for csv_file in csv_files:
        ds = load_dataset("csv", data_files=str(csv_file),
                          delimiter="\t" if csv_file.suffix == ".tsv" else ",")
        if "train" in ds:
            ds = ds["train"]
        datasets.append(ds)

    # Parquet files
    parquet_files = sorted(dir_path.glob("*.parquet"))
    for pq_file in parquet_files:
        ds = load_dataset("parquet", data_files=str(pq_file))
        if "train" in ds:
            ds = ds["train"]
        datasets.append(ds)

    if not datasets:
        dataset = Dataset.from_list([])
    elif len(datasets) == 1:
        dataset = datasets[0]
    else:
        dataset = concatenate_datasets(datasets)

    print(f"[ELS] ✅ Loaded {len(dataset)} samples from directory")
    return dataset


# ---------------------------------------------------------------------------
# NEW: Google Cloud Storage Loader
# ---------------------------------------------------------------------------

def _load_gcs(path: str, **kwargs) -> Any:
    """Load dataset from Google Cloud Storage (gs://bucket/path/file)."""
    print(f"[ELS] ☁️ Loading from GCS: {path}")

    try:
        from google.cloud import storage as gcs_storage
        from datasets import Dataset

        creds = _resolve_credentials("gcs", **kwargs)

        # Parse gs://bucket/key
        stripped = path.replace("gs://", "")
        parts = stripped.split("/", 1)
        bucket_name = parts[0]
        blob_path = parts[1] if len(parts) > 1 else ""

        # Build client
        client_kwargs = {}
        creds_path = creds.get("gcs_credentials") or kwargs.get("gcs_credentials")
        if creds_path and os.path.isfile(creds_path):
            from google.oauth2 import service_account
            sa_creds = service_account.Credentials.from_service_account_file(creds_path)
            client_kwargs["credentials"] = sa_creds
        project = creds.get("gcs_project") or kwargs.get("gcs_project")
        if project:
            client_kwargs["project"] = project

        client = gcs_storage.Client(**client_kwargs)
        bucket = client.bucket(bucket_name)
        blob = bucket.blob(blob_path)

        raw_bytes = blob.download_as_bytes()

        dataset = _parse_content_by_extension(raw_bytes, blob_path)
        print(f"[ELS] ✅ Loaded {len(dataset)} samples from GCS")
        return dataset

    except ImportError:
        print("[ELS] ⚠️ google-cloud-storage not installed. Install with: pip install google-cloud-storage")
        raise
    except Exception as e:
        print(f"[ELS] ❌ GCS load failed: {e}")
        raise


# ---------------------------------------------------------------------------
# NEW: Azure Blob Storage Loader
# ---------------------------------------------------------------------------

def _load_azure(path: str, **kwargs) -> Any:
    """Load dataset from Azure Blob Storage (az://container/blob or https://*.blob.core.windows.net/...)."""
    print(f"[ELS] ☁️ Loading from Azure Blob: {path}")

    try:
        from azure.storage.blob import BlobServiceClient
        from datasets import Dataset

        creds = _resolve_credentials("azure", **kwargs)
        connection_string = (
            kwargs.get("azure_connection_string")
            or creds.get("azure_connection_string")
        )
        account_name = kwargs.get("azure_account_name") or creds.get("azure_account_name")
        account_key = kwargs.get("azure_account_key") or creds.get("azure_account_key")

        # Parse URI into container + blob_name
        path_lower = path.lower()
        if path_lower.startswith("az://"):
            stripped = path[len("az://"):]
            parts = stripped.split("/", 1)
            container_name = parts[0]
            blob_name = parts[1] if len(parts) > 1 else ""
        elif ".blob.core.windows.net" in path_lower:
            # https://<account>.blob.core.windows.net/<container>/<blob>
            from urllib.parse import urlparse
            parsed = urlparse(path)
            path_parts = parsed.path.lstrip("/").split("/", 1)
            container_name = path_parts[0]
            blob_name = path_parts[1] if len(path_parts) > 1 else ""
            if not account_name:
                account_name = parsed.hostname.split(".")[0]
        else:
            raise ValueError(f"Cannot parse Azure path: {path}")

        # Build client
        if connection_string:
            service_client = BlobServiceClient.from_connection_string(connection_string)
        elif account_name and account_key:
            service_client = BlobServiceClient(
                account_url=f"https://{account_name}.blob.core.windows.net",
                credential=account_key,
            )
        else:
            raise ValueError(
                "Azure credentials required. Set AZURE_STORAGE_CONNECTION_STRING env var "
                "or pass azure_connection_string / (azure_account_name + azure_account_key)."
            )

        blob_client = service_client.get_blob_client(container=container_name, blob=blob_name)
        raw_bytes = blob_client.download_blob().readall()

        dataset = _parse_content_by_extension(raw_bytes, blob_name)
        print(f"[ELS] ✅ Loaded {len(dataset)} samples from Azure Blob")
        return dataset

    except ImportError:
        print("[ELS] ⚠️ azure-storage-blob not installed. Install with: pip install azure-storage-blob")
        raise
    except Exception as e:
        print(f"[ELS] ❌ Azure Blob load failed: {e}")
        raise


# ---------------------------------------------------------------------------
# NEW: PostgreSQL Loader
# ---------------------------------------------------------------------------

def _load_postgres(uri: str, **kwargs) -> Any:
    """
    Load dataset from PostgreSQL.

    Args:
        uri: PostgreSQL connection URI (postgres:// or postgresql://)
        query: SQL query to execute (required kwarg)
    """
    print(f"[ELS] 🐘 Loading from PostgreSQL: {_mask_secret(uri)}")

    try:
        import psycopg2
        import psycopg2.extras
        from datasets import Dataset

        query = kwargs.get("query")
        if not query:
            raise ValueError("PostgreSQL loader requires 'query' kwarg with a SQL SELECT statement.")

        conn = psycopg2.connect(uri)
        try:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(query)
                rows = cur.fetchall()
        finally:
            conn.close()

        data = [dict(row) for row in rows]
        dataset = Dataset.from_list(data)
        print(f"[ELS] ✅ Loaded {len(dataset)} rows from PostgreSQL")
        return dataset

    except ImportError:
        print("[ELS] ⚠️ psycopg2 not installed. Install with: pip install psycopg2-binary")
        raise
    except Exception as e:
        print(f"[ELS] ❌ PostgreSQL load failed: {e}")
        raise


# ---------------------------------------------------------------------------
# NEW: MongoDB Loader
# ---------------------------------------------------------------------------

def _load_mongodb(uri: str, **kwargs) -> Any:
    """
    Load dataset from MongoDB.

    Args:
        uri: MongoDB connection URI (mongodb:// or mongodb+srv://)
        database: Database name (required kwarg)
        collection: Collection name (required kwarg)
        filter: Optional MongoDB query filter dict (default: {})
        limit: Optional max documents to return
    """
    print(f"[ELS] 🍃 Loading from MongoDB: {_mask_secret(uri)}")

    try:
        from pymongo import MongoClient
        from datasets import Dataset

        database = kwargs.get("database")
        collection = kwargs.get("collection")
        if not database or not collection:
            raise ValueError("MongoDB loader requires 'database' and 'collection' kwargs.")

        query_filter = kwargs.get("filter", {})
        limit = kwargs.get("limit", 0)

        client = MongoClient(uri)
        try:
            db = client[database]
            col = db[collection]
            cursor = col.find(query_filter)
            if limit:
                cursor = cursor.limit(limit)

            data = []
            for doc in cursor:
                # Convert ObjectId to string for serialization
                doc["_id"] = str(doc["_id"])
                data.append(doc)
        finally:
            client.close()

        dataset = Dataset.from_list(data)
        print(f"[ELS] ✅ Loaded {len(dataset)} documents from MongoDB")
        return dataset

    except ImportError:
        print("[ELS] ⚠️ pymongo not installed. Install with: pip install pymongo")
        raise
    except Exception as e:
        print(f"[ELS] ❌ MongoDB load failed: {e}")
        raise


# ---------------------------------------------------------------------------
# NEW: Delta Lake Loader
# ---------------------------------------------------------------------------

def _load_delta(path: str, **kwargs) -> Any:
    """
    Load dataset from Delta Lake table (local, S3, GCS, or Azure).

    Args:
        path: Path to .delta directory (local or cloud)
        version: Optional version number for time travel
        storage_options: Optional dict of storage credentials for cloud paths
    """
    print(f"[ELS] 🔺 Loading from Delta Lake: {path}")

    try:
        from deltalake import DeltaTable
        from datasets import Dataset

        dt_kwargs = {}
        version = kwargs.get("version")
        if version is not None:
            dt_kwargs["version"] = int(version)

        storage_options = kwargs.get("storage_options")
        if storage_options:
            dt_kwargs["storage_options"] = storage_options

        dt = DeltaTable(path, **dt_kwargs)
        df = dt.to_pandas()

        dataset = Dataset.from_pandas(df)
        print(f"[ELS] ✅ Loaded {len(dataset)} rows from Delta Lake" +
              (f" (version={version})" if version is not None else ""))
        return dataset

    except ImportError:
        print("[ELS] ⚠️ deltalake not installed. Install with: pip install deltalake")
        raise
    except Exception as e:
        print(f"[ELS] ❌ Delta Lake load failed: {e}")
        raise


# ---------------------------------------------------------------------------
# NEW: SFTP Loader
# ---------------------------------------------------------------------------

def _load_sftp(path: str, **kwargs) -> Any:
    """
    Load dataset from SFTP server.

    URI format: sftp://[user:pass@]host[:port]/path/to/file.json
    Extra kwargs: sftp_key_path (path to SSH private key)
    """
    print(f"[ELS] 📡 Loading from SFTP: {_mask_secret(path)}")

    try:
        import paramiko
        from datasets import Dataset
        from urllib.parse import urlparse

        creds = _resolve_credentials("sftp", **kwargs)

        parsed = urlparse(path)
        hostname = parsed.hostname
        port = parsed.port or 22
        username = parsed.username
        password = parsed.password
        remote_path = parsed.path  # e.g. /data/train.jsonl

        key_path = kwargs.get("sftp_key_path") or creds.get("sftp_key_path")

        # Connect
        transport = paramiko.Transport((hostname, port))
        try:
            if key_path:
                pkey = paramiko.RSAKey.from_private_key_file(key_path)
                transport.connect(username=username or "root", pkey=pkey)
            elif password:
                transport.connect(username=username, password=password)
            else:
                raise ValueError(
                    "SFTP requires credentials: include user:pass in URI or provide sftp_key_path."
                )

            sftp = paramiko.SFTPClient.from_transport(transport)
            try:
                # Download to temp file
                suffix = Path(remote_path).suffix or ".json"
                with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
                    sftp.getfo(remote_path, tmp)
                    tmp_path = tmp.name
            finally:
                sftp.close()
        finally:
            transport.close()

        # Parse the downloaded file
        try:
            if suffix == ".parquet":
                from datasets import load_dataset
                ds = load_dataset("parquet", data_files=tmp_path)
                dataset = ds["train"] if "train" in ds else ds
            else:
                with open(tmp_path, "r", encoding="utf-8") as f:
                    content = f.read()
                if suffix == ".jsonl":
                    data = [json.loads(line) for line in content.split("\n") if line.strip()]
                else:
                    data = json.loads(content)
                    if not isinstance(data, list):
                        data = [data]
                dataset = Dataset.from_list(data)
        finally:
            os.unlink(tmp_path)

        print(f"[ELS] ✅ Loaded {len(dataset)} samples from SFTP")
        return dataset

    except ImportError:
        print("[ELS] ⚠️ paramiko not installed. Install with: pip install paramiko")
        raise
    except Exception as e:
        print(f"[ELS] ❌ SFTP load failed: {e}")
        raise


# ---------------------------------------------------------------------------
# Streaming Loader
# ---------------------------------------------------------------------------

def prepare_text_dataset_streaming(
    path: str,
    format: str = "alpaca",
    split: str = "train",
    column_map: Optional[Dict[str, str]] = None,
    text_column: str = "text",
    max_samples: Optional[int] = None,
    **kwargs,
) -> Any:
    """
    Load a text dataset in streaming mode (no full RAM load).

    Returns an IterableDataset that supports .skip()/.take() for shard slicing.
    Use for large datasets (>50k samples) to avoid OOM.

    Args:
        path: Source path (HuggingFace ID, local file, or URL)
        format: Dataset format ("alpaca", "instruction-response", "chat", "raw")
        split: Dataset split
        column_map: Map source columns to expected format
        text_column: Column name for formatted text output
        max_samples: Limit number of samples
        **kwargs: Additional loader arguments (incl. token/hf_token for auth)

    Returns:
        IterableDataset in streaming mode
    """
    from datasets import load_dataset

    # Normalize HF URLs to dataset IDs
    if "huggingface.co/datasets/" in path.lower():
        path = DataSourceRouter._extract_hf_dataset_id(path)
        print(f"[ELS] 🔗 Extracted HF dataset ID: {path}")

    name = kwargs.pop('name', None)

    # Resolve HF token for streaming too
    creds = _resolve_credentials("huggingface", **kwargs)
    token = kwargs.pop("token", None) or kwargs.pop("hf_token", None) or creds.get("token")

    # Auto-detect config if not provided
    if name is None:
        try:
            from datasets import get_dataset_config_names
            config_kwargs = {"token": token} if token else {}
            configs = get_dataset_config_names(path, **config_kwargs)
            if configs and len(configs) > 0:
                name = configs[0]
                print(f"[ELS] ℹ️ Auto-selected dataset config: {name}")
        except Exception:
            pass

    # Strip credential kwargs that load_dataset doesn't understand
    load_kwargs = {k: v for k, v in kwargs.items() if k not in (
        "gcs_credentials", "gcs_project", "azure_connection_string",
        "azure_account_key", "azure_account_name", "sftp_key_path",
        "credentials",
    )}
    if token:
        load_kwargs["token"] = token

    print(f"[ELS] 🌊 Loading dataset in STREAMING mode: {path}" + (f" (config: {name})" if name else ""))
    dataset = load_dataset(path, name, split=split, streaming=True, **load_kwargs)

    # Apply column mapping
    if column_map:
        dataset = dataset.rename_columns(column_map)

    # Format based on type (streaming .map)
    if format == "alpaca":
        dataset = dataset.map(lambda row: _format_alpaca_row(row, text_column))
    elif format == "instruction-response":
        dataset = dataset.map(lambda row: _format_instruction_response_row(row, text_column))
    elif format == "chat":
        dataset = dataset.map(lambda row: _format_chat_row(row, text_column))
    # "raw" = no formatting

    if max_samples:
        dataset = dataset.take(max_samples)

    print(f"[ELS] ✅ Streaming dataset ready (format={format})")
    return dataset


# ---------------------------------------------------------------------------
# Format helpers (streaming row-level)
# ---------------------------------------------------------------------------

def _format_alpaca_row(row: dict, text_column: str) -> dict:
    """Format a single row in Alpaca style (for streaming .map)."""
    instruction = row.get("instruction", "")
    input_text = row.get("input", "")
    output = row.get("output", row.get("response", ""))
    if input_text:
        text = f"### Instruction:\n{instruction}\n\n### Input:\n{input_text}\n\n### Response:\n{output}"
    else:
        text = f"### Instruction:\n{instruction}\n\n### Response:\n{output}"
    return {text_column: text}


def _format_instruction_response_row(row: dict, text_column: str) -> dict:
    """Format a single row as instruction-response (for streaming .map)."""
    instruction = row.get("instruction", row.get("prompt", row.get("question", "")))
    response = row.get("response", row.get("output", row.get("answer", "")))
    text = f"### Instruction:\n{instruction}\n\n### Response:\n{response}"
    return {text_column: text}


def _format_chat_row(row: dict, text_column: str) -> dict:
    """Format a single chat row (for streaming .map)."""
    messages = row.get("messages", row.get("conversation", []))
    formatted = []
    for msg in messages:
        role = msg.get("role", msg.get("from", "user")).upper()
        content = msg.get("content", msg.get("value", ""))
        formatted.append(f"{role}: {content}")
    return {text_column: "\n".join(formatted)}


# ---------------------------------------------------------------------------
# Main Dataset Preparation (non-streaming)
# ---------------------------------------------------------------------------

def prepare_text_dataset(
    path: str,
    format: str = "alpaca",
    split: str = "train",
    column_map: Optional[Dict[str, str]] = None,
    text_column: str = "text",
    max_samples: Optional[int] = None,
    **kwargs,
) -> Any:
    """
    Prepare a text dataset for LLM fine-tuning.

    Args:
        path: Source path (HuggingFace ID, S3 URI, GCS, Azure, DB, local file, or URL)
        format: Dataset format ("alpaca", "instruction-response", "chat", "raw")
        split: Dataset split (for HuggingFace)
        column_map: Map source columns to expected format
        text_column: Column name for formatted text output
        max_samples: Limit number of samples (for testing)
        **kwargs: Additional loader arguments (incl. token, credentials)

    Returns:
        Formatted dataset ready for training

    Example:
        >>> dataset = els.data.prepare_text_dataset("philschmid/alpaca-20k", format="alpaca")
        >>> dataset = els.data.prepare_text_dataset("s3://mybucket/data.jsonl")
        >>> dataset = els.data.prepare_text_dataset("gs://mybucket/data.json")
        >>> dataset = els.data.prepare_text_dataset("postgres://user:pass@host/db", query="SELECT * FROM data")
    """
    # Load data
    kwargs['split'] = split
    dataset = DataSourceRouter.load(path, **kwargs)

    # Apply column mapping
    if column_map:
        dataset = dataset.rename_columns(column_map)

    # Limit samples
    if max_samples and len(dataset) > max_samples:
        dataset = dataset.select(range(max_samples))

    # Auto-detect format if "auto"
    if format == "auto":
        cols = dataset.column_names if hasattr(dataset, 'column_names') else []
        if "instruction" in cols and "output" in cols:
            format = "alpaca"
        elif "instruction" in cols and "response" in cols:
            format = "instruction-response"
        elif "conversations" in cols or "messages" in cols:
            format = "chat"
        elif text_column in cols:
            format = "raw"
        else:
            format = "alpaca"  # default fallback

    # Format based on type
    if format == "alpaca":
        dataset = _format_alpaca(dataset, text_column)
    elif format == "instruction-response":
        dataset = _format_instruction_response(dataset, text_column)
    elif format == "chat":
        dataset = _format_chat(dataset, text_column)
    # "raw" = no formatting

    print(f"[ELS] ✅ Dataset prepared: {len(dataset)} samples, format={format}")
    return dataset


# ---------------------------------------------------------------------------
# Format helpers (batch-level for non-streaming)
# ---------------------------------------------------------------------------

def _format_alpaca(dataset: Any, text_column: str) -> Any:
    """Format dataset in Alpaca style."""
    def format_row(row):
        instruction = row.get("instruction", "")
        input_text = row.get("input", "")
        output = row.get("output", row.get("response", ""))

        if input_text:
            text = f"### Instruction:\n{instruction}\n\n### Input:\n{input_text}\n\n### Response:\n{output}"
        else:
            text = f"### Instruction:\n{instruction}\n\n### Response:\n{output}"

        return {text_column: text}

    return dataset.map(format_row)


def _format_instruction_response(dataset: Any, text_column: str) -> Any:
    """Format dataset as instruction-response pairs."""
    def format_row(row):
        instruction = row.get("instruction", row.get("prompt", row.get("question", "")))
        response = row.get("response", row.get("output", row.get("answer", "")))

        text = f"### Instruction:\n{instruction}\n\n### Response:\n{response}"
        return {text_column: text}

    return dataset.map(format_row)


def _format_chat(dataset: Any, text_column: str) -> Any:
    """Format chat/conversation datasets."""
    def format_row(row):
        messages = row.get("messages", row.get("conversation", []))

        formatted = []
        for msg in messages:
            role = msg.get("role", msg.get("from", "user")).upper()
            content = msg.get("content", msg.get("value", ""))
            formatted.append(f"{role}: {content}")

        return {text_column: "\n".join(formatted)}

    return dataset.map(format_row)


# ---------------------------------------------------------------------------
# Vision Dataset
# ---------------------------------------------------------------------------

def prepare_vision_dataset(
    image_folder: str,
    metadata_file: str,
    image_column: str = "image",
    instruction_column: str = "instruction",
    response_column: str = "response",
    max_samples: Optional[int] = None,
    **kwargs,
) -> Any:
    """
    Prepare a vision dataset for VLM fine-tuning.

    Args:
        image_folder: Path to folder containing images (local or S3)
        metadata_file: JSON file with image-text pairs
        image_column: Column name for image filename/path
        instruction_column: Column name for instructions
        response_column: Column name for responses
        max_samples: Limit number of samples
        **kwargs: Additional arguments

    Returns:
        Dataset with 'image_path', 'instruction', 'response' columns
    """
    from datasets import Dataset
    from PIL import Image

    print(f"[ELS] 🖼️ Preparing vision dataset...")

    metadata_ds = DataSourceRouter.load(metadata_file, **kwargs)

    is_s3 = image_folder.startswith("s3://")

    def add_image_path(row):
        img_name = row.get(image_column, "")

        if is_s3:
            path = f"{image_folder.rstrip('/')}/{img_name}"
        else:
            path = str(Path(image_folder) / img_name)

        return {
            "image_path": path,
            "instruction": row.get(instruction_column, ""),
            "response": row.get(response_column, ""),
        }

    dataset = metadata_ds.map(add_image_path)

    if max_samples and len(dataset) > max_samples:
        dataset = dataset.select(range(max_samples))

    print(f"[ELS] ✅ Vision dataset prepared: {len(dataset)} samples")
    return dataset


# ---------------------------------------------------------------------------
# Direct S3 Helper (preserved for backwards compatibility)
# ---------------------------------------------------------------------------

def load_from_s3(
    bucket: str,
    key: str,
    endpoint_url: Optional[str] = None,
    aws_access_key_id: Optional[str] = None,
    aws_secret_access_key: Optional[str] = None,
) -> Any:
    """
    Direct helper to load data from S3/MinIO.

    Args:
        bucket: S3 bucket name
        key: Object key (path within bucket)
        endpoint_url: Custom endpoint (for MinIO)
        aws_access_key_id: AWS access key (or set via env)
        aws_secret_access_key: AWS secret key (or set via env)

    Returns:
        Dataset
    """
    s3_path = f"s3://{bucket}/{key}"
    return _load_s3(
        s3_path,
        endpoint_url=endpoint_url,
        aws_access_key_id=aws_access_key_id,
        aws_secret_access_key=aws_secret_access_key,
    )
