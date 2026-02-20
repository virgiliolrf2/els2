"""
Elysium SDK — Python client for the Elysium distributed training platform.

Quick Start:
    import elysium_sdk as elysium

    elysium.configure(api_key="elk_...")   # or set ELYSIUM_API_KEY env var

    job = elysium.train(
        model_id = "meta-llama/Meta-Llama-3-8B",
        dataset  = "tatsu-lab/alpaca",
        lora     = elysium.LoRAConfig(r=16, alpha=32),
        epochs   = 3,
    )

    job.stream()                         # live metrics in terminal
    job.download("./llama3-finetuned")   # download trained model

Pre-Training:
    job = elysium.train(
        model_id = "gpt2",
        pretrain = elysium.PreTrainingConfig(
            dataset_id      = "HuggingFaceFW/fineweb-edu",
            dataset_config  = "sample-10BT",
            sequence_length = 2048,
            packing         = True,
        ),
        max_steps     = 10000,
        learning_rate = 1e-5,
    )
    job.stream()
"""

import io
import json
import os
import sys
import time
from dataclasses import dataclass, field
from typing import List, Optional

import requests


# ==================== EXCEPTIONS ====================

class ElysiumError(Exception):
    """Base exception for Elysium SDK."""


class AuthenticationError(ElysiumError):
    """Raised when API key is invalid or missing."""


class InsufficientCreditsError(ElysiumError):
    """Raised when the account doesn't have enough credits."""


class ModelTooLargeError(ElysiumError):
    """Raised when the model exceeds plan limits."""


class JobError(ElysiumError):
    """Raised when a job operation fails."""


# ==================== CONFIG DATACLASSES ====================

@dataclass
class LoRAConfig:
    """
    LoRA adapter configuration for parameter-efficient fine-tuning.

    Attributes:
        r:              LoRA rank. Higher = more capacity and VRAM.
        alpha:          LoRA scaling factor (effective scale = alpha / r).
        dropout:        Dropout probability for LoRA layers.
        target_modules: List of module names to apply LoRA to. Auto-detected from
                        architecture if None (llama, mistral, qwen, phi, gemma …).
        bias:           Whether to train bias params: "none" | "all" | "lora_only".
        use_rslora:     Rank-Stabilized LoRA — better training stability at high r.
        use_dora:       Weight-Decomposed LoRA — often improves convergence.
    """
    r: int = 16
    alpha: int = 32
    dropout: float = 0.05
    target_modules: Optional[List[str]] = None
    bias: str = "none"
    use_rslora: bool = False
    use_dora: bool = False


@dataclass
class DatasetConfig:
    """
    Dataset configuration.

    Attributes:
        path:                   HuggingFace dataset ID or local path.
        name:                   Dataset subset/config name (e.g. "wikitext-2-raw-v1").
        split:                  Dataset split to use ("train", "train[:80%]", etc.).
        text_column:            Column containing text (for language modeling).
        instruction_column:     Column containing instructions (for chat/instruct datasets).
        response_column:        Column containing expected responses.
        max_samples:            Cap the number of training samples.
        streaming:              Use streaming mode for very large datasets.
        preprocessing_workers:  Number of workers for tokenization.
    """
    path: str = None
    name: Optional[str] = None
    split: str = "train"
    text_column: str = "text"
    instruction_column: Optional[str] = None
    response_column: Optional[str] = None
    max_samples: Optional[int] = None
    streaming: bool = False
    preprocessing_workers: int = 4


@dataclass
class SchedulerConfig:
    """
    Learning rate scheduler configuration.

    Attributes:
        type:          Scheduler type: cosine | linear | constant | polynomial | onecycle.
        warmup_steps:  Steps for linear LR warmup.
        warmup_ratio:  Alternative to warmup_steps (fraction of total steps).
        num_cycles:    Number of cosine cycles (for cosine_with_restarts).
        min_lr_ratio:  Minimum LR as a fraction of the peak LR.
        power:         Polynomial decay exponent.
    """
    type: str = "cosine"
    warmup_steps: int = 0
    warmup_ratio: float = 0.0
    num_cycles: float = 0.5
    min_lr_ratio: float = 0.0
    power: float = 1.0


