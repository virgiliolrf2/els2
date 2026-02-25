"""
Elysium Dataset Management Routes
Upload, preview, convert, filter, and manage training datasets.
"""

import json
import csv
import io
import os
import shutil
import hashlib
import flask
from pathlib import Path
from flask import jsonify, request, send_file
from werkzeug.utils import secure_filename


def init_dataset_routes(app, db, log_fn, datasets_dir):
    """Register dataset management routes."""

    ALLOWED_EXTENSIONS = {'.json', '.jsonl', '.csv', '.parquet'}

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

    def _user_dir(wallet_id):
        """Return the dataset directory for a given wallet, creating it if needed."""
        d = Path(datasets_dir) / wallet_id
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _read_dataset(file_path):
        """Read a dataset file and return a list of dicts."""
        ext = file_path.suffix.lower()
        if ext == '.csv':
            with open(file_path, 'r', encoding='utf-8', newline='') as f:
                reader = csv.DictReader(f)
                return list(reader)
        elif ext == '.json':
            with open(file_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
                if isinstance(data, list):
                    return data
                return [data]
        elif ext == '.jsonl':
            rows = []
            with open(file_path, 'r', encoding='utf-8') as f:
                for line in f:
                    line = line.strip()
                    if line:
                        rows.append(json.loads(line))
            return rows
        else:
            return None

    def _write_dataset(file_path, rows):
        """Write a list of dicts to a dataset file."""
        ext = file_path.suffix.lower()
        if ext == '.csv':
            if not rows:
                with open(file_path, 'w', encoding='utf-8', newline='') as f:
                    f.write('')
                return
            fieldnames = list(rows[0].keys())
            with open(file_path, 'w', encoding='utf-8', newline='') as f:
                writer = csv.DictWriter(f, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows(rows)
        elif ext == '.json':
            with open(file_path, 'w', encoding='utf-8') as f:
                json.dump(rows, f, indent=2, ensure_ascii=False)
        elif ext == '.jsonl':
            with open(file_path, 'w', encoding='utf-8') as f:
                for row in rows:
                    f.write(json.dumps(row, ensure_ascii=False) + '\n')

    # ── Paginated preview ──
    @app.route('/api/v1/datasets/<filename>/preview-paginated')
    def api_dataset_preview_paginated(filename):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        wallet_id = user['wallet_id']
        safe_name = secure_filename(filename)
        file_path = _user_dir(wallet_id) / safe_name
        if not file_path.exists():
            return jsonify({'error': 'File not found'}), 404

        page = request.args.get('page', 1, type=int)
        page_size = request.args.get('page_size', 50, type=int)
        sort_col = request.args.get('sort_col', None)
        sort_dir = request.args.get('sort_dir', 'asc')
        search = request.args.get('search', '').strip()

        rows = _read_dataset(file_path)
        if rows is None:
            return jsonify({'error': 'Unsupported format for preview'}), 400

        # Search filter
        if search:
            search_lower = search.lower()
            rows = [r for r in rows if any(
                search_lower in str(v).lower() for v in r.values()
            )]

        # Sort
        if sort_col and rows and sort_col in rows[0]:
            reverse = sort_dir.lower() == 'desc'
            rows = sorted(rows, key=lambda r: str(r.get(sort_col, '')), reverse=reverse)

        total = len(rows)
        start = (page - 1) * page_size
        end = start + page_size
        page_rows = rows[start:end]
        columns = list(rows[0].keys()) if rows else []

        return jsonify({
            'columns': columns,
            'rows': page_rows,
            'total': total,
            'page': page,
            'page_size': page_size,
            'total_pages': (total + page_size - 1) // page_size if page_size > 0 else 0,
        })

    # ── Rename dataset ──
    @app.route('/api/v1/datasets/<filename>/rename', methods=['POST'])
    def api_dataset_rename(filename):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        wallet_id = user['wallet_id']
        safe_name = secure_filename(filename)
        file_path = _user_dir(wallet_id) / safe_name
        if not file_path.exists():
            return jsonify({'error': 'File not found'}), 404

        data = request.get_json(force=True)
        new_name = data.get('new_name', '').strip()
        if not new_name:
            return jsonify({'error': 'new_name is required'}), 400

        new_safe = secure_filename(new_name)
        new_path = _user_dir(wallet_id) / new_safe
        if new_path.exists():
            return jsonify({'error': 'A file with that name already exists'}), 409

        file_path.rename(new_path)

        # Rename sidecar meta file if it exists
        meta_path = file_path.parent / (safe_name + '.meta.json')
        if meta_path.exists():
            new_meta_path = new_path.parent / (new_safe + '.meta.json')
            meta_path.rename(new_meta_path)

        log_fn(f"Dataset renamed: {safe_name} -> {new_safe} (wallet={wallet_id})")
        return jsonify({'success': True, 'new_filename': new_safe})

    # ── Download dataset ──
    @app.route('/api/v1/datasets/<filename>/download')
    def api_dataset_download(filename):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        wallet_id = user['wallet_id']
        safe_name = secure_filename(filename)
        file_path = _user_dir(wallet_id) / safe_name
        if not file_path.exists():
            return jsonify({'error': 'File not found'}), 404

        return send_file(str(file_path), as_attachment=True, download_name=safe_name)

    # ── Convert format ──
    @app.route('/api/v1/datasets/<filename>/convert', methods=['POST'])
    def api_dataset_convert(filename):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        wallet_id = user['wallet_id']
        safe_name = secure_filename(filename)
        file_path = _user_dir(wallet_id) / safe_name
        if not file_path.exists():
            return jsonify({'error': 'File not found'}), 404

        data = request.get_json(force=True)
        target_format = data.get('target_format', '').lower().strip()
        if target_format not in ('csv', 'jsonl', 'json'):
            return jsonify({'error': 'target_format must be csv, jsonl, or json'}), 400

        rows = _read_dataset(file_path)
        if rows is None:
            return jsonify({'error': 'Unsupported source format for conversion'}), 400

        stem = file_path.stem
        new_name = f"{stem}.{target_format}"
        new_safe = secure_filename(new_name)
        new_path = _user_dir(wallet_id) / new_safe
        _write_dataset(new_path, rows)

        log_fn(f"Dataset converted: {safe_name} -> {new_safe} (wallet={wallet_id})")
        return jsonify({'success': True, 'new_filename': new_safe, 'row_count': len(rows)})

    # ── Modify columns ──
    @app.route('/api/v1/datasets/<filename>/columns', methods=['PUT'])
    def api_dataset_columns(filename):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        wallet_id = user['wallet_id']
        safe_name = secure_filename(filename)
        file_path = _user_dir(wallet_id) / safe_name
        if not file_path.exists():
            return jsonify({'error': 'File not found'}), 404

        data = request.get_json(force=True)
        rename_map = data.get('rename', {})
        drop_cols = data.get('drop', [])

        rows = _read_dataset(file_path)
        if rows is None:
            return jsonify({'error': 'Unsupported format for column operations'}), 400

        updated_rows = []
        for row in rows:
            new_row = {}
            for k, v in row.items():
                if k in drop_cols:
                    continue
                new_key = rename_map.get(k, k)
                new_row[new_key] = v
            updated_rows.append(new_row)

        _write_dataset(file_path, updated_rows)
        columns = list(updated_rows[0].keys()) if updated_rows else []

        log_fn(f"Dataset columns modified: {safe_name} (wallet={wallet_id})")
        return jsonify({'success': True, 'columns': columns})

    # ── Filter rows ──
    @app.route('/api/v1/datasets/<filename>/filter', methods=['POST'])
    def api_dataset_filter(filename):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        wallet_id = user['wallet_id']
        safe_name = secure_filename(filename)
        file_path = _user_dir(wallet_id) / safe_name
        if not file_path.exists():
            return jsonify({'error': 'File not found'}), 404

        data = request.get_json(force=True)
        column = data.get('column', '')
        operator = data.get('operator', '')
        value = data.get('value', '')
        save_as = data.get('save_as', '')

        if not column or not operator:
            return jsonify({'error': 'column and operator are required'}), 400
        if not save_as:
            return jsonify({'error': 'save_as is required'}), 400

        rows = _read_dataset(file_path)
        if rows is None:
            return jsonify({'error': 'Unsupported format for filtering'}), 400

        filtered = []
        for row in rows:
            cell = str(row.get(column, ''))
            if operator == 'contains':
                if value.lower() in cell.lower():
                    filtered.append(row)
            elif operator == 'equals':
                if cell == str(value):
                    filtered.append(row)
            elif operator == 'gt':
                try:
                    if float(cell) > float(value):
                        filtered.append(row)
                except (ValueError, TypeError):
                    pass
            elif operator == 'lt':
                try:
                    if float(cell) < float(value):
                        filtered.append(row)
                except (ValueError, TypeError):
                    pass
            elif operator == 'not_empty':
                if cell.strip():
                    filtered.append(row)

        new_safe = secure_filename(save_as)
        new_path = _user_dir(wallet_id) / new_safe
        _write_dataset(new_path, filtered)

        log_fn(f"Dataset filtered: {safe_name} -> {new_safe}, {len(filtered)} rows (wallet={wallet_id})")
        return jsonify({'success': True, 'new_filename': new_safe, 'row_count': len(filtered)})

    # ── Duplicate dataset ──
    @app.route('/api/v1/datasets/<filename>/duplicate', methods=['POST'])
    def api_dataset_duplicate(filename):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        wallet_id = user['wallet_id']
        safe_name = secure_filename(filename)
        file_path = _user_dir(wallet_id) / safe_name
        if not file_path.exists():
            return jsonify({'error': 'File not found'}), 404

        data = request.get_json(silent=True) or {}
        new_name = data.get('new_name', '').strip()
        if not new_name:
            stem = file_path.stem
            ext = file_path.suffix
            new_name = f"{stem}_copy{ext}"

        new_safe = secure_filename(new_name)
        new_path = _user_dir(wallet_id) / new_safe
        shutil.copy2(str(file_path), str(new_path))

        log_fn(f"Dataset duplicated: {safe_name} -> {new_safe} (wallet={wallet_id})")
        return jsonify({'success': True, 'new_filename': new_safe})

    # ── Update tags ──
    @app.route('/api/v1/datasets/<filename>/tags', methods=['PUT'])
    def api_dataset_update_tags(filename):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        wallet_id = user['wallet_id']
        safe_name = secure_filename(filename)
        file_path = _user_dir(wallet_id) / safe_name
        if not file_path.exists():
            return jsonify({'error': 'File not found'}), 404

        data = request.get_json(force=True)
        tags = data.get('tags', [])

        meta_path = file_path.parent / (safe_name + '.meta.json')
        meta = {}
        if meta_path.exists():
            with open(meta_path, 'r', encoding='utf-8') as f:
                meta = json.load(f)
        meta['tags'] = tags
        with open(meta_path, 'w', encoding='utf-8') as f:
            json.dump(meta, f, indent=2, ensure_ascii=False)

        log_fn(f"Dataset tags updated: {safe_name} (wallet={wallet_id})")
        return jsonify({'success': True, 'tags': tags})

    # ── Get tags ──
    @app.route('/api/v1/datasets/<filename>/tags')
    def api_dataset_get_tags(filename):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        wallet_id = user['wallet_id']
        safe_name = secure_filename(filename)
        file_path = _user_dir(wallet_id) / safe_name
        if not file_path.exists():
            return jsonify({'error': 'File not found'}), 404

        meta_path = file_path.parent / (safe_name + '.meta.json')
        tags = []
        if meta_path.exists():
            with open(meta_path, 'r', encoding='utf-8') as f:
                meta = json.load(f)
                tags = meta.get('tags', [])

        return jsonify({'tags': tags})

    # ── Import from HuggingFace ──
    @app.route('/api/v1/datasets/import-hf', methods=['POST'])
    def api_dataset_import_hf():
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        wallet_id = user['wallet_id']

        try:
            from datasets import load_dataset
        except ImportError:
            return jsonify({'error': 'HuggingFace datasets library is not installed'}), 400

        data = request.get_json(force=True)
        dataset_id = data.get('dataset_id', '').strip()
        split = data.get('split', 'train')
        subset = data.get('subset', None)

        if not dataset_id:
            return jsonify({'error': 'dataset_id is required'}), 400

        # Check for connected HuggingFace account token
        hf_token = None
        try:
            hf_accounts = [a for a in db.get_cloud_accounts(wallet_id)
                           if a.get('provider') == 'huggingface' and a.get('status') == 'active']
            if hf_accounts:
                import base64
                from elysium_crypto_v2 import ChaCha20Cipher
                key = os.environ.get('CLOUD_ENCRYPTION_KEY')
                if key:
                    cipher = ChaCha20Cipher.from_b64(key)
                    encrypted = base64.b64decode(hf_accounts[0]['encrypted_credentials'])
                    creds = json.loads(cipher.decrypt(encrypted, wallet_id.encode('utf-8')).decode('utf-8'))
                    hf_token = creds.get('token')
        except Exception:
            pass

        try:
            load_args = {'path': dataset_id, 'split': split}
            if subset:
                load_args['name'] = subset
            if hf_token:
                load_args['token'] = hf_token
            ds = load_dataset(**load_args)
        except Exception as e:
            return jsonify({'error': f'Failed to load dataset: {str(e)}'}), 400

        safe_id = secure_filename(dataset_id.replace('/', '_'))
        out_name = f"{safe_id}_{split}.jsonl"
        out_path = _user_dir(wallet_id) / out_name

        row_count = 0
        with open(out_path, 'w', encoding='utf-8') as f:
            for row in ds:
                f.write(json.dumps(dict(row), ensure_ascii=False, default=str) + '\n')
                row_count += 1

        log_fn(f"HuggingFace dataset imported: {dataset_id} ({row_count} rows) -> {out_name} (wallet={wallet_id})")
        return jsonify({'success': True, 'filename': out_name, 'row_count': row_count})

    # ── Import from URL ──
    @app.route('/api/v1/datasets/import-url', methods=['POST'])
    def api_dataset_import_url():
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        wallet_id = user['wallet_id']

        data = request.get_json(force=True)
        url = data.get('url', '').strip()
        filename = data.get('filename', '').strip()

        if not url:
            return jsonify({'error': 'url is required'}), 400

        max_size = 500 * 1024 * 1024  # 500MB

        # ── Handle s3:// protocol ──
        if url.startswith('s3://'):
            try:
                import boto3
            except ImportError:
                return jsonify({'error': 'boto3 is not installed. Install it to import from S3.'}), 400
            parts = url[5:].split('/', 1)
            if len(parts) < 2:
                return jsonify({'error': 'Invalid S3 URL. Expected s3://bucket/key'}), 400
            bucket, key = parts[0], parts[1]
            if not filename:
                filename = key.split('/')[-1] or 'download'
            safe_name = secure_filename(filename)
            out_path = _user_dir(wallet_id) / safe_name
            try:
                s3 = boto3.client('s3')
                s3.download_file(bucket, key, str(out_path))
            except Exception as e:
                return jsonify({'error': f'S3 download failed: {str(e)}'}), 400
            file_size = out_path.stat().st_size
            log_fn(f"S3 dataset imported: {url} -> {safe_name} ({file_size} bytes) (wallet={wallet_id})")
            return jsonify({'success': True, 'filename': safe_name, 'size': file_size})

        # ── Handle gs:// protocol ──
        if url.startswith('gs://'):
            try:
                from google.cloud import storage as gcs_storage
            except ImportError:
                return jsonify({'error': 'google-cloud-storage is not installed. Install it to import from GCS.'}), 400
            parts = url[5:].split('/', 1)
            if len(parts) < 2:
                return jsonify({'error': 'Invalid GCS URL. Expected gs://bucket/path'}), 400
            bucket_name, blob_path = parts[0], parts[1]
            if not filename:
                filename = blob_path.split('/')[-1] or 'download'
            safe_name = secure_filename(filename)
            out_path = _user_dir(wallet_id) / safe_name
            try:
                client = gcs_storage.Client()
                bucket = client.bucket(bucket_name)
                blob = bucket.blob(blob_path)
                blob.download_to_filename(str(out_path))
            except Exception as e:
                return jsonify({'error': f'GCS download failed: {str(e)}'}), 400
            file_size = out_path.stat().st_size
            log_fn(f"GCS dataset imported: {url} -> {safe_name} ({file_size} bytes) (wallet={wallet_id})")
            return jsonify({'success': True, 'filename': safe_name, 'size': file_size})

        # ── Handle wasbs:// / Azure Blob ──
        if url.startswith('wasbs://') or url.startswith('wasb://'):
            try:
                from azure.storage.blob import BlobServiceClient
            except ImportError:
                return jsonify({'error': 'azure-storage-blob is not installed. Install it to import from Azure.'}), 400
            return jsonify({'error': 'Azure wasbs:// imports require connection string configuration'}), 400

        # ── Handle GitHub blob URLs: convert to raw ──
        import re as _re
        gh_match = _re.match(r'^https?://github\.com/([^/]+/[^/]+)/blob/(.+)', url)
        if gh_match:
            repo, path_part = gh_match.group(1), gh_match.group(2)
            url = f'https://raw.githubusercontent.com/{repo}/{path_part}'

        # ── Auto-detect filename from URL path if not provided ──
        if not filename:
            from urllib.parse import urlparse, unquote
            parsed = urlparse(url)
            path_name = unquote(parsed.path.split('/')[-1])
            if path_name and '.' in path_name:
                filename = path_name
            else:
                filename = 'download.bin'

        import requests as http_requests

        safe_name = secure_filename(filename)
        out_path = _user_dir(wallet_id) / safe_name

        try:
            resp = http_requests.get(url, stream=True, timeout=60)
            resp.raise_for_status()

            content_length = resp.headers.get('Content-Length')
            if content_length and int(content_length) > max_size:
                return jsonify({'error': 'File exceeds 500MB size limit'}), 400

            downloaded = 0
            with open(out_path, 'wb') as f:
                for chunk in resp.iter_content(chunk_size=8192):
                    downloaded += len(chunk)
                    if downloaded > max_size:
                        f.close()
                        out_path.unlink(missing_ok=True)
                        return jsonify({'error': 'File exceeds 500MB size limit'}), 400
                    f.write(chunk)
        except http_requests.exceptions.Timeout:
            return jsonify({'error': 'Download timed out'}), 408
        except http_requests.exceptions.RequestException as e:
            return jsonify({'error': f'Download failed: {str(e)}'}), 400

        file_size = out_path.stat().st_size
        log_fn(f"URL dataset imported: {url} -> {safe_name} ({file_size} bytes) (wallet={wallet_id})")
        return jsonify({'success': True, 'filename': safe_name, 'size': file_size})

    # ── Bulk delete ──
    @app.route('/api/v1/datasets/bulk-delete', methods=['POST'])
    def api_dataset_bulk_delete():
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        wallet_id = user['wallet_id']

        data = request.get_json(force=True)
        filenames = data.get('filenames', [])

        deleted = 0
        for fname in filenames:
            safe_name = secure_filename(fname)
            file_path = _user_dir(wallet_id) / safe_name
            if file_path.exists():
                file_path.unlink()
                deleted += 1
                # Also remove sidecar meta file if it exists
                meta_path = file_path.parent / (safe_name + '.meta.json')
                if meta_path.exists():
                    meta_path.unlink()

        log_fn(f"Bulk delete: {deleted}/{len(filenames)} files deleted (wallet={wallet_id})")
        return jsonify({'success': True, 'deleted': deleted})

    def _hf_search(query, limit):
        """Execute a single HuggingFace dataset search and return parsed results."""
        import urllib.request
        import urllib.parse

        hf_url = f"https://huggingface.co/api/datasets?search={urllib.parse.quote(query)}&limit={limit}&sort=downloads&direction=-1"
        req = urllib.request.Request(hf_url, headers={'User-Agent': 'Elysium/1.0'})
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = json.loads(resp.read().decode('utf-8'))

        results = []
        seen_ids = set()
        for ds in raw:
            ds_id = ds.get('id', '')
            if ds_id in seen_ids:
                continue
            seen_ids.add(ds_id)
            results.append({
                'id': ds_id,
                'description': (ds.get('description') or ds.get('cardData', {}).get('description', '') or '')[:200],
                'downloads': ds.get('downloads', 0),
                'likes': ds.get('likes', 0),
                'tags': (ds.get('tags') or [])[:8],
                'last_modified': ds.get('lastModified', ''),
            })
        return results

    # Mapping of domain keywords to broader ML search terms for fallback
    _DOMAIN_FALLBACK_QUERIES = {
        'restaurant': ['customer service conversation', 'food review', 'conversational QA'],
        'restaurante': ['customer service conversation', 'food review', 'conversational QA'],
        'chatbot': ['conversational', 'dialogue instruction', 'chat'],
        'e-commerce': ['customer support dialogue', 'product review', 'e-commerce'],
        'ecommerce': ['customer support dialogue', 'product review', 'shopping'],
        'medical': ['medical QA', 'clinical conversation', 'biomedical'],
        'healthcare': ['medical QA', 'clinical dialogue', 'health'],
        'legal': ['legal QA', 'legal document', 'law'],
        'education': ['educational QA', 'instruction tuning', 'tutoring'],
        'finance': ['financial QA', 'finance sentiment', 'financial'],
        'support': ['customer support', 'helpdesk conversation', 'support dialogue'],
        'atendimento': ['customer service conversation', 'support dialogue', 'chat'],
        'vendas': ['sales conversation', 'customer dialogue', 'e-commerce chat'],
        'saude': ['medical QA', 'health conversation', 'clinical'],
        'code': ['code instruction', 'code generation', 'programming'],
    }

    def _generate_fallback_queries(original_query):
        """Generate broader fallback search terms from domain-specific queries."""
        words = original_query.lower().split()
        fallbacks = []
        for word in words:
            if word in _DOMAIN_FALLBACK_QUERIES:
                fallbacks.extend(_DOMAIN_FALLBACK_QUERIES[word])
        # Deduplicate while preserving order
        seen = set()
        unique = []
        for q in fallbacks:
            if q not in seen:
                seen.add(q)
                unique.append(q)
        return unique[:3]

    @app.route('/api/v1/datasets/search-hf', methods=['GET'])
    def api_dataset_search_hf():
        """Search HuggingFace Hub for datasets with automatic fallback queries."""
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401

        query = request.args.get('q', '').strip()
        if not query:
            return jsonify({'error': 'Query parameter "q" is required'}), 400

        limit = min(int(request.args.get('limit', '10')), 20)

        try:
            results = _hf_search(query, limit)

            # If no results, try fallback queries based on domain keywords
            fallback_used = None
            if not results:
                fallbacks = _generate_fallback_queries(query)
                for fb_query in fallbacks:
                    results = _hf_search(fb_query, limit)
                    if results:
                        fallback_used = fb_query
                        break

            resp = {'results': results, 'query': query}
            if fallback_used:
                resp['fallback_query'] = fallback_used
            return jsonify(resp)
        except Exception as e:
            if 'URLError' in type(e).__name__:
                log_fn(f"[DATASETS] HuggingFace search failed: {e}")
                return jsonify({'error': 'Failed to search HuggingFace. Check your internet connection.'}), 502
            log_fn(f"[DATASETS] HuggingFace search error: {e}")
            return jsonify({'error': f'Search failed: {str(e)}'}), 500

    # ==================== Dataset Preview (v1-compat) ====================

    @app.route('/api/client/datasets/preview/<filename>')
    def api_client_dataset_preview(filename):
        """Preview first rows of a dataset (v1-compat simple preview)."""
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Not authenticated'}), 401
        wallet_id = user.get('wallet_id', '')
        filepath = _user_dir(wallet_id) / secure_filename(filename)
        if not filepath.exists():
            return jsonify({'error': 'File not found'}), 404

        try:
            rows = []
            columns = []
            total_rows = 0
            ext = filepath.suffix.lower()

            if ext == '.csv':
                with open(filepath, 'r', encoding='utf-8', errors='replace') as f:
                    reader = csv.DictReader(f)
                    columns = reader.fieldnames or []
                    for i, row in enumerate(reader):
                        if i < 5:
                            rows.append(dict(row))
                        total_rows = i + 1
            elif ext == '.json':
                with open(filepath, 'r', encoding='utf-8', errors='replace') as f:
                    data = json.load(f)
                    if isinstance(data, list):
                        total_rows = len(data)
                        rows = data[:5]
                        columns = list(rows[0].keys()) if rows else []
                    else:
                        total_rows = 1
                        rows = [data]
                        columns = list(data.keys())
            elif ext == '.jsonl':
                with open(filepath, 'r', encoding='utf-8', errors='replace') as f:
                    for i, line in enumerate(f):
                        line = line.strip()
                        if not line:
                            continue
                        obj = json.loads(line)
                        if i < 5:
                            rows.append(obj)
                        if i == 0:
                            columns = list(obj.keys())
                        total_rows = i + 1
            else:
                return jsonify({
                    'valid': True, 'format': ext, 'size': filepath.stat().st_size,
                    'rows': [], 'columns': [], 'total_rows': 0,
                    'message': f'Preview not available for {ext} files',
                })

            return jsonify({
                'valid': True, 'format': ext, 'size': filepath.stat().st_size,
                'rows': rows, 'columns': columns, 'total_rows': total_rows,
            })
        except Exception as e:
            return jsonify({'valid': False, 'error': str(e), 'size': filepath.stat().st_size})

    # ==================== Dataset Statistics ====================

    @app.route('/api/v1/datasets/<filename>/stats', methods=['GET'])
    def api_v1_dataset_stats(filename):
        """Get detailed statistics for a dataset (column types, counts, detected format)."""
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        wallet_id = user.get('wallet_id', '')
        fpath = _user_dir(wallet_id) / secure_filename(filename)
        if not fpath.exists():
            return jsonify({'error': 'Dataset not found'}), 404

        ext = fpath.suffix.lower().lstrip('.')
        stats = {'filename': filename, 'format': ext, 'columns': [], 'total_rows': 0,
                 'size_bytes': fpath.stat().st_size}
        try:
            rows_data = []
            if ext == 'jsonl':
                with open(fpath, 'r', encoding='utf-8', errors='ignore') as fh:
                    for i, line in enumerate(fh):
                        if i < 5000:
                            try:
                                rows_data.append(json.loads(line))
                            except Exception:
                                pass
                        stats['total_rows'] = i + 1
            elif ext == 'json':
                with open(fpath, 'r', encoding='utf-8', errors='ignore') as fh:
                    data = json.load(fh)
                    if isinstance(data, list):
                        rows_data = data[:5000]
                        stats['total_rows'] = len(data)
                    else:
                        rows_data = [data]
                        stats['total_rows'] = 1
            elif ext == 'csv':
                with open(fpath, 'r', encoding='utf-8', errors='ignore') as fh:
                    reader = csv.DictReader(fh)
                    for i, row in enumerate(reader):
                        if i < 5000:
                            rows_data.append(row)
                        stats['total_rows'] = i + 1

            if rows_data:
                all_keys = set()
                for r in rows_data:
                    if isinstance(r, dict):
                        all_keys.update(r.keys())
                col_stats = []
                for key in sorted(all_keys):
                    values = [r.get(key) for r in rows_data if isinstance(r, dict)]
                    non_null = [v for v in values if v is not None and v != '']
                    lengths = [len(str(v)) for v in non_null]
                    col_info = {
                        'name': key, 'type': 'string', 'total': len(values),
                        'non_null': len(non_null), 'null_count': len(values) - len(non_null),
                        'unique': len(set(str(v) for v in non_null)),
                        'avg_length': round(sum(lengths) / max(len(lengths), 1), 1),
                        'min_length': min(lengths) if lengths else 0,
                        'max_length': max(lengths) if lengths else 0,
                    }
                    numeric_vals = []
                    for v in non_null:
                        try:
                            numeric_vals.append(float(v))
                        except (ValueError, TypeError):
                            pass
                    if len(numeric_vals) > len(non_null) * 0.8 and numeric_vals:
                        col_info['type'] = 'numeric'
                        col_info['mean'] = round(sum(numeric_vals) / len(numeric_vals), 4)
                        col_info['min_val'] = min(numeric_vals)
                        col_info['max_val'] = max(numeric_vals)
                    col_stats.append(col_info)
                stats['columns'] = col_stats

                sample = rows_data[0] if isinstance(rows_data[0], dict) else {}
                keys = set(sample.keys())
                if {'instruction', 'output'}.issubset(keys):
                    stats['detected_format'] = 'alpaca'
                elif 'conversations' in keys:
                    stats['detected_format'] = 'sharegpt'
                elif {'prompt', 'chosen', 'rejected'}.issubset(keys):
                    stats['detected_format'] = 'preference'
                elif 'text' in keys:
                    stats['detected_format'] = 'raw_text'
                else:
                    stats['detected_format'] = 'custom'
        except Exception as e:
            stats['error'] = str(e)
        return jsonify(stats)

    # ==================== Dataset Split ====================

    @app.route('/api/v1/datasets/<filename>/split', methods=['POST'])
    def api_v1_dataset_split(filename):
        """Split dataset into train/val/test sets."""
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        wallet_id = user.get('wallet_id', '')
        user_dir = _user_dir(wallet_id)
        fpath = user_dir / secure_filename(filename)
        if not fpath.exists():
            return jsonify({'error': 'Dataset not found'}), 404

        d = request.get_json(silent=True) or {}
        train_ratio = d.get('train_ratio', 0.8)
        val_ratio = d.get('val_ratio', 0.1)
        seed = d.get('seed', 42)

        ext = fpath.suffix.lower().lstrip('.')
        try:
            rows = []
            header = ''
            if ext == 'jsonl':
                with open(fpath, 'r', encoding='utf-8', errors='ignore') as fh:
                    rows = [line for line in fh if line.strip()]
            elif ext == 'json':
                with open(fpath, 'r', encoding='utf-8', errors='ignore') as fh:
                    data = json.load(fh)
                    if isinstance(data, list):
                        rows = [json.dumps(item) + '\n' for item in data]
                    else:
                        return jsonify({'error': 'JSON file must contain an array'}), 400
            elif ext == 'csv':
                with open(fpath, 'r', encoding='utf-8', errors='ignore') as fh:
                    all_lines = fh.readlines()
                    header = all_lines[0] if all_lines else ''
                    rows = all_lines[1:]
            else:
                return jsonify({'error': f'Split not supported for .{ext}'}), 400

            import random
            rng = random.Random(seed)
            rng.shuffle(rows)
            n = len(rows)
            n_train = int(n * train_ratio)
            n_val = int(n * val_ratio)

            base = fpath.stem
            out_ext = '.jsonl' if ext in ('json', 'jsonl') else f'.{ext}'
            created = []
            for split_name, split_rows in [('train', rows[:n_train]),
                                            ('val', rows[n_train:n_train + n_val]),
                                            ('test', rows[n_train + n_val:])]:
                if not split_rows:
                    continue
                out_name = f"{base}_{split_name}{out_ext}"
                with open(user_dir / out_name, 'w', encoding='utf-8') as fh:
                    if ext == 'csv' and header:
                        fh.write(header)
                    fh.writelines(split_rows)
                created.append({'filename': out_name, 'rows': len(split_rows), 'split': split_name})
            return jsonify({'success': True, 'splits': created, 'seed': seed})
        except Exception as e:
            return jsonify({'error': str(e)}), 500

    # ==================== Dataset Delete ====================

    @app.route('/api/v1/datasets/<filename>', methods=['DELETE'])
    def api_v1_dataset_delete(filename):
        """Delete a dataset file."""
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        wallet_id = user.get('wallet_id', '')
        fpath = _user_dir(wallet_id) / secure_filename(filename)
        if not fpath.exists():
            return jsonify({'error': 'Dataset not found'}), 404
        fpath.unlink()
        return jsonify({'success': True})
