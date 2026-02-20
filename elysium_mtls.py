"""
Elysium mTLS - Mutual TLS Authentication
Certificate-based authentication between Master and Nodes.

Features:
    - Ed25519-based certificates
    - Short-lived node certificates (24h)
    - Certificate pinning
    - Mutual authentication
    - Challenge-response registration
"""

import os
import time
import json
import hashlib
import secrets
import threading
from pathlib import Path
from typing import Optional, Dict, Tuple, List
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta

try:
    from elysium_crypto_v2 import (
        Ed25519Keypair, X25519Keypair,
        hash_blake3, hash_blake3_hex,
        generate_hardware_fingerprint,
        verify_signature_with_public
    )
    HAS_CRYPTO_V2 = True
except ImportError:
    HAS_CRYPTO_V2 = False
    print("[mTLS] ⚠️ elysium_crypto_v2 not available")


@dataclass
class NodeCertificate:
    """
    Lightweight certificate for node authentication.
    Signed by Master's CA key.
    """
    node_id: str
    public_key: bytes  # Ed25519 public key
    hardware_fingerprint: str
    issued_at: float
    expires_at: float
    serial: int
    issuer: str  # Master ID
    signature: bytes  # Master's signature over certificate data
    
    def is_valid(self) -> bool:
        """Check if certificate is still valid."""
        now = time.time()
        return self.issued_at <= now <= self.expires_at
    
    def to_bytes(self) -> bytes:
        """Serialize for transmission."""
        data = {
            "node_id": self.node_id,
            "public_key": self.public_key.hex(),
            "hardware_fingerprint": self.hardware_fingerprint,
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
            "serial": self.serial,
            "issuer": self.issuer,
            "signature": self.signature.hex()
        }
        return json.dumps(data).encode('utf-8')
    
    @classmethod
    def from_bytes(cls, data: bytes) -> 'NodeCertificate':
        """Deserialize from transmission."""
        d = json.loads(data.decode('utf-8'))
        return cls(
            node_id=d["node_id"],
            public_key=bytes.fromhex(d["public_key"]),
            hardware_fingerprint=d["hardware_fingerprint"],
            issued_at=d["issued_at"],
            expires_at=d["expires_at"],
            serial=d["serial"],
            issuer=d["issuer"],
            signature=bytes.fromhex(d["signature"])
        )
    
    def get_signing_data(self) -> bytes:
        """Get data that was signed (for verification)."""
        return json.dumps({
            "node_id": self.node_id,
            "public_key": self.public_key.hex(),
            "hardware_fingerprint": self.hardware_fingerprint,
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
            "serial": self.serial,
            "issuer": self.issuer
        }, sort_keys=True).encode('utf-8')
    
    def verify(self, master_public_key: bytes) -> bool:
        """Verify certificate signature with Master's public key."""
        if not self.is_valid():
            return False
        
        return verify_signature_with_public(
            master_public_key,
            self.get_signing_data(),
            self.signature
        )


@dataclass
class RegistrationChallenge:
    """Challenge for node registration."""
    challenge_id: str
    challenge_bytes: bytes
    created_at: float
    expires_at: float
    node_public_key: bytes = None
    
    def is_expired(self) -> bool:
        return time.time() > self.expires_at


