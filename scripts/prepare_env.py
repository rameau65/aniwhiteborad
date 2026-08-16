#!/usr/bin/env python3
"""
스트리밍 필기 애니메이션 - 환경 부팅 스크립트

책임:
  1. 존재하다 skill 디렉터리 아래에 격리 만들기 Python 가상 환경(이미 존재하는 경우 재사용)
  2. 작업에 필요한 타사 라이브러리를 가져올 수 있는지 확인
  3. 누락된 라이브러리 자동 완성
  4. 마지막 줄 인쇄 ENV_PY=<통역사 경로>,상위 계층 호출자가 캡처할 수 있도록

용법:
  python prepare_env.py          # 구축된 환경 + 종속성 보완, 출력 ENV_PY
  python prepare_env.py --check  # 감지만 수행, 누락된 경우 0이 아닌 코드로 종료
"""
from __future__ import annotations

import os
import subprocess
import sys
import venv
from pathlib import Path

# skill 루트 디렉터리 = 이 스크립트는 두 단계 위로 올라갑니다.
SKILL_ROOT = Path(__file__).resolve().parent.parent
VENV_ROOT = SKILL_ROOT / ".venv"

# 통역사 가져오기 이름 -> pip 설치 이름
DEPS: dict[str, str] = {
    "cv2": "opencv-python",
    "numpy": "numpy",
    "av": "av",  # PyAV:순수한 pip 설치됨 H.264 코딩, 시스템 불필요 ffmpeg
    "PIL": "Pillow",  # render_annotation_preview.py 도면 영역 번호 미리보기(중국어 레이블 포함)
}


def interpreter_path() -> Path:
    """가상 환경에서 python 실행 가능 위치(크로스 플랫폼)"""
    if sys.platform.startswith("win"):
        return VENV_ROOT / "Scripts" / "python.exe"
    return VENV_ROOT / "bin" / "python"


def ensure_venv(check_only: bool) -> Path:
    py = interpreter_path()
    if VENV_ROOT.exists() and py.exists():
        print(f"[ok] 기존 가상 환경 재사용: {VENV_ROOT}")
        return py

    if check_only:
        print(f"[err] 아직 가상환경이 구축되지 않았습니다.: {VENV_ROOT}")
        sys.exit(1)

    print(f"[..] 가상 환경 만들기: {VENV_ROOT}")
    venv.create(str(VENV_ROOT), with_pip=True)
    print("[ok] 가상 환경 준비")
    return py


def can_import(py: Path, import_name: str) -> bool:
    probe = subprocess.run(
        [str(py), "-c", f"import {import_name}"],
        capture_output=True,
    )
    return probe.returncode == 0


def install(py: Path, packages: list[str]) -> bool:
    if not packages:
        return True
    print(f"[..] 종속성 설치: {', '.join(packages)}")
    res = subprocess.run(
        [str(py), "-m", "pip", "install", "--quiet", *packages],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        print(f"[err] 설치 실패:\n{res.stderr}")
        return False
    print("[ok] 종속성 설치가 완료되었습니다.")
    return True


def main() -> None:
    check_only = "--check" in sys.argv

    py = ensure_venv(check_only)

    missing: list[str] = []
    for import_name, pip_name in DEPS.items():
        if can_import(py, import_name):
            print(f"[ok] {pip_name}")
        else:
            print(f"[miss] {pip_name}")
            missing.append(pip_name)

    if missing:
        if check_only:
            print(f"\n부족 {len(missing)} 의존: {', '.join(missing)}")
            sys.exit(1)
        if not install(py, missing):
            sys.exit(1)

    # 마지막 줄: 호출자가 캡처하도록 합의된 출력
    print(f"\nENV_PY={py}")


if __name__ == "__main__":
    main()
