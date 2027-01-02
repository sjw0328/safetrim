<img src="https://raw.githubusercontent.com/sjw0328/safetrim/main/docs/banner.svg" width="100%" alt="safetrim. Smaller packaged Python apps.">

<div align="center">

**파이썬 앱 용량을 줄이는 도구입니다. 쓰지 않는 파일을 빼고, 앱을 실제로 실행해 보고, 필요했던 파일은 되돌려 놓습니다.**

만든 사람 [Juwon Seo (서주원)](https://github.com/sjw0328) · [English](https://github.com/sjw0328/safetrim/blob/main/README.md) · [Changelog](https://github.com/sjw0328/safetrim/blob/main/CHANGELOG.md)

[![PyPI](https://img.shields.io/pypi/v/safetrim?style=flat-square&color=111111)](https://pypi.org/project/safetrim/)
[![Python](https://img.shields.io/pypi/pyversions/safetrim?style=flat-square&color=111111)](https://pypi.org/project/safetrim/)
[![License: MIT](https://img.shields.io/badge/License-MIT-111111?style=flat-square)](https://github.com/sjw0328/safetrim/blob/main/LICENSE)
[![Ask DeepWiki](https://deepwiki.com/badge.svg)](https://deepwiki.com/sjw0328/safetrim)

</div>

<table>
<tr>
<td width="250" align="center"><h3>184 → 70 MB</h3>venv 예시</td>
<td width="250" align="center"><h3>0개</h3>의존성</td>
<td width="250" align="center"><h3>3단계</h3>제거 수준</td>
<td width="250" align="center"><h3>한/영</h3>창(GUI)</td>
</tr>
</table>

PyInstaller `--onedir` 폴더, 가상환경, 패키지 폴더(AWS Lambda, `pip install --target`)에 쓸 수 있습니다. 다른 패키지에 의존하지 않습니다.

```
pip install safetrim
safetrim trim dist\MyApp -o dist\MyApp-slim
```

창으로 쓰려면 이렇게 엽니다. exe를 고르고 버튼을 누르면 됩니다.

```
safetrim gui
```

![safetrim 창](https://raw.githubusercontent.com/sjw0328/safetrim/main/docs/window-ko.png)

원본 폴더는 수정하지 않습니다. 뺀 파일은 결과 폴더 옆 `MyApp-slim.removed`에 남아 있어서 되돌릴 수 있습니다.

## 측정 결과

<table>
<tr>
<th width="250" align="left">폴더</th>
<th width="250" align="left">확인한 동작</th>
<th width="250" align="left"><code>balanced</code></th>
<th width="250" align="left"><code>max</code></th>
</tr>
<tr><td>가상환경: pandas, matplotlib, requests</td><td>pandas 스크립트</td><td>184 → 70 MB</td><td>184 → 64 MB</td></tr>
<tr><td>Lambda 폴더: boto3, requests</td><td>S3 호출</td><td>25.5 → 25.5 MB</td><td>25.5 → 4.7 MB</td></tr>
<tr><td>PyInstaller(Windows): OpenCV, tkinter</td><td>창을 열고 닫기</td><td>180 → 155 MB</td><td>180 → 143 MB</td></tr>
<tr><td>PyInstaller(Linux): PySide6, OpenCV</td><td>창을 열고 닫기</td><td>382 → 380 MB</td><td>382 → 333 MB</td></tr>
</table>

2026년 12월에 한 번씩 잰 값이고, Windows 앱은 Wine에서 빌드하고 실행했습니다. 넣은 라이브러리를 대부분 쓰는 앱은 거의 줄지 않습니다.

## 실제 제보에 적용해 본 결과

[ippontech/iroco2#313](https://github.com/ippontech/iroco2/issues/313): AWS Lambda 레이어(pyarrow, pandas, numpy, botocore)가 약 305MB라서 압축 해제 한도 262.1MB(262,144,000바이트)를 넘는다는 제보입니다. safetrim 제작자가 파이썬 3.11로 레이어를 다시 만들어 측정했습니다.

<table>
<tr>
<th width="250" align="left">방법</th>
<th width="500" align="left">크기</th>
<th width="250" align="left">한도 이내</th>
</tr>
<tr><td>원본</td><td>305MB</td><td>아니요</td></tr>
<tr><td>safetrim <code>balanced</code></td><td>243.3MB</td><td>예</td></tr>
<tr><td>safetrim <code>--level max</code></td><td>189.6MB</td><td>예</td></tr>
<tr><td>safetrim 없이: <code>--no-compile</code> + <code>tests/</code> 삭제</td><td>233.9MB</td><td>예</td></tr>
</table>

각 결과물로 해당 프로젝트의 `lambda_handler`가 로컬 가짜 S3/SQS에서 작은 CSV·Parquet 파일을 처리하는 것을 확인했습니다. AWS에서는 시험하지 않았고, 해당 프로젝트가 결과를 확인하거나 채택한 것은 아닙니다(2026년 12월 27일 기준).

## 확인 명령(check)

앱이 여전히 되는지 판단할 명령입니다. **확인 명령이 실행하지 않은 기능은 망가져도 알 수 없습니다.** 결과물은 배포 전에 직접 테스트해 주세요.

```
safetrim trim dist\MyApp -o dist\MyApp-slim --check "dist\MyApp\MyApp.exe --selftest"
safetrim trim .venv -o .venv-slim --check "{python} -m pytest -q" --source src
```

- `{python}`은 줄인 사본을 쓰는 파이썬, `{dir}`은 사본 폴더입니다.
- `--check`는 여러 번 쓸 수 있습니다.
- `--alive 10`: 창이나 서버처럼 계속 켜져 있는 프로그램용입니다. 10초 뒤에도 켜져 있으면 정상으로 봅니다.
- `--by-hand`: 시작할 때 앱을 켜 줍니다. 직접 쓰는 동안 불러온 라이브러리와 읽은 파일은 남깁니다(Windows처럼 읽은 기록이 남지 않는 곳에서는 데이터 파일을 그대로 둡니다). 창에서는 기본으로 켜져 있습니다.
- `--same-output`: 출력 내용까지 같아야 합니다.

확인 명령을 믿을 수 없으면 이유를 알려 주고 멈춥니다. 빼기 전부터 실패하거나, 돌릴 때마다 결과가 다르거나, 폴더가 비어 있어도 통과하는 경우입니다.

## 단계(level)

<table>
<tr>
<th width="300" align="left"><code>--level</code></th>
<th width="700" align="left">확인 명령이 쓰지 않았을 때 빼 보는 것</th>
</tr>
<tr><td><code>safe</code></td><td>테스트, 문서, 헤더, 타입 스텁</td></tr>
<tr><td><code>balanced</code> (기본)</td><td>위 항목 + 쓰는 것들이 요구하지 않는 패키지, 연결된 곳이 없는 라이브러리</td></tr>
<tr><td><code>max</code></td><td>외부 패키지의 쓰지 않은 파일 전부</td></tr>
</table>

직접 만든 파일, 라이선스 파일, 런타임 DLL은 모든 단계에서 그대로 둡니다. `--source`로 소스 폴더를 알려 주면 코드가 import하는 패키지는 `balanced`에서 남깁니다.

## 바이트코드 제외와 용량 제한

```
safetrim trim build\lambda -o build\lambda-slim --check "{python} smoke.py" --no-bytecode --max-size lambda
```

- `--no-bytecode`: 소스가 함께 있는 `__pycache__` 파일도 뺍니다. 가상환경 하나(pandas, matplotlib, requests)에서 결과가 85.0MB에서 71.9MB로 줄었고, 이 파일을 다시 만들 수 없는 조건에서 pandas 스크립트 실행은 약 0.3초에서 1.2초로 느려졌습니다. AWS Lambda에서는 콜드 스타트가 느려질 수 있습니다.
- `--max-size 250MB`: 결과가 이보다 크면 종료 코드 3으로 끝나서 CI를 멈추는 데 쓸 수 있습니다. 결과물은 남습니다. `lambda`는 AWS Lambda의 압축 해제 한도(262,144,000바이트)이고, 이 한도는 함수와 레이어를 합친 크기입니다.
- `safetrim scan 폴더 --max-size 250MB`: 아무것도 실행하지 않고 크기만 확인합니다.

## 더 보기

<details>
<summary><b>되돌리기</b></summary>
<br>

```
safetrim restore dist\MyApp-slim cv2
safetrim restore dist\MyApp-slim "*"
```

패키지 이름으로 되돌리면 그 패키지에 필요한 패키지도 같이 돌아옵니다.

</details>

<details>
<summary><b>단일 exe(--onefile)</b></summary>
<br>

`--onedir`로 빌드해서 줄인 다음, 아래 명령이 출력하는 내용을 `.spec` 파일의 `a = Analysis(...)` 아래에 붙여 넣고 다시 빌드합니다.

```
safetrim spec dist\MyApp-slim
```

</details>

## 한계

- 창을 열려면 tkinter가 필요합니다. Windows용 파이썬에는 보통 들어 있습니다.
- Windows는 파일을 읽은 시각을 기록하지 않는 경우가 많습니다. 이때 exe의 데이터 파일은 확인 명령 결과로만 판단합니다.
- 같은 라이브러리가 이미 깔린 PC에서는 빠진 것을 모를 수 있습니다. 다른 PC에서도 실행해 보세요.
- PyInstaller exe 안에 묶인 파이썬 모듈(PYZ)은 줄이지 않습니다. `--exclude-module`을 쓰세요.
- macOS `.app`은 지원하지 않습니다. 그 밖의 macOS 폴더는 실제 맥에서 테스트하지 못했습니다.
- 확인 명령은 실제로 프로그램을 실행합니다. 폴더 밖에서 하는 일은 그대로 반영됩니다.

## 라이선스

MIT. 보증 없이 있는 그대로(AS IS) 제공합니다. 자세한 내용은 [LICENSE](LICENSE)를 보세요.
