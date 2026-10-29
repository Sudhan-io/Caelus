"""Incremental sentence splitter for real-time streaming TTS synthesis."""

import re
from typing import List

# Common English abbreviations that shouldn't trigger sentence splitting
COMMON_ABBREVIATIONS = {
    "mr", "mrs", "ms", "dr", "prof", "sr", "jr", "vs", "etc", "eg", "ie", "al", "fig",
}


class SentenceSplitter:
    """Buffers streaming token deltas and yields complete sentences."""

    def __init__(self):
        self._buffer = ""

    def feed(self, text_chunk: str) -> List[str]:
        """Appends text chunk and returns list of completed sentences."""
        self._buffer += text_chunk
        sentences = []

        while True:
            match = re.search(r'([.!?]+)(\s+|$)', self._buffer)
            if not match:
                break

            candidate = self._buffer[:match.end(1)].strip()
            words = candidate.split()
            last_token = words[-1].rstrip(".!?").lower() if words else ""

            if last_token in COMMON_ABBREVIATIONS:
                after_abbr = self._buffer[match.end(1):]
                next_match = re.search(r'([.!?]+)(\s+|$)', after_abbr)
                if not next_match:
                    break
                actual_end = match.end(1) + next_match.end(1)
                candidate = self._buffer[:actual_end].strip()
                slice_end = match.end(1) + next_match.end()
            else:
                slice_end = match.end()

            if candidate:
                sentences.append(candidate)
            self._buffer = self._buffer[slice_end:]

        return sentences

    def flush(self) -> List[str]:
        """Flushes remaining text in buffer when stream ends."""
        remaining = self._buffer.strip()
        self._buffer = ""
        if remaining:
            return [remaining]
        return []