@dataclass
class PreTrainingConfig:
    """
    Continual pre-training configuration.

    Use this for training (or continuing training) a base model from scratch
    on a large unlabelled corpus. Unlike fine-tuning, this uses the full model
    weights (no LoRA) and benefits from sequence packing.

    Attributes:
        dataset_id:      HuggingFace dataset ID (e.g. "cerebras/SlimPajama-627B").
        dataset_config:  Dataset subset/config name.
        sequence_length: Token sequence length. Higher = more context, more VRAM.
        packing:         Pack multiple short documents into one sequence (improves throughput).
        eval_dataset_id: Optional evaluation dataset ID for perplexity tracking.
        eval_steps:      Evaluate every N steps.
        save_steps:      Save checkpoint every N steps.
        min_doc_length:  Skip documents shorter than this (tokens).
        dedup:           Deduplicate sequences in the corpus.
        seed:            Random seed for reproducibility.
    """
    dataset_id: str = None
    dataset_config: Optional[str] = None
    sequence_length: int = 2048
    packing: bool = True
    eval_dataset_id: Optional[str] = None
    eval_steps: int = 500
    save_steps: int = 1000
    min_doc_length: int = 64
    dedup: bool = True
    seed: int = 42


# ==================== TERMINAL REPORTER ====================

class TerminalReporter:
    """Rich terminal progress display for training jobs."""

    COLORS = {
        'green':  '\033[92m',
        'yellow': '\033[93m',
        'blue':   '\033[94m',
        'cyan':   '\033[96m',
        'red':    '\033[91m',
        'gray':   '\033[90m',
        'bold':   '\033[1m',
        'dim':    '\033[2m',
        'reset':  '\033[0m',
    }

    def __init__(self):
        self._start_time = None
        self._best_loss = float('inf')
        self._use_colors = hasattr(sys.stdout, 'isatty') and sys.stdout.isatty()

    def _c(self, text, *colors):
        if not self._use_colors:
            return str(text)
        prefix = ''.join(self.COLORS.get(c, '') for c in colors)
        return f"{prefix}{text}{self.COLORS['reset']}"

    def _bar(self, pct, width=30):
        filled = int(width * min(pct, 100) / 100)
        return '█' * filled + '░' * (width - filled)

    def _elapsed(self):
        s = int(time.time() - (self._start_time or time.time()))
        return f"{s // 60}m {s % 60:02d}s"

    def start(self, job: 'Job'):
        self._start_time = time.time()
        sep = self._c('━' * 52, 'gray')
        print(f"\n{sep}")
        print(f"  {self._c('ELYSIUM', 'green', 'bold')}  {self._c('Training Started', 'bold')}")
        print(sep)
        print(f"  {self._c('Job ID', 'gray')}    {self._c(job.id, 'cyan')}")
        if job.model:
            print(f"  {self._c('Model', 'gray')}     {self._c(job.model, 'blue')}")
        if job.training_method:
            print(f"  {self._c('Method', 'gray')}    {self._c(job.training_method, 'blue')}")
        print(f"  {self._c('Dashboard', 'gray')} {self._c(job.url, 'dim')}")
        if job.estimated_cost is not None:
            print(f"  {self._c('Est. Cost', 'gray')} {self._c(f'${job.estimated_cost:.4f}', 'yellow')}")
        print(f"{sep}\n")

    def update(self, event: dict):
        status     = event.get('status', 'UNKNOWN')
        progress   = event.get('progress', 0) or 0
        loss       = event.get('loss')
        step       = event.get('step', 0)
        lr         = event.get('lr')
        throughput = event.get('tokens_per_sec')

        if loss is not None and loss < self._best_loss:
            self._best_loss = loss

        bar = self._c(self._bar(progress), 'green')
        pct = self._c(f'{progress:5.1f}%', 'bold')

        meta = []
        if step:
            meta.append(f"step {self._c(str(step), 'cyan')}")
        if loss is not None:
            meta.append(f"loss {self._c(f'{loss:.4f}', 'yellow')}")
        if lr is not None:
            meta.append(f"lr {self._c(f'{lr:.2e}', 'gray')}")
        if throughput is not None:
            meta.append(f"{self._c(f'{throughput:.0f}', 'cyan')} tok/s")
        meta.append(self._elapsed())

        status_color = {
            'ACTIVE': 'green', 'PENDING': 'yellow',
            'COMPLETED': 'green', 'FAILED': 'red',
        }.get(status, 'gray')
        badge    = self._c(f'[{status}]', status_color)
        meta_str = '  ·  '.join(meta)

        print(f"  {bar} {pct}  {meta_str}  {badge}")

    def finish(self, job: 'Job'):
        elapsed = self._elapsed()
        sep = self._c('━' * 52, 'gray')
        print(f"\n{sep}")
        if job.status == 'COMPLETED':
            print(f"  {self._c('✓ Training Complete', 'green', 'bold')}  ({elapsed})")
            if self._best_loss < float('inf'):
                print(f"  {self._c('Best loss', 'gray')}  {self._c(f'{self._best_loss:.4f}', 'yellow')}")
            dl_hint = 'job.download("./my_model")'
            print(f"  {self._c('To download:', 'gray')} {self._c(dl_hint, 'cyan')}")
        else:
            print(f"  {self._c(f'✗ Job {job.status}', 'red', 'bold')}  ({elapsed})")
        print(f"{sep}\n")


