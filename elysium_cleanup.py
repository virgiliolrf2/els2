"""Centralized cleanup for Elysium training artifacts."""
import os
import shutil
import tempfile
import logging

logger = logging.getLogger("elysium.cleanup")

OFFLOAD_DIR = os.path.join(tempfile.gettempdir(), "elysium_offload")


def cleanup_training_artifacts(purge_hf_cache_model: str = None, jobs_dir: str = None):
    """
    Remove all training leftovers: offload dir, checkpoints, outputs, HF cache.
    Safe to call multiple times (idempotent).
    """
    cleaned = []

    # 1. Disk offload folder
    if os.path.isdir(OFFLOAD_DIR):
        shutil.rmtree(OFFLOAD_DIR, ignore_errors=True)
        cleaned.append("offload_dir")

    # 2. Local checkpoints/outputs (relative to CWD or job dir)
    for d in ("./checkpoints", "./outputs"):
        if os.path.isdir(d):
            shutil.rmtree(d, ignore_errors=True)
            cleaned.append(d)

    # 3. Jobs directory contents (node-level)
    if jobs_dir and os.path.isdir(jobs_dir):
        for entry in os.listdir(jobs_dir):
            path = os.path.join(jobs_dir, entry)
            if os.path.isdir(path):
                shutil.rmtree(path, ignore_errors=True)
                cleaned.append(f"job:{entry}")

    # 4. HF cache for specific model (best-effort)
    if purge_hf_cache_model:
        try:
            from huggingface_hub import scan_cache_dir
            cache_info = scan_cache_dir()
            revs = []
            for repo in cache_info.repos:
                if purge_hf_cache_model in repo.repo_id:
                    for rev in repo.revisions:
                        revs.append(rev.commit_hash)
            if revs:
                strategy = cache_info.delete_revisions(*revs)
                strategy.execute()
                cleaned.append(f"hf_cache:{purge_hf_cache_model}")
        except Exception:
            pass

    if cleaned:
        logger.info(f"[CLEANUP] Removed: {', '.join(cleaned)}")
    return cleaned


def cleanup_gpu():
    """Release GPU memory. Safe to call without GPU."""
    import gc
    gc.collect()
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
            torch.cuda.synchronize()
    except ImportError:
        pass
