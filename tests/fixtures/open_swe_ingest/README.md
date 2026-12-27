# Open-SWE offline replay fixture

Run from the repository root in the same environment as the CI `test` job.

```sh
python -m pip install -r requirements.txt -r .github/requirements/open-swe-ingest.txt 'pytest==8.4.1'
python -m pytest -q tests/test_open_swe_ingest.py
```

After dependency installation, the test blocks socket and DNS access and maps
the pinned dataset requests to local Parquet files built from `inputs.json`.
Each replay starts with an empty output directory.

- `py` and `rs` are resolved, permissively licensed traces with upstream joins
  and one-line model patches. Both enter the curated output.
- `unresolved` has the same join and license as `py` but is dropped at filtering.
- Verified lists `fixture/rs`, so it goes to `eval_only_swebench`. Lite lists an
  unrelated repo. The first eight hex digits of SHA-256 of `fixture/py`, taken
  modulo five, put it in `train`. The `eval` bucket is empty.

The expected JSONL files are derived from the synthetic rows and the output
schema independently of the ingestion script. The sidecar includes the base
commit and normalized timestamp. The pinned split digests hash the UTF-8 repo
names in reported order, each followed by a newline. An empty bucket hashes
zero bytes.
