# Open-SWE offline replay fixture

Run from the repository root in the same environment as the CI `test` job.

```sh
python -m pip install -r requirements.txt -r .github/requirements/open-swe-ingest.txt 'pytest==8.4.1'
python -m pytest -q tests/test_open_swe_ingest.py
```

After dependency installation, the test blocks socket and DNS access and maps
the pinned dataset requests to local Parquet files built from `inputs.json`.
Each replay starts with an empty output directory.

- Four resolved, permissively licensed traces have upstream joins and
  one-line model patches. All four appear in filtered output. The test caps
  curation at two per language, so the `py` row stays filtered only.
- The explicit PR URL for `py` identifies the repo after a rename. The
  other rows derive their PR URLs from the upstream repo and instance ID.
  The eval row has an older instance-ID stem than its upstream repo.
- `unresolved` shares the join and license of `py` and is dropped at filtering.
- Verified lists `fixture/rs` and Lite lists `Fixture/LITE`. Both matched
  repos go to `eval_only_swebench`. Lite lists a different PR from the one ingested for its repo,
  so only the Verified row contributes an instance-level overlap. The first eight SHA-256 hex digits of
  `fixture/py` and `fixture/eval-8`, taken modulo five, put them in `train`
  and `eval`, respectively.

The expected JSONL files are derived from the synthetic rows and the output
schema independently of the ingestion script. The sidecar includes the base
commit and normalized timestamp. The pinned split digests hash the UTF-8 repo
names in reported order, each followed by a newline. An empty bucket hashes
zero bytes.