# ==================== JOB ====================

class Job:
    """
    Represents a training job on the Elysium platform.

    Attributes:
        id:             Unique job identifier.
        status:         Current status: PENDING | ACTIVE | COMPLETED | FAILED | CANCELLED.
        model:          HuggingFace model ID used for training.
        training_method: Method used: lora | full | dpo | pretrain.
        estimated_cost: Estimated cost in USD (from billing preview).
        balance_after:  Remaining account balance after this job's estimated cost.
    """

    def __init__(self, data: dict, client: 'Client'):
        self._data   = data
        self._client = client
        job = data.get('job', data)
        self.id              = job.get('job_id') or job.get('id', '—')
        self.status          = job.get('status', 'PENDING')
        self.model           = job.get('model')
        self.training_method = job.get('training_method')
        self.created_at      = job.get('created_at')
        billing              = data.get('billing', {})
        self.estimated_cost  = billing.get('estimated_cost')
        self.balance_after   = billing.get('balance_after')

    @property
    def url(self) -> str:
        """Dashboard URL for this job."""
        return f"{self._client.base_url}/client/jobs/{self.id}"

    def refresh(self) -> 'Job':
        """Fetch latest job state from the server."""
        data = self._client.get_job(self.id)
        job  = data.get('job', data)
        self.status = job.get('status', self.status)
        self._data  = data
        return self

    def stream(self, interval: int = 3) -> None:
        """
        Stream live training metrics to the terminal with a rich progress display.
        Blocks until the job reaches a terminal state.

        Args:
            interval: Polling interval in seconds.
        """
        reporter = TerminalReporter()
        reporter.start(self)
        for event in self._client.stream_progress(self.id, interval=interval):
            self.status = event.get('status', self.status)
            reporter.update(event)
        reporter.finish(self)

    def wait(self, verbose: bool = True) -> 'Job':
        """
        Block until the job reaches a terminal state.

        Args:
            verbose: If True, shows rich terminal progress (same as stream()).

        Returns:
            self (with refreshed status)
        """
        if verbose:
            self.stream()
        else:
            self._client._wait_for_job(self.id)
        return self.refresh()

    def cancel(self) -> dict:
        """
        Cancel the job. Unused credits are refunded proportionally.

        Returns:
            dict with cancellation status and refund amount.
        """
        result = self._client.cancel_job(self.id)
        self.status = 'CANCELLED'
        return result

    def download(self, output_path: str = ".") -> str:
        """
        Download trained model files to a local directory.

        Args:
            output_path: Directory to extract/save model files.

        Returns:
            Path to the output directory.
        """
        return self._client.download_model(self.id, output_path)

    def metrics(self) -> dict:
        """
        Get training metrics history (loss, lr, grad_norm, perplexity, etc.).

        Returns:
            dict with a "metrics" list of per-step dicts.
        """
        return self._client.get_metrics(self.id)

    def __repr__(self) -> str:
        return f"<Job id={self.id!r} status={self.status!r} model={self.model!r}>"