class MasterCertificateAuthority:
    """
    Certificate Authority running on Master.
    Issues and validates node certificates.
    """
    
    CERT_VALIDITY_HOURS = 24
    CHALLENGE_VALIDITY_SECONDS = 300
    
    def __init__(self, ca_keypair: 'Ed25519Keypair' = None, 
                 master_id: str = "elysium-master"):
        if ca_keypair:
            self.ca_keypair = ca_keypair
        else:
            self.ca_keypair = Ed25519Keypair.generate()
        
        self.master_id = master_id
        self.serial_counter = int(time.time())
        
        # Pending challenges
        self._challenges: Dict[str, RegistrationChallenge] = {}
        
        # Issued certificates (by node_id)
        self._certificates: Dict[str, NodeCertificate] = {}
        
        # Revoked serials
        self._revoked: set = set()
        
        self._lock = threading.Lock()
        
        # Stats
        self.stats = {
            "certificates_issued": 0,
            "certificates_revoked": 0,
            "challenges_created": 0,
            "verifications": 0
        }
    
    def get_public_key(self) -> bytes:
        """Get CA public key for certificate pinning."""
        return self.ca_keypair.get_public_bytes()
    
    def create_challenge(self, node_public_key: bytes) -> RegistrationChallenge:
        """Create registration challenge for a new node."""
        challenge_id = secrets.token_hex(16)
        challenge_bytes = secrets.token_bytes(32)
        
        challenge = RegistrationChallenge(
            challenge_id=challenge_id,
            challenge_bytes=challenge_bytes,
            created_at=time.time(),
            expires_at=time.time() + self.CHALLENGE_VALIDITY_SECONDS,
            node_public_key=node_public_key
        )
        
        with self._lock:
            self._challenges[challenge_id] = challenge
            self.stats["challenges_created"] += 1
        
        return challenge
    
    def verify_challenge_response(self, challenge_id: str, 
                                  signature: bytes) -> Optional[NodeCertificate]:
        """
        Verify node's challenge response and issue certificate.
        
        Args:
            challenge_id: ID of the challenge
            signature: Node's signature over challenge_bytes
            
        Returns:
            NodeCertificate if verification succeeds, None otherwise
        """
        with self._lock:
            challenge = self._challenges.get(challenge_id)
            
            if not challenge:
                return None
            
            if challenge.is_expired():
                del self._challenges[challenge_id]
                return None
            
            # Verify signature
            if not verify_signature_with_public(
                challenge.node_public_key,
                challenge.challenge_bytes,
                signature
            ):
                return None
            
            # Clean up challenge
            del self._challenges[challenge_id]
        
        # Issue certificate
        return self.issue_certificate(
            node_public_key=challenge.node_public_key,
            hardware_fingerprint=hash_blake3_hex(challenge.node_public_key)[:16]
        )
    
    def issue_certificate(self, node_public_key: bytes, 
                         hardware_fingerprint: str) -> NodeCertificate:
        """Issue a new certificate for a node."""
        now = time.time()
        
        with self._lock:
            self.serial_counter += 1
            serial = self.serial_counter
        
        node_id = hash_blake3_hex(node_public_key)[:16]
        
        cert = NodeCertificate(
            node_id=node_id,
            public_key=node_public_key,
            hardware_fingerprint=hardware_fingerprint,
            issued_at=now,
            expires_at=now + (self.CERT_VALIDITY_HOURS * 3600),
            serial=serial,
            issuer=self.master_id,
            signature=b""  # Placeholder
        )
        
        # Sign certificate
        cert.signature = self.ca_keypair.sign(cert.get_signing_data())
        
        with self._lock:
            self._certificates[node_id] = cert
            self.stats["certificates_issued"] += 1
        
        print(f"[CA] ✅ Issued certificate for node {node_id}")
        return cert
    
    def verify_certificate(self, cert: NodeCertificate) -> bool:
        """Verify a node's certificate."""
        with self._lock:
            self.stats["verifications"] += 1
        
        # Check if revoked
        if cert.serial in self._revoked:
            return False
        
        # Check validity and signature
        return cert.verify(self.get_public_key())
    
    def revoke_certificate(self, node_id: str = None, serial: int = None):
        """Revoke a certificate."""
        with self._lock:
            if serial:
                self._revoked.add(serial)
                self.stats["certificates_revoked"] += 1
            
            if node_id and node_id in self._certificates:
                cert = self._certificates[node_id]
                self._revoked.add(cert.serial)
                del self._certificates[node_id]
                self.stats["certificates_revoked"] += 1
    
    def get_stats(self) -> Dict:
        with self._lock:
            return {
                **self.stats,
                "active_certificates": len(self._certificates),
                "revoked_count": len(self._revoked),
                "pending_challenges": len(self._challenges)
            }


