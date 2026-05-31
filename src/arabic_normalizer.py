"""
arabic_normalizer.py
--------------------
Full Arabic text normalization pipeline.

Runs BEFORE field-specific parsing on any raw OCR text.
Handles: diacritics, alef variants, noise tokens, fragment merging,
         RTL markers, Arabic-Indic digit unification.
"""

import re
import unicodedata
from typing import List, Tuple, Optional

# ─── Arabic Unicode ranges ────────────────────────────────────────────────────
_AR_RANGE      = r'\u0600-\u06FF'
_AR_EXTENDED   = r'\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF'
_ARABIC_RE     = re.compile(f'[{_AR_RANGE}]+')

# ─── Diacritics (tashkeel) to strip ──────────────────────────────────────────
_DIACRITICS = re.compile(
    '[\u064B\u064C\u064D\u064E\u064F\u0650\u0651\u0652'   # fathah..sukun
    '\u0653\u0654\u0655\u0656\u0657\u0658\u0659\u065A'    # extended
    '\u065B\u065C\u065D\u065E\u065F\u0670]'               # superscript alef
)

# ─── Invisible / directional markers ─────────────────────────────────────────
_INVISIBLE = re.compile('[\u200B-\u200F\u202A-\u202E\u2066-\u2069\uFEFF]')

# ─── Noise token: >50% of chars are symbols / punctuation ────────────────────
_MOSTLY_SYMBOL_RE = re.compile(r'^[^\u0600-\u06FF\w]{2,}$')

# Arabic-Indic → Western digit map
_AR_DIGIT_TABLE = str.maketrans('٠١٢٣٤٥٦٧٨٩', '0123456789')

# ─── Alef / Hamza / Taʾ marbūṭa normalisation ────────────────────────────────
# Normalise all alef variants → bare alef (ا)
_ALEF_VARIANTS = str.maketrans('أإآٱ', 'اااا')
# Normalise taʾ marbūṭa → hāʾ  (ة → ه)  — optional, helps matching
_TA_MARBUTA    = str.maketrans('ة', 'ه')
# Normalise final yāʾ → alef maqsura (ي → ى) — less common, disabled by default
# _FINAL_YA = str.maketrans('ي', 'ى')

# ─── Noise tokens that commonly appear as OCR artefacts ─────────────────────
_NOISE_SYMBOLS_RE = re.compile(
    r'(?:^|(?<=\s))'           # start of string or after whitespace
    r'[^\u0600-\u06FF\w]{1,3}' # 1-3 non-Arabic, non-word chars
    r'(?:\s|$)'                # followed by whitespace or end
)

# ─── Common Arabic particle & short words (single chars often valid) ─────────
_ARABIC_PARTICLES = {'و', 'ف', 'ب', 'ل', 'ك', 'م', 'لا', 'في', 'من', 'على', 'إلى'}

# ─── Noise words that appear in OCR scans of Life Healthcare forms ───────────
_FORM_NOISE = {
    'claim', 'form', 'كيف', 'للخدمات', 'life', 'healthcare', 'lfc', 'lfe',
    'insurance', 'medical', 'clدam', 'clدlm', 'fomm', 'foмm', 'fом',
}


# ─────────────────────────────────────────────────────────────────────────────
# Core normalisation steps
# ─────────────────────────────────────────────────────────────────────────────

def strip_diacritics(text: str) -> str:
    """Remove all Arabic tashkeel / diacritic marks."""
    return _DIACRITICS.sub('', text)


def strip_invisible(text: str) -> str:
    """Remove Unicode directional / zero-width markers."""
    return _INVISIBLE.sub('', text)


def normalize_alef(text: str) -> str:
    """Unify alef variants (أ إ آ ٱ) → bare alef (ا)."""
    return text.translate(_ALEF_VARIANTS)


def normalize_digits(text: str) -> str:
    """Convert Arabic-Indic digits ٠١٢ to Western 012."""
    return text.translate(_AR_DIGIT_TABLE)


def _is_noise_token(tok: str) -> bool:
    """Return True if this token is almost certainly OCR noise."""
    if not tok:
        return True
    alpha_count = sum(1 for c in tok if c.isalpha() or '\u0600' <= c <= '\u06FF')
    sym_count   = sum(1 for c in tok if not c.isalnum() and c not in ' \t-_.')
    # >60% symbols and not a recognized Arabic particle
    if len(tok) >= 2 and sym_count / len(tok) > 0.6 and tok not in _ARABIC_PARTICLES:
        return True
    # Pure symbol tokens (e.g. "$;:", "=[^", "٦05#[^1")
    if sym_count == len(tok):
        return True
    # Very short non-Arabic Latin tokens (single chars, not digits)
    is_arabic = bool(_ARABIC_RE.search(tok))
    if not is_arabic and len(tok) == 1 and not tok.isdigit():
        return True
    return False


