# Contributing

Use Python 3.10+ on Linux or macOS. No runtime third-party dependencies.

```sh
python -m pip install -e .
python -m unittest discover -s tests -v
bash examples/demo.sh
python -m residency benchmark
```

Open an issue with the OS, Python version, filesystem and minimal reproduction.
Never attach personal app data, vault manifests containing private paths, or
credentials. Keep testing inside temporary managed directories.

For policy changes, compare against all existing policies on identical
traces and report both hit rate and transfer volume, including regressions.
For filesystem changes, add failure-path and integrity tests; avoid modifying
the unregistered source directory or discarding the only verified copy.

Pull requests and small reproducible examples are welcome.

## Engineering and research standards

These rules apply to all contributions. The dataset and experimental rules apply whenever work involves data, evaluation, or performance claims.

- Version datasets before running experiments.
- Separate tuning and evaluation data.
- Establish a baseline before claiming improvements.
- Preserve previous results, including failures.
- Write regression tests.
- Commit one logical change at a time.
- Document limitations honestly.

Before submitting work, record the dataset version or revision, split and baseline used, relevant configuration, test commands and results, and any known limitations. Mark unrun tests and unavailable data explicitly; do not invent results. Avoid committing private data or credentials, and follow the project's existing privacy and licensing requirements.
