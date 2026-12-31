# Changelog

## 1.1.0

- `--no-bytecode`: also leaves out `__pycache__` files whose source is there. Smaller, but imports are slower wherever Python cannot write them again.
- `--max-size SIZE` for `trim` and `scan`: exit code 3 if the folder is larger, for use in CI. `lambda` stands for the unzipped limit of AWS Lambda (262,144,000 bytes).
- `scan` shows how much of a folder is bytecode that has its source.

## 1.0.0

First release.

- `trim`, `scan`, `restore` and `spec` on the command line, and `trim()` for Python code.
- A window: `safetrim gui` or `safetrim-gui`, in English and Korean.
- `--by-hand`: use the app yourself first; what you use is kept.
