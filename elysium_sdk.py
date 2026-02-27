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

    job.stream()                         # live metrics in terminal (SSE)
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
import tempfile
import time
from dataclasses import dataclass, field
from typing import List, Optional

import requests
from urllib3.util.retry import Retry
from requests.adapters import HTTPAdapter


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


class NotFoundError(ElysiumError):
    """Raised when the requested resource is not found (404)."""


class RateLimitError(ElysiumError):
    """Raised on 429 Too Many Requests. Check retry_after attribute."""

    def __init__(self, message: str, retry_after: Optional[float] = None):
        super().__init__(message)
        self.retry_after = retry_after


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


@dataclass
class ExportConfig:
    """
    Post-training export configuration.

    Attributes:
        safetensors: Always export SafeTensors (default True).
        gguf:        Export GGUF format for llama.cpp inference.
        gguf_quant:  GGUF quantization methods (e.g. ["q4_k_m", "q5_k_m"]).
        push_to_hub: Auto-push to HuggingFace Hub after export.
        hub_repo:    HuggingFace repo ID (e.g. "username/model-name").
        hub_token:   HuggingFace API token (falls back to HF_TOKEN env var).
        hub_private: Make the HF Hub repo private.
    """
    safetensors: bool = True
    gguf: bool = False
    gguf_quant: List[str] = field(default_factory=lambda: ["q4_k_m"])
    push_to_hub: bool = False
    hub_repo: Optional[str] = None
    hub_token: Optional[str] = None
    hub_private: bool = False


@dataclass
class PipelineConfig:
    """
    SWARM pipeline parallelism configuration for large models.

    Enables distributed pipeline-parallel training across multiple nodes,
    with 7 layers of latency optimization (topology-aware assignment,
    multi-path stages, double-buffered comm, activation compression,
    zero-bubble scheduling, stale fallback, adaptive microbatch sizing).

    Attributes:
        min_workers:             Minimum workers to form a pipeline.
        redundancy_factor:       Workers per stage for fault tolerance (SWARM).
        activation_compression:  Rank ratio for SVD compression (0.1 = 90% compression).
        stale_fallback:          Use stale activations on timeout.
        zero_bubble:             Enable B/W split scheduling for fewer bubbles.
        streaming_sync_subsets:  Number of Streaming DiLoCo subsets (inter-cluster sync).
        adaptive_microbatch:     Auto-adjust microbatch config by network conditions.
        num_microbatches:        Number of microbatches per pipeline fill.
        total_layers:            Override total model layers (auto-detected if 0).
        latency_threshold_ms:    Max latency to group workers in same cluster.
    """
    min_workers: int = 4
    redundancy_factor: int = 2
    activation_compression: float = 0.1
    stale_fallback: bool = True
    zero_bubble: bool = True
    streaming_sync_subsets: int = 10
    adaptive_microbatch: bool = True
    num_microbatches: int = 8
    total_layers: int = 0
    latency_threshold_ms: float = 50.0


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

    def stream(self, interval: int = 3, use_sse: bool = True) -> None:
        """
        Stream live training metrics to the terminal with a rich progress display.
        Blocks until the job reaches a terminal state.

        Args:
            interval: Polling interval in seconds (used when SSE is unavailable).
            use_sse:  If True, prefer SSE streaming; falls back to polling on failure.
        """
        reporter = TerminalReporter()
        reporter.start(self)
        source = (
            self._client.stream_progress_sse(self.id)
            if use_sse
            else self._client.stream_progress(self.id, interval=interval)
        )
        for event in source:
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

    def download(self, output_path: str = ".", progress_callback=None) -> str:
        """
        Download trained model files to a local directory.

        Args:
            output_path:       Directory to extract/save model files.
            progress_callback: Optional callback(downloaded_bytes, total_bytes).

        Returns:
            Path to the output directory.
        """
        return self._client.download_model(
            self.id, output_path, progress_callback=progress_callback,
        )

    def metrics(self) -> dict:
        """
        Get training metrics history (loss, lr, grad_norm, perplexity, etc.).

        Returns:
            dict with a "metrics" list of per-step dicts.
        """
        return self._client.get_metrics(self.id)

    def logs(self, level: str = None, limit: int = 200) -> list:
        """
        Get training logs for this job.

        Args:
            level: Filter by log level (INFO, WARNING, ERROR).
            limit: Max number of log entries.

        Returns:
            List of log entry dicts.
        """
        data = self._client.get_job_logs(self.id, level=level, limit=limit)
        return data.get('logs', data if isinstance(data, list) else [])

    def register(self, name: str, **kwargs) -> dict:
        """
        Register the trained model in the model registry.

        Args:
            name:   Display name for the model in the registry.
            **kwargs: Additional args forwarded to client.register_model().

        Returns:
            dict with the registered model info.
        """
        return self._client.register_model(name=name, job_id=self.id, **kwargs)

    def __repr__(self) -> str:
        return f"<Job id={self.id!r} status={self.status!r} model={self.model!r}>"


