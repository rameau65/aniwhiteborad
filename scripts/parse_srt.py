#!/usr/bin/env python3
"""
SRT 분석하다 + 스토리보드 제안

묶음 .srt 자막은 구조화된 자막 스트립으로 구문 분석되고 "각 막"을 클릭합니다. 25-35 자막 추천드립니다
장면을 그룹화하고 각 장면의 시작 및 종료 시간과 총 지속 시간을 제공합니다(→ sceneDurationMs)그리고 텍스트.

목적: 같이 srt-whiteboard-animation 워크플로 섹션 1 단계 입력 기준——
내러티브 이벤트를 읽고, 일러스트레이션 전략을 계획하고, 각 이미지에 대한 라벨링을 결정합니다. sceneDurationMs.

용법:
  python parse_srt.py <부제.srt> [--target-sec 30] [--min-sec 25] [--max-sec 35]

산출:JSON(stdout),전지:
  cues    각 자막: {index, startMs, endMs, durMs, text}
  scenes  제안된 시나리오: {sceneIndex, startMs, endMs, sceneDurationMs, cueRange, text}
기준 stderr 직접 읽을 수 있도록 사람이 읽을 수 있는 요약을 인쇄합니다.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

_TIME = re.compile(r"(\d+):(\d{2}):(\d{2})[,.](\d{1,3})")


def _to_ms(h: str, m: str, s: str, ms: str) -> int:
    return ((int(h) * 60 + int(m)) * 60 + int(s)) * 1000 + int(ms.ljust(3, "0"))


def parse_srt(text: str) -> list[dict]:
    """묶음 SRT 텍스트는 자막 스트립 목록으로 구문 분석됩니다. 추가 빈 줄을 허용하고,BOM、콤마/도트 밀리초로 구분됩니다."""
    text = text.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n")
    blocks = re.split(r"\n\s*\n", text.strip())
    cues: list[dict] = []
    for block in blocks:
        lines = [ln for ln in block.split("\n") if ln.strip() != ""]
        if not lines:
            continue
        # 타임라인이 포함된 행 찾기
        time_line_idx = next((i for i, ln in enumerate(lines) if "-->" in ln), None)
        if time_line_idx is None:
            continue
        times = _TIME.findall(lines[time_line_idx])
        if len(times) < 2:
            continue
        start = _to_ms(*times[0])
        end = _to_ms(*times[1])
        body = " ".join(lines[time_line_idx + 1:]).strip()
        cues.append({
            "index": len(cues) + 1,
            "startMs": start,
            "endMs": end,
            "durMs": max(0, end - start),
            "text": body,
        })
    return cues


def group_scenes(cues: list[dict], target_sec: float, min_sec: float, max_sec: float) -> list[dict]:
    """
    연속된 자막을 대상 지속 시간별로 장면으로 클러스터링: 누적 target 근처에서 장면이 중단되고,
    그러나 그 이상은 아니다 min、다음보다 크지 않음 max(초과하다 max 강제 커튼 브레이크).
    """
    scenes: list[dict] = []
    bucket: list[dict] = []
    target_ms, min_ms, max_ms = target_sec * 1000, min_sec * 1000, max_sec * 1000

    def flush() -> None:
        if not bucket:
            return
        start = bucket[0]["startMs"]
        end = bucket[-1]["endMs"]
        scenes.append({
            "sceneIndex": len(scenes) + 1,
            "startMs": start,
            "endMs": end,
            "sceneDurationMs": max(0, end - start),
            "cueRange": [bucket[0]["index"], bucket[-1]["index"]],
            "text": " ".join(c["text"] for c in bucket).strip(),
        })
        bucket.clear()

    for cue in cues:
        # 이것을 현재 장면에 통합하면 max,커튼을 먼저 부수세요(너무 긴 커튼을 피하기 위해)
        if bucket:
            span_with = cue["endMs"] - bucket[0]["startMs"]
            if span_with > max_ms:
                flush()
        bucket.append(cue)
        span = bucket[-1]["endMs"] - bucket[0]["startMs"]
        # 목표를 달성하고 그 이상 min 커튼이 잘려있어요
        if span >= target_ms and span >= min_ms:
            flush()
    flush()
    return scenes


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="SRT 분석하다 + 스토리보드 제안")
    p.add_argument("srt", help="자막 파일 경로 (.srt)")
    p.add_argument("--target-sec", type=float, default=30.0, help="액트당 목표 보컬 초(기본값) 30)")
    p.add_argument("--min-sec", type=float, default=25.0, help="행위당 최소 초(기본값) 25)")
    p.add_argument("--max-sec", type=float, default=35.0, help="행위당 최대 시간(초)(기본값 35)")
    args = p.parse_args(argv)

    try:
        raw = Path(args.srt).read_text(encoding="utf-8-sig")
    except OSError as e:
        print(f"[err] 자막을 읽을 수 없습니다: {e}", file=sys.stderr)
        return 1

    cues = parse_srt(raw)
    if not cues:
        print("[err] 자막 스트립이 구문 분석되지 않았습니다. 확인하세요. SRT 체재", file=sys.stderr)
        return 1
    scenes = group_scenes(cues, args.target_sec, args.min_sec, args.max_sec)

    total_ms = cues[-1]["endMs"] - cues[0]["startMs"]
    print(f"자막 스트립: {len(cues)}  총 기간: {total_ms/1000:.1f}s  제안된 시나리오: {len(scenes)}", file=sys.stderr)
    for s in scenes:
        print(f"  화면{s['sceneIndex']:>2}  {s['startMs']/1000:6.1f}-{s['endMs']/1000:6.1f}s "
              f"({s['sceneDurationMs']/1000:4.1f}s, 부제{s['cueRange'][0]}-{s['cueRange'][1]}): "
              f"{s['text'][:40]}", file=sys.stderr)

    json.dump({"cues": cues, "scenes": scenes}, sys.stdout, ensure_ascii=False, indent=2)
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
