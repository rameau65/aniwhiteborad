#!/usr/bin/env python3
"""
여러 장면 병합: 각 장면의 화이트보드에 애니메이션 적용 MP4 순서대로 잘라서 하나의 완전한 영상으로 만듭니다.

시스템 우선순위 ffmpeg 무손실 접합(-c copy,다시 인코딩하지 않음); 각 조각의 크기/일관성이 없거나 누락된 인코딩
ffmpeg 언제, 다시 PyAV 패딩을 프레임별로 첫 번째 세그먼트 크기로 다시 인코딩하고 크기를 조정합니다. 한 조각이 남아있습니다.

용법:
  <ENV_PY> merge_scenes.py --inputs a.mp4 b.mp4 c.mp4 --output final.mp4
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def _ffmpeg_concat_copy(inputs: list[Path], output: Path) -> bool:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        return False
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as f:
        for p in inputs:
            f.write(f"file '{p.resolve().as_posix()}'\n")
        list_path = Path(f.name)
    try:
        res = subprocess.run(
            [ffmpeg, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
             "-i", str(list_path), "-c", "copy", str(output)],
            capture_output=True, text=True,
        )
        if res.returncode == 0:
            print(f"  ffmpeg 무손실 접합 완료: {output}")
            return True
        print(f"  [warn] ffmpeg -c copy 실패했습니다. 녹음해 보세요.: {res.stderr.strip()[:200]}")
        res = subprocess.run(
            [ffmpeg, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
             "-i", str(list_path), "-c:v", "libx264", "-crf", "20",
             "-pix_fmt", "yuv420p", "-vf", "scale='trunc(iw/2)*2':'trunc(ih/2)*2'", str(output)],
            capture_output=True, text=True,
        )
        if res.returncode == 0:
            print(f"  ffmpeg 리코딩 및 접합 완료: {output}")
            return True
        print(f"  [warn] ffmpeg 재인코딩도 실패함: {res.stderr.strip()[:200]}")
        return False
    finally:
        list_path.unlink(missing_ok=True)


def _pyav_concat(inputs: list[Path], output: Path) -> bool:
    try:
        import av
    except ImportError:
        return False
    import numpy as np  # noqa: F401
    first = av.open(str(inputs[0]))
    vs = first.streams.video[0]
    w, h = vs.codec_context.width, vs.codec_context.height
    rate = vs.average_rate
    first.close()

    out = av.open(str(output), mode="w")
    ostream = out.add_stream("h264", rate=rate)
    ostream.width, ostream.height = w, h
    ostream.pix_fmt = "yuv420p"
    ostream.options = {"crf": "24", "preset": "medium"}
    for p in inputs:
        cont = av.open(str(p))
        for frame in cont.decode(video=0):
            if frame.width != w or frame.height != h:
                frame = frame.reformat(width=w, height=h)
            for pkt in ostream.encode(frame):
                out.mux(pkt)
        cont.close()
    for pkt in ostream.encode(None):
        out.mux(pkt)
    out.close()
    print(f"  PyAV 접합 완료: {output}")
    return True


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="화이트보드 애니메이션의 여러 장면을 순서대로 병합 MP4")
    p.add_argument("--inputs", nargs="+", required=True, help="재생순서대로 MP4 목록")
    p.add_argument("--output", required=True, help="출력 경로 병합")
    args = p.parse_args(argv)

    inputs = [Path(x) for x in args.inputs]
    missing = [str(x) for x in inputs if not x.exists()]
    if missing:
        print(f"[err] 입력 파일이 누락되었습니다.: {', '.join(missing)}", file=sys.stderr)
        return 1
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)

    if _ffmpeg_concat_copy(inputs, output) or _pyav_concat(inputs, output):
        print(f"OUTPUT={output.resolve()}")
        return 0
    print("[err] 병합 실패: 시스템 없음 ffmpeg 그리고 PyAV 사용할 수 없음", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
