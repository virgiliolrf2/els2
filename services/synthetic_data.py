"""
Elysium Synthetic Data Generator
Generates privacy-preserving synthetic datasets.
"""

import random
import math
import json
import csv
import re
import time
import logging
import hashlib
import string
from dataclasses import dataclass, field
from typing import List, Dict, Optional, Any, Tuple
from pathlib import Path
from collections import Counter

logger = logging.getLogger(__name__)


def _log_default(msg):
    logger.info(msg)
    print(f"[SYNTHETIC] {msg}", flush=True)


# ---------------------------------------------------------------------------
# Common data pools
# ---------------------------------------------------------------------------

COMMON_NAMES = [
    "Ana", "Bruno", "Carlos", "Diana", "Eduardo", "Fernanda", "Gabriel",
    "Helena", "Igor", "Juliana", "Lucas", "Maria", "Nicolas", "Olivia",
    "Pedro", "Renata", "Sofia", "Thiago", "Valentina", "William",
    "Alice", "Bernardo", "Camila", "Daniel", "Elisa", "Felipe",
    "Giovanna", "Henrique", "Isabella", "Joao", "Karina", "Leonardo",
    "Marina", "Nathan", "Patricia", "Rafael", "Sandra", "Tiago",
    "Vanessa", "Xavier", "Yasmin", "Arthur", "Beatriz", "Caio",
    "Debora", "Emanuel", "Flavia", "Gustavo", "Heloisa", "Ines",
]

COMMON_SURNAMES = [
    "Silva", "Santos", "Oliveira", "Souza", "Rodrigues", "Ferreira",
    "Alves", "Pereira", "Lima", "Gomes", "Costa", "Ribeiro",
    "Martins", "Carvalho", "Almeida", "Lopes", "Soares", "Fernandes",
    "Vieira", "Barbosa", "Rocha", "Dias", "Nascimento", "Andrade",
]

COMMON_DOMAINS = [
    "gmail.com", "hotmail.com", "outlook.com", "yahoo.com.br",
    "uol.com.br", "terra.com.br", "proton.me", "icloud.com",
    "company.com.br", "example.org",
]

COMMON_WORDS = [
    "o", "a", "de", "que", "e", "do", "da", "em", "um", "para",
    "com", "nao", "uma", "os", "no", "se", "na", "por", "mais",
    "as", "dos", "como", "mas", "foi", "ao", "ele", "das", "tem",
    "seu", "sua", "ou", "ser", "quando", "muito", "ha", "nos",
    "ja", "esta", "eu", "tambem", "so", "pelo", "pela", "ate",
    "isso", "ela", "entre", "era", "depois", "sem", "mesmo",
]


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------

@dataclass
class SynthesisReport:
    method: str = ''
    input_rows: int = 0
    output_rows: int = 0
    columns: List[str] = field(default_factory=list)
    duration_seconds: float = 0.0
    privacy_budget_epsilon: Optional[float] = None
    notes: List[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            'method': self.method,
            'input_rows': self.input_rows,
            'output_rows': self.output_rows,
            'columns': self.columns,
            'duration_seconds': round(self.duration_seconds, 3),
            'privacy_budget_epsilon': self.privacy_budget_epsilon,
            'notes': self.notes,
        }


# ---------------------------------------------------------------------------
# Built-in random generators
# ---------------------------------------------------------------------------

def _random_name(rng: random.Random) -> str:
    first = rng.choice(COMMON_NAMES)
    last = rng.choice(COMMON_SURNAMES)
    return f"{first} {last}"


def _random_email(rng: random.Random) -> str:
    first = rng.choice(COMMON_NAMES).lower()
    last = rng.choice(COMMON_SURNAMES).lower()
    num = rng.randint(1, 999)
    domain = rng.choice(COMMON_DOMAINS)
    return f"{first}.{last}{num}@{domain}"


def _random_phone(rng: random.Random) -> str:
    ddd = rng.randint(11, 99)
    n1 = rng.randint(90000, 99999)
    n2 = rng.randint(1000, 9999)
    return f"+55 {ddd} {n1}-{n2}"


def _random_cpf(rng: random.Random) -> str:
    """Generate a valid CPF with correct check digits."""
    digits = [rng.randint(0, 9) for _ in range(9)]
    # First check digit
    total = sum(d * (10 - i) for i, d in enumerate(digits))
    r = (total * 10) % 11
    digits.append(0 if r == 10 else r)
    # Second check digit
    total = sum(d * (11 - i) for i, d in enumerate(digits))
    r = (total * 10) % 11
    digits.append(0 if r == 10 else r)
    d = digits
    return f"{d[0]}{d[1]}{d[2]}.{d[3]}{d[4]}{d[5]}.{d[6]}{d[7]}{d[8]}-{d[9]}{d[10]}"