# ==================== CLIENT ====================

class Client:
    """
    Elysium API client for programmatic access.

    Args:
        api_key:     API key (elk_...). Falls back to ELYSIUM_API_KEY env var.
        base_url:    Master server URL. Falls back to ELYSIUM_MASTER_URL env var
                     or http://127.0.0.1:5000.
        timeout:     Default request timeout in seconds.
        max_retries: Number of automatic retries on transient failures (429/5xx).
    """

    def __init__(self, api_key=None, base_url=None, timeout=30, max_retries=3):
        self.api_key  = api_key or os.environ.get("ELYSIUM_API_KEY", "")
        self.base_url = (
            base_url or os.environ.get("ELYSIUM_MASTER_URL", "http://127.0.0.1:5000")
        ).rstrip("/")
        self.timeout  = timeout
        self._session = requests.Session()
        if self.api_key:
            self._session.headers['X-API-Key']     = self.api_key
            self._session.headers['Authorization'] = f'Bearer {self.api_key}'

        # Retry adapter for transient failures
        retry = Retry(
            total=max_retries,
            backoff_factor=0.5,  # 0.5s, 1s, 2s
            status_forcelist=[429, 500, 502, 503, 504],
            raise_on_status=False,
        )
        adapter = HTTPAdapter(max_retries=retry)
        self._session.mount('http://', adapter)
        self._session.mount('https://', adapter)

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
        if resp.status_code == 404:
            try:
                detail = resp.json().get('error', resp.text)
            except Exception:
                detail = resp.text
            raise NotFoundError(f"Not found: {path} — {detail}")
        if resp.status_code == 429:
            retry_after = None
            ra = resp.headers.get('Retry-After')
            if ra:
                try:
                    retry_after = float(ra)
                except ValueError:
                    pass
            raise RateLimitError(
                f"Rate limited on {path}. Retry-After: {ra or 'unknown'}",
                retry_after=retry_after,
            )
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

    # ── Billing & Usage ──────────────────────────────────────────────────────

    def get_billing_overview(self) -> dict:
        """Get billing overview including plan, balance, payment method, and recent charges."""
        return self._request('GET', '/api/client/billing/overview')

    def get_transactions(self, limit: int = 50) -> dict:
        """Get billing transaction history."""
        return self._request('GET', '/api/client/billing/transactions', params={'limit': limit})

    def get_spending_limit(self) -> dict:
        """Get current monthly spending limit."""
        return self._request('GET', '/api/client/billing/spending-limit')

    def set_spending_limit(self, limit: float) -> dict:
        """
        Set monthly spending limit.

        Args:
            limit: Maximum monthly spend in USD.
        """
        return self._request('POST', '/api/client/billing/spending-limit', json={'limit': limit})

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
        export: Optional[ExportConfig] = None,
        pipeline: Optional[PipelineConfig] = None,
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

        # Resolve ExportConfig → kwargs
        if isinstance(export, ExportConfig):
            kwargs['export'] = {
                'safetensors': export.safetensors,
                'gguf': export.gguf,
                'gguf_quant': export.gguf_quant,
                'push_to_hub': export.push_to_hub,
                'hub_repo': export.hub_repo,
                'hub_token': export.hub_token,
                'hub_private': export.hub_private,
            }

        # Resolve PipelineConfig → kwargs
        if isinstance(pipeline, PipelineConfig):
            kwargs['strategy'] = 'swarm_pipeline'
            kwargs['pipeline'] = {
                'min_workers': pipeline.min_workers,
                'redundancy_factor': pipeline.redundancy_factor,
                'activation_compression': pipeline.activation_compression,
                'stale_fallback': pipeline.stale_fallback,
                'zero_bubble': pipeline.zero_bubble,
                'streaming_sync_subsets': pipeline.streaming_sync_subsets,
                'adaptive_microbatch': pipeline.adaptive_microbatch,
                'num_microbatches': pipeline.num_microbatches,
                'total_layers': pipeline.total_layers,
                'latency_threshold_ms': pipeline.latency_threshold_ms,
                'strategy': 'swarm_pipeline',
            }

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

    # ── Job Logs ─────────────────────────────────────────────────────────────

    def get_job_logs(self, job_id: str, level: str = None,
                     limit: int = 200, offset: int = 0) -> dict:
        """
        Get training logs for a job.

        Args:
            job_id: The job ID.
            level:  Filter by log level (INFO, WARNING, ERROR).
            limit:  Max number of log entries to return.
            offset: Number of entries to skip (for pagination).

        Returns:
            dict with 'logs' list of log entry dicts.
        """
        params = {'limit': limit, 'offset': offset}
        if level:
            params['level'] = level
        return self._request('GET', f'/api/v1/jobs/{job_id}/logs', params=params)

    # ── Download ─────────────────────────────────────────────────────────────

    def download_model(self, job_id: str, output_path: str = ".",
                       progress_callback=None, chunk_size: int = 1048576) -> str:
        """
        Download trained model files to a local directory.

        Args:
            job_id:            The job ID.
            output_path:       Local directory to save/extract files.
            progress_callback: Optional callback(downloaded_bytes, total_bytes).
                               total_bytes may be None if server doesn't send Content-Length.
            chunk_size:        Download chunk size in bytes (default 1 MB).

        Returns:
            Path to the output directory.
        """
        url  = f"{self.base_url}/api/v1/jobs/{job_id}/download"
        resp = self._session.get(url, timeout=300, stream=True)

        if resp.status_code == 401:
            raise AuthenticationError("Invalid or missing API key.")
        if resp.status_code == 403:
            raise ElysiumError("Not authorized to download this job's model.")
        if resp.status_code == 404:
            raise NotFoundError(f"Model not found for job {job_id}.")
        if resp.status_code != 200:
            raise JobError(f"Download failed: {resp.status_code}")

        os.makedirs(output_path, exist_ok=True)

        total_bytes = None
        cl = resp.headers.get('Content-Length')
        if cl:
            try:
                total_bytes = int(cl)
            except ValueError:
                pass

        content_type = resp.headers.get('Content-Type', '')
        disposition  = resp.headers.get('Content-Disposition', '')
        is_zip = 'zip' in content_type or disposition.endswith('.zip')

        # Stream to temp file first (avoid loading entire zip in memory)
        tmp_fd, tmp_path = tempfile.mkstemp(
            suffix='.zip' if is_zip else '.bin',
            dir=output_path,
        )
        try:
            downloaded = 0
            with os.fdopen(tmp_fd, 'wb') as tmp_f:
                for chunk in resp.iter_content(chunk_size=chunk_size):
                    tmp_f.write(chunk)
                    downloaded += len(chunk)
                    if progress_callback:
                        progress_callback(downloaded, total_bytes)

            if is_zip:
                import zipfile
                with zipfile.ZipFile(tmp_path, 'r') as zf:
                    zf.extractall(output_path)
                print(f"Model extracted to {output_path}")
            else:
                final_path = os.path.join(output_path, f"model_{job_id}.bin")
                os.replace(tmp_path, final_path)
                tmp_path = None  # Don't delete in finally
                print(f"Model saved to {final_path}")
        finally:
            if tmp_path and os.path.exists(tmp_path):
                os.remove(tmp_path)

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

    def delete_dataset(self, filename: str) -> dict:
        """Delete an uploaded dataset."""
        return self._request('DELETE', f'/api/v1/datasets/{filename}')

    def get_dataset_stats(self, filename: str) -> dict:
        """
        Get detailed statistics for a dataset (row count, columns, size, etc.).

        Args:
            filename: Dataset filename as returned by list_datasets().
        """
        return self._request('GET', f'/api/v1/datasets/{filename}/stats')

    def preview_dataset(self, filename: str, page: int = 1,
                        page_size: int = 50, search: str = None) -> dict:
        """
        Get a paginated preview of dataset contents.

        Args:
            filename:  Dataset filename.
            page:      Page number (1-based).
            page_size: Number of rows per page.
            search:    Optional text filter.
        """
        params = {'page': page, 'page_size': page_size}
        if search:
            params['search'] = search
        return self._request('GET', f'/api/v1/datasets/{filename}/preview-paginated',
                             params=params)

    def rename_dataset(self, filename: str, new_name: str) -> dict:
        """
        Rename an uploaded dataset.

        Args:
            filename: Current dataset filename.
            new_name: New filename.
        """
        return self._request('POST', f'/api/v1/datasets/{filename}/rename',
                             json={'new_name': new_name})

    def convert_dataset(self, filename: str, target_format: str) -> dict:
        """
        Convert a dataset to a different format (csv, jsonl, parquet).

        Args:
            filename:      Dataset filename.
            target_format: Target format string.
        """
        return self._request('POST', f'/api/v1/datasets/{filename}/convert',
                             json={'target_format': target_format})

    def filter_dataset(self, filename: str, column: str, operator: str,
                       value: str, save_as: str = None) -> dict:
        """
        Filter a dataset by column value and optionally save the result.

        Args:
            filename: Dataset filename.
            column:   Column name to filter on.
            operator: Filter operator (eq, neq, contains, gt, lt, etc.).
            value:    Value to compare against.
            save_as:  If set, save filtered result as a new dataset.
        """
        payload = {'column': column, 'operator': operator, 'value': value}
        if save_as:
            payload['save_as'] = save_as
        return self._request('POST', f'/api/v1/datasets/{filename}/filter',
                             json=payload)

    def split_dataset(self, filename: str, train_ratio: float = 0.8,
                      val_ratio: float = 0.1, seed: int = 42) -> dict:
        """
        Split a dataset into train/validation/test sets.

        Args:
            filename:    Dataset filename.
            train_ratio: Fraction for training set (default 0.8).
            val_ratio:   Fraction for validation set (default 0.1).
                         Test set gets the remainder.
            seed:        Random seed for reproducibility.
        """
        return self._request('POST', f'/api/v1/datasets/{filename}/split',
                             json={'train_ratio': train_ratio,
                                   'val_ratio': val_ratio, 'seed': seed})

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

    def mark_notification_read(self, notification_id: str) -> dict:
        """Mark a single notification as read."""
        return self._request('POST', f'/api/notifications/{notification_id}/read')

    def mark_all_notifications_read(self) -> dict:
        """Mark all notifications as read."""
        return self._request('POST', '/api/notifications/read-all')

    # ── Streaming ─────────────────────────────────────────────────────────────

    def stream_progress(self, job_id: str, interval: int = 3):
        """
        Generator that yields progress dicts until the job reaches a terminal state.
        Uses polling. For real-time updates, prefer stream_progress_sse().

        Args:
            job_id:   The job ID to poll.
            interval: Polling interval in seconds.

        Yields:
            dict with keys: status, progress, loss, step, lr, tokens_per_sec, job_id.
        """
        _TERMINAL = ('COMPLETED', 'FAILED', 'CANCELLED', 'STOPPED')
        last_step = -1
        consecutive_errors = 0
        consecutive_conn_errors = 0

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

                # Reset error counters on success
                consecutive_errors = 0
                consecutive_conn_errors = 0

                if event['step'] != last_step:
                    yield event
                    last_step = event['step']

                if status in _TERMINAL:
                    yield event
                    return

            except (AuthenticationError, KeyboardInterrupt):
                raise
            except (ConnectionError, requests.ConnectionError, requests.Timeout) as e:
                consecutive_conn_errors += 1
                if consecutive_conn_errors >= 10:
                    raise ElysiumError(
                        f"Lost connection to server after {consecutive_conn_errors} "
                        f"consecutive failures: {e}"
                    ) from e
            except ElysiumError:
                consecutive_errors += 1
                if consecutive_errors >= 5:
                    raise

            time.sleep(interval)

    def stream_progress_sse(self, job_id: str):
        """
        Generator that yields progress dicts via Server-Sent Events (SSE).
        Falls back to polling (stream_progress) if SSE connection fails.

        Args:
            job_id: The job ID to stream.

        Yields:
            dict with keys: type, status, progress, loss, step, lr, tokens_per_sec, job_id.
        """
        _TERMINAL = ('COMPLETED', 'FAILED', 'CANCELLED', 'STOPPED')
        url = f"{self.base_url}/api/v1/jobs/{job_id}/stream"

        try:
            resp = self._session.get(url, stream=True, timeout=(10, 60))
            if resp.status_code != 200:
                # SSE not available, fall back to polling
                yield from self.stream_progress(job_id)
                return
        except Exception:
            yield from self.stream_progress(job_id)
            return

        try:
            for line in resp.iter_lines(decode_unicode=True):
                if line is None:
                    continue
                line = line.strip()
                if not line or line.startswith(':'):
                    continue  # skip empty lines and keepalive comments
                if line.startswith('data: '):
                    raw = line[6:]
                    try:
                        data = json.loads(raw)
                    except json.JSONDecodeError:
                        continue

                    event = {
                        'type':           data.get('type', 'update'),
                        'status':         data.get('status', 'UNKNOWN'),
                        'progress':       data.get('progress', 0),
                        'loss':           data.get('current_loss') or data.get('loss'),
                        'step':           data.get('step', 0),
                        'lr':             data.get('current_lr') or data.get('lr'),
                        'tokens_per_sec': data.get('tokens_per_sec'),
                        'job_id':         job_id,
                    }
                    yield event

                    if event['status'] in _TERMINAL:
                        return
        except (KeyboardInterrupt, AuthenticationError):
            raise
        except Exception:
            # SSE stream broke, fall back to polling for the remainder
            yield from self.stream_progress(job_id)

    # ── Model Registry ───────────────────────────────────────────────────────

    def list_models(self) -> list:
        """List all models in the registry."""
        data = self._request('GET', '/api/client/registry')
        return data.get('models', data if isinstance(data, list) else [])

    def get_model(self, model_id: int) -> dict:
        """Get detailed information about a registered model."""
        return self._request('GET', f'/api/client/registry/{model_id}')

    def register_model(self, name: str, description: str = None,
                       job_id: str = None, model_path: str = None,
                       metrics: dict = None, tags: list = None,
                       config: dict = None) -> dict:
        """
        Register a new model in the registry.

        Args:
            name:        Display name for the model.
            description: Optional model description.
            job_id:      Training job ID that produced this model.
            model_path:  Path to model artifacts.
            metrics:     Dict of evaluation metrics.
            tags:        List of string tags for categorization.
            config:      Model configuration dict.
        """
        payload = {'name': name}
        if description is not None:
            payload['description'] = description
        if job_id is not None:
            payload['job_id'] = job_id
        if model_path is not None:
            payload['model_path'] = model_path
        if metrics is not None:
            payload['metrics'] = metrics
        if tags is not None:
            payload['tags'] = tags
        if config is not None:
            payload['config'] = config
        return self._request('POST', '/api/client/registry', json=payload)

    def update_model(self, model_id: int, **kwargs) -> dict:
        """
        Update a registered model's metadata.

        Args:
            model_id: Registry model ID.
            **kwargs: Fields to update (name, description, tags, config, metrics).
        """
        return self._request('PUT', f'/api/client/registry/{model_id}', json=kwargs)

    def delete_model(self, model_id: int) -> dict:
        """Delete a model from the registry."""
        return self._request('DELETE', f'/api/client/registry/{model_id}')

    def promote_model(self, model_id: int, stage: str) -> dict:
        """
        Promote a model to a lifecycle stage.

        Args:
            model_id: Registry model ID.
            stage:    Target stage (e.g. "staging", "production", "archived").
        """
        return self._request('POST', f'/api/client/registry/{model_id}/promote',
                             json={'stage': stage})

    def deploy_model(self, model_id: int, endpoint_name: str = None,
                     instance_type: str = None, **kwargs) -> dict:
        """
        Deploy a registered model to an inference endpoint.

        Args:
            model_id:      Registry model ID.
            endpoint_name: Name for the deployment endpoint.
            instance_type: Compute instance type.
            **kwargs:      Additional deployment options.
        """
        payload = {**kwargs}
        if endpoint_name is not None:
            payload['endpoint_name'] = endpoint_name
        if instance_type is not None:
            payload['instance_type'] = instance_type
        return self._request('POST', f'/api/client/registry/{model_id}/deploy',
                             json=payload)

    def compare_models(self, model_ids: list) -> dict:
        """
        Compare multiple models side-by-side.

        Args:
            model_ids: List of registry model IDs to compare.
        """
        return self._request('POST', '/api/client/registry/compare',
                             json={'model_ids': model_ids})

    def search_models(self, q: str = None, stage: str = None,
                      tag: str = None) -> list:
        """
        Search models in the registry.

        Args:
            q:     Search query string.
            stage: Filter by lifecycle stage.
            tag:   Filter by tag.
        """
        params = {}
        if q:
            params['q'] = q
        if stage:
            params['stage'] = stage
        if tag:
            params['tag'] = tag
        data = self._request('GET', '/api/client/registry/search', params=params)
        return data.get('models', data if isinstance(data, list) else [])

    def get_model_card(self, model_id: int) -> dict:
        """Get the model card (documentation, metrics, usage info) for a registered model."""
        return self._request('GET', f'/api/client/registry/{model_id}/card')

    def get_model_versions(self, model_id: int) -> dict:
        """Get version history for a registered model."""
        return self._request('GET', f'/api/client/registry/{model_id}/versions')

    # ── Experiments ──────────────────────────────────────────────────────────

    def list_experiments(self) -> list:
        """List all experiments."""
        data = self._request('GET', '/api/client/experiments')
        return data.get('experiments', data if isinstance(data, list) else [])

    def get_experiment(self, experiment_id: int) -> dict:
        """Get detailed information about an experiment."""
        return self._request('GET', f'/api/client/experiments/{experiment_id}')

    def create_experiment(self, name: str, description: str = None,
                          tags: list = None, config: dict = None,
                          job_id: str = None) -> dict:
        """
        Create a new experiment for tracking.

        Args:
            name:        Experiment name.
            description: Optional description.
            tags:        List of string tags.
            config:      Experiment configuration dict.
            job_id:      Associated training job ID.
        """
        payload = {'name': name}
        if description is not None:
            payload['description'] = description
        if tags is not None:
            payload['tags'] = tags
        if config is not None:
            payload['config'] = config
        if job_id is not None:
            payload['job_id'] = job_id
        return self._request('POST', '/api/client/experiments', json=payload)

    def update_experiment(self, experiment_id: int, **kwargs) -> dict:
        """
        Update an experiment's metadata.

        Args:
            experiment_id: Experiment ID.
            **kwargs:      Fields to update (name, description, tags, config, status).
        """
        return self._request('PUT', f'/api/client/experiments/{experiment_id}',
                             json=kwargs)

    def log_experiment_metrics(self, experiment_id: int, step: int,
                               metrics: dict) -> dict:
        """
        Log metrics for an experiment at a given step.

        Args:
            experiment_id: Experiment ID.
            step:          Training step number.
            metrics:       Dict of metric name → value (e.g. {"loss": 0.42, "acc": 0.91}).
        """
        return self._request('POST', f'/api/client/experiments/{experiment_id}/metrics',
                             json={'step': step, 'metrics': metrics})

    def compare_experiments(self, experiment_ids: list) -> dict:
        """
        Compare multiple experiments side-by-side.

        Args:
            experiment_ids: List of experiment IDs to compare.
        """
        return self._request('POST', '/api/client/experiments/compare',
                             json={'experiment_ids': experiment_ids})

    # ── Monitoring ───────────────────────────────────────────────────────────

    def list_monitors(self) -> list:
        """List all model monitors."""
        data = self._request('GET', '/api/client/monitors')
        return data.get('monitors', data if isinstance(data, list) else [])

    def get_monitor(self, monitor_id: int) -> dict:
        """Get detailed information about a monitor."""
        return self._request('GET', f'/api/client/monitors/{monitor_id}')

    def create_monitor(self, model_id: int, alert_threshold: float = None,
                       check_interval: int = None, baseline: dict = None) -> dict:
        """
        Create a new model monitor for drift detection.

        Args:
            model_id:        Registry model ID to monitor.
            alert_threshold: Drift threshold to trigger alerts (0.0–1.0).
            check_interval:  Check interval in seconds.
            baseline:        Baseline metrics dict for comparison.
        """
        payload = {'model_id': model_id}
        if alert_threshold is not None:
            payload['alert_threshold'] = alert_threshold
        if check_interval is not None:
            payload['check_interval'] = check_interval
        if baseline is not None:
            payload['baseline'] = baseline
        return self._request('POST', '/api/client/monitors', json=payload)

    def update_monitor(self, monitor_id: int, **kwargs) -> dict:
        """
        Update a monitor's configuration.

        Args:
            monitor_id: Monitor ID.
            **kwargs:   Fields to update (alert_threshold, check_interval, baseline, enabled).
        """
        return self._request('PUT', f'/api/client/monitors/{monitor_id}', json=kwargs)

    def list_alerts(self) -> list:
        """List all monitoring alerts."""
        data = self._request('GET', '/api/client/monitors/alerts')
        return data.get('alerts', data if isinstance(data, list) else [])

    def acknowledge_alert(self, alert_id: int) -> dict:
        """Acknowledge a monitoring alert."""
        return self._request('POST', f'/api/client/monitors/alerts/{alert_id}/ack')

    # ── Webhooks ─────────────────────────────────────────────────────────────

    def list_webhooks(self) -> list:
        """List registered webhooks."""
        data = self._request('GET', '/api/webhooks')
        return data.get('webhooks', data if isinstance(data, list) else [])

    def create_webhook(self, url: str, events: list) -> dict:
        """
        Register a new webhook.

        Args:
            url:    Webhook callback URL.
            events: List of event types to subscribe to
                    (e.g. ["job.completed", "job.failed"]).
        """
        return self._request('POST', '/api/webhooks', json={'url': url, 'events': events})

    def delete_webhook(self, webhook_id: str) -> dict:
        """Delete a webhook by ID."""
        return self._request('DELETE', f'/api/webhooks/{webhook_id}')

    # ── Pipelines ────────────────────────────────────────────────────────────

    def list_pipeline_templates(self) -> list:
        """List available pipeline templates."""
        data = self._request('GET', '/api/client/pipelines/templates')
        return data.get('templates', data if isinstance(data, list) else [])

    def list_pipelines(self) -> list:
        """List all pipelines."""
        data = self._request('GET', '/api/client/pipelines')
        return data.get('pipelines', data if isinstance(data, list) else [])

    def get_pipeline(self, pipeline_id: int) -> dict:
        """Get detailed information about a pipeline."""
        return self._request('GET', f'/api/client/pipelines/{pipeline_id}')

    def create_pipeline(self, name: str, template: str = None,
                        description: str = None, steps: list = None,
                        schedule: str = None) -> dict:
        """
        Create a new ML pipeline.

        Args:
            name:        Pipeline name.
            template:    Template ID to base the pipeline on.
            description: Optional description.
            steps:       List of pipeline step dicts.
            schedule:    Cron expression for scheduled execution.
        """
        payload = {'name': name}
        if template is not None:
            payload['template'] = template
        if description is not None:
            payload['description'] = description
        if steps is not None:
            payload['steps'] = steps
        if schedule is not None:
            payload['schedule'] = schedule
        return self._request('POST', '/api/client/pipelines', json=payload)

    def delete_pipeline(self, pipeline_id: int) -> dict:
        """Delete a pipeline."""
        return self._request('DELETE', f'/api/client/pipelines/{pipeline_id}')

    def run_pipeline(self, pipeline_id: int) -> dict:
        """Trigger a pipeline execution."""
        return self._request('POST', f'/api/client/pipelines/{pipeline_id}/run')

    # ── Inference ────────────────────────────────────────────────────────────

    def infer(self, prompt: str, job_id: str = None, model: str = None,
              system_prompt: str = None, max_tokens: int = None,
              temperature: float = None, top_p: float = None) -> dict:
        """
        Run inference on a trained model.

        Args:
            prompt:        Input text prompt.
            job_id:        Job ID of the trained model to use.
            model:         Alternative: model name/path.
            system_prompt: Optional system prompt for chat models.
            max_tokens:    Maximum tokens to generate.
            temperature:   Sampling temperature (0.0–2.0).
            top_p:         Top-p (nucleus) sampling.

        Returns:
            dict with generated text and metadata.
        """
        payload = {'prompt': prompt}
        if job_id is not None:
            payload['job_id'] = job_id
        if model is not None:
            payload['model'] = model
        if system_prompt is not None:
            payload['system_prompt'] = system_prompt
        if max_tokens is not None:
            payload['max_tokens'] = max_tokens
        if temperature is not None:
            payload['temperature'] = temperature
        if top_p is not None:
            payload['top_p'] = top_p
        return self._request('POST', '/api/inference', json=payload)

    def classify(self, text: str, job_id: str = None, model: str = None) -> dict:
        """
        Run classification inference.

        Args:
            text:   Input text to classify.
            job_id: Job ID of the trained model.
            model:  Alternative: model name/path.

        Returns:
            dict with classification results (labels, scores).
        """
        payload = {'text': text}
        if job_id is not None:
            payload['job_id'] = job_id
        if model is not None:
            payload['model'] = model
        return self._request('POST', '/api/inference/classify', json=payload)

    # ── Knowledge Bank ────────────────────────────────────────────────────────

    def search_skills(self, query: str = None, domain: str = None,
                      base_model: str = None, top_k: int = 5) -> dict:
        """Search skill vectors in the Knowledge Bank."""
        payload = {}
        if query:
            payload['tags'] = query.split() if isinstance(query, str) else query
        if domain:
            payload['tags'] = payload.get('tags', []) + [domain]
        if base_model:
            payload['base_model'] = base_model
        payload['top_k'] = top_k
        return self._request('POST', '/api/knowledge/search', json=payload)

    def list_skill_vectors(self, base_model: str = None, domain: str = None,
                           limit: int = 50) -> dict:
        """List available skill vectors."""
        params = {}
        if base_model:
            params['base_model'] = base_model
        if domain:
            params['domain'] = domain
        params['limit'] = limit
        return self._request('GET', '/api/knowledge/vectors', params=params)

    def get_skill_vector(self, vector_id: str) -> dict:
        """Get details of a specific skill vector."""
        return self._request('GET', f'/api/knowledge/vectors/{vector_id}')

    def knowledge_bank_stats(self) -> dict:
        """Get Knowledge Bank statistics."""
        return self._request('GET', '/api/knowledge/stats')

    # ── BitNet Training ────────────────────────────────────────────────────────

    def train_bitnet(self, model_id: str, dataset=None, bitnet_config: dict = None,
                     **kwargs) -> 'Job':
        """Launch a BitNet 1.58-bit training job for extreme efficiency."""
        kwargs['bitnet'] = True
        kwargs['bitnet_config'] = bitnet_config or {}
        return self.train(model_id=model_id, dataset=dataset, **kwargs)

    # ── Swarm AGI ──────────────────────────────────────────────────────────────

    def list_experts(self, domain: str = None, status: str = 'ready') -> dict:
        """List experts in the swarm."""
        params = {}
        if domain:
            params['domain'] = domain
        if status:
            params['status'] = status
        return self._request('GET', '/api/swarm/experts', params=params)

    def get_expert(self, expert_id: str) -> dict:
        """Get details of a specific expert."""
        return self._request('GET', f'/api/swarm/experts/{expert_id}')

    def query_swarm(self, prompt: str, domain: str = None, cascade: bool = False) -> dict:
        """Send a query to the swarm router."""
        payload = {'prompt': prompt, 'cascade': cascade}
        if domain:
            payload['domain'] = domain
        return self._request('POST', '/api/swarm/query', json=payload)

    def swarm_stats(self) -> dict:
        """Get swarm statistics."""
        return self._request('GET', '/api/swarm/stats')

    def submit_swarm_feedback(self, expert_id: str, domain: str, score: float) -> dict:
        """Submit feedback on expert response quality."""
        return self._request('POST', '/api/swarm/feedback', json={
            'expert_id': expert_id, 'domain': domain, 'score': score,
        })

    # ── Network / Energy ───────────────────────────────────────────────────────

    def get_energy_map(self) -> dict:
        """Get global energy cost map of the network."""
        return self._request('GET', '/api/energy/map')

    def get_energy_stats(self) -> dict:
        """Get network energy statistics."""
        return self._request('GET', '/api/energy/stats')

    def estimate_energy_cost(self, gpu_hours: float, preference: str = 'balanced') -> dict:
        """Estimate energy cost for a training job."""
        return self._request('POST', '/api/energy/estimate', json={
            'gpu_hours': gpu_hours, 'energy_preference': preference,
        })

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


