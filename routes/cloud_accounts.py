"""
Elysium Cloud Account Integration Routes
Connect AWS S3, Google Cloud Storage, and HuggingFace accounts.
Credentials encrypted at rest with ChaCha20-Poly1305 AEAD.
Supports OAuth login for HuggingFace and Google Cloud.
"""

import json
import os
import base64
import hashlib
import html
import time
import flask
from pathlib import Path
from flask import jsonify, request, redirect
from werkzeug.utils import secure_filename

# ── OAuth provider configuration ──

OAUTH_PROVIDERS = {
    'huggingface': {
        'auth_url': 'https://huggingface.co/oauth/authorize',
        'token_url': 'https://huggingface.co/oauth/token',
        'scopes': 'openid profile read-repos',
        'client_id_env': 'HUGGINGFACE_CLIENT_ID',
        'client_secret_env': 'HUGGINGFACE_CLIENT_SECRET',
    },
    'google': {
        'auth_url': 'https://accounts.google.com/o/oauth2/v2/auth',
        'token_url': 'https://oauth2.googleapis.com/token',
        'scopes': 'https://www.googleapis.com/auth/devstorage.read_only',
        'client_id_env': 'GOOGLE_CLIENT_ID',
        'client_secret_env': 'GOOGLE_CLIENT_SECRET',
        'extra_params': {'access_type': 'offline', 'prompt': 'consent'},
    },
}