# ==================== CLIENT ====================

class Client:
    """
    Elysium API client for programmatic access.

    Args:
        api_key:  API key (elk_...). Falls back to ELYSIUM_API_KEY env var.
        base_url: Master server URL. Falls back to ELYSIUM_MASTER_URL env var
                  or http://127.0.0.1:5000.
        timeout:  Default request timeout in seconds.
    """

    def __init__(self, api_key=None, base_url=None, timeout=30):
        self.api_key  = api_key or os.environ.get("ELYSIUM_API_KEY", "")
        self.base_url = (
            base_url or os.environ.get("ELYSIUM_MASTER_URL", "http://127.0.0.1:5000")
        ).rstrip("/")
        self.timeout  = timeout
        self._session = requests.Session()
        if self.api_key:
            self._session.headers['X-API-Key']     = self.api_key
            self._session.headers['Authorization'] = f'Bearer {self.api_key}'

    def _request(self, method, path, **kwargs):
        """Make an authenticated request to the Elysium API."""
        kwargs.setdefault('timeout', self.timeout)
        url  = f"{self.base_url}{path}"
        resp = self._session.request(method, url, **kwargs)

        if resp.status_code == 401:
            raise AuthenticationError("Invalid or missing API key.")
        if resp.status_code == 402:
            try:
                detail = resp.json()
            except Exception:
                detail = {'error': resp.text}
            raise InsufficientCreditsError(
                f"Insufficient credits: balance=${detail.get('balance', '?')}, "
                f"cost=${detail.get('estimated_cost', '?')}, "
                f"shortfall=${detail.get('shortfall', '?')}"
            )
        if resp.status_code == 403:
            try:
                detail = resp.json()
            except Exception:
                detail = {'error': resp.text}
            err_msg = detail.get('error', '')
            if 'Model too large' in err_msg:
                raise ModelTooLargeError(detail.get('message', err_msg))
            raise ElysiumError(f"API error 403: {err_msg}")
        if resp.status_code >= 400:
            try:
                detail = resp.json().get('error', resp.text)
            except Exception:
                detail = resp.text
            raise ElysiumError(f"API error {resp.status_code}: {detail}")

        return resp.json()

    # ── Account ───────────────────────────────────────────────────────────────

    def get_account(self) -> dict:
        """
        Get account info: plan, balance, subscription, and model size limits.

        Returns:
            dict with wallet_id, email, plan, balance, spending_limit,
            subscription, and plan_limits.
        """
        return self._request('GET', '/api/v1/account')

    # ── Cost Estimation ───────────────────────────────────────────────────────

    def estimate_cost(self, model_id: str, dataset=None, epochs: int = 1, **kwargs) -> dict:
        """
        Estimate the cost of a training job without creating it.

        Args:
            model_id: HuggingFace model ID.
            dataset:  Uploaded dataset name (optional).
            epochs:   Number of training epochs.

        Returns:
            dict with estimated_cost, gpu_hours, balance, sufficient, model_allowed.
        """
        payload = {'model': model_id, 'epochs': epochs}
        if dataset:
            payload['dataset'] = dataset
        return self._request('POST', '/api/v1/jobs/estimate', json=payload)

    # ── Core Training — high-level ─────────────────────────────────────────────

    def train(
        self,
        model_id: str,
        dataset=None,
        lora: Optional[LoRAConfig] = None,
        scheduler: Optional[SchedulerConfig] = None,
        pretrain: Optional[PreTrainingConfig] = None,
        **kwargs,
    ) -> Job:
        """
        Launch a training job with dataclass config support.

        Args:
            model_id:   HuggingFace model ID (e.g. "meta-llama/Meta-Llama-3-8B").
            dataset:    DatasetConfig instance, or a HuggingFace dataset ID string.
            lora:       LoRAConfig for parameter-efficient fine-tuning. Pass None
                        to fall back to the training_method kwarg (default "lora").
            scheduler:  SchedulerConfig for the learning rate schedule.
            pretrain:   PreTrainingConfig to enable continual pre-training mode
                        (full model training on a large corpus, no LoRA).
            **kwargs:   Any additional parameters accepted by launch() — e.g.
                        model_type, epochs, batch_size, learning_rate, max_steps,
                        quantization, precision, gradient_accumulation, seed, etc.

        Returns:
            Job instance with .stream(), .wait(), .download(), .cancel(), .metrics()
        """
        # Resolve DatasetConfig → kwargs
        if isinstance(dataset, DatasetConfig):
            kwargs['hf_dataset_id'] = dataset.path
            if dataset.name:
                kwargs['dataset_config']  = dataset.name
            kwargs['dataset_split']       = dataset.split
            kwargs['text_column']         = dataset.text_column
            if dataset.instruction_column:
                kwargs['instruction_column'] = dataset.instruction_column
            if dataset.response_column:
                kwargs['response_column']    = dataset.response_column
            if dataset.max_samples:
                kwargs['max_samples']        = dataset.max_samples
        elif dataset is not None:
            kwargs['hf_dataset_id'] = dataset

        # Resolve LoRAConfig → kwargs
        if isinstance(lora, LoRAConfig):
            kwargs.setdefault('training_method', 'lora')
            kwargs['lora_r']       = lora.r
            kwargs['lora_alpha']   = lora.alpha
            kwargs['lora_dropout'] = lora.dropout
            kwargs['lora_bias']    = lora.bias
            kwargs['use_rslora']   = lora.use_rslora
            kwargs['use_dora']     = lora.use_dora
            if lora.target_modules:
                kwargs['target_modules'] = lora.target_modules

        # Resolve SchedulerConfig → kwargs
        if isinstance(scheduler, SchedulerConfig):
            kwargs['scheduler']    = scheduler.type
            kwargs['warmup_steps'] = scheduler.warmup_steps
            kwargs['warmup_ratio'] = scheduler.warmup_ratio
            kwargs['lr_min_ratio'] = scheduler.min_lr_ratio

        # Resolve PreTrainingConfig → kwargs (overrides lora config)
        if isinstance(pretrain, PreTrainingConfig):
            kwargs['training_method'] = 'pretrain'
            kwargs['hf_dataset_id']   = pretrain.dataset_id
            if pretrain.dataset_config:
                kwargs['dataset_config']  = pretrain.dataset_config
            kwargs['max_seq_length']  = pretrain.sequence_length
            kwargs['packing']         = pretrain.packing
            kwargs['eval_steps']      = pretrain.eval_steps
            kwargs['save_steps']      = pretrain.save_steps
            kwargs['seed']            = pretrain.seed
            if pretrain.eval_dataset_id:
                kwargs['eval_dataset_id'] = pretrain.eval_dataset_id

        result = self.launch(model_id=model_id, **kwargs)
        return Job(result, self)

    # ── Core Training — low-level ──────────────────────────────────────────────

    def launch(
        self,
        model_id: str,
        dataset=None,
        hf_dataset_id=None,
        model_type: str = "llm",
        training_method: str = "lora",
        epochs: int = 1,
        batch_size: int = 4,
        learning_rate: float = 2e-4,
        max_steps=None,
        optimizer: str = "adamw_8bit",
        precision: str = "auto",
        quantization: str = "4bit",
        lora_r: int = 16,
        lora_alpha: int = 32,
        lora_dropout: float = 0.05,
        scheduler: str = "cosine",
        gradient_accumulation: int = 4,
        max_seq_length: int = 2048,
        warmup_steps: int = 0,
        gradient_clipping: float = 1.0,
        seed: int = 42,
        weight_decay: float = 0.01,
        dpo_beta=None,
        max_prompt_length=None,
        wait: bool = False,
        progress_callback=None,
        **extra_params,
    ) -> dict:
        """
        Low-level job launch — returns the raw API response dict.

        For a richer experience with dataclass configs and a Job object,
        use train() instead. This method is kept for backward compatibility
        and for cases where you need the raw response.

        Returns:
            dict with 'success', 'job', and 'billing' keys.
        """
        payload = {
            'model':                model_id,
            'model_type':           model_type,
            'training_method':      training_method,
            'hf_dataset_id':        hf_dataset_id or dataset,
            'epochs':               epochs,
            'batch_size':           batch_size,
            'learning_rate':        learning_rate,
            'optimizer':            optimizer,
            'precision':            precision,
            'quantization':         quantization,
            'lora_r':               lora_r,
            'lora_alpha':           lora_alpha,
            'lora_dropout':         lora_dropout,
            'scheduler':            scheduler,
            'gradient_accumulation': gradient_accumulation,
            'max_seq_length':       max_seq_length,
            'warmup_steps':         warmup_steps,
            'gradient_clipping':    gradient_clipping,
            'seed':                 seed,
            'weight_decay':         weight_decay,
            **extra_params,
        }
        if max_steps is not None:
            payload['max_steps'] = max_steps
        if dpo_beta is not None:
            payload['dpo_beta'] = dpo_beta
        if max_prompt_length is not None:
            payload['max_prompt_length'] = max_prompt_length

        result = self._request('POST', '/api/v1/jobs', json=payload)

        if wait and result.get('success'):
            job_id = result.get('job', {}).get('job_id') or result.get('job_id')
            if job_id:
                self._wait_for_job(job_id, progress_callback)

        return result

    # ── Job Management ────────────────────────────────────────────────────────

    def cancel_job(self, job_id: str) -> dict:
        """
        Cancel a running or queued job. Unused credits are refunded proportionally.

        Returns:
            dict with cancellation status, refund amount, and credits used.
        """
        return self._request('POST', f'/api/v1/jobs/{job_id}/cancel')

    def get_job(self, job_id: str) -> dict:
        """Get detailed information about a job."""
        return self._request('GET', f'/api/v1/jobs/{job_id}')

    def list_jobs(self, status: str = None, limit: int = 50) -> dict:
        """
        List jobs for the authenticated user.

        Args:
            status: Filter by status — PENDING | ACTIVE | COMPLETED | FAILED.
            limit:  Max number of jobs to return.
        """
        params = {}
        if status:
            params['status'] = status
        if limit:
            params['limit'] = limit
        return self._request('GET', '/api/v1/jobs', params=params)

    def get_metrics(self, job_id: str) -> dict:
        """Get training metrics history for a job."""
        return self._request('GET', '/api/job/metrics', params={'job_id': job_id})

    def download_model(self, job_id: str, output_path: str = ".") -> str:
        """
        Download trained model files to a local directory.

        Args:
            job_id:      The job ID.
            output_path: Local directory to save/extract files.

        Returns:
            Path to the output directory.
        """
        url  = f"{self.base_url}/api/v1/jobs/{job_id}/download"
        resp = self._session.get(url, timeout=300, stream=True)

        if resp.status_code == 403:
            raise ElysiumError("Not authorized to download this job's model.")
        if resp.status_code != 200:
            raise JobError(f"Download failed: {resp.status_code}")

        os.makedirs(output_path, exist_ok=True)

        content_type = resp.headers.get('Content-Type', '')
        disposition  = resp.headers.get('Content-Disposition', '')
        if 'zip' in content_type or disposition.endswith('.zip'):
            import zipfile
            zip_data = io.BytesIO(resp.content)
            with zipfile.ZipFile(zip_data, 'r') as zf:
                zf.extractall(output_path)
            print(f"Model extracted to {output_path}")
        else:
            filepath = os.path.join(output_path, f"model_{job_id}.bin")
            with open(filepath, 'wb') as f:
                for chunk in resp.iter_content(chunk_size=8192):
                    f.write(chunk)
            print(f"Model saved to {filepath}")

        return output_path

    # ── Datasets ──────────────────────────────────────────────────────────────

    def upload_dataset(self, file_path: str) -> dict:
        """
        Upload a dataset file for training.

        Args:
            file_path: Path to dataset file (.json, .jsonl, .csv, .parquet, .zip).
        """
        if not os.path.exists(file_path):
            raise FileNotFoundError(f"Dataset file not found: {file_path}")
        filename = os.path.basename(file_path)
        with open(file_path, 'rb') as f:
            files = {'file': (filename, f)}
            return self._request('POST', '/api/v1/datasets/upload', files=files)

    def list_datasets(self) -> dict:
        """List uploaded datasets."""
        return self._request('GET', '/api/v1/datasets')

    # ── API Keys ──────────────────────────────────────────────────────────────

    def create_api_key(self, name: str = "sdk") -> dict:
        """Create a new API key (requires session auth)."""
        return self._request('POST', '/api/keys/create', json={'name': name})

    def list_api_keys(self) -> dict:
        """List API keys for the authenticated user."""
        return self._request('GET', '/api/keys')

    def delete_api_key(self, key_id: str) -> dict:
        """Delete an API key by ID."""
        return self._request('DELETE', f'/api/keys/{key_id}')

    # ── Notifications ─────────────────────────────────────────────────────────

    def get_notifications(self, unread_only: bool = False) -> dict:
        """Get notifications for the authenticated user."""
        return self._request(
            'GET', '/api/notifications',
            params={'unread_only': '1' if unread_only else '0'},
        )

    # ── Streaming ─────────────────────────────────────────────────────────────

    def stream_progress(self, job_id: str, interval: int = 3):
        """
        Generator that yields progress dicts until the job reaches a terminal state.

        Args:
            job_id:   The job ID to poll.
            interval: Polling interval in seconds.

        Yields:
            dict with keys: status, progress, loss, step, lr, tokens_per_sec, job_id.
        """
        last_step = -1
        while True:
            try:
                data   = self.get_job(job_id)
                job    = data.get('job', data)
                status = job.get('status', 'UNKNOWN')

                event = {
                    'status':         status,
                    'progress':       job.get('progress', 0),
                    'loss':           job.get('current_loss'),
                    'step':           job.get('step', 0),
                    'lr':             job.get('current_lr'),
                    'tokens_per_sec': job.get('tokens_per_sec'),
                    'job_id':         job_id,
                }

                if event['step'] != last_step:
                    yield event
                    last_step = event['step']

                if status in ('COMPLETED', 'FAILED', 'CANCELLED', 'STOPPED'):
                    yield event
                    return

            except Exception:
                pass

            time.sleep(interval)

    # ── Internal ──────────────────────────────────────────────────────────────

    def _wait_for_job(self, job_id: str, progress_callback=None):
        """Block until job completes, printing simple text progress."""
        print(f"Waiting for job {job_id}...")
        for event in self.stream_progress(job_id):
            status   = event['status']
            progress = event.get('progress', 0)
            loss     = event.get('loss')

            msg = f"  [{status}] {progress:.1f}%"
            if loss:
                msg += f" | loss: {loss:.4f}"
            print(msg)

            if progress_callback:
                progress_callback(event)

            if status in ('COMPLETED', 'FAILED', 'CANCELLED', 'STOPPED'):
                print("Job completed!" if status == 'COMPLETED' else f"Job ended: {status}")
                break


