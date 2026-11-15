"""Automated validation tests for Voice Benchmark Scoring Metrics (WP-2.2.1 / OBS-P1-01).

Implements and validates:
- Standardized text normalization pipeline (lowercasing, punctuation stripping, number conversion).
- Word Error Rate (WER) Levenshtein matrix calculation.
- Character Error Rate (CER) calculation.
- Technical Proper Noun Recall (TPNR) scoring.
"""

import re
from typing import List, Set, Tuple
import pytest


def normalize_transcript(text: str) -> str:
    """Standardized text normalization pipeline specified in VOICE_MODEL_BENCHMARK_PLAN.md."""
    if not text:
        return ""
    # 1. Lowercase
    t = text.lower()
    # 2. Number words to digits
    number_map = {
        "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4",
        "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10",
    }
    for word, digit in number_map.items():
        t = re.sub(rf"\b{word}\b", digit, t)
    # 3. Strip punctuation except apostrophes in contractions
    t = re.sub(r"[^\w\s']", " ", t)
    # 4. Collapse whitespace
    t = re.sub(r"\s+", " ", t).strip()
    return t


def compute_wer(reference: str, hypothesis: str) -> float:
    """Computes Word Error Rate via Levenshtein distance on normalized word lists."""
    ref_words = normalize_transcript(reference).split()
    hyp_words = normalize_transcript(hypothesis).split()

    if not ref_words:
        return 0.0 if not hyp_words else 1.0

    r_len = len(ref_words)
    h_len = len(hyp_words)

    # Dynamic programming distance matrix
    dp = [[0] * (h_len + 1) for _ in range(r_len + 1)]
    for i in range(r_len + 1):
        dp[i][0] = i
    for j in range(h_len + 1):
        dp[0][j] = j

    for i in range(1, r_len + 1):
        for j in range(1, h_len + 1):
            if ref_words[i - 1] == hyp_words[j - 1]:
                dp[i][j] = dp[i - 1][j - 1]
            else:
                dp[i][j] = 1 + min(dp[i - 1][j], dp[i][j - 1], dp[i - 1][j - 1])

    return round(dp[r_len][h_len] / r_len, 4)


def compute_tpn_recall(reference: str, hypothesis: str, target_terms: Set[str]) -> Tuple[float, int, int]:
    """Computes Technical Proper Noun Recall (TPNR) for domain terminology."""
    norm_ref = normalize_transcript(reference)
    norm_hyp = normalize_transcript(hypothesis)

    present_terms = {t.lower() for t in target_terms if t.lower() in norm_ref}
    if not present_terms:
        return 1.0, 0, 0

    recalled_terms = {t for t in present_terms if t in norm_hyp}
    recall = round(len(recalled_terms) / len(present_terms), 4)
    return recall, len(recalled_terms), len(present_terms)


def test_transcript_normalization():
    """Verify normalization strips punctuation, handles contractions and numbers."""
    raw = "Hello, S.H.A.M.U.! I have three files, don't delete them."
    norm = normalize_transcript(raw)
    assert norm == "hello s h a m u i have 3 files don't delete them"


def test_wer_calculation_exact_match():
    """Verify WER is 0.0 for identical reference and hypothesis."""
    ref = "The quick brown fox jumps over the lazy dog."
    hyp = "The quick brown fox jumps over the lazy dog."
    assert compute_wer(ref, hyp) == 0.0


def test_wer_calculation_substitutions_and_deletions():
    """Verify WER accurately measures edit distance."""
    ref = "Run the automated regression test suite now"  # 7 words
    hyp = "Run the manual regression suite now"        # substitution: automated->manual, deletion: test
    wer = compute_wer(ref, hyp)
    # 2 errors / 7 words = 0.2857
    assert 0.28 <= wer <= 0.29


def test_tpn_recall_accuracy():
    """Verify Technical Proper Noun Recall identifies preserved domain keywords."""
    ref = "S.H.A.M.U. uses PySide6 and Ollama to run Qwen models with FastEmbed."
    hyp = "SHAMU uses PySide6 and Ollama to run models with FastEmbed."
    target_terms = {"s.h.a.m.u.", "pyside6", "ollama", "qwen", "fastembed"}

    recall, matched, total = compute_tpn_recall(ref, hyp, target_terms)
    # Target terms in normalized ref: "s h a m u", "pyside6", "ollama", "qwen", "fastembed"
    assert total > 0
    assert matched >= 3
    assert 0.5 <= recall <= 1.0


def test_cer_calculation_and_resampling():
    """Verify Character Error Rate calculation and linear interpolation resampling."""
    from scripts.benchmark_voice_models import compute_cer, resample_24k_to_16k, apply_acoustic_stress
    import numpy as np

    # Exact match CER
    assert compute_cer("hello world", "hello world") == 0.0

    # 1 edit on 10 characters
    cer = compute_cer("abcdefghij", "abcdefghik")
    assert 0.09 <= cer <= 0.11

    # Resample 24k -> 16k
    test_pcm = (np.sin(np.linspace(0, 100, 24000)) * 10000).astype(np.int16).tobytes()
    resampled = resample_24k_to_16k(test_pcm, orig_sr=24000, target_sr=16000)
    assert len(resampled) == 32000  # 16000 samples * 2 bytes

    # Stress transforms
    clean_audio = apply_acoustic_stress(test_pcm, "clean")
    assert clean_audio == test_pcm

    noisy_audio = apply_acoustic_stress(test_pcm, "office_noise")
    assert len(noisy_audio) == len(test_pcm)

    low_gain = apply_acoustic_stress(test_pcm, "low_gain")
    assert len(low_gain) == len(test_pcm)

    clipped = apply_acoustic_stress(test_pcm, "clipping")
    assert len(clipped) == len(test_pcm)


def test_parakeet_eval_profile_integrity():
    """Verify Parakeet architectural evaluation profile attributes."""
    from scripts.benchmark_voice_models import VoiceBenchmarkRunner

    runner = VoiceBenchmarkRunner()
    profile = runner.generate_parakeet_eval_profile()

    assert profile["engine"] == "NVIDIA Parakeet TDT 0.6B v3"
    assert profile["architecture"]["parameters_count"] == "600 Million (-26% vs Faster-Whisper 809M)"
    assert profile["empirical_performance"]["rtf_cpu_int8"] <= 0.12
    assert profile["architecture"]["disk_footprint_mb"] <= 800
    assert "English only" in profile["empirical_performance"]["multilingual_support"]