def clean_noise_tokens(text: str) -> str:
    """
    Remove OCR noise tokens from whitespace-separated text.
    Keeps Arabic words, digits, and known language tokens.
    """
    tokens = text.split()
    clean: List[str] = []
    for tok in tokens:
        lower = tok.lower().strip('.,;:()[]{}|*#^~`\'\"\\/')
        # Explicitly known form noise
        if lower in _FORM_NOISE:
            continue
        if _is_noise_token(tok):
            continue
        clean.append(tok)
    return ' '.join(clean)


def merge_arabic_fragments(text: str) -> str:
    """
    Merge wrongly-split Arabic word fragments.

    Arabic OCR often splits one word into multiple tokens, e.g.:
        "م ن ص ور" → "منصور"
        "علي  من  صور" (3 valid words — do NOT merge)

    Strategy: if two adjacent Arabic tokens are each ≤ 2 chars AND
    together look like a word (≥ 4 chars), merge them.
    """
    tokens = text.split()
    if len(tokens) < 2:
        return text
    merged: List[str] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        is_ar = bool(_ARABIC_RE.fullmatch(tok))
        # Try merging short Arabic fragments
        if is_ar and len(tok) <= 2 and i + 1 < len(tokens):
            nxt = tokens[i + 1]
            nxt_ar = bool(_ARABIC_RE.fullmatch(nxt))
            if nxt_ar and len(nxt) <= 2:
                combined = tok + nxt
                if len(combined) >= 3:
                    merged.append(combined)
                    i += 2
                    continue
        merged.append(tok)
        i += 1
    return ' '.join(merged)


# ─────────────────────────────────────────────────────────────────────────────
# Top-level normalizer for a raw OCR string
# ─────────────────────────────────────────────────────────────────────────────

def normalize_arabic_ocr(text: str,
                          field: str = 'other',
                          aggressive: bool = False) -> str:
    """
    Full normalisation pipeline for raw Arabic OCR output.

    Steps (in order):
      1. Strip invisible / directional Unicode markers
      2. Normalize Arabic-Indic digits to Western digits
      3. Strip diacritics (tashkeel)
      4. Normalize alef variants
      5. Clean individual noise tokens
      6. Merge Arabic letter fragments
      7. Field-specific cleanup

    Args:
        text:       Raw OCR string
        field:      'name' | 'date' | 'id' | 'stamp' | 'other'
        aggressive: If True, also strip isolated digits and Latin chars
                    (use for name fields only)

    Returns:
        Cleaned, normalized text — or empty string if nothing useful remains.
    """
    if not text:
        return ''

    t = text

    # 1. Invisible markers
    t = strip_invisible(t)

    # 2. Digits
    t = normalize_digits(t)

    # 3. Diacritics
    t = strip_diacritics(t)

    # 4. Alef normalization
    t = normalize_alef(t)

    # 5. Collapse multiple whitespace / newlines
    t = re.sub(r'[\r\n\t]+', ' ', t)
    t = re.sub(r' {2,}', ' ', t).strip()

    # 6. Noise token removal
    t = clean_noise_tokens(t)

    # 7. Fragment merging (Arabic only)
    t = merge_arabic_fragments(t)

    # 8. Field-specific rules
    if field == 'name' and aggressive:
        # For name: remove isolated single Latin letters
        t = re.sub(r'(?<!\w)[A-Za-z](?!\w)', '', t)
        t = re.sub(r' {2,}', ' ', t).strip()

    if field == 'id':
        # For IDs: keep only digits, dashes, and slashes
        t = re.sub(r'[^\d\-/]', ' ', t)
        t = re.sub(r' {2,}', ' ', t).strip()
        # Extract longest digit sequence
        nums = re.findall(r'\d{4,}', t)
        if nums:
            t = max(nums, key=len)

    if field == 'date':
        # Normalize date separators
        t = re.sub(r'[،,]', '/', t)

    # Final whitespace collapse
    t = re.sub(r' {2,}', ' ', t).strip()

    return t


def is_valid_output(text: str, field: str) -> bool:
    """
    Decide if a normalized text string is valid enough to output,
    or should be returned as None (not detected).

    Returns True if the text looks like real content for the given field.
    """
    if not text or not text.strip():
        return False

    t = text.strip()

    if field == 'name':
        # Need at least 2 Arabic chars OR 4+ chars of any script
        ar_chars = len(re.findall(r'[\u0600-\u06FF]', t))
        return ar_chars >= 2 or (len(t) >= 4 and any(c.isalpha() for c in t))

    if field == 'date':
        # Must contain digits
        return bool(re.search(r'\d', t))

    if field == 'id':
        # Must be 4+ digit string
        return bool(re.search(r'\d{4,}', t))

    if field == 'stamp':
        # Any Arabic word or meaningful Latin word
        ar = bool(re.search(r'[\u0600-\u06FF]{3,}', t))
        lat = bool(re.search(r'[A-Za-z]{3,}', t))
        return ar or lat

    # Other fields
    return len(t) >= 2
