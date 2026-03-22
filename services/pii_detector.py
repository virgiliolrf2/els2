"""
Elysium PII Detection & Sanitization Service
Detects and optionally redacts personally identifiable information from datasets.
"""

import re
import csv
import json
import hashlib
import logging
import time
import threading
from dataclasses import dataclass, field
from typing import List, Dict, Optional, Set, Tuple
from pathlib import Path

logger = logging.getLogger(__name__)


@dataclass
class PIIMatch:
    type: str       # email, phone, cpf, cnpj, credit_card, ip, date_of_birth, passport, rg, address, person, org
    value: str
    start: int
    end: int
    confidence: float = 1.0


@dataclass
class PIIScanReport:
    total_rows: int = 0
    rows_with_pii: int = 0
    pii_by_type: Dict[str, int] = field(default_factory=dict)
    risk_level: str = 'none'  # none, low, medium, high, critical
    sample_findings: List[Dict] = field(default_factory=list)
    scan_duration_seconds: float = 0.0

    def to_dict(self) -> dict:
        return {
            'total_rows': self.total_rows,
            'rows_with_pii': self.rows_with_pii,
            'pii_by_type': self.pii_by_type,
            'risk_level': self.risk_level,
            'sample_findings': self.sample_findings[:10],
            'scan_duration_seconds': round(self.scan_duration_seconds, 3),
        }


# ---------------------------------------------------------------------------
# PII Regex Patterns
# ---------------------------------------------------------------------------

PII_PATTERNS: Dict[str, re.Pattern] = {
    'email': re.compile(
        r'[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}',
        re.IGNORECASE,
    ),
    'phone': re.compile(
        r'(?:'
        r'\+?\d{1,3}[\s\-]?\(?\d{2,3}\)?[\s\-]?\d{4,5}[\s\-]?\d{4}'
        r'|'
        r'\(?\d{2,3}\)?[\s\-]?\d{4,5}[\s\-]?\d{4}'
        r')'
    ),
    'cpf': re.compile(
        r'\b\d{3}[\.\s]?\d{3}[\.\s]?\d{3}[\-\s]?\d{2}\b'
    ),
    'cnpj': re.compile(
        r'\b\d{2}[\.\s]?\d{3}[\.\s]?\d{3}[/\s]?\d{4}[\-\s]?\d{2}\b'
    ),
    'credit_card': re.compile(
        r'\b(?:'
        r'4[0-9]{12}(?:[0-9]{3})?'       # Visa
        r'|5[1-5][0-9]{14}'               # Mastercard
        r'|3[47][0-9]{13}'                # Amex
        r'|6(?:011|5[0-9]{2})[0-9]{12}'   # Discover
        r')\b'
    ),
    'ipv4': re.compile(
        r'\b(?:(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)\.){3}'
        r'(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)\b'
    ),
    'date_of_birth': re.compile(
        r'\b(?:'
        r'\d{2}/\d{2}/(?:19|20)\d{2}'    # DD/MM/YYYY
        r'|(?:19|20)\d{2}-\d{2}-\d{2}'   # YYYY-MM-DD
        r')\b'
    ),
    'rg': re.compile(
        r'\b\d{2}[\.\s]?\d{3}[\.\s]?\d{3}[\-\s]?\d{1}\b'
    ),
    'passport': re.compile(
        r'\b[A-Z]{2}[0-9]{6,7}\b'
    ),
}

# Types considered higher risk
_HIGH_RISK_TYPES = {'credit_card', 'passport', 'cnpj'}
_MEDIUM_RISK_TYPES = {'cpf', 'date_of_birth', 'rg'}
_LOW_RISK_TYPES = {'email', 'phone', 'ipv4'}


# ---------------------------------------------------------------------------
# CPF / CNPJ checksum validation
# ---------------------------------------------------------------------------