def init_cloud_account_routes(app, db, log_fn, datasets_dir):
    """Register cloud account management routes."""

    def _resolve_user():
        api_key = request.headers.get('X-API-Key') or request.headers.get(
            'Authorization', '').replace('Bearer ', '')
        if api_key and api_key.startswith('elk_'):
            key_hash = hashlib.sha256(api_key.encode()).hexdigest()
            key_data = db.get_api_key_by_hash(key_hash)
            if key_data:
                wallet_id = key_data.get('wallet_id')
                if wallet_id:
                    user = db.get_user_by_wallet(wallet_id) if hasattr(db, 'get_user_by_wallet') else None
                    if user:
                        return user
                    email = key_data.get('user_email')
                    if email:
                        return db.get_user_by_email(email)
        if 'user_id' in flask.session:
            return db.get_user_by_email(flask.session['user_id'])
        return None

    def _get_cipher():
        """Get or create the ChaCha20 cipher for credential encryption."""
        from elysium_crypto_v2 import ChaCha20Cipher
        key = os.environ.get('CLOUD_ENCRYPTION_KEY')
        if not key:
            cipher = ChaCha20Cipher.generate()
            os.environ['CLOUD_ENCRYPTION_KEY'] = cipher.get_key_b64()
            log_fn("Auto-generated CLOUD_ENCRYPTION_KEY (set in env for persistence)")
            return cipher
        return ChaCha20Cipher.from_b64(key)

    def _encrypt_credentials(creds_dict, wallet_id):
        cipher = _get_cipher()
        plaintext = json.dumps(creds_dict).encode('utf-8')
        encrypted = cipher.encrypt(plaintext, wallet_id.encode('utf-8'))
        return base64.b64encode(encrypted).decode('utf-8')

    def _decrypt_credentials(account):
        cipher = _get_cipher()
        encrypted = base64.b64decode(account['encrypted_credentials'])
        plaintext = cipher.decrypt(encrypted, account['wallet_id'].encode('utf-8'))
        return json.loads(plaintext.decode('utf-8'))

    def _user_dir(wallet_id):
        d = Path(datasets_dir) / wallet_id
        d.mkdir(parents=True, exist_ok=True)
        return d

    # ── Validation helpers ──

    def _get_hf_token(creds):
        """Get the HF access token from either manual or OAuth credentials."""
        return creds.get('token') or creds.get('access_token', '')

    def _validate_huggingface(creds):
        """Validate HuggingFace token via whoami API."""
        import urllib.request
        token = _get_hf_token(creds)
        req = urllib.request.Request(
            'https://huggingface.co/api/whoami',
            headers={'Authorization': f"Bearer {token}", 'User-Agent': 'Elysium/1.0'}
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode('utf-8'))
                return True, {'username': data.get('name', data.get('fullname', ''))}
        except Exception as e:
            return False, {'error': str(e)}

    def _validate_s3(creds):
        """Validate AWS S3 credentials."""
        try:
            import boto3
            client = boto3.client(
                's3',
                aws_access_key_id=creds['access_key_id'],
                aws_secret_access_key=creds['secret_access_key'],
                region_name=creds.get('region', 'us-east-1')
            )
            client.list_buckets()
            return True, {'region': creds.get('region', 'us-east-1'), 'bucket': creds.get('bucket', '')}
        except ImportError:
            # Fallback: test with a simple HEAD request using SigV4
            return False, {'error': 'boto3 is not installed'}
        except Exception as e:
            return False, {'error': str(e)}

    def _validate_gcs(creds):
        """Validate Google Cloud Storage credentials (service account or OAuth)."""
        import urllib.request
        if creds.get('token_type') == 'oauth':
            # OAuth credentials — validate by testing the access token
            access_token = creds.get('access_token', '')
            try:
                req = urllib.request.Request(
                    'https://www.googleapis.com/oauth2/v2/userinfo',
                    headers={'Authorization': f'Bearer {access_token}', 'User-Agent': 'Elysium/1.0'},
                )
                with urllib.request.urlopen(req, timeout=15) as resp:
                    data = json.loads(resp.read().decode('utf-8'))
                    return True, {'email': data.get('email', ''), 'auth_method': 'oauth'}
            except Exception as e:
                return False, {'error': str(e)}
        try:
            sa = json.loads(creds['service_account_json']) if isinstance(creds['service_account_json'], str) else creds['service_account_json']
            # Simple validation: check required fields exist
            if 'client_email' not in sa or 'private_key' not in sa:
                return False, {'error': 'Invalid service account JSON: missing client_email or private_key'}
            project_id = creds.get('project_id', sa.get('project_id', ''))
            return True, {'project_id': project_id, 'bucket': creds.get('bucket', ''), 'client_email': sa.get('client_email', '')}
        except (json.JSONDecodeError, TypeError) as e:
            return False, {'error': f'Invalid service account JSON: {e}'}
        except Exception as e:
            return False, {'error': str(e)}

    # ── OAuth helpers ──

    def _get_oauth_redirect_uri(provider):
        from elysium_config import Config
        return f"{Config.BASE_URL}/api/oauth/callback/{provider}"

    def _create_oauth_state(wallet_id):
        """Encrypt wallet_id + nonce + timestamp into an opaque state parameter."""
        cipher = _get_cipher()
        payload = json.dumps({
            'wallet_id': wallet_id,
            'nonce': base64.b64encode(os.urandom(16)).decode(),
            'ts': time.time(),
        }).encode('utf-8')
        encrypted = cipher.encrypt(payload, b'oauth-state')
        return base64.urlsafe_b64encode(encrypted).decode('utf-8')

    def _verify_oauth_state(state):
        """Decrypt state and validate 10-minute TTL. Returns wallet_id or None."""
        try:
            cipher = _get_cipher()
            encrypted = base64.urlsafe_b64decode(state)
            plaintext = cipher.decrypt(encrypted, b'oauth-state')
            data = json.loads(plaintext.decode('utf-8'))
            if time.time() - data['ts'] > 600:  # 10 min TTL
                return None
            return data['wallet_id']
        except Exception:
            return None

    def _exchange_oauth_code(provider, code, redirect_uri):
        """Exchange authorization code for tokens at the provider's token endpoint."""
        import urllib.request
        import urllib.parse
        cfg = OAUTH_PROVIDERS[provider]
        client_id = os.environ.get(cfg['client_id_env'], '')
        client_secret = os.environ.get(cfg['client_secret_env'], '')
        body = urllib.parse.urlencode({
            'grant_type': 'authorization_code',
            'code': code,
            'redirect_uri': redirect_uri,
            'client_id': client_id,
            'client_secret': client_secret,
        }).encode('utf-8')
        req = urllib.request.Request(
            cfg['token_url'],
            data=body,
            headers={'Content-Type': 'application/x-www-form-urlencoded', 'User-Agent': 'Elysium/1.0'},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode('utf-8'))

    def _fetch_hf_user_info(access_token):
        """Get HuggingFace username via /api/whoami."""
        import urllib.request
        req = urllib.request.Request(
            'https://huggingface.co/api/whoami',
            headers={'Authorization': f'Bearer {access_token}', 'User-Agent': 'Elysium/1.0'},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode('utf-8'))
            return data.get('name', data.get('fullname', ''))

    def _fetch_google_user_info(access_token):
        """Get Google user email via userinfo endpoint."""
        import urllib.request
        req = urllib.request.Request(
            'https://www.googleapis.com/oauth2/v2/userinfo',
            headers={'Authorization': f'Bearer {access_token}', 'User-Agent': 'Elysium/1.0'},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode('utf-8'))
            return data.get('email', '')

    def _oauth_success_page(provider, account_id, origin):
        """Return HTML that postMessages success to opener and auto-closes."""
        return f"""<!DOCTYPE html>
<html><head><title>Elysium OAuth</title></head>
<body>
<p>Connected! This window will close automatically.</p>
<script>
if (window.opener) {{
  window.opener.postMessage({{
    type: 'oauth-success',
    provider: '{html.escape(provider)}',
    account_id: {int(account_id)}
  }}, '{html.escape(origin)}');
}}
setTimeout(function() {{ window.close(); }}, 1500);
</script>
</body></html>"""

    def _oauth_error_page(message):
        """Return HTML with escaped error message."""
        safe = html.escape(message)
        return f"""<!DOCTYPE html>
<html><head><title>Elysium OAuth Error</title></head>
<body>
<p>OAuth Error: {safe}</p>
<p>You may close this window.</p>
<script>
if (window.opener) {{
  window.opener.postMessage({{
    type: 'oauth-error',
    error: '{safe.replace(chr(39), "&#39;")}'
  }}, '*');
}}
</script>
</body></html>"""

    def _maybe_refresh_google_token(creds, account, wallet_id):
        """Refresh expired Google OAuth access token using refresh_token."""
        if creds.get('token_type') != 'oauth':
            return creds
        expires_at = creds.get('expires_at', 0)
        if time.time() < expires_at - 60:  # still valid (1 min buffer)
            return creds
        refresh_token = creds.get('refresh_token')
        if not refresh_token:
            return creds
        import urllib.request
        import urllib.parse
        cfg = OAUTH_PROVIDERS['google']
        client_id = os.environ.get(cfg['client_id_env'], '')
        client_secret = os.environ.get(cfg['client_secret_env'], '')
        body = urllib.parse.urlencode({
            'grant_type': 'refresh_token',
            'refresh_token': refresh_token,
            'client_id': client_id,
            'client_secret': client_secret,
        }).encode('utf-8')
        req = urllib.request.Request(
            cfg['token_url'],
            data=body,
            headers={'Content-Type': 'application/x-www-form-urlencoded', 'User-Agent': 'Elysium/1.0'},
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                token_data = json.loads(resp.read().decode('utf-8'))
            creds['access_token'] = token_data['access_token']
            creds['expires_at'] = time.time() + token_data.get('expires_in', 3600)
            # Persist refreshed token
            encrypted = _encrypt_credentials(creds, wallet_id)
            db.update_cloud_account_credentials(account['id'], wallet_id, encrypted)
            log_fn(f"Google OAuth token refreshed (account={account['id']})")
        except Exception as e:
            log_fn(f"Google OAuth token refresh failed: {e}")
        return creds

    # ── GCS service account auth helper ──

    def _gcs_service_account_token(creds):
        """Generate a short-lived OAuth2 token from GCS service account JSON key using JWT."""
        import urllib.request
        import urllib.parse
        sa = creds.get('service_account_json', '')
        if isinstance(sa, str):
            sa = json.loads(sa)
        private_key_pem = sa.get('private_key', '')
        client_email = sa.get('client_email', '')
        if not private_key_pem or not client_email:
            return None

        # Build JWT assertion for Google OAuth2
        now = int(time.time())
        header = base64.urlsafe_b64encode(json.dumps({"alg": "RS256", "typ": "JWT"}).encode()).rstrip(b'=')
        payload = base64.urlsafe_b64encode(json.dumps({
            "iss": client_email,
            "scope": "https://www.googleapis.com/auth/devstorage.read_only",
            "aud": "https://oauth2.googleapis.com/token",
            "iat": now,
            "exp": now + 3600,
        }).encode()).rstrip(b'=')
        signing_input = header + b'.' + payload

        try:
            # Use cryptography library if available (preferred)
            from cryptography.hazmat.primitives import hashes, serialization
            from cryptography.hazmat.primitives.asymmetric import padding
            key = serialization.load_pem_private_key(private_key_pem.encode(), password=None)
            signature = key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
        except ImportError:
            try:
                # Fallback to PyJWT
                import jwt as pyjwt
                token = pyjwt.encode({
                    "iss": client_email,
                    "scope": "https://www.googleapis.com/auth/devstorage.read_only",
                    "aud": "https://oauth2.googleapis.com/token",
                    "iat": now,
                    "exp": now + 3600,
                }, private_key_pem, algorithm="RS256")
                # Exchange JWT for access token
                body = urllib.parse.urlencode({
                    'grant_type': 'urn:ietf:params:oauth:grant-type:jwt-bearer',
                    'assertion': token,
                }).encode()
                req = urllib.request.Request(
                    'https://oauth2.googleapis.com/token',
                    data=body,
                    headers={'Content-Type': 'application/x-www-form-urlencoded'},
                )
                with urllib.request.urlopen(req, timeout=15) as resp:
                    return json.loads(resp.read().decode())['access_token']
            except ImportError:
                log_fn("GCS service account auth requires 'cryptography' or 'PyJWT' package")
                return None

        sig_b64 = base64.urlsafe_b64encode(signature).rstrip(b'=')
        jwt_token = (signing_input + b'.' + sig_b64).decode()

        body = urllib.parse.urlencode({
            'grant_type': 'urn:ietf:params:oauth:grant-type:jwt-bearer',
            'assertion': jwt_token,
        }).encode()
        req = urllib.request.Request(
            'https://oauth2.googleapis.com/token',
            data=body,
            headers={'Content-Type': 'application/x-www-form-urlencoded'},
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return json.loads(resp.read().decode())['access_token']
        except Exception as e:
            log_fn(f"GCS service account token exchange failed: {e}")
            return None

    def _gcs_auth_headers(creds, account=None, wallet_id=None):
        """Build Authorization headers for GCS API calls (OAuth or service account)."""
        headers = {'User-Agent': 'Elysium/1.0'}
        if creds.get('token_type') == 'oauth':
            if account and wallet_id:
                creds = _maybe_refresh_google_token(creds, account, wallet_id)
            headers['Authorization'] = f"Bearer {creds.get('access_token', '')}"
        elif creds.get('service_account_json'):
            token = _gcs_service_account_token(creds)
            if token:
                headers['Authorization'] = f"Bearer {token}"
        return headers, creds

    # ── Browse helpers ──

    def _browse_huggingface(creds, prefix, item_type):
        """Browse HuggingFace datasets or models for the authenticated user."""
        import urllib.request
        import urllib.parse
        token = _get_hf_token(creds)
        username = ''
        try:
            req = urllib.request.Request(
                'https://huggingface.co/api/whoami',
                headers={'Authorization': f"Bearer {token}", 'User-Agent': 'Elysium/1.0'}
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode('utf-8'))
                username = data.get('name', '')
        except Exception:
            pass

        endpoint = 'datasets' if item_type != 'models' else 'models'
        url = f"https://huggingface.co/api/{endpoint}"
        if username:
            url += f"?author={urllib.parse.quote(username)}"
        else:
            url += "?limit=50"

        req = urllib.request.Request(
            url,
            headers={'Authorization': f"Bearer {token}", 'User-Agent': 'Elysium/1.0'}
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                raw = json.loads(resp.read().decode('utf-8'))
            items = []
            for item in raw:
                items.append({
                    'name': item.get('id', ''),
                    'type': 'file',
                    'size': item.get('downloads', 0),
                    'last_modified': item.get('lastModified', ''),
                })
            return {'items': items, 'prefix': prefix, 'has_more': False}
        except Exception:
            return {'items': [], 'prefix': prefix, 'has_more': False}

    def _browse_s3(creds, prefix):
        """Browse S3 bucket contents."""
        try:
            import boto3
            client = boto3.client(
                's3',
                aws_access_key_id=creds['access_key_id'],
                aws_secret_access_key=creds['secret_access_key'],
                region_name=creds.get('region', 'us-east-1')
            )
            bucket = creds.get('bucket', '')
            if not bucket:
                # List buckets as top-level folders
                response = client.list_buckets()
                items = [{'name': b['Name'], 'type': 'folder', 'last_modified': b['CreationDate'].isoformat()} for b in response.get('Buckets', [])]
                return {'items': items, 'prefix': '', 'has_more': False}

            params = {'Bucket': bucket, 'Delimiter': '/', 'MaxKeys': 200}
            if prefix:
                params['Prefix'] = prefix

            response = client.list_objects_v2(**params)
            items = []
            # Folders
            for cp in response.get('CommonPrefixes', []):
                name = cp['Prefix']
                if prefix:
                    name = name[len(prefix):]
                items.append({'name': name.rstrip('/'), 'type': 'folder'})
            # Files
            for obj in response.get('Contents', []):
                name = obj['Key']
                if prefix:
                    name = name[len(prefix):]
                if name:
                    items.append({
                        'name': name,
                        'type': 'file',
                        'size': obj.get('Size', 0),
                        'last_modified': obj['LastModified'].isoformat() if hasattr(obj['LastModified'], 'isoformat') else str(obj['LastModified']),
                    })
            has_more = response.get('IsTruncated', False)
            return {'items': items, 'prefix': prefix or '', 'has_more': has_more}
        except ImportError:
            return {'items': [], 'prefix': prefix or '', 'has_more': False, 'error': 'boto3 is not installed'}
        except Exception as e:
            return {'items': [], 'prefix': prefix or '', 'has_more': False, 'error': str(e)}

    def _browse_gcs(creds, prefix, account=None, wallet_id=None):
        """Browse GCS bucket contents."""
        import urllib.request
        import urllib.parse
        bucket = creds.get('bucket', '')
        if not bucket:
            return {'items': [], 'prefix': '', 'has_more': False, 'error': 'No bucket configured'}

        url = f"https://storage.googleapis.com/storage/v1/b/{urllib.parse.quote(bucket)}/o?delimiter=/&maxResults=200"
        if prefix:
            url += f"&prefix={urllib.parse.quote(prefix)}"

        try:
            headers, creds = _gcs_auth_headers(creds, account, wallet_id)
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode('utf-8'))

            items = []
            for p in data.get('prefixes', []):
                name = p
                if prefix:
                    name = name[len(prefix):]
                items.append({'name': name.rstrip('/'), 'type': 'folder'})
            for obj in data.get('items', []):
                name = obj.get('name', '')
                if prefix:
                    name = name[len(prefix):]
                if name:
                    items.append({
                        'name': name,
                        'type': 'file',
                        'size': int(obj.get('size', 0)),
                        'last_modified': obj.get('updated', ''),
                    })
            return {'items': items, 'prefix': prefix or '', 'has_more': 'nextPageToken' in data}
        except Exception as e:
            return {'items': [], 'prefix': prefix or '', 'has_more': False, 'error': str(e)}

    # ── Import helpers ──

    def _import_from_s3(creds, file_key, dest_dir):
        """Download a file from S3 to local storage."""
        import boto3
        client = boto3.client(
            's3',
            aws_access_key_id=creds['access_key_id'],
            aws_secret_access_key=creds['secret_access_key'],
            region_name=creds.get('region', 'us-east-1')
        )
        bucket = creds['bucket']
        filename = secure_filename(file_key.split('/')[-1])
        dest_path = dest_dir / filename
        client.download_file(bucket, file_key, str(dest_path))
        return filename, dest_path.stat().st_size

    def _import_from_gcs(creds, file_key, dest_dir, account=None, wallet_id=None):
        """Download a file from GCS to local storage."""
        import urllib.request
        import urllib.parse
        bucket = creds['bucket']
        url = f"https://storage.googleapis.com/storage/v1/b/{urllib.parse.quote(bucket)}/o/{urllib.parse.quote(file_key, safe='')}?alt=media"
        filename = secure_filename(file_key.split('/')[-1])
        dest_path = dest_dir / filename
        headers, creds = _gcs_auth_headers(creds, account, wallet_id)
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=120) as resp:
            with open(dest_path, 'wb') as f:
                while True:
                    chunk = resp.read(8192)
                    if not chunk:
                        break
                    f.write(chunk)
        return filename, dest_path.stat().st_size

    def _import_from_hf(creds, repo_id, dest_dir):
        """Import a HuggingFace dataset to local storage."""
        try:
            from datasets import load_dataset
            ds = load_dataset(path=repo_id, split='train', token=_get_hf_token(creds))
            safe_id = secure_filename(repo_id.replace('/', '_'))
            out_name = f"{safe_id}_train.jsonl"
            out_path = dest_dir / out_name
            row_count = 0
            with open(out_path, 'w', encoding='utf-8') as f:
                for row in ds:
                    f.write(json.dumps(dict(row), ensure_ascii=False, default=str) + '\n')
                    row_count += 1
            return out_name, out_path.stat().st_size, row_count
        except ImportError:
            raise ValueError('HuggingFace datasets library is not installed')

    # ── Routes ──

    @app.route('/api/cloud-accounts', methods=['GET'])
    def api_cloud_accounts_list():
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        accounts = db.get_cloud_accounts(user['wallet_id'])
        result = []
        for a in accounts:
            meta = a.get('meta', '{}')
            if isinstance(meta, str):
                try:
                    meta = json.loads(meta)
                except Exception:
                    meta = {}
            result.append({
                'id': a['id'],
                'provider': a['provider'],
                'label': a['label'],
                'status': a['status'],
                'meta': meta,
                'created_at': a['created_at'],
            })
        return jsonify({'accounts': result})

    @app.route('/api/cloud-accounts', methods=['POST'])
    def api_cloud_accounts_create():
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        wallet_id = user['wallet_id']
        data = request.get_json(force=True)

        provider = data.get('provider', '').strip().lower()
        label = data.get('label', '').strip()
        if provider not in ('huggingface', 's3', 'gcs'):
            return jsonify({'error': 'Invalid provider. Must be huggingface, s3, or gcs'}), 400
        if not label:
            return jsonify({'error': 'Label is required'}), 400

        # Extract credentials based on provider
        if provider == 'huggingface':
            token = data.get('token', '').strip()
            if not token:
                return jsonify({'error': 'Token is required'}), 400
            creds = {'token': token}
        elif provider == 's3':
            creds = {
                'access_key_id': data.get('access_key_id', '').strip(),
                'secret_access_key': data.get('secret_access_key', '').strip(),
                'region': data.get('region', 'us-east-1').strip(),
                'bucket': data.get('bucket', '').strip(),
            }
            if not creds['access_key_id'] or not creds['secret_access_key']:
                return jsonify({'error': 'Access key ID and secret access key are required'}), 400
        elif provider == 'gcs':
            creds = {
                'service_account_json': data.get('service_account_json', '').strip(),
                'project_id': data.get('project_id', '').strip(),
                'bucket': data.get('bucket', '').strip(),
            }
            if not creds['service_account_json']:
                return jsonify({'error': 'Service account JSON is required'}), 400

        # Validate credentials
        validators = {
            'huggingface': _validate_huggingface,
            's3': _validate_s3,
            'gcs': _validate_gcs,
        }
        valid, meta = validators[provider](creds)
        if not valid:
            return jsonify({'error': f"Validation failed: {meta.get('error', 'Unknown error')}"}), 400

        # Encrypt and store
        encrypted = _encrypt_credentials(creds, wallet_id)
        meta_json = json.dumps(meta)
        account_id = db.create_cloud_account(wallet_id, provider, label, encrypted, meta_json)
        if not account_id:
            return jsonify({'error': 'Failed to create cloud account'}), 500

        log_fn(f"Cloud account created: {provider}/{label} (wallet={wallet_id})")
        return jsonify({
            'success': True,
            'id': account_id,
            'provider': provider,
            'label': label,
            'status': 'active',
            'meta': meta,
        })

    @app.route('/api/cloud-accounts/<int:account_id>', methods=['DELETE'])
    def api_cloud_accounts_delete(account_id):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        db.delete_cloud_account(account_id, user['wallet_id'])
        log_fn(f"Cloud account deleted: id={account_id} (wallet={user['wallet_id']})")
        return jsonify({'success': True})

    @app.route('/api/cloud-accounts/<int:account_id>/validate', methods=['POST'])
    def api_cloud_accounts_validate(account_id):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        wallet_id = user['wallet_id']

        account = db.get_cloud_account(account_id, wallet_id)
        if not account:
            return jsonify({'error': 'Account not found'}), 404

        try:
            creds = _decrypt_credentials(account)
        except Exception:
            db.update_cloud_account_status(account_id, wallet_id, 'invalid')
            return jsonify({'valid': False, 'error': 'Failed to decrypt credentials'}), 400

        # Auto-refresh expired Google OAuth tokens before validation
        if account['provider'] == 'gcs':
            creds = _maybe_refresh_google_token(creds, account, wallet_id)

        validators = {
            'huggingface': _validate_huggingface,
            's3': _validate_s3,
            'gcs': _validate_gcs,
        }
        validator = validators.get(account['provider'])
        if not validator:
            return jsonify({'valid': False, 'error': 'Unknown provider'}), 400

        valid, meta = validator(creds)
        new_status = 'active' if valid else 'invalid'
        db.update_cloud_account_status(account_id, wallet_id, new_status)

        return jsonify({'valid': valid, 'status': new_status, 'meta': meta})

    @app.route('/api/cloud-accounts/<int:account_id>/browse', methods=['GET'])
    def api_cloud_accounts_browse(account_id):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        wallet_id = user['wallet_id']

        account = db.get_cloud_account(account_id, wallet_id)
        if not account:
            return jsonify({'error': 'Account not found'}), 404

        try:
            creds = _decrypt_credentials(account)
        except Exception:
            return jsonify({'error': 'Failed to decrypt credentials'}), 400

        prefix = request.args.get('prefix', '')
        item_type = request.args.get('type', 'datasets')
        provider = account['provider']

        if provider == 'huggingface':
            result = _browse_huggingface(creds, prefix, item_type)
        elif provider == 's3':
            result = _browse_s3(creds, prefix)
        elif provider == 'gcs':
            result = _browse_gcs(creds, prefix, account=account, wallet_id=wallet_id)
        else:
            return jsonify({'error': 'Unknown provider'}), 400

        return jsonify(result)

    @app.route('/api/cloud-accounts/<int:account_id>/import', methods=['POST'])
    def api_cloud_accounts_import(account_id):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        wallet_id = user['wallet_id']

        account = db.get_cloud_account(account_id, wallet_id)
        if not account:
            return jsonify({'error': 'Account not found'}), 404

        try:
            creds = _decrypt_credentials(account)
        except Exception:
            return jsonify({'error': 'Failed to decrypt credentials'}), 400

        data = request.get_json(force=True)
        file_key = data.get('file_key', '').strip()
        if not file_key:
            return jsonify({'error': 'file_key is required'}), 400

        # Validate the resulting filename won't be empty after sanitization
        raw_name = file_key.split('/')[-1]
        if not raw_name or not secure_filename(raw_name):
            return jsonify({'error': 'Invalid file_key: cannot derive a safe filename'}), 400

        dest_dir = _user_dir(wallet_id)
        provider = account['provider']

        try:
            if provider == 's3':
                filename, size = _import_from_s3(creds, file_key, dest_dir)
                log_fn(f"S3 import: {file_key} -> {filename} (wallet={wallet_id})")
                return jsonify({'success': True, 'filename': filename, 'size': size})
            elif provider == 'gcs':
                filename, size = _import_from_gcs(creds, file_key, dest_dir, account=account, wallet_id=wallet_id)
                log_fn(f"GCS import: {file_key} -> {filename} (wallet={wallet_id})")
                return jsonify({'success': True, 'filename': filename, 'size': size})
            elif provider == 'huggingface':
                filename, size, row_count = _import_from_hf(creds, file_key, dest_dir)
                log_fn(f"HF import: {file_key} -> {filename} ({row_count} rows) (wallet={wallet_id})")
                return jsonify({'success': True, 'filename': filename, 'size': size, 'row_count': row_count})
            else:
                return jsonify({'error': 'Unknown provider'}), 400
        except Exception as e:
            return jsonify({'error': f'Import failed: {str(e)}'}), 400

    # ── OAuth routes ──

    def _resolve_user_from_query_token():
        """Resolve user from ?token= query param (used by OAuth popups that can't send headers)."""
        api_key = request.args.get('token', '')
        if api_key and api_key.startswith('elk_'):
            key_hash = hashlib.sha256(api_key.encode()).hexdigest()
            key_data = db.get_api_key_by_hash(key_hash)
            if key_data:
                wallet_id = key_data.get('wallet_id')
                if wallet_id:
                    user = db.get_user_by_wallet(wallet_id) if hasattr(db, 'get_user_by_wallet') else None
                    if user:
                        return user
                    email = key_data.get('user_email')
                    if email:
                        return db.get_user_by_email(email)
        return None

    @app.route('/api/oauth/authorize/<provider>')
    def api_oauth_authorize(provider):
        """Start OAuth flow: validate user, build auth URL, redirect popup to provider."""
        import urllib.parse
        if provider not in OAUTH_PROVIDERS:
            return _oauth_error_page('Unknown provider'), 400

        cfg = OAUTH_PROVIDERS[provider]
        client_id = os.environ.get(cfg['client_id_env'], '')
        if not client_id:
            return _oauth_error_page(f'OAuth not configured for {provider}'), 500

        user = _resolve_user_from_query_token()
        if not user:
            return _oauth_error_page('Unauthorized'), 401

        state = _create_oauth_state(user['wallet_id'])
        redirect_uri = _get_oauth_redirect_uri(provider)

        params = {
            'client_id': client_id,
            'redirect_uri': redirect_uri,
            'response_type': 'code',
            'scope': cfg['scopes'],
            'state': state,
        }
        if 'extra_params' in cfg:
            params.update(cfg['extra_params'])

        auth_url = f"{cfg['auth_url']}?{urllib.parse.urlencode(params)}"
        return redirect(auth_url)

    @app.route('/api/oauth/callback/<provider>')
    def api_oauth_callback(provider):
        """Handle OAuth callback: exchange code, encrypt token, store, postMessage back."""
        if provider not in OAUTH_PROVIDERS:
            return _oauth_error_page('Unknown provider'), 400

        error = request.args.get('error')
        if error:
            desc = request.args.get('error_description', error)
            return _oauth_error_page(desc), 400

        code = request.args.get('code', '')
        state = request.args.get('state', '')
        if not code or not state:
            return _oauth_error_page('Missing code or state parameter'), 400

        wallet_id = _verify_oauth_state(state)
        if not wallet_id:
            return _oauth_error_page('Invalid or expired state parameter'), 400

        redirect_uri = _get_oauth_redirect_uri(provider)

        try:
            token_data = _exchange_oauth_code(provider, code, redirect_uri)
        except Exception as e:
            return _oauth_error_page(f'Token exchange failed: {e}'), 400

        from elysium_config import Config
        origin = Config.BASE_URL

        try:
            if provider == 'huggingface':
                access_token = token_data.get('access_token', '')
                username = _fetch_hf_user_info(access_token)
                creds = {'token': access_token, 'token_type': 'oauth'}
                meta = {'username': username, 'auth_method': 'oauth'}
                label = f"HuggingFace ({username})" if username else "HuggingFace (OAuth)"

            elif provider == 'google':
                access_token = token_data.get('access_token', '')
                refresh_token = token_data.get('refresh_token', '')
                expires_in = token_data.get('expires_in', 3600)
                email = _fetch_google_user_info(access_token)
                creds = {
                    'access_token': access_token,
                    'refresh_token': refresh_token,
                    'expires_at': time.time() + expires_in,
                    'token_type': 'oauth',
                }
                meta = {'email': email, 'auth_method': 'oauth'}
                label = f"Google Cloud ({email})" if email else "Google Cloud (OAuth)"
            else:
                return _oauth_error_page('Unknown provider'), 400

            encrypted = _encrypt_credentials(creds, wallet_id)
            meta_json = json.dumps(meta)
            account_id = db.create_cloud_account(wallet_id, provider, label, encrypted, meta_json)
            if not account_id:
                return _oauth_error_page('Failed to create cloud account'), 500

            log_fn(f"OAuth cloud account created: {provider}/{label} (wallet={wallet_id})")
            return _oauth_success_page(provider, account_id, origin)

        except Exception as e:
            return _oauth_error_page(f'Failed to complete OAuth: {e}'), 400