def _random_date(rng: random.Random, min_year: int = 1950,
                 max_year: int = 2005) -> str:
    year = rng.randint(min_year, max_year)
    month = rng.randint(1, 12)
    day = rng.randint(1, 28)
    return f"{day:02d}/{month:02d}/{year}"


def _random_text(rng: random.Random, min_words: int = 5,
                 max_words: int = 30) -> str:
    length = rng.randint(min_words, max_words)
    words = [rng.choice(COMMON_WORDS) for _ in range(length)]
    # Capitalize first word
    if words:
        words[0] = words[0].capitalize()
    return ' '.join(words) + '.'


# ---------------------------------------------------------------------------
# SyntheticDataGenerator
# ---------------------------------------------------------------------------

class SyntheticDataGenerator:
    """Generates synthetic datasets preserving statistical properties
    while eliminating personally identifiable information."""

    def __init__(self, log_fn=None, pii_detector=None):
        self._log = log_fn or _log_default
        self._pii_detector = pii_detector

    # ------------------------------------------------------------------
    # Column type inference
    # ------------------------------------------------------------------

    @staticmethod
    def _infer_column_type(values: List[Any]) -> str:
        """Infer whether a column is numeric, categorical, or text."""
        numeric_count = 0
        total = 0
        max_len = 0
        unique = set()
        for v in values:
            if v is None:
                continue
            total += 1
            s = str(v).strip()
            unique.add(s)
            max_len = max(max_len, len(s))
            try:
                float(s)
                numeric_count += 1
            except ValueError:
                pass

        if total == 0:
            return 'text'
        if numeric_count / total > 0.8:
            return 'numeric'
        # Categorical if relatively few unique values or short strings
        if len(unique) <= max(10, total * 0.3) and max_len < 100:
            return 'categorical'
        return 'text'

    # ------------------------------------------------------------------
    # Statistical synthesis
    # ------------------------------------------------------------------

    def generate_statistical(self, rows: List[Dict], num_rows: int,
                             seed: int = 42) -> List[Dict]:
        """Generate synthetic rows by sampling from learned distributions.

        - Numeric columns: Gaussian(mean, std)
        - Categorical columns: frequency-based sampling
        - Text columns: word-level bigram Markov chain
        """
        rng = random.Random(seed)
        if not rows:
            return []

        columns = list(rows[0].keys())
        col_types: Dict[str, str] = {}
        col_stats: Dict[str, Any] = {}

        for col in columns:
            values = [r.get(col) for r in rows]
            ctype = self._infer_column_type(values)
            col_types[col] = ctype

            if ctype == 'numeric':
                nums = []
                for v in values:
                    try:
                        nums.append(float(v))
                    except (TypeError, ValueError):
                        pass
                if nums:
                    mean = sum(nums) / len(nums)
                    var = sum((x - mean) ** 2 for x in nums) / max(len(nums) - 1, 1)
                    std = math.sqrt(var)
                    col_stats[col] = {'mean': mean, 'std': std, 'min': min(nums), 'max': max(nums)}
                else:
                    col_stats[col] = {'mean': 0, 'std': 1, 'min': 0, 'max': 1}

            elif ctype == 'categorical':
                counter = Counter(str(v) for v in values if v is not None)
                total = sum(counter.values())
                items = list(counter.keys())
                weights = [counter[k] / total for k in items]
                col_stats[col] = {'items': items, 'weights': weights}

            else:  # text
                # Build bigram model
                bigrams: Dict[str, Counter] = {}
                starters: List[str] = []
                for v in values:
                    if v is None:
                        continue
                    words = str(v).split()
                    if not words:
                        continue
                    starters.append(words[0])
                    for i in range(len(words) - 1):
                        w = words[i].lower()
                        nxt = words[i + 1]
                        if w not in bigrams:
                            bigrams[w] = Counter()
                        bigrams[w][nxt] += 1
                # Convert to sampling lists
                bigram_model: Dict[str, Tuple[List[str], List[float]]] = {}
                for w, cnt in bigrams.items():
                    items = list(cnt.keys())
                    total = sum(cnt.values())
                    weights = [cnt[k] / total for k in items]
                    bigram_model[w] = (items, weights)

                avg_len = sum(len(str(v).split()) for v in values if v) / max(len(values), 1)
                col_stats[col] = {
                    'bigrams': bigram_model,
                    'starters': starters,
                    'avg_len': max(int(avg_len), 3),
                }

        # Generate rows
        synthetic: List[Dict] = []
        for _ in range(num_rows):
            row: Dict[str, Any] = {}
            for col in columns:
                ctype = col_types[col]
                stats = col_stats.get(col, {})

                if ctype == 'numeric':
                    val = rng.gauss(stats['mean'], max(stats['std'], 1e-9))
                    val = max(stats['min'], min(stats['max'], val))
                    # Preserve int if original was int-like
                    if stats['std'] == 0 or (stats['min'] == int(stats['min'])
                                             and stats['max'] == int(stats['max'])):
                        val = int(round(val))
                    else:
                        val = round(val, 4)
                    row[col] = val

                elif ctype == 'categorical':
                    items = stats.get('items', [''])
                    weights = stats.get('weights', [1.0])
                    chosen = rng.choices(items, weights=weights, k=1)[0]
                    row[col] = chosen

                else:  # text
                    bigram_model = stats.get('bigrams', {})
                    starters = stats.get('starters', [])
                    avg_len = stats.get('avg_len', 10)

                    if starters and bigram_model:
                        word = rng.choice(starters)
                        words = [word]
                        target_len = max(3, rng.randint(
                            max(1, avg_len - 3), avg_len + 3))
                        for _ in range(target_len - 1):
                            key = word.lower()
                            if key in bigram_model:
                                items, weights = bigram_model[key]
                                word = rng.choices(items, weights=weights, k=1)[0]
                            else:
                                word = rng.choice(COMMON_WORDS)
                            words.append(word)
                        row[col] = ' '.join(words)
                    else:
                        row[col] = _random_text(rng)

            synthetic.append(row)

        return synthetic

    # ------------------------------------------------------------------
    # Template-based synthesis
    # ------------------------------------------------------------------

    def generate_from_templates(self, rows: List[Dict], num_rows: int,
                                pii_detector=None,
                                seed: int = 42) -> List[Dict]:
        """Generate synthetic rows by extracting templates from originals
        and filling PII slots with generated values.

        Each row's text fields are scanned for PII. Detected PII is replaced
        with type-based placeholders, then new values are generated for each
        placeholder in every synthetic row.
        """
        rng = random.Random(seed)
        detector = pii_detector or self._pii_detector

        if not rows:
            return []

        columns = list(rows[0].keys())

        # Build templates: for each text value, replace PII with {TYPE_N}
        templates: List[Dict[str, str]] = []
        for row in rows:
            tmpl: Dict[str, str] = {}
            for col in columns:
                val = row.get(col)
                if val is None:
                    tmpl[col] = ''
                    continue
                s = str(val)
                if detector:
                    try:
                        matches = detector.detect(s)
                        # Replace from end to start to preserve indices
                        for m in reversed(matches):
                            if m.confidence < 0.5:
                                continue
                            placeholder = f"{{{m.type.upper()}}}"
                            s = s[:m.start] + placeholder + s[m.end:]
                    except Exception:
                        pass
                tmpl[col] = s
            templates.append(tmpl)

        if not templates:
            return self.generate_statistical(rows, num_rows, seed)

        # PII replacement generators
        _generators = {
            '{EMAIL}': lambda: _random_email(rng),
            '{PHONE}': lambda: _random_phone(rng),
            '{CPF}': lambda: _random_cpf(rng),
            '{PERSON}': lambda: _random_name(rng),
            '{DATE_OF_BIRTH}': lambda: _random_date(rng),
            '{IPV4}': lambda: f"{rng.randint(10,223)}.{rng.randint(0,255)}.{rng.randint(0,255)}.{rng.randint(1,254)}",
            '{RG}': lambda: f"{rng.randint(10,99)}.{rng.randint(100,999)}.{rng.randint(100,999)}-{rng.randint(0,9)}",
            '{CREDIT_CARD}': lambda: f"4{rng.randint(100,999)} {rng.randint(1000,9999)} {rng.randint(1000,9999)} {rng.randint(1000,9999)}",
            '{CNPJ}': lambda: f"{rng.randint(10,99)}.{rng.randint(100,999)}.{rng.randint(100,999)}/0001-{rng.randint(10,99)}",
            '{PASSPORT}': lambda: f"{''.join(rng.choices(string.ascii_uppercase, k=2))}{rng.randint(100000,9999999)}",
            '{ORG}': lambda: f"{rng.choice(COMMON_SURNAMES)} {rng.choice(['Ltda', 'S.A.', 'Inc', 'Corp'])}",
            '{ADDRESS}': lambda: f"Rua {rng.choice(COMMON_SURNAMES)}, {rng.randint(1,9999)}",
        }

        # Generate synthetic rows
        synthetic: List[Dict] = []
        for i in range(num_rows):
            tmpl = templates[i % len(templates)]
            row: Dict[str, Any] = {}
            for col in columns:
                text = tmpl.get(col, '')
                # Replace all placeholders with generated values
                for placeholder, gen_fn in _generators.items():
                    while placeholder in text:
                        text = text.replace(placeholder, gen_fn(), 1)
                row[col] = text
            synthetic.append(row)

        return synthetic

    # ------------------------------------------------------------------
    # Differential-privacy synthesis
    # ------------------------------------------------------------------

    def generate_dp_synthetic(self, rows: List[Dict], num_rows: int,
                              epsilon: float = 1.0,
                              seed: int = 42) -> List[Dict]:
        """Generate differentially-private synthetic data.

        - Numeric: add calibrated Laplace noise to statistics
        - Categorical: exponential mechanism for value selection
        - Text: word frequency with DP noise + random sentence generation
        """
        rng = random.Random(seed)
        if not rows:
            return []

        columns = list(rows[0].keys())
        col_types: Dict[str, str] = {}
        col_stats: Dict[str, Any] = {}

        # Budget split across columns
        per_col_eps = epsilon / max(len(columns), 1)

        for col in columns:
            values = [r.get(col) for r in rows]
            ctype = self._infer_column_type(values)
            col_types[col] = ctype

            if ctype == 'numeric':
                nums = []
                for v in values:
                    try:
                        nums.append(float(v))
                    except (TypeError, ValueError):
                        pass
                if nums:
                    mean = sum(nums) / len(nums)
                    var = sum((x - mean) ** 2 for x in nums) / max(len(nums) - 1, 1)
                    std = math.sqrt(var)
                    sensitivity = (max(nums) - min(nums)) / max(len(nums), 1)
                    # Add Laplace noise to mean
                    noisy_mean = mean + self._laplace(rng, sensitivity / max(per_col_eps, 1e-9))
                    noisy_std = abs(std + self._laplace(rng, sensitivity / max(per_col_eps, 1e-9)))
                    col_stats[col] = {
                        'mean': noisy_mean, 'std': noisy_std,
                        'min': min(nums), 'max': max(nums),
                    }
                else:
                    col_stats[col] = {'mean': 0, 'std': 1, 'min': 0, 'max': 1}

            elif ctype == 'categorical':
                counter = Counter(str(v) for v in values if v is not None)
                items = list(counter.keys())
                counts = [counter[k] for k in items]
                # Exponential mechanism: add noise to counts
                noisy_counts = [
                    max(0, c + self._laplace(rng, 1.0 / max(per_col_eps, 1e-9)))
                    for c in counts
                ]
                total = sum(noisy_counts) or 1.0
                weights = [c / total for c in noisy_counts]
                col_stats[col] = {'items': items, 'weights': weights}

            else:  # text
                # Word frequency with noise
                word_counter: Counter = Counter()
                lengths: List[int] = []
                for v in values:
                    if v is None:
                        continue
                    words = str(v).split()
                    lengths.append(len(words))
                    word_counter.update(w.lower() for w in words)

                items = list(word_counter.keys()) or list(COMMON_WORDS)
                counts = [word_counter.get(w, 0) for w in items]
                noisy = [max(0, c + self._laplace(rng, 1.0 / max(per_col_eps, 1e-9)))
                         for c in counts]
                total = sum(noisy) or 1.0
                weights = [c / total for c in noisy]
                avg_len = sum(lengths) / max(len(lengths), 1) if lengths else 10
                col_stats[col] = {
                    'words': items, 'weights': weights,
                    'avg_len': max(int(avg_len), 3),
                }

        # Generate rows
        synthetic: List[Dict] = []
        for _ in range(num_rows):
            row: Dict[str, Any] = {}
            for col in columns:
                ctype = col_types[col]
                stats = col_stats.get(col, {})

                if ctype == 'numeric':
                    val = rng.gauss(stats['mean'], max(stats['std'], 1e-9))
                    val = max(stats['min'], min(stats['max'], val))
                    if stats['std'] == 0 or (stats['min'] == int(stats['min'])
                                             and stats['max'] == int(stats['max'])):
                        val = int(round(val))
                    else:
                        val = round(val, 4)
                    row[col] = val

                elif ctype == 'categorical':
                    items = stats.get('items', [''])
                    weights = stats.get('weights', [1.0])
                    row[col] = rng.choices(items, weights=weights, k=1)[0]

                else:
                    words_pool = stats.get('words', COMMON_WORDS)
                    weights = stats.get('weights', [1.0] * len(words_pool))
                    avg_len = stats.get('avg_len', 10)
                    length = max(3, rng.randint(max(1, avg_len - 3), avg_len + 3))
                    words = rng.choices(words_pool, weights=weights, k=length)
                    if words:
                        words[0] = words[0].capitalize()
                    row[col] = ' '.join(words) + '.'

            synthetic.append(row)

        return synthetic

    @staticmethod
    def _laplace(rng: random.Random, scale: float) -> float:
        """Sample from Laplace(0, scale) distribution."""
        u = rng.random() - 0.5
        sign = 1 if u >= 0 else -1
        return -scale * sign * math.log(1 - 2 * abs(u) + 1e-15)

    # ------------------------------------------------------------------
    # File-level synthesis
    # ------------------------------------------------------------------

    def synthesize_file(self, input_path: str, output_path: str,
                        method: str = 'statistical',
                        num_rows: Optional[int] = None,
                        **kwargs) -> SynthesisReport:
        """Read a dataset, synthesize, and write the result.

        Args:
            input_path: Source JSON/JSONL/CSV file.
            output_path: Destination file (same format as input).
            method: 'statistical', 'template', or 'dp'.
            num_rows: Number of rows to generate (default: same as input).
            **kwargs: Extra parameters (seed, epsilon, pii_detector).

        Returns:
            SynthesisReport with generation details.
        """
        start_time = time.time()
        report = SynthesisReport(method=method)

        # Read input
        rows = self._read_file(input_path)
        report.input_rows = len(rows)
        if rows:
            report.columns = list(rows[0].keys())

        target = num_rows or len(rows)
        report.output_rows = target
        seed = kwargs.get('seed', 42)

        # Generate
        if method == 'template':
            detector = kwargs.get('pii_detector', self._pii_detector)
            synthetic = self.generate_from_templates(rows, target,
                                                     pii_detector=detector,
                                                     seed=seed)
            report.notes.append("Template-based with PII replacement")

        elif method == 'dp':
            eps = kwargs.get('epsilon', 1.0)
            synthetic = self.generate_dp_synthetic(rows, target,
                                                    epsilon=eps, seed=seed)
            report.privacy_budget_epsilon = eps
            report.notes.append(f"Differentially private (epsilon={eps})")

        else:
            synthetic = self.generate_statistical(rows, target, seed=seed)
            report.notes.append("Statistical distribution matching")

        # Write output
        self._write_file(output_path, synthetic)

        report.duration_seconds = time.time() - start_time
        self._log(f"Synthesized {len(synthetic)} rows ({method}) -> {output_path}")
        return report

    # ------------------------------------------------------------------
    # File I/O helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _read_file(file_path: str) -> List[Dict]:
        path = Path(file_path)
        suffix = path.suffix.lower()

        if suffix == '.jsonl':
            rows = []
            with open(path, 'r', encoding='utf-8') as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rows.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
            return rows

        elif suffix == '.json':
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            if isinstance(data, list):
                return data
            return [data]

        elif suffix == '.csv':
            with open(path, 'r', encoding='utf-8', newline='') as f:
                reader = csv.DictReader(f)
                return list(reader)

        return []

    @staticmethod
    def _write_file(file_path: str, rows: List[Dict]):
        path = Path(file_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        suffix = path.suffix.lower()

        if suffix == '.jsonl':
            with open(path, 'w', encoding='utf-8') as f:
                for row in rows:
                    f.write(json.dumps(row, ensure_ascii=False) + '\n')

        elif suffix == '.json':
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(rows, f, ensure_ascii=False, indent=2)

        elif suffix == '.csv':
            if not rows:
                path.write_text('', encoding='utf-8')
                return
            fieldnames = list(rows[0].keys())
            with open(path, 'w', encoding='utf-8', newline='') as f:
                writer = csv.DictWriter(f, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows(rows)
        else:
            # Default to JSONL
            with open(path, 'w', encoding='utf-8') as f:
                for row in rows:
                    f.write(json.dumps(row, ensure_ascii=False) + '\n')
