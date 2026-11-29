#!/usr/bin/env python3
"""Optional, local cl100k_base encoder for run.py's --tokenizer protocol."""

import hashlib
import json
import os
import sys
from pathlib import Path

import tiktoken

URL = "https://openaipublic.blob.core.windows.net/encodings/cl100k_base.tiktoken"
SHA256 = "223921b76ee99bde995b7ff738513eef100fb51d18c93597a113bcffe865b2a7"


def main():
    cache_dir = os.environ.get("TIKTOKEN_CACHE_DIR")
    if not cache_dir:
        sys.exit("Set TIKTOKEN_CACHE_DIR to the prepared local cache (see docs/benchmark.md).")
    vocab = Path(cache_dir) / hashlib.sha1(URL.encode("ascii")).hexdigest()
    if not vocab.is_file() or hashlib.sha256(vocab.read_bytes()).hexdigest() != SHA256:
        sys.exit("Prepare the official cl100k_base vocabulary as described in docs/benchmark.md.")
    encoder = tiktoken.get_encoding("cl100k_base")
    messages = json.load(sys.stdin)
    print(json.dumps([len(encoder.encode_ordinary(message)) for message in messages]))


if __name__ == "__main__":
    main()