def validate_cpf(cpf_str: str) -> bool:
    """Validate a Brazilian CPF number using its check digits."""
    digits = re.sub(r'\D', '', cpf_str)
    if len(digits) != 11:
        return False
    # Reject known invalid sequences (all same digit)
    if digits == digits[0] * 11:
        return False
    # First check digit
    total = sum(int(digits[i]) * (10 - i) for i in range(9))
    remainder = (total * 10) % 11
    if remainder == 10:
        remainder = 0
    if remainder != int(digits[9]):
        return False
    # Second check digit
    total = sum(int(digits[i]) * (11 - i) for i in range(10))
    remainder = (total * 10) % 11
    if remainder == 10:
        remainder = 0
    return remainder == int(digits[10])


def validate_cnpj(cnpj_str: str) -> bool:
    """Validate a Brazilian CNPJ number using its check digits."""
    digits = re.sub(r'\D', '', cnpj_str)
    if len(digits) != 14:
        return False
    if digits == digits[0] * 14:
        return False
    # First check digit
    weights_1 = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    total = sum(int(digits[i]) * weights_1[i] for i in range(12))
    remainder = total % 11
    check1 = 0 if remainder < 2 else 11 - remainder
    if check1 != int(digits[12]):
        return False
    # Second check digit
    weights_2 = [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    total = sum(int(digits[i]) * weights_2[i] for i in range(13))
    remainder = total % 11
    check2 = 0 if remainder < 2 else 11 - remainder
    return check2 == int(digits[13])


# ---------------------------------------------------------------------------
# PIIDetector
# ---------------------------------------------------------------------------

class PIIDetector:
    """Detects and redacts personally identifiable information in text and datasets."""

    def __init__(self, use_ner: bool = True):
        self._use_ner = use_ner
        self._ner_model = None
        self._ner_tokenizer = None
        self._ner_pipeline = None
        self._ner_loaded = False
        self._ner_available = False
        self._ner_lock = threading.Lock()

    # ------------------------------------------------------------------
    # NER (optional)
    # ------------------------------------------------------------------

    def _load_ner_model(self):
        """Lazy-load dslim/bert-base-NER if transformers is available."""
        if self._ner_loaded:
            return
        with self._ner_lock:
            if self._ner_loaded:
                return
            try:
                from transformers import pipeline as hf_pipeline
                self._ner_pipeline = hf_pipeline(
                    "ner",
                    model="dslim/bert-base-NER",
                    aggregation_strategy="simple",
                )
                self._ner_available = True
                logger.info("NER model loaded (dslim/bert-base-NER)")
            except Exception as exc:
                logger.debug("NER model not available: %s", exc)
                self._ner_available = False
            self._ner_loaded = True

    def _detect_ner(self, text: str) -> List[PIIMatch]:
        """Detect PERSON, ORG, GPE entities using NER."""
        if not self._ner_available or self._ner_pipeline is None:
            return []

        matches: List[PIIMatch] = []
        try:
            # Truncate to avoid OOM on very long texts
            truncated = text[:5000]
            entities = self._ner_pipeline(truncated)
            entity_map = {
                'PER': 'person',
                'ORG': 'org',
                'LOC': 'address',
                'MISC': 'org',
            }
            for ent in entities:
                group = ent.get('entity_group', '')
                pii_type = entity_map.get(group)
                if pii_type is None:
                    continue
                score = float(ent.get('score', 0.0))
                if score < 0.7:
                    continue
                word = ent.get('word', '').strip()
                if len(word) < 2:
                    continue
                start = int(ent.get('start', 0))
                end = int(ent.get('end', start + len(word)))
                matches.append(PIIMatch(
                    type=pii_type,
                    value=word,
                    start=start,
                    end=end,
                    confidence=round(score, 3),
                ))
        except Exception as exc:
            logger.warning("NER detection failed: %s", exc)
        return matches

    # ------------------------------------------------------------------
    # Core detection
    # ------------------------------------------------------------------

    def detect(self, text: str) -> List[PIIMatch]:
        """Find all PII occurrences in *text*. Returns a list of PIIMatch."""
        if not text:
            return []

        matches: List[PIIMatch] = []
        seen_spans: Set[Tuple[int, int]] = set()

        # Regex-based detection
        for pii_type, pattern in PII_PATTERNS.items():
            for m in pattern.finditer(text):
                span = (m.start(), m.end())
                if span in seen_spans:
                    continue
                value = m.group()
                confidence = 1.0

                # Extra validation for CPF / CNPJ to reduce false positives
                if pii_type == 'cpf':
                    if not validate_cpf(value):
                        confidence = 0.4
                elif pii_type == 'cnpj':
                    if not validate_cnpj(value):
                        confidence = 0.4

                # Skip very short IPs that might be version strings
                if pii_type == 'ipv4' and value in ('0.0.0.0', '127.0.0.1', '255.255.255.255'):
                    confidence = 0.3

                seen_spans.add(span)
                matches.append(PIIMatch(
                    type=pii_type,
                    value=value,
                    start=m.start(),
                    end=m.end(),
                    confidence=confidence,
                ))

        # NER-based detection
        if self._use_ner:
            self._load_ner_model()
            for ner_match in self._detect_ner(text):
                # Avoid overlapping with regex matches
                overlap = False
                for s, e in seen_spans:
                    if not (ner_match.end <= s or ner_match.start >= e):
                        overlap = True
                        break
                if not overlap:
                    seen_spans.add((ner_match.start, ner_match.end))
                    matches.append(ner_match)

        # Sort by position
        matches.sort(key=lambda m: m.start)
        return matches

    # ------------------------------------------------------------------
    # Redaction
    # ------------------------------------------------------------------

    def redact(self, text: str, types: Optional[Set[str]] = None) -> str:
        """Replace PII with ``[TYPE_N]`` placeholders.

        Args:
            text: Input text.
            types: Optional set of PII types to redact.  ``None`` = all.

        Returns:
            Redacted text.
        """
        matches = self.detect(text)
        if not matches:
            return text

        counters: Dict[str, int] = {}
        result_parts: List[str] = []
        prev_end = 0

        for m in matches:
            if types is not None and m.type not in types:
                continue
            if m.confidence < 0.5:
                continue
            counters[m.type] = counters.get(m.type, 0) + 1
            placeholder = f"[{m.type.upper()}_{counters[m.type]}]"
            result_parts.append(text[prev_end:m.start])
            result_parts.append(placeholder)
            prev_end = m.end

        result_parts.append(text[prev_end:])
        return ''.join(result_parts)

    # ------------------------------------------------------------------
    # Hashing (pseudonymization)
    # ------------------------------------------------------------------

    def hash_pii(self, text: str, salt: str, types: Optional[Set[str]] = None) -> str:
        """Replace PII with deterministic SHA-256 hashes (pseudonymization).

        Same PII value + salt always produces the same hash, enabling re-identification
        by the data owner who knows the salt.
        """
        matches = self.detect(text)
        if not matches:
            return text

        result_parts: List[str] = []
        prev_end = 0

        for m in matches:
            if types is not None and m.type not in types:
                continue
            if m.confidence < 0.5:
                continue
            digest = hashlib.sha256(f"{salt}:{m.value}".encode()).hexdigest()[:16]
            replacement = f"[{m.type.upper()}#{digest}]"
            result_parts.append(text[prev_end:m.start])
            result_parts.append(replacement)
            prev_end = m.end

        result_parts.append(text[prev_end:])
        return ''.join(result_parts)

    # ------------------------------------------------------------------
    # Dataset scanning
    # ------------------------------------------------------------------

    def _iter_rows(self, file_path: str):
        """Yield (row_index, text) tuples from JSON, JSONL, or CSV."""
        path = Path(file_path)
        suffix = path.suffix.lower()

        if suffix == '.jsonl':
            with open(path, 'r', encoding='utf-8') as f:
                for idx, line in enumerate(f):
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                        text = self._extract_text(obj)
                        yield idx, text
                    except json.JSONDecodeError:
                        continue

        elif suffix == '.json':
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            if isinstance(data, list):
                for idx, obj in enumerate(data):
                    yield idx, self._extract_text(obj)
            elif isinstance(data, dict):
                yield 0, self._extract_text(data)

        elif suffix == '.csv':
            with open(path, 'r', encoding='utf-8', newline='') as f:
                reader = csv.DictReader(f)
                for idx, row in enumerate(reader):
                    text = ' '.join(str(v) for v in row.values() if v)
                    yield idx, text
        else:
            # Try as plain text, one line per row
            with open(path, 'r', encoding='utf-8') as f:
                for idx, line in enumerate(f):
                    yield idx, line.strip()

    @staticmethod
    def _extract_text(obj) -> str:
        """Extract all text content from a JSON object."""
        if isinstance(obj, str):
            return obj
        if isinstance(obj, dict):
            parts = []
            for v in obj.values():
                if isinstance(v, str):
                    parts.append(v)
                elif isinstance(v, (list, dict)):
                    parts.append(json.dumps(v, ensure_ascii=False))
            return ' '.join(parts)
        return str(obj)

    def scan_dataset(self, file_path: str) -> PIIScanReport:
        """Scan a dataset file and return a PII report."""
        report = PIIScanReport()
        start_time = time.time()

        pii_type_counts: Dict[str, int] = {}
        rows_with_pii = 0
        total_rows = 0

        for row_idx, text in self._iter_rows(file_path):
            total_rows += 1
            matches = self.detect(text)
            high_conf = [m for m in matches if m.confidence >= 0.5]
            if high_conf:
                rows_with_pii += 1
                for m in high_conf:
                    pii_type_counts[m.type] = pii_type_counts.get(m.type, 0) + 1
                # Store samples (up to 10)
                if len(report.sample_findings) < 10:
                    report.sample_findings.append({
                        'row': row_idx,
                        'types': list({m.type for m in high_conf}),
                        'count': len(high_conf),
                    })

        report.total_rows = total_rows
        report.rows_with_pii = rows_with_pii
        report.pii_by_type = pii_type_counts
        report.scan_duration_seconds = time.time() - start_time
        report.risk_level = self._compute_risk_level(report)
        return report

    @staticmethod
    def _compute_risk_level(report: PIIScanReport) -> str:
        """Determine risk level from scan results."""
        if report.rows_with_pii == 0:
            return 'none'

        types_found = set(report.pii_by_type.keys())

        # Critical: more than 50 % rows have PII
        if report.total_rows > 0 and (report.rows_with_pii / report.total_rows) > 0.5:
            return 'critical'

        # High: credit cards, passports, or CNPJ found
        if types_found & _HIGH_RISK_TYPES:
            return 'high'

        # Medium: CPF, date of birth, RG
        if types_found & _MEDIUM_RISK_TYPES:
            return 'medium'

        # Low: only emails, phones, IPs
        return 'low'

    # ------------------------------------------------------------------
    # Dataset redaction
    # ------------------------------------------------------------------

    def redact_dataset(self, file_path: str, output_path: str,
                       types: Optional[Set[str]] = None):
        """Create a redacted copy of a dataset file."""
        path = Path(file_path)
        suffix = path.suffix.lower()

        if suffix == '.jsonl':
            self._redact_jsonl(file_path, output_path, types)
        elif suffix == '.json':
            self._redact_json(file_path, output_path, types)
        elif suffix == '.csv':
            self._redact_csv(file_path, output_path, types)
        else:
            self._redact_text(file_path, output_path, types)

    def _redact_jsonl(self, src: str, dst: str, types: Optional[Set[str]]):
        with open(src, 'r', encoding='utf-8') as fin, \
             open(dst, 'w', encoding='utf-8') as fout:
            for line in fin:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                    redacted = self._redact_obj(obj, types)
                    fout.write(json.dumps(redacted, ensure_ascii=False) + '\n')
                except json.JSONDecodeError:
                    fout.write(line + '\n')

    def _redact_json(self, src: str, dst: str, types: Optional[Set[str]]):
        with open(src, 'r', encoding='utf-8') as f:
            data = json.load(f)
        if isinstance(data, list):
            data = [self._redact_obj(obj, types) for obj in data]
        elif isinstance(data, dict):
            data = self._redact_obj(data, types)
        with open(dst, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

    def _redact_csv(self, src: str, dst: str, types: Optional[Set[str]]):
        with open(src, 'r', encoding='utf-8', newline='') as fin:
            reader = csv.DictReader(fin)
            fieldnames = reader.fieldnames or []
            rows = []
            for row in reader:
                new_row = {}
                for k, v in row.items():
                    new_row[k] = self.redact(str(v), types) if v else v
                rows.append(new_row)
        with open(dst, 'w', encoding='utf-8', newline='') as fout:
            writer = csv.DictWriter(fout, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)

    def _redact_text(self, src: str, dst: str, types: Optional[Set[str]]):
        with open(src, 'r', encoding='utf-8') as fin, \
             open(dst, 'w', encoding='utf-8') as fout:
            for line in fin:
                fout.write(self.redact(line, types))

    def _redact_obj(self, obj, types: Optional[Set[str]]):
        """Recursively redact PII in a JSON-like object."""
        if isinstance(obj, str):
            return self.redact(obj, types)
        if isinstance(obj, dict):
            return {k: self._redact_obj(v, types) for k, v in obj.items()}
        if isinstance(obj, list):
            return [self._redact_obj(item, types) for item in obj]
        return obj

    # ------------------------------------------------------------------
    # Dataset hashing (pseudonymization)
    # ------------------------------------------------------------------

    def hash_dataset(self, file_path: str, output_path: str, salt: str,
                     types: Optional[Set[str]] = None):
        """Create a pseudonymized copy using deterministic hashing."""
        path = Path(file_path)
        suffix = path.suffix.lower()

        if suffix == '.jsonl':
            self._hash_jsonl(file_path, output_path, salt, types)
        elif suffix == '.json':
            self._hash_json(file_path, output_path, salt, types)
        elif suffix == '.csv':
            self._hash_csv(file_path, output_path, salt, types)
        else:
            self._hash_text(file_path, output_path, salt, types)

    def _hash_jsonl(self, src: str, dst: str, salt: str, types: Optional[Set[str]]):
        with open(src, 'r', encoding='utf-8') as fin, \
             open(dst, 'w', encoding='utf-8') as fout:
            for line in fin:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                    hashed = self._hash_obj(obj, salt, types)
                    fout.write(json.dumps(hashed, ensure_ascii=False) + '\n')
                except json.JSONDecodeError:
                    fout.write(line + '\n')

    def _hash_json(self, src: str, dst: str, salt: str, types: Optional[Set[str]]):
        with open(src, 'r', encoding='utf-8') as f:
            data = json.load(f)
        if isinstance(data, list):
            data = [self._hash_obj(obj, salt, types) for obj in data]
        elif isinstance(data, dict):
            data = self._hash_obj(data, salt, types)
        with open(dst, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

    def _hash_csv(self, src: str, dst: str, salt: str, types: Optional[Set[str]]):
        with open(src, 'r', encoding='utf-8', newline='') as fin:
            reader = csv.DictReader(fin)
            fieldnames = reader.fieldnames or []
            rows = []
            for row in reader:
                new_row = {}
                for k, v in row.items():
                    new_row[k] = self.hash_pii(str(v), salt, types) if v else v
                rows.append(new_row)
        with open(dst, 'w', encoding='utf-8', newline='') as fout:
            writer = csv.DictWriter(fout, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)

    def _hash_text(self, src: str, dst: str, salt: str, types: Optional[Set[str]]):
        with open(src, 'r', encoding='utf-8') as fin, \
             open(dst, 'w', encoding='utf-8') as fout:
            for line in fin:
                fout.write(self.hash_pii(line, salt, types))

    def _hash_obj(self, obj, salt: str, types: Optional[Set[str]]):
        """Recursively hash PII in a JSON-like object."""
        if isinstance(obj, str):
            return self.hash_pii(obj, salt, types)
        if isinstance(obj, dict):
            return {k: self._hash_obj(v, salt, types) for k, v in obj.items()}
        if isinstance(obj, list):
            return [self._hash_obj(item, salt, types) for item in obj]
        return obj