# ==================== MODULE-LEVEL API ====================

_global_client: Optional[Client] = None


def configure(api_key: str = None, base_url: str = None, timeout: int = 30) -> Client:
    """
    Configure the default module-level client.

    Args:
        api_key:  API key (elk_...). Falls back to ELYSIUM_API_KEY env var.
        base_url: Master server URL. Falls back to ELYSIUM_MASTER_URL env var.
        timeout:  Default request timeout in seconds.

    Returns:
        The configured Client instance.

    Example:
        import elysium_sdk as elysium
        elysium.configure(api_key="elk_...")
        job = elysium.train(model_id="meta-llama/Meta-Llama-3-8B", dataset="...")
    """
    global _global_client
    _global_client = Client(api_key=api_key, base_url=base_url, timeout=timeout)
    return _global_client


def train(
    model_id: str,
    dataset=None,
    lora: Optional[LoRAConfig] = None,
    scheduler: Optional[SchedulerConfig] = None,
    pretrain: Optional[PreTrainingConfig] = None,
    **kwargs,
) -> Job:
    """
    Launch a training job using the module-level client.

    Requires configure() to be called first, or ELYSIUM_API_KEY env var to be set.

    Args:
        model_id:  HuggingFace model ID.
        dataset:   DatasetConfig or HuggingFace dataset ID string.
        lora:      LoRAConfig for fine-tuning.
        scheduler: SchedulerConfig for LR scheduling.
        pretrain:  PreTrainingConfig for continual pre-training.
        **kwargs:  Forwarded to Client.train() → Client.launch().

    Returns:
        Job instance.
    """
    global _global_client
    if _global_client is None:
        _global_client = Client()
    return _global_client.train(
        model_id=model_id, dataset=dataset,
        lora=lora, scheduler=scheduler, pretrain=pretrain,
        **kwargs,
    )


