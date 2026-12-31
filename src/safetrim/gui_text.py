"""What the window says: ``key: (English, Korean)``."""

from __future__ import annotations

import locale
import os
import sys
from typing import Dict, Tuple

TEXT: Dict[str, Tuple[str, str]] = {
    "tagline": ("Take unused files out of a Python app. The original folder is not changed.",
                "파이썬 앱에서 안 쓰는 파일을 빼서 용량을 줄여요. 원본 폴더는 건드리지 않아요."),
    "other_language": ("한국어", "English"),
    # setup
    "folder": ("Folder to trim", "줄일 폴더"),
    "pick_exe": ("Choose exe", "exe 선택"),
    "pick_folder": ("Choose folder", "폴더 선택"),
    "folder_hint": ("An app built with PyInstaller --onedir, a virtual environment, or a folder of installed packages.",
                    "PyInstaller --onedir로 만든 앱, 가상환경(venv), 패키지 폴더를 넣을 수 있어요."),
    "reading": ("Reading the folder…", "폴더를 살펴보는 중이에요…"),
    "found": ("{kind} · {size} · {files} files", "{kind} · {size} · 파일 {files}개"),
    "kind_pyinstaller": ("PyInstaller app", "PyInstaller 앱"),
    "kind_folder": ("App folder", "앱 폴더"),
    "kind_venv": ("Virtual environment", "가상환경"),
    "kind_packages": ("Package folder", "패키지 폴더"),
    "check": ("How to tell that it still works", "제대로 되는지 확인하는 방법"),
    "check_app": ("Start the app; it works if it is still open after", "앱을 켜 보고, 이만큼 켜져 있으면 정상으로 보기"),
    "seconds": ("seconds", "초"),
    "by_hand": ("Let me use the app first. Features I use then are kept (recommended)",
                "먼저 제가 앱을 직접 써 볼게요. 그때 쓴 기능은 남겨요 (추천)"),
    "check_file": ("Run a Python file; it works if it ends without an error", "파이썬 파일을 실행해서 오류 없이 끝나면 정상으로 보기"),
    "check_command": ("My own commands, one per line", "명령을 직접 입력하기 (한 줄에 하나)"),
    "command_hint": ("{python}: the Python of the smaller copy. {dir}: the copy itself.",
                     "{python}은 줄인 사본의 파이썬, {dir}은 사본 폴더예요."),
    "warning": ("A feature that is not used during the check can break without being noticed.",
                "확인할 때 안 쓴 기능은 망가져도 알 수 없어요."),
    "level": ("How much to remove", "얼마나 줄일까요?"),
    "level_safe": ("Careful", "조심스럽게"),
    "level_safe_hint": ("Tests, docs and headers only", "테스트, 문서, 헤더만 빼요"),
    "level_balanced": ("Balanced", "적당히"),
    "level_balanced_hint": ("Also packages and libraries nothing uses", "안 쓰는 패키지와 라이브러리도 빼요"),
    "level_max": ("As much as possible", "최대한"),
    "level_max_hint": ("Every unused file; needs thorough checks", "안 쓴 파일을 다 빼요. 꼼꼼히 확인해야 해요"),
    "more": ("More settings", "자세한 설정"),
    "output": ("Save to", "저장할 곳"),
    "keep": ("Always keep", "꼭 남길 것"),
    "keep_hint": ("Package names or files, separated by commas", "패키지나 파일 이름을 쉼표로 나눠 적어요"),
    "source": ("My source code", "내 소스 폴더"),
    "source_hint": ("Packages it imports are kept (not at the last level)", "여기서 import하는 패키지는 남겨요 ('최대한'은 제외)"),
    "choose": ("Choose", "선택"),
    "start": ("Start", "줄이기 시작"),
    "open_result": ("Open an earlier result", "이전 결과 열기"),
    "ask_folder": ("Choose a folder first.", "먼저 줄일 폴더를 골라 주세요."),
    "ask_file": ("Choose the Python file to run.", "실행할 파이썬 파일을 골라 주세요."),
    "ask_command": ("Type at least one command.", "확인할 명령을 한 줄 이상 적어 주세요."),
    "ask_seconds": ("Enter the seconds as a number of 1 or more.", "초는 1 이상의 숫자로 적어 주세요."),
    "ask_quotes": ("A quotation mark in the command is not closed.", "명령에 닫히지 않은 따옴표가 있어요."),
    "ask_replace": ("{path}\n\nThere is an earlier result here. Replace it?",
                    "{path}\n\n이전에 줄인 결과가 있어요. 지우고 새로 만들까요?"),
    # at work
    "copy": ("Copying…", "복사하는 중이에요…"),
    "copy_sub": ("{size}, {files} files", "{size}, 파일 {files}개"),
    "hand": ("The app is open. Your turn!", "앱을 켰어요. 직접 써 보세요"),
    "hand_sub": ("Use the features that matter to you, then close the app or press the button.",
                 "평소에 쓰는 기능을 하나씩 눌러 본 다음, 앱을 닫거나 아래 버튼을 눌러 주세요."),
    "hand_done": ("I am done", "다 써 봤어요"),
    "untouched": ("Running it with all files…", "아무것도 안 뺀 상태로 실행해 보는 중이에요…"),
    "counter": ("Making sure that the check notices missing files…", "파일이 빠지면 알아챌 수 있는지 보는 중이에요…"),
    "search": ("Unused: {size}. Trying without it…", "안 쓴 파일 {size}를 찾았어요. 빼 볼게요…"),
    "run": ("Running without {size}…", "{size} 빼고 실행해 보는 중이에요…"),
    "run_sub": ("Run {run}", "{run}번째 실행"),
    "ran_ok": ("Works without {size}", "{size} 빼도 잘 돼요"),
    "ran_bad": ("Something in these {size} is needed, putting it back", "{size} 중에 필요한 파일이 있어서 되돌려요"),
    "on_off": ("The app opens and closes several times. That is the check, not a crash.",
               "앱이 여러 번 켜졌다 꺼져요. 확인하느라 일부러 끄는 거라 고장이 아니에요."),
    "stop": ("Stop", "멈추기"),
    "stopping": ("Stopping…", "멈추는 중이에요…"),
    "ask_quit": ("Stop and close? The unfinished copy is deleted.", "멈추고 닫을까요? 만들던 사본은 지워져요."),
    # result
    "saved": ("{size} smaller ({percent}%)", "{size} 줄었어요 ({percent}%)"),
    "saved_nothing": ("There was nothing to remove", "뺄 만한 파일이 없었어요"),
    "saved_nothing_sub": ("What the check did not use may still be needed. The next level removes more.",
                          "안 쓴 것처럼 보여도 필요할 수 있는 파일은 남겼어요. 한 단계 높이면 더 줄어들 수 있어요."),
    "test_it": ("Try every feature once before you give it to others.", "배포하기 전에 기능을 한 번씩 눌러 보세요."),
    "removed": ("Removed", "뺀 파일"),
    "removed_hint": ("If something does not work, select it here and put it back.",
                     "안 되는 기능이 있으면 여기서 골라 되돌리세요."),
    "column_name": ("Name", "이름"),
    "column_size": ("Size", "크기"),
    "restore": ("Put back", "되돌리기"),
    "restore_none": ("Select something in the list first.", "먼저 목록에서 되돌릴 것을 골라 주세요."),
    "restored": ("{files} files put back. Now {size}.", "파일 {files}개를 되돌렸어요. 지금은 {size}예요."),
    "run_app": ("Start the app", "앱 켜 보기"),
    "open_folder": ("Open folder", "폴더 열기"),
    "copy_spec": ("Copy .spec lines", ".spec 내용 복사"),
    "spec_copied": ("Copied. Paste it below a = Analysis(...) in the .spec file and build again.",
                    "복사했어요. .spec 파일의 a = Analysis(...) 아래에 붙여 넣고 다시 빌드하세요."),
    "again": ("Back to start", "처음으로"),
    "back": ("Back", "돌아가기"),
    "failed": ("It stopped here", "여기서 멈췄어요"),
    "nothing_left": ("Your original is as it was, and the unfinished copy was deleted.",
                     "원본은 그대로고, 만들던 사본은 지웠어요."),
    # errors, by code
    "error_stopped": ("Stopped.", "멈췄어요."),
    "error_not-a-folder": ("This is not a folder.", "폴더가 아니에요."),
    "error_one-file": ("A one-file exe cannot be trimmed. Build it with --onedir and choose the exe in that folder.",
                       "단일 exe는 바로 줄일 수 없어요. --onedir로 빌드한 다음 그 폴더 안의 exe를 골라 주세요."),
    "error_app-bundle": ("macOS .app bundles are not supported.", "macOS .app은 지원하지 않아요."),
    "error_no-packages": ("This virtual environment has no packages folder.", "가상환경인데 패키지 폴더가 없어요."),
    "error_output-inside": ("Save the result outside the folder to trim.", "결과는 줄일 폴더 바깥에 저장해 주세요."),
    "error_output-ours": ("There is an earlier result in this place.", "이전에 줄인 결과가 이미 있어요."),
    "error_output-exists": ("The place to save to already exists. Choose a new folder name.",
                            "저장할 곳에 이미 다른 폴더가 있어요. 새 이름을 적어 주세요."),
    "error_no-python": ("This virtual environment has no Python.", "가상환경 안에 파이썬이 없어요."),
    "error_no-clean-python": ("Could not prepare a Python for the check.", "확인에 쓸 파이썬을 준비하지 못했어요."),
    "error_no-source": ("The source code folder does not exist.", "적어 준 소스 폴더가 없어요."),
    "error_no-program": ("There is no app exe in this folder.", "이 폴더에는 앱 exe가 없어요."),
    "error_no-check": ("Say how to check that it works.", "제대로 되는지 확인할 방법을 정해 주세요."),
    "error_no-result": ("This is not a result of safetrim.", "safetrim으로 줄인 폴더가 아니에요."),
    "error_not-frozen": ("This was not a PyInstaller folder.", "PyInstaller 앱이 아니에요."),
    "error_check-fails": ("The check already fails before anything is removed. Fix that first.",
                          "아무것도 빼기 전인데 확인이 실패했어요. 이 문제부터 고쳐 주세요."),
    "error_check-varies": ("The check gives different results with the same files, so it cannot be relied on.",
                           "같은 파일인데 실행할 때마다 결과가 달라서 확인을 믿을 수 없어요."),
    "error_check-unrelated": ("The check also passes when the folder is empty: it is using another copy. "
                              "Start the command with {python} or use {dir}.",
                              "폴더가 비어 있어도 확인이 통과해요. 다른 곳의 파일을 쓰고 있다는 뜻이에요. "
                              "명령을 {python}으로 시작하거나 {dir}을 써 주세요."),
    "error_result-varies": ("The result worked once and then failed, so the check cannot be relied on.",
                            "줄인 결과가 한 번은 됐다가 다시 하니 실패했어요. 확인을 믿을 수 없어서 멈췄어요."),
    "error_unexpected": ("An unexpected error.", "예상하지 못한 오류예요."),
    # notes, by code
    "note_no-bytecode": ("Python bytecode (__pycache__) was left out, so starting can take longer.",
                         "파이썬 바이트코드(__pycache__)를 뺐어요. 시작이 느려질 수 있어요."),
    "note_start-only": ("Only the start of the app was checked.", "앱이 켜지는지만 확인했어요."),
    "note_max-runs": ("Stopped searching after {detail} runs.", "{detail}번 실행하고 찾기를 마쳤어요."),
    "note_wrote": ("The app wrote to its folder ({detail}). That was undone.", "앱이 폴더 안에 쓴 파일({detail})은 원래대로 돌려놨어요."),
    "note_blind": ("This drive does not record when files are read. Data files were judged by the check alone.",
                   "이 드라이브는 파일을 읽은 기록이 안 남아서, 데이터 파일은 실행 결과로만 판단했어요."),
    "note_blind-kept": ("This drive does not record when files are read, so data files stay and only libraries were removed.",
                        "이 드라이브는 파일을 읽은 기록이 안 남아서, 데이터 파일은 남기고 라이브러리만 뺐어요."),
    "note_kept": ("Not used in the check, but your code or another package needs it, so it stays: {detail}",
                  "확인할 때 안 썼지만 코드나 다른 패키지에 필요해서 남겼어요: {detail}"),
    "note_system-packages": ("This environment also uses the system's packages, which can hide a missing file.",
                             "이 가상환경은 시스템 패키지도 같이 써요. 그래서 빠진 파일을 못 알아챌 수 있어요."),
    "note_no-records": ("There are no install records, so only little can be removed here.",
                        "패키지 설치 기록이 없어서 뺄 수 있는 게 거의 없어요."),
}


def system_language() -> int:
    """1 for Korean, 0 for everything else. ``SAFETRIM_LANG=en|ko`` decides if set."""
    asked = os.environ.get("SAFETRIM_LANG", "").lower()
    if asked:
        return int(asked.startswith("ko"))
    if os.name == "nt":
        import ctypes

        return int(ctypes.WinDLL("kernel32").GetUserDefaultUILanguage() & 0x3FF == 0x12)
    if sys.platform == "darwin":
        import subprocess

        try:
            said = subprocess.run(["defaults", "read", "-g", "AppleLanguages"], stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, timeout=5).stdout.decode("utf-8", "replace")
            return int(said.strip(' (\n"').startswith("ko"))
        except (OSError, subprocess.SubprocessError):
            pass
    name = os.environ.get("LC_ALL") or os.environ.get("LC_MESSAGES") or os.environ.get("LANG") or locale.getlocale()[0]
    return int((name or "").lower().startswith("ko"))
