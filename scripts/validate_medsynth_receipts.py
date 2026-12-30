#!/usr/bin/env python3
"""Report offline MedSynth Hyperagent lineage without emitting draft content."""

import argparse
from pathlib import Path

from lib.hermes_normalize import canonical_dumps
from lib.medsynth_receipts import verify_exchange


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exchange", type=Path, required=True)
    parser.add_argument("--batch-manifest", type=Path, required=True)
    args = parser.parse_args()
    report = verify_exchange(args.exchange, args.batch_manifest)
    print(canonical_dumps(report))
    return int(report["status"] == "refused")


if __name__ == "__main__":
    raise SystemExit(main())