class NodeAuthenticator:
    """
    Authentication client running on worker nodes.
    Handles registration and certificate management.
    """
    
    def __init__(self, identity_keypair: 'Ed25519Keypair' = None,
                 storage_path: str = None):
        if identity_keypair:
            self.identity = identity_keypair
        else:
            self.identity = Ed25519Keypair.generate()
        
        self.storage_path = Path(storage_path) if storage_path else Path.home() / ".elysium" / "auth"
        self.storage_path.mkdir(parents=True, exist_ok=True)
        
        self.certificate: Optional[NodeCertificate] = None
        self.master_public_key: Optional[bytes] = None
        
        # Try to load existing certificate
        self._load_certificate()
    
    def get_public_key(self) -> bytes:
        """Get node's public key."""
        return self.identity.get_public_bytes()
    
    def get_hardware_fingerprint(self) -> str:
        """Get hardware fingerprint."""
        if HAS_CRYPTO_V2:
            return generate_hardware_fingerprint()
        return hash_blake3_hex(self.get_public_key())
    
    def set_master_public_key(self, master_public_key: bytes):
        """Set Master's public key for certificate pinning."""
        self.master_public_key = master_public_key
        
        # Save for persistence
        key_path = self.storage_path / "master_public.key"
        key_path.write_bytes(master_public_key)
    
    def sign_challenge(self, challenge_bytes: bytes) -> bytes:
        """Sign registration challenge."""
        return self.identity.sign(challenge_bytes)
    
    def store_certificate(self, cert: NodeCertificate):
        """Store received certificate."""
        self.certificate = cert
        
        cert_path = self.storage_path / "node_certificate.json"
        cert_path.write_bytes(cert.to_bytes())
    
    def _load_certificate(self):
        """Load certificate from storage."""
        cert_path = self.storage_path / "node_certificate.json"
        key_path = self.storage_path / "master_public.key"
        
        if cert_path.exists():
            try:
                self.certificate = NodeCertificate.from_bytes(cert_path.read_bytes())
            except Exception:
                pass
        
        if key_path.exists():
            self.master_public_key = key_path.read_bytes()
    
    def is_authenticated(self) -> bool:
        """Check if we have a valid certificate."""
        if not self.certificate or not self.master_public_key:
            return False
        
        return self.certificate.verify(self.master_public_key)
    
    def needs_renewal(self, hours_before_expiry: float = 4) -> bool:
        """Check if certificate needs renewal."""
        if not self.certificate:
            return True
        
        renewal_time = self.certificate.expires_at - (hours_before_expiry * 3600)
        return time.time() > renewal_time
    
    def create_auth_header(self, message_body: bytes) -> Dict:
        """
        Create authentication header for requests.
        Includes signature for the message body.
        """
        if not self.certificate:
            raise ValueError("Not authenticated")
        
        timestamp = int(time.time())
        
        # Sign: timestamp + body hash
        body_hash = hash_blake3(message_body)
        signature_payload = timestamp.to_bytes(8, 'big') + body_hash
        signature = self.identity.sign(signature_payload)
        
        return {
            "X-Elysium-Node-ID": self.certificate.node_id,
            "X-Elysium-Timestamp": str(timestamp),
            "X-Elysium-Signature": signature.hex(),
            "X-Elysium-Certificate": self.certificate.to_bytes().hex()
        }
    
    def verify_master_response(self, response_body: bytes, 
                              signature_hex: str) -> bool:
        """Verify response is from authentic Master."""
        if not self.master_public_key:
            return False
        
        signature = bytes.fromhex(signature_hex)
        return verify_signature_with_public(
            self.master_public_key,
            response_body,
            signature
        )


class MutualAuthenticator:
    """
    Verifies incoming requests from authenticated nodes.
    Used by Master to validate node requests.
    """
    
    MAX_CLOCK_DRIFT_SECONDS = 60
    
    def __init__(self, ca: MasterCertificateAuthority):
        self.ca = ca
        
        # Replay protection: seen signatures
        self._seen_signatures: Dict[str, float] = {}
        self._lock = threading.Lock()
    
    def verify_request(self, headers: Dict, body: bytes) -> Optional[str]:
        """
        Verify incoming request from a node.
        
        Returns:
            node_id if verified, None otherwise
        """
        node_id = headers.get("X-Elysium-Node-ID")
        timestamp_str = headers.get("X-Elysium-Timestamp")
        signature_hex = headers.get("X-Elysium-Signature")
        cert_hex = headers.get("X-Elysium-Certificate")
        
        if not all([node_id, timestamp_str, signature_hex, cert_hex]):
            return None
        
        try:
            timestamp = int(timestamp_str)
            signature = bytes.fromhex(signature_hex)
            cert = NodeCertificate.from_bytes(bytes.fromhex(cert_hex))
        except (ValueError, json.JSONDecodeError):
            return None
        
        # Verify timestamp (clock drift)
        now = int(time.time())
        if abs(now - timestamp) > self.MAX_CLOCK_DRIFT_SECONDS:
            return None
        
        # Verify certificate
        if not self.ca.verify_certificate(cert):
            return None
        
        # Verify signature
        body_hash = hash_blake3(body)
        signature_payload = timestamp.to_bytes(8, 'big') + body_hash
        
        if not verify_signature_with_public(cert.public_key, signature_payload, signature):
            return None
        
        # Replay protection
        sig_key = signature_hex[:32]
        with self._lock:
            if sig_key in self._seen_signatures:
                return None
            self._seen_signatures[sig_key] = time.time()
            
            # Cleanup old signatures
            cutoff = time.time() - 300
            self._seen_signatures = {
                k: v for k, v in self._seen_signatures.items()
                if v > cutoff
            }
        
        return node_id


# Flask/HTTP integration helpers
def create_mtls_middleware(ca: MasterCertificateAuthority):
    """Create Flask middleware for mTLS verification."""
    authenticator = MutualAuthenticator(ca)
    
    def verify_node_request():
        from flask import request, abort
        
        # Skip for registration endpoints
        if request.path.startswith('/api/node/register'):
            return
        
        node_id = authenticator.verify_request(
            dict(request.headers),
            request.get_data()
        )
        
        if not node_id:
            abort(401, "Authentication failed")
        
        # Store node_id for route handlers
        request.node_id = node_id
    
    return verify_node_request


__all__ = [
    'NodeCertificate',
    'RegistrationChallenge',
    'MasterCertificateAuthority',
    'NodeAuthenticator',
    'MutualAuthenticator',
    'create_mtls_middleware',
]
