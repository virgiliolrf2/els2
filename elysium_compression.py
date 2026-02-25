"""
Elysium Compression - Adaptive Gradient Compression with Error Feedback
Reduces bandwidth by 99% while preserving learning through error accumulation.

Key Features:
- Top-K sparsification with configurable K
- Error feedback (residual accumulation)
- Adaptive K based on training dynamics
- Per-layer compression statistics
"""

import numpy as np
import struct
import zlib
from typing import Dict, List, Tuple, Optional
from dataclasses import dataclass, field
from collections import defaultdict

try:
    import torch
    HAS_TORCH = True
except ImportError:
    HAS_TORCH = False


@dataclass
class CompressionStats:
    """Statistics for compression performance."""
    original_bytes: int = 0
    compressed_bytes: int = 0
    gradients_processed: int = 0
    
    @property
    def ratio(self) -> float:
        if self.compressed_bytes == 0:
            return 0.0
        return self.original_bytes / self.compressed_bytes


class AdaptiveTopKCompressor:
    """
    Adaptive Top-K gradient compression with error feedback.
    
    The key insight: we keep track of gradients we didn't send (residual)
    and add them to the next gradient. This ensures NO information is lost
    over time - it's just delayed.
    
    Usage:
        compressor = AdaptiveTopKCompressor(initial_k=0.01)
        
        for step in training:
            gradients = model.get_gradients()
            compressed = compressor.compress(gradients)
            send_to_coordinator(compressed)
    """
    
    def __init__(self, initial_k: float = 0.01, min_k: float = 0.001, max_k: float = 0.1):
        """
        Args:
            initial_k: Initial keep ratio (0.01 = keep top 1%)
            min_k: Minimum keep ratio (for aggressive compression)
            max_k: Maximum keep ratio (for recovery from stalls)
        """
        self.k = initial_k
        self.min_k = min_k
        self.max_k = max_k
        
        # Error buffers for each layer (the "feedback" part)
        self.error_buffers: Dict[str, np.ndarray] = {}
        
        # Stats
        self.stats = CompressionStats()
        self.per_layer_stats: Dict[str, CompressionStats] = defaultdict(CompressionStats)
        
        # Adaptive control
        self.loss_history: List[float] = []
        self.k_history: List[float] = [initial_k]
    
    def compress(self, gradients: Dict[str, np.ndarray]) -> Dict[str, bytes]:
        """
        Compress gradients using Top-K with error feedback.
        
        Args:
            gradients: Dict mapping layer name to gradient array
            
        Returns:
            Dict mapping layer name to compressed bytes
        """
        compressed = {}
        
        for name, grad in gradients.items():
            original_size = grad.nbytes
            
            # Add residual from previous step (ERROR FEEDBACK)
            if name in self.error_buffers:
                grad = grad + self.error_buffers[name]
            
            # Flatten for Top-K selection
            flat = grad.flatten().astype(np.float32)
            k = max(1, int(len(flat) * self.k))
            
            # Get top-k indices by absolute value
            abs_vals = np.abs(flat)
            top_k_indices = np.argpartition(abs_vals, -k)[-k:]
            top_k_values = flat[top_k_indices]
            
            # Store residual (what we're NOT sending)
            mask = np.ones_like(flat, dtype=bool)
            mask[top_k_indices] = False
            self.error_buffers[name] = (flat * mask).reshape(grad.shape)
            
            # Encode sparse representation
            compressed_bytes = self._encode_sparse(
                top_k_indices.astype(np.int32),
                top_k_values,
                grad.shape
            )
            
            compressed[name] = compressed_bytes
            
            # Update stats
            self.stats.original_bytes += original_size
            self.stats.compressed_bytes += len(compressed_bytes)
            self.stats.gradients_processed += 1
            
            layer_stats = self.per_layer_stats[name]
            layer_stats.original_bytes += original_size
            layer_stats.compressed_bytes += len(compressed_bytes)
            layer_stats.gradients_processed += 1
        
        return compressed
    
    def decompress(self, compressed: Dict[str, bytes]) -> Dict[str, np.ndarray]:
        """
        Decompress sparse gradients back to dense arrays.
        
        Args:
            compressed: Dict mapping layer name to compressed bytes
            
        Returns:
            Dict mapping layer name to dense gradient arrays
        """
        decompressed = {}
        
        for name, data in compressed.items():
            indices, values, shape = self._decode_sparse(data)
            
            # Reconstruct dense array
            flat = np.zeros(np.prod(shape), dtype=np.float32)
            flat[indices] = values
            decompressed[name] = flat.reshape(shape)
        
        return decompressed
    
    def _encode_sparse(self, indices: np.ndarray, values: np.ndarray,
                       shape: Tuple[int, ...], cipher=None) -> bytes:
        """Encode sparse tensor to bytes, with optional encrypt-after-compress.

        Args:
            indices: Top-K indices
            values: Top-K values
            shape: Original tensor shape
            cipher: Optional AEAD cipher (e.g., AdaptiveAEADCipher) for
                    compress-then-encrypt pipeline. Must have .encrypt(data, aad) method.
        """
        # Header: shape dimensions
        header = struct.pack('I', len(shape))
        for dim in shape:
            header += struct.pack('I', dim)

        # Number of non-zero elements
        header += struct.pack('I', len(indices))

        # Indices and values as raw bytes
        indices_bytes = indices.tobytes()
        values_bytes = values.astype(np.float32).tobytes()

        # Combine and compress
        raw_data = header + indices_bytes + values_bytes
        compressed = zlib.compress(raw_data, level=1)  # Fast compression

        # Optional: encrypt after compression
        if cipher is not None:
            compressed = cipher.encrypt(compressed)

        return compressed

    def _decode_sparse(self, data: bytes, cipher=None) -> Tuple[np.ndarray, np.ndarray, Tuple[int, ...]]:
        """Decode sparse tensor from bytes, with optional decrypt-before-decompress.

        Args:
            data: Compressed (and optionally encrypted) bytes
            cipher: Optional AEAD cipher for decryption. Must have .decrypt(data, aad) method.
        """
        # Optional: decrypt before decompression
        if cipher is not None:
            data = cipher.decrypt(data)

        # Decompress
        raw_data = zlib.decompress(data)

        # Parse header
        offset = 0
        n_dims = struct.unpack_from('I', raw_data, offset)[0]
        offset += 4

        shape = []
        for _ in range(n_dims):
            shape.append(struct.unpack_from('I', raw_data, offset)[0])
            offset += 4
        shape = tuple(shape)

        n_elements = struct.unpack_from('I', raw_data, offset)[0]
        offset += 4

        # Parse indices and values
        indices_size = n_elements * 4  # int32
        values_size = n_elements * 4   # float32

        indices = np.frombuffer(raw_data[offset:offset+indices_size], dtype=np.int32)
        offset += indices_size

        values = np.frombuffer(raw_data[offset:offset+values_size], dtype=np.float32)

        return indices, values, shape
    
    def adapt_k(self, current_loss: float):
        """
        Adapt compression ratio based on training dynamics.
        
        If loss is stalling → increase k (send more gradients)
        If loss is decreasing well → decrease k (more aggressive compression)
        """
        self.loss_history.append(current_loss)
        
        if len(self.loss_history) < 10:
            return  # Need history to adapt
        
        recent = self.loss_history[-5:]
        previous = self.loss_history[-10:-5]
        
        recent_avg = sum(recent) / len(recent)
        previous_avg = sum(previous) / len(previous)
        
        # Loss improvement ratio
        improvement = (previous_avg - recent_avg) / (previous_avg + 1e-8)
        
        if improvement < 0.01:  # Loss stalling or increasing
            # Increase k to send more gradients
            self.k = min(self.max_k, self.k * 1.5)
            print(f"[COMPRESS] 📈 Loss stalling, increasing k to {self.k:.4f}")
            
        elif improvement > 0.05:  # Good progress
            # Decrease k for more aggressive compression
            self.k = max(self.min_k, self.k * 0.8)
            print(f"[COMPRESS] 📉 Good progress, decreasing k to {self.k:.4f}")
        
        self.k_history.append(self.k)
    
    def should_compress(self, step: int, total_steps: int, loss: float) -> bool:
        """
        Decide whether to compress at this step.
        
        Returns False in critical training phases where compression
        might hurt convergence.
        """
        progress = step / max(1, total_steps)
        
        # Early training warmup: moderate compression
        if progress < 0.05:
            self.k = min(self.max_k, self.k * 1.2)  # Be conservative
            return True
        
        # Late fine-tuning: reduce compression if loss is high
        if progress > 0.9:
            target_loss = self.loss_history[0] * 0.1 if self.loss_history else 0.1
            if loss > target_loss * 1.5:
                return False  # Send full gradients
        
        return True
    
    def get_residual_norm(self) -> Dict[str, float]:
        """Get L2 norm of residual errors per layer."""
        return {
            name: float(np.linalg.norm(buf))
            for name, buf in self.error_buffers.items()
        }
    
    def reset_residuals(self):
        """Clear all error buffers (for checkpoint sync)."""
        self.error_buffers.clear()
    
    def get_stats(self) -> Dict:
        return {
            "compression_ratio": self.stats.ratio,
            "original_mb": self.stats.original_bytes / 1e6,
            "compressed_mb": self.stats.compressed_bytes / 1e6,
            "gradients_processed": self.stats.gradients_processed,
            "current_k": self.k,
            "residual_layers": len(self.error_buffers)
        }