# ==================== LEGACY COMPAT ====================

def launch(entry_point=None, model_id=None, dataset=None,
           hyperparameters=None, compute="cpu", wait=True):
    """
    Legacy launch function for backwards compatibility.
    Prefer using Client.train() or the module-level train() for new code.
    """
    client = Client()

    if model_id:
        hp = hyperparameters or {}
        return client.launch(model_id=model_id, dataset=dataset, wait=wait, **hp)

    elif entry_point:
        import dill
        payload_bytes   = dill.dumps(entry_point)
        hyperparameters = hyperparameters or {}

        job_name = f"elysium-{int(time.time())}"
        job_spec = {
            "TrainingJobName": job_name,
            "AlgorithmSpecification": {
                "Framework": "dill-runtime",
                "InputMode": "Serialized",
            },
            "HyperParameters": {**hyperparameters, "dataset": dataset},
            "ResourceConfig": {"Compute": compute},
        }

        master_url = client.base_url
        try:
            files = {'payload': ('job.pkl', payload_bytes, 'application/octet-stream')}
            r = requests.post(
                f"{master_url}/api/job/start",
                data={'spec': json.dumps(job_spec)},
                files=files,
                timeout=30,
            )
            if r.status_code == 200:
                print(f"Job {job_name} submitted.")
                if wait:
                    client._wait_for_job(job_name)
            else:
                print(f"Submission failed: {r.text}")
        except Exception as e:
            print(f"Connection error: {e}")

    else:
        raise ValueError("Must provide either 'entry_point' or 'model_id'")
