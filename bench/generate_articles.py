#!/usr/bin/env python3
"""Generate a synthetic article list for the throughput benchmark.

Codes look like the real samples in examples/articles.txt (mix of digits and
uppercase letters, 9-12 chars) but are otherwise arbitrary — the mock server
does not need real Avito part numbers to exercise the parsing pipeline.
"""
from __future__ import annotations

import argparse
import random
import string


def make_article(rng: random.Random) -> str:
    length = rng.choice([9, 10, 11, 12])
    chars = []
    for _ in range(length):
        if rng.random() < 0.75:
            chars.append(rng.choice(string.digits))
        else:
            chars.append(rng.choice(string.ascii_uppercase))
    # keep it looking like a part number: start with a digit
    if not chars[0].isdigit():
        chars[0] = rng.choice(string.digits)
    return "".join(chars)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, default=3500)
    parser.add_argument("--output", default="bench/articles_3500.txt")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    rng = random.Random(args.seed)
    seen: set[str] = set()
    articles: list[str] = []
    while len(articles) < args.count:
        code = make_article(rng)
        if code in seen:
            continue
        seen.add(code)
        articles.append(code)

    with open(args.output, "w", encoding="utf-8") as fh:
        fh.write("\n".join(articles) + "\n")
    print(f"Written {len(articles)} articles to {args.output}")


if __name__ == "__main__":
    main()