class CompressionController:
    """
    High-level controller for gradient compression.
    Coordinates compression, decompression, and aggregation.
    """
    
    def __init__(self, mode: str = "adaptive"):
        """
        Args:
            mode: "adaptive" | "fixed" | "disabled"
        """
        self.mode = mode
        self.compressor = AdaptiveTopKCompressor()
        self.enabled = mode != "disabled"
    
    def compress_gradients(self, gradients: Dict[str, np.ndarray], 
                          step: int = 0, total_steps: int = 1000,
                          loss: float = 0.0) -> Dict[str, bytes]:
        """Compress gradients if enabled and appropriate."""
        if not self.enabled:
            return self._encode_full(gradients)
        
        if self.mode == "adaptive":
            if not self.compressor.should_compress(step, total_steps, loss):
                return self._encode_full(gradients)
            self.compressor.adapt_k(loss)
        
        return self.compressor.compress(gradients)
    
    def decompress_gradients(self, compressed: Dict[str, bytes], 
                            is_sparse: bool = True) -> Dict[str, np.ndarray]:
        """Decompress gradients."""
        if not is_sparse:
            return self._decode_full(compressed)
        return self.compressor.decompress(compressed)
    
    def _encode_full(self, gradients: Dict[str, np.ndarray]) -> Dict[str, bytes]:
        """Encode full gradients (no compression)."""
        return {
            name: zlib.compress(grad.astype(np.float32).tobytes())
            for name, grad in gradients.items()
        }
    
    def _decode_full(self, compressed: Dict[str, bytes]) -> Dict[str, np.ndarray]:
        """Decode full gradients."""
        # Need shape info stored somewhere...
        raise NotImplementedError("Full gradient mode needs shape metadata")


# Torch-specific utilities
if HAS_TORCH:
    def compress_torch_gradients(model, compressor: AdaptiveTopKCompressor) -> Dict[str, bytes]:
        """Compress gradients from a PyTorch model."""
        gradients = {}
        for name, param in model.named_parameters():
            if param.grad is not None:
                gradients[name] = param.grad.detach().cpu().numpy()
        
        return compressor.compress(gradients)
    
    def decompress_to_torch(compressed: Dict[str, bytes], 
                           compressor: AdaptiveTopKCompressor,
                           device: str = "cpu") -> Dict[str, 'torch.Tensor']:
        """Decompress to PyTorch tensors."""
        numpy_grads = compressor.decompress(compressed)
        return {
            name: torch.from_numpy(arr).to(device)
            for name, arr in numpy_grads.items()
        }


__all__ = [
    'AdaptiveTopKCompressor',
    'CompressionController',
    'CompressionStats'
]

if HAS_TORCH:
    __all__.extend(['compress_torch_gradients', 'decompress_to_torch'])
