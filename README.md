# safetrim

[한국어 문서 (Korean)](README.ko.md)

**Make a packaged Python app smaller. safetrim removes files the app does not use, runs the app, and puts back what turned out to be needed.**

Works on PyInstaller `--onedir` folders, virtual environments, and folders of installed packages (AWS Lambda, `pip install --target`). No dependencies.

```
pip install safetrim
safetrim trim .venv -o .venv-slim --check "{python} smoke.py"
```

```
copying 184 MB (5472 files, venv)
untouched: {python} smoke.py -> exit code 0 (0.97s)
run 1: without 114 MB -> ok
...
184 MB -> 69.5 MB  (-62%, 5472 -> 1271 files, 3 runs, 6s)
removed:
   27.1 MB  fontTools
   23.0 MB  matplotlib
   14.7 MB  pandas  (part of it)
```

Or use the window (English and Korean):

```
safetrim gui
```

![The safetrim window](https://raw.githubusercontent.com/sjw0328/safetrim/main/docs/window.png)

The original folder is not modified. Removed files are kept next to the result and can be restored.

## What to expect

| Folder | Check | `balanced` | `max` |
|---|---|---|---|
| venv: pandas, matplotlib, requests | a pandas script | 184 → 70 MB | 184 → 64 MB |
| Lambda folder: boto3, requests | an S3 call | 25.5 → 25.5 MB | 25.5 → 4.7 MB |
| PyInstaller, Windows: OpenCV, tkinter | open the window, close it | 180 → 155 MB | 180 → 143 MB |
| PyInstaller, Linux: PySide6, OpenCV | open the window, close it | 382 → 380 MB | 382 → 333 MB |

One run each in December 2026; the Windows app was built and run under Wine. An app that uses most of what it bundles gets little smaller.

## Tried on a reported problem

[ippontech/iroco2#313](https://github.com/ippontech/iroco2/issues/313): an AWS Lambda layer (pyarrow, pandas, numpy, botocore) of about 305 MB, over the 262.1 MB (262,144,000 bytes) unzipped limit. The author of safetrim rebuilt the layer with Python 3.11 and measured:

| Method | Size | Under the limit |
|---|---|---|
| Original | 305 MB | no |
| safetrim, `balanced` | 243.3 MB | yes |
| safetrim, `--level max` | 189.6 MB | yes |
| Without safetrim: `--no-compile` and deleting `tests/` | 233.9 MB | yes |

With each result, the project's `lambda_handler` processed small CSV and Parquet files against a local fake S3/SQS. It was not tested on AWS, and the project has not confirmed or adopted the result (as of December 27, 2026).

## Checks

A check is a command that has to keep working. **A feature that no check runs can break without being noticed**, so the result is as good as your checks. Test the result the way you test a release.

```
safetrim trim dist/MyApp -o dist/MyApp-slim                                      # starts the app, 15 seconds
safetrim trim dist/MyApp -o dist/MyApp-slim --check "dist/MyApp/MyApp --selftest"
safetrim trim .venv -o .venv-slim --check "{python} -m pytest -q" --source src
```

- `{python}` is the Python that uses the trimmed copy, `{dir}` is the copy. Paths into the original folder are redirected to the copy.
- `--check` can be repeated. A check passes with exit code 0 and no new error messages.
- `--alive 10`: for windows and servers. Still running after 10 seconds counts as working.
- `--by-hand`: starts the app for you first. Libraries that are loaded and files that are read while you use it are kept (where reading files is not recorded, usual on Windows, data files stay). The window does this by default.
- `--same-output`: the printed text has to stay the same too.

safetrim stops with an explanation when a check cannot be relied on: it fails before anything is removed, gives different results on the same files, or also passes when the folder is empty (then it is testing some other copy).

## Levels

| `--level` | Tries to remove, if the checks did not use it |
|---|---|
| `safe` | tests, docs, headers, type stubs |
| `balanced` (default) | also whole packages that nothing you use requires, and shared libraries that nothing left is linked to |
| `max` | every unused file of third-party packages |

Your own files, licenses and runtime libraries (`python3*.dll`, `vcruntime*.dll`, ...) are left alone at every level. With `--source`, packages that your code imports stay at `balanced` even if no check uses them. `--keep PATTERN` keeps more, `--also PATTERN` allows more.

## Put something back

```
safetrim restore dist/MyApp-slim cv2
safetrim restore dist/MyApp-slim "*"
```

A package given by name brings the packages it requires.

## One-file exe

Trim a `--onedir` build, then let the `.spec` file leave the same files out:

```
safetrim spec dist/MyApp-slim
```

Paste the printed lines below `a = Analysis(...)` and build again.

## Docker

```dockerfile
RUN pip install safetrim && safetrim trim /venv -o /venv-slim --check "{python} smoke.py" --source /app
# final stage
COPY --from=build /venv-slim /venv
```

Copy it to the path the environment was created at; the scripts in `bin` contain that path.

## Python

```python
import safetrim

result = safetrim.trim("dist/MyApp", "dist/MyApp-slim",
                       checks=[safetrim.Check(["dist/MyApp/MyApp"], alive=10)])
print(result.saved, result.packages_removed)
```

`safetrim trim --json` prints the same data. `safetrim scan FOLDER` shows what takes the space without running anything.

## How it works

1. Copy the folder and run the checks on the copy twice, noting which files are read (access times, Python audit events, loaded libraries).
2. Run the checks on an empty folder. They have to fail.
3. Take away what was not used and run the checks. If one fails, put back what the error names, or split the rest in half and try again.
4. Run the checks once more on the final state.

## Limits

- The window needs tkinter. Python for Windows normally includes it; on Debian and Ubuntu it is `sudo apt install python3-tk`.
- Windows often does not record file access times. For a frozen exe, unused data files are then judged by the checks alone.
- A library missing from the result can go unnoticed on a PC that has the same library installed. Try the result on another PC.
- Python modules inside a PyInstaller exe (the PYZ archive) are not trimmed. Use `--exclude-module` for those.
- macOS `.app` bundles are not supported. Other macOS folders have not been tested on a real Mac.
- Checks run your program with your rights. Whatever it does outside the folder really happens.

## License

MIT, provided "as is" without warranty; see [LICENSE](LICENSE). Test the trimmed result before you distribute it.