def configure(api_key: str = None, base_url: str = None, timeout: int = 30,
              max_retries: int = 3) -> Client:
    """
    Configure the default module-level client.

    Args:
        api_key:     API key (elk_...). Falls back to ELYSIUM_API_KEY env var.
        base_url:    Master server URL. Falls back to ELYSIUM_MASTER_URL env var.
        timeout:     Default request timeout in seconds.
        max_retries: Number of automatic retries on transient failures.

    Returns:
        The configured Client instance.

    Example:
        import elysium_sdk as elysium
        elysium.configure(api_key="elk_...")
        job = elysium.train(model_id="meta-llama/Meta-Llama-3-8B", dataset="...")
    """
    global _global_client
    _global_client = Client(
        api_key=api_key, base_url=base_url,
        timeout=timeout, max_retries=max_retries,
    )
    return _global_client


def train(
    model_id: str,
    dataset=None,
    lora: Optional[LoRAConfig] = None,
    scheduler: Optional[SchedulerConfig] = None,
    pretrain: Optional[PreTrainingConfig] = None,
    export: Optional[ExportConfig] = None,
    pipeline: Optional[PipelineConfig] = None,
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
        pipeline:  PipelineConfig for SWARM pipeline parallelism.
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
        export=export, pipeline=pipeline,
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
