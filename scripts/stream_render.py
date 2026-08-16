#!/usr/bin/env python3
"""
스트리밍 필기 애니메이션 - 단일 이미지 렌더링 입구

컬러 사진을 "펜촉이 연속적인 궤적을 따라 미끄러지며 이동하면서 잉크를 떨어뜨리는" 화이트보드 애니메이션으로 렌더링합니다.
전체 프로세스는 세 가지 단락으로 나뉩니다.
  글쓰기 시작(ink)   펜촉은 잉크의 흐름을 따라 검은 선을 그어 놓는다.
  색상 추가(color) 같은 궤적을 되돌아보면 펜촉이 원래의 색으로 바뀌어 그림을 빛나게 한다
  시선(gaze)  펜을 닫은 후 잠시 멈추면 완전한 원본 이미지가 표시됩니다.

"프레임별 점프" 방법과 다릅니다. 이 렌더러는 그리기 순서를 펜촉의 이동 폴리라인으로 간주합니다.
인접한 드롭 포인트 사이에 보간이 이루어지며, 잉크 브러시가 펜촉과 함께 미끄러지면서 연속적으로 잉크를 떨어뜨려 일관된 필기 흐름을 형성합니다.
"""
from __future__ import annotations

import argparse
import datetime
import math
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

import cv2
import numpy as np

# ──────────────────────────────────────────────────────────────
# 자원 포지셔닝
# ──────────────────────────────────────────────────────────────
_SCRIPT_DIR = Path(__file__).resolve().parent
_ASSETS_DIR = _SCRIPT_DIR.parent / "assets"
DEFAULT_HAND_PNG = _ASSETS_DIR / "drawing-hand.png"


def _imread_any(path: str | Path, flags: int = cv2.IMREAD_COLOR) -> np.ndarray | None:
    """
    중국어와 호환되는 그림 읽기/공간 등 ASCII 성격 Windows 길.
    먼저 사용하세요 np.fromfile 바이트를 읽은 다음 넘겨주세요. cv2.imdecode 디코딩,
    우회로 cv2.imread 옳든 그르든 ASCII 경로 호환성 문제.
    """
    raw = np.fromfile(str(path), dtype=np.uint8)
    if raw.size == 0:
        return None
    return cv2.imdecode(raw, flags)


# ──────────────────────────────────────────────────────────────
# 중앙 집중식 렌더링 매개변수
# ──────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Config:
    fps: int = 60                  # 고주파 출력으로 펜촉의 움직임을 연속 쓰기에 더욱 가깝게 만듭니다.
    grid_edge: int = 10            # 더 작은 그리드는 선 그리기에 나타나는 블록성을 줄입니다.
    sample_step: int = 2           # 펜촉 궤적의 픽셀 샘플링 간격
    cap_long_edge: int = 1080      # 그래프의 긴 변의 상한을 입력하세요.
    brush_radius: int = 40         # 색상 스테이지 원형 잉크 브러시 반경 추가
    ink_weight: int = 2            # 라인 아트 세그먼트 가중치: 필기를 관찰하는 데 더 많은 시간을 허용합니다.
    color_weight: int = 1          # 색상 세그먼트 가중치 추가
    gaze_seconds: float = 3.0      # 시선 세그먼트 기본 초
    ink_threshold: int = 10        # 이 값 아래의 픽셀 회색조는 "잉크"로 간주됩니다.
    ink_reveal_radius: int = 4     # 펜촉의 각 궤적을 통해 선 그리기의 반경을 알 수 있습니다.
    target_hand_height: int = 493  # 크기 조정 후 손 재질의 목표 높이(누름 1080p 조정)
    # 머티리얼에서 펜촉의 정규화된 좌표(0..1),잉크 드롭 포인트가 정렬되는 재질의 픽셀을 결정합니다.
    # 내장 drawing-hand.png 자른 후 펜촉이 이미지의 왼쪽 상단에 떨어지므로 앵커 포인트는 (0, 0).
    # 여기에 설명된 것은 손 이미지의 윤곽선이 아닌 떨어지는 잉크의 실제 접촉점입니다.
    tip_anchor_x: float = 0.0
    tip_anchor_y: float = 0.0
    canvas_hex: str = "#F6F1E3"    # 캔버스 배경색
    match_bg: bool = True          # 원본 이미지의 배경을 캔버스의 배경색으로 염색하여 브러시 스트로크를 만듭니다./배경 색상을 일관되게 지정하세요.
    match_bg_threshold: int = 28   # 원본 이미지의 배경색과의 차이는 이 값보다 작으며 배경색으로 간주됩니다(BGR 3채널 합)
    steps_per_frame: int = 4       # 프레임당 진행된 드롭 포인트의 벤치마크 수
    # ── contour-wipe 컬러링 모드 특별 ──
    color_fill: str = "contour-wipe"  # 컬러링 스타일: "contour-wipe" 윤곽 인식 하향식 스캐닝(기본) | "brush" 트랙을 따라 브러시
    wipe_decay: float = 0.86       # 저항 필드의 라인별 하향 감쇠 계수(반감기≈4.6px)
    wipe_delay_ratio: float = 0.04  # 앞쪽 가장자리에서 빼는 윤곽선의 픽셀 비율(×h,~에 고정되어 있다[12,52])
    wipe_blocks: int = 18          # 펜촉이 앞뒤로 수평으로 획을 긋는 횟수
    # ── 쓰기 시작 시 적응형 일시 중지(시뮬레이션"펜을 바꾸고 숨을 쉬세요"율)──
    # pause_mode: "heavy" 명백한 일시 중지(기본);"auto" 콘텐츠 밀도에 따른 자동 비닝;"off" 일시 중지를 닫습니다."light" 소량
    pause_mode: str = "heavy"
    pause_ratio_heavy: float = 0.03   # 저밀도(느린 속도)일시 정지 비율: 약. 3% 일시 정지로 사용되는 프레임
    pause_ratio_light: float = 0.008  # 중간 밀도 일시 정지 비율: 약. 0.8%
    # 밀도 비닝 임계값: 사용"프레임당 프레임"(frames_per_cell) 콘텐츠 대비 애니메이션 지속 시간의 충분성을 측정합니다.
    # >= heavy_fpc 잉여가 많다 → heavy 파일(더 일시중지);>= light_fpc 보통의 → light 파일;
    # < light_fpc 밀도 높은 콘텐츠와 빡빡한 지속 시간 → 일시 정지가 없습니다.
    pause_heavy_fpc: float = 0.7
    pause_light_fpc: float = 0.4
    # ── 필기 경로 모드 ──
    # ink_path_mode: "grid" 그리드 중심 보간(기본) | "skeleton" 뼈대 수준 픽셀 추적
    ink_path_mode: str = "grid"
    skeleton_min_points: int = 8        # 최소 뼈대 스트로크 포인트 수(조각 필터링)
    skeleton_resample_spacing: float = 2.5  # 스켈레톤 리샘플 간격(픽셀)


# ──────────────────────────────────────────────────────────────
# 간단한 기계 장치
# ──────────────────────────────────────────────────────────────
def _hex_to_bgr(hex_color: str) -> np.ndarray:
    digits = hex_color.lstrip("#")
    if len(digits) != 6:
        raise ValueError(f"잘못된 색상 값: {hex_color}")
    r = int(digits[0:2], 16)
    g = int(digits[2:4], 16)
    b = int(digits[4:6], 16)
    return np.array([b, g, r], dtype=np.uint8)


def _bounding_box(mask: np.ndarray) -> tuple[tuple[int, int], tuple[int, int]]:
    ys, xs = np.where(mask > 0)
    if len(xs) == 0:
        return (0, 0), (0, 0)
    return (int(xs.min()), int(ys.min())), (int(xs.max()), int(ys.max()))


# ──────────────────────────────────────────────────────────────
# 잉크 그리드 블록
# ──────────────────────────────────────────────────────────────
def _to_grid_blocks(image: np.ndarray, edge: int) -> np.ndarray:
    """묶음 HxW(x C)이미지를 잘라서 (라인 수, 열 수, edge, edge[, C]) 타일보기."""
    image = np.ascontiguousarray(image)
    h, w = image.shape[:2]
    if h % edge or w % edge:
        raise ValueError(f"이미지 크기 {w}x{h} 이어야 한다 {edge} 정수배")
    rows, cols = h // edge, w // edge
    if image.ndim == 2:
        return image.reshape(rows, edge, cols, edge).transpose(0, 2, 1, 3)
    return image.reshape(rows, edge, cols, edge, image.shape[2]).transpose(0, 2, 1, 3, 4)


def _active_mask(threshold_map: np.ndarray, edge: int, threshold: int) -> np.ndarray:
    """잉크가 포함된 그리드: 임계값보다 낮은 회색조를 가진 블록 내에 픽셀이 있는 경우 참입니다."""
    blocks = _to_grid_blocks(threshold_map, edge)
    return np.any(blocks < threshold, axis=(2, 3))


# ──────────────────────────────────────────────────────────────
# 잉크 흐름 클러스터링 + 밀도 경사 걷기
# ──────────────────────────────────────────────────────────────
def _label_components(active: np.ndarray) -> tuple[np.ndarray, int]:
    """잉크 그리드로 해보세요 8 연결된 연결된 도메인 태그, 반환 (라벨 지도, 도메인 수)."""
    n, labels = cv2.connectedComponents(active.astype(np.uint8), connectivity=8)
    return labels, n - 1  # 배경 라벨 제거 0


def _component_cells(labels: np.ndarray, label: int) -> list[tuple[int, int]]:
    coords = np.argwhere(labels == label)
    return [(int(r), int(c)) for r, c in coords]


def _merge_small_components(
    components: list[list[tuple[int, int]]],
    merge_threshold: int,
) -> list[list[tuple[int, int]]]:
    """
    작은 연결 도메인(그리드 수)을 넣습니다. ≤ merge_threshold)우주에서 가장 가까운 대규모 연결된 도메인으로 병합합니다.
    많은 양을 피하세요 1-2 격자 조각이 큰 텍스트 블록 사이에 산재해 있어 "텍스트 블록이 완료되기 전에 건너뛰게 됩니다."
    통합할 대규모 연결된 도메인이 없는 경우 그대로 둡니다(잉크가 폐기되지 않음).
    """
    if not components:
        return components
    big = [c for c in components if len(c) > merge_threshold]
    small = [c for c in components if len(c) <= merge_threshold]
    if not small or not big:
        return components

    # 각 대규모 지역의 중심 예산 책정
    centroids = []
    for cells in big:
        rs = [c[0] for c in cells]
        cs = [c[1] for c in cells]
        centroids.append((sum(rs) / len(rs), sum(cs) / len(cs)))

    # 각각의 작은 조각은 가장 가까운 큰 영역으로 병합됩니다.
    merged = [list(cells) for cells in big]  # 사본, 첨부 가능
    for cells in small:
        rs = [c[0] for c in cells]
        cs = [c[1] for c in cells]
        cr = sum(rs) / len(rs)
        cc = sum(cs) / len(cs)
        best = min(
            range(len(big)),
            key=lambda i: (centroids[i][0] - cr) ** 2 + (centroids[i][1] - cc) ** 2,
        )
        merged[best].extend(cells)
    return merged


def _bounds(cells: Sequence[tuple[int, int]]) -> tuple[int, int, int, int]:
    rows = [row for row, _ in cells]
    cols = [col for _, col in cells]
    return min(rows), min(cols), max(rows), max(cols)


def _split_bridge_connected_component(
    cells: list[tuple[int, int]],
    min_side_cells: int = 20,
) -> list[list[tuple[int, int]]]:
    """Split a very wide component when it is connected only by a thin bridge.

    A baseline, arrow, or stray outline can join separate objects into one
    connected component.  Drawing that component with one nearest-neighbour
    walk makes the pen alternate between those objects.  Valleys in the
    vertical ink projection are reliable weak-bridge signals at grid scale.
    """
    if len(cells) < min_side_cells * 2:
        return [cells]

    min_row, min_col, max_row, max_col = _bounds(cells)
    height = max_row - min_row + 1
    width = max_col - min_col + 1
    if width < 16 or height < 10:
        return [cells]

    counts = {col: 0 for col in range(min_col, max_col + 1)}
    for _, col in cells:
        counts[col] += 1
    valley_limit = max(3, int(np.ceil(height * 0.30)))
    edge_guard = 4
    valleys: list[tuple[int, int]] = []
    start: int | None = None
    for col in range(min_col, max_col + 2):
        low = col <= max_col and counts[col] <= valley_limit
        if low and start is None:
            start = col
        elif not low and start is not None:
            end = col - 1
            if (
                end - start + 1 >= 2
                and start > min_col + edge_guard
                and end < max_col - edge_guard
            ):
                valleys.append((start, end))
            start = None
    if not valleys:
        return [cells]

    # Prefer the broadest empty corridor.  It is much less likely to be an
    # internal detail of a character than a one-column dip.
    start, end = max(valleys, key=lambda band: (band[1] - band[0], -band[0]))
    cut = (start + end) // 2
    left = [cell for cell in cells if cell[1] <= cut]
    right = [cell for cell in cells if cell[1] > cut]
    if len(left) < min_side_cells or len(right) < min_side_cells:
        return [cells]
    return (
        _split_bridge_connected_component(left, min_side_cells)
        + _split_bridge_connected_component(right, min_side_cells)
    )


def _split_bridge_connected_components(
    components: list[list[tuple[int, int]]],
) -> list[list[tuple[int, int]]]:
    return [
        piece
        for cells in components
        for piece in _split_bridge_connected_component(cells)
    ]


def _boxes_touch(
    first: tuple[int, int, int, int],
    second: tuple[int, int, int, int],
    margin: int = 2,
) -> bool:
    """Whether two component boxes belong to the same visual region."""
    a_top, a_left, a_bottom, a_right = first
    b_top, b_left, b_bottom, b_right = second
    return not (
        a_right + margin < b_left
        or b_right + margin < a_left
        or a_bottom + margin < b_top
        or b_bottom + margin < a_top
    )


def _group_adjacent_stroke_groups(
    groups: list[tuple[str, list[tuple[int, int]]]],
) -> list[list[tuple[str, list[tuple[int, int]]]]]:
    """Keep overlapping label parts and outline pieces in one draw region."""
    regions: list[list[tuple[str, list[tuple[int, int]]]]] = []
    boxes: list[tuple[int, int, int, int]] = []
    for group in groups:
        group_box = _bounds(group[1])
        touching = [index for index, box in enumerate(boxes) if _boxes_touch(group_box, box)]
        if not touching:
            regions.append([group])
            boxes.append(group_box)
            continue
        target = touching[0]
        regions[target].append(group)
        top, left, bottom, right = boxes[target]
        boxes[target] = (
            min(top, group_box[0]), min(left, group_box[1]),
            max(bottom, group_box[2]), max(right, group_box[3]),
        )
        # Merge any regions newly bridged by the expanded box.
        for index in reversed(touching[1:]):
            regions[target].extend(regions.pop(index))
            other = boxes.pop(index)
            top, left, bottom, right = boxes[target]
            boxes[target] = (
                min(top, other[0]), min(left, other[1]),
                max(bottom, other[2]), max(right, other[3]),
            )
    return regions


def classify_stroke_groups(
    active: np.ndarray,
) -> list[tuple[str, list[tuple[int, int]]]]:
    """Classify connected ink regions as a main subject, text, or local contour."""
    labels, count = _label_components(active)
    components = [
        _component_cells(labels, label)
        for label in range(1, count + 1)
    ]
    components = [cells for cells in components if cells]
    if not components:
        return []

    # A long ground line may connect a mountain, a character, and a crowd.
    # Split that weak connection before any region ordering is decided.
    components = _split_bridge_connected_components(components)

    # 큰 텍스트의 연속 그리기를 방해하는 조각을 피하기 위해 작은 조각을 가장 가까운 큰 영역으로 병합합니다.
    total_cells = sum(len(c) for c in components)
    merge_threshold = max(3, int(total_cells * 0.005))
    components = _merge_small_components(components, merge_threshold)

    subject_index = max(range(len(components)), key=lambda index: len(components[index]))
    groups: list[tuple[str, list[tuple[int, int]], tuple[int, int, int]]] = []
    for index, cells in enumerate(components):
        min_row, min_col, max_row, max_col = _bounds(cells)
        height = max_row - min_row + 1
        width = max_col - min_col + 1
        density = len(cells) / (height * width)
        if index == subject_index:
            kind, rank = "subject", 0
        elif height >= 2 and width / height >= 2.2 and density >= 0.5:
            kind, rank = "text", 1
        else:
            kind, rank = "contour", 2
        groups.append((kind, cells, (rank, min_row, min_col)))

    groups.sort(key=lambda group: group[2])
    return [(kind, cells) for kind, cells, _ in groups]


def _density_seed(cells: Sequence[tuple[int, int]], radius: int = 2) -> tuple[int, int]:
    """"가장 두꺼운 잉크 위치에서 쓰기"를 시뮬레이션하기 위한 시작점으로 가장 조밀한 로컬 이웃이 있는 그리드를 선택합니다."""
    cell_set = set(cells)
    best = cells[0]
    best_score = -1
    for (r, c) in cells:
        score = sum(
            1
            for dr in range(-radius, radius + 1)
            for dc in range(-radius, radius + 1)
            if (r + dr, c + dc) in cell_set
        )
        if score > best_score:
            best_score = score
            best = (r, c)
    return best


def _gradient_walk(cells: Sequence[tuple[int, int]]) -> list[tuple[int, int]]:
    """
    밀도 경사 유도 그리디 워크: 밀도가 가장 높은 시드 격자에서 시작하여 각 단계에서 선택
    “방문하지 않은 이웃들 중 국지적 밀도가 가장 높고, 그것이 온 방향과의 각도가 가장 작은 그리드,
    "잉크 표시를 최대한 따르고 회전을 적게 하는" 연속적인 필기를 형성합니다.
    연결할 수 있는 이웃이 없으면 방문하지 않은 가장 가까운 전역 셀로 점프하고 계속합니다.
    """
    if not cells:
        return []

    cell_set = set(cells)
    seed = _density_seed(cells)
    visited: set[tuple[int, int]] = {seed}
    path: list[tuple[int, int]] = [seed]
    current = seed
    prev_dir = (0, 0)

    while len(visited) < len(cells):
        neighbors = [
            (r, c)
            for dr in (-1, 0, 1)
            for dc in (-1, 0, 1)
            if (dr or dc)
            and (r := current[0] + dr, c := current[1] + dc) in cell_set
            and (r, c) not in visited
        ]
        if neighbors:
            def cost(cell: tuple[int, int]) -> tuple:
                # 이웃이 많을수록 좋고(음수 부호가 가장 작을수록 좋음), 방향 변화가 작을수록 좋고, 최종적으로 위치별로 안정적인 정렬이 가능합니다.
                local = sum(
                    1
                    for dr in (-1, 0, 1)
                    for dc in (-1, 0, 1)
                    if (cell[0] + dr, cell[1] + dc) in cell_set
                    and (cell[0] + dr, cell[1] + dc) not in visited
                )
                step = (cell[0] - current[0], cell[1] - current[1])
                turn = (step[0] - prev_dir[0]) ** 2 + (step[1] - prev_dir[1]) ** 2
                return (-local, turn, cell[0], cell[1])

            nxt = min(neighbors, key=cost)
        else:
            # 부러진 펜: 방문하지 않은 가장 가까운 셀로 이동
            unvisited = [cell for cell in cells if cell not in visited]
            nxt = min(
                unvisited,
                key=lambda cell: (
                    (cell[0] - current[0]) ** 2 + (cell[1] - current[1]) ** 2,
                    cell[0],
                    cell[1],
                ),
            )

        prev_dir = (nxt[0] - current[0], nxt[1] - current[1])
        path.append(nxt)
        visited.add(nxt)
        current = nxt

    return path


def _nearest_neighbor_order(
    cells: Sequence[tuple[int, int]], seed: tuple[int, int]
) -> list[tuple[int, int]]:
    """~에서 seed 연속적인 필기를 형성하기 위해 가장 가까운 방문하지 않은 그리드로 각 단계를 수행하는 것으로 시작하십시오."""
    if not cells:
        return []
    remaining = list(cells)
    ordered: list[tuple[int, int]] = []
    current = seed if seed in remaining else remaining[0]
    while remaining:
        ordered.append(current)
        remaining.remove(current)
        if not remaining:
            break
        current = min(
            remaining,
            key=lambda cell: (cell[0] - ordered[-1][0]) ** 2
            + (cell[1] - ordered[-1][1]) ** 2,
        )
    return ordered


def _text_scan_order(
    cells: Sequence[tuple[int, int]], segment_cols: int = 4
) -> list[tuple[int, int]]:
    """
    텍스트 영역의 특수 그리기 방법: 단락별로 가로로 스캔하여 쓰기를 시뮬레이션합니다.
    그리드를 열별로 여러 세그먼트로 자릅니다(각 세그먼트 segment_cols 열 너비), 단락은 열의 왼쪽에서 오른쪽으로 정렬됩니다.
    "블록을 그리지만 완전히 채우지 않는" 것을 방지하려면 가장 가까운 이웃을 사용하여 단락 내에서 잉크를 따라 지속적으로 이동합니다(울타리로 한 줄씩 스캔하는 대신).
    "다음 단락으로 건너뛰고 처음부터 다시 시작하세요."
    """
    if not cells:
        return []
    if segment_cols < 1:
        segment_cols = 1
    left_col = min(col for _, col in cells)
    # "열 시작"을 누르세요 // segment_cols”버킷으로 나누어 버킷 번호가 작은 것(왼쪽)부터 먼저 뽑습니다.
    buckets: dict[int, list[tuple[int, int]]] = {}
    for cell in cells:
        bucket_key = (cell[1] - left_col) // segment_cols
        buckets.setdefault(bucket_key, []).append(cell)

    ordered: list[tuple[int, int]] = []
    prev_tail: tuple[int, int] | None = None
    for key in sorted(buckets):
        seg_cells = buckets[key]
        # 섹션의 시작점: 섹션 간 건너뛰기를 줄이기 위해 이전 섹션의 종료 지점에 최대한 가깝게 하세요.
        if prev_tail is not None:
            seed = min(
                seg_cells,
                key=lambda cell: (cell[0] - prev_tail[0]) ** 2
                + (cell[1] - prev_tail[1]) ** 2,
            )
        else:
            seed = min(seg_cells, key=lambda cell: (cell[0], cell[1]))
        seg_order = _nearest_neighbor_order(seg_cells, seed)
        ordered.extend(seg_order)
        prev_tail = seg_order[-1]
    return ordered


def _order_stream_by_kind(
    kind: str, cells: list[tuple[int, int]]
) -> list[tuple[int, int]]:
    """영역 유형에 따라 그리기 방법 선택: 단락, 본문별로 텍스트를 가로로 스캔/윤곽선 걷기 밀도 걷기."""
    if kind == "text":
        return _text_scan_order(cells)
    return _gradient_walk(cells)


def _chain_region_paths(
    groups: list[tuple[str, list[tuple[int, int]]]],
) -> list[tuple[int, int]]:
    """Finish every component in one visual region before leaving it."""
    paths = [_order_stream_by_kind(kind, cells) for kind, cells in groups]
    remaining = [path for path in paths if path]
    ordered: list[tuple[int, int]] = []
    tail: tuple[int, int] | None = None
    while remaining:
        if tail is None:
            pick_index = 0  # groups retain subject/text/contour priority.
        else:
            pick_index = min(
                range(len(remaining)),
                key=lambda index: min(
                    (remaining[index][0][0] - tail[0]) ** 2
                    + (remaining[index][0][1] - tail[1]) ** 2,
                    (remaining[index][-1][0] - tail[0]) ** 2
                    + (remaining[index][-1][1] - tail[1]) ** 2,
                ),
            )
        path = remaining.pop(pick_index)
        if tail is not None and len(path) > 1:
            head_distance = (path[0][0] - tail[0]) ** 2 + (path[0][1] - tail[1]) ** 2
            end_distance = (path[-1][0] - tail[0]) ** 2 + (path[-1][1] - tail[1]) ** 2
            if end_distance < head_distance:
                path.reverse()
        ordered.extend(path)
        tail = path[-1]
    return ordered


def cluster_ink_streams(active: np.ndarray) -> list[list[tuple[int, int]]]:
    """
    의미론에 따라 잉크 패턴을 여러 잉크 흐름으로 수집합니다. 본체(subject) → 단어(text) → 국소 윤곽(contour),
    각 기사 내 유형에 따라 그리기 방법을 선택합니다(텍스트는 단락에 따라 스캔되고 다른 밀도는 방황됩니다).
    잉크 흐름은 "출구에서 입구까지 가장 가까운 이웃"에 따라 직렬로 동적으로 연결되며, 필요한 경우 펜 건너뛰기를 줄이기 위해 전체 흐름을 역전시킵니다.
    반환되는 것은 연속적으로 정렬된 여러 필기 스트림입니다.
    """
    if not active.any():
        return []
    groups = classify_stroke_groups(active)
    # A stream is now a complete visual region, not merely one connected
    # component.  Thus a label's border, its characters, and its arrow cannot
    # be interrupted by a different object that happens to be closer.
    regions = _group_adjacent_stroke_groups(groups)
    streams = [_chain_region_paths(region) for region in regions]
    streams = [s for s in streams if s]
    if not streams:
        return []

    # 시리즈: 본체(첫 번째 분기)가 시작된 다음, 매번 현재 출구에 가장 가까운 입구의 잉크 흐름이 선택됩니다.
    # 필요한 경우 시작점이 이전 잉크의 출구에 더 가까워지도록 전체 잉크 흐름을 역전시킵니다.
    ordered: list[list[tuple[int, int]]] = []
    remaining = list(streams)
    tail: tuple[int, int] | None = None
    while remaining:
        if tail is None:
            pick_idx = 0  # classify 제목이 맨 앞으로 정렬되었습니다.
        else:
            def dist_to_tail(stream: list[tuple[int, int]]) -> int:
                head = stream[0]
                return (head[0] - tail[0]) ** 2 + (head[1] - tail[1]) ** 2
            pick_idx = min(range(len(remaining)), key=lambda i: dist_to_tail(remaining[i]))
        pick = remaining.pop(pick_idx)
        # 상황에 따라 역방향 : 꼬리가 빠지는 경우 pick 끝점이 시작점보다 가까워지면 방향이 반대가 됩니다.
        if tail is not None and len(pick) > 1:
            head = pick[0]
            end = pick[-1]
            d_end = (end[0] - tail[0]) ** 2 + (end[1] - tail[1]) ** 2
            d_head = (head[0] - tail[0]) ** 2 + (head[1] - tail[1]) ** 2
            if d_end < d_head:
                pick = pick[::-1]
        ordered.append(pick)
        tail = pick[-1]
    return ordered


def flatten_streams(streams: list[list[tuple[int, int]]]) -> list[tuple[int, int]]:
    return [cell for stream in streams for cell in stream]


# ──────────────────────────────────────────────────────────────
# 부리 / 손을 가리는 것
# ──────────────────────────────────────────────────────────────
def _load_hand(path: Path, target_h: int) -> tuple[np.ndarray, np.ndarray] | None:
    """
    손 자료를 읽고 목표 높이에 비례하여 크기를 조정합니다.
    우선 사항 alpha 채널 마스크; 없음 alpha "흰색 또는 배경에 가까움" 감지로 돌아갑니다.
    반품 (소유BGR, 정규화된 마스크[0..1]),실패 시 복귀 None.
    """
    if not path.exists():
        return None
    raw = _imread_any(path, cv2.IMREAD_UNCHANGED)
    if raw is None:
        return None

    if raw.ndim == 3 and raw.shape[2] == 4:
        hand = raw[:, :, :3]
        mask = raw[:, :, 3]
    else:
        hand = raw
        gray = cv2.cvtColor(hand, cv2.COLOR_BGR2GRAY)
        _, mask = cv2.threshold(gray, 250, 255, cv2.THRESH_BINARY_INV)

    # 유효한 영역으로 자르기
    (x0, y0), (x1, y1) = _bounding_box(mask)
    if x1 <= x0 or y1 <= y0:
        return None
    hand = hand[y0:y1 + 1, x0:x1 + 1]
    mask = mask[y0:y1 + 1, x0:x1 + 1]

    scale = target_h / hand.shape[0]
    new_w = max(1, int(round(hand.shape[1] * scale)))
    interp = cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR
    hand = cv2.resize(hand, (new_w, target_h), interpolation=interp)
    mask = cv2.resize(mask, (new_w, target_h), interpolation=interp)
    mask = mask.astype(np.float32) / 255.0

    # 마스크에 따른 후속 블렌딩을 용이하게 하기 위해 마스크 외부 영역을 검은색으로 만듭니다.
    hand[mask <= 0] = 0
    return hand, mask


def _procedural_tip(target_h: int) -> tuple[np.ndarray, np.ndarray]:
    """
    펜 팁: 프로그래밍 방식으로 마커 그리기(펜 배럴 그라데이션 + 둥근 머리의 부드러운 가장자리 + 떨어지는 그림자).
    어떠한 외부 사진에도 의존하지 않으며, 소재가 없어도 사진 제작이 가능합니다.
    """
    w = max(1, int(target_h * 0.34))
    h = target_h
    rgba = np.zeros((h, w, 4), dtype=np.uint8)

    # 떨어지는 그림자: 오프셋된 어두운 밴드, 부드러워지고 베이스로 사용됨
    shadow = np.zeros((h, w), dtype=np.uint8)
    cv2.rectangle(shadow, (3, int(h * 0.06)), (w - 2, int(h * 0.62)), 90, thickness=-1)
    shadow = cv2.GaussianBlur(shadow, (15, 15), 0)
    rgba[:, :, 3] = shadow

    # 펜 배럴: 밝은 부분에서 어두운 부분까지 수직 그라데이션
    for y in range(h):
        t = y / max(1, h - 1)
        shade = int(220 - 130 * t)
        rgba[y, :, 0:3] = (shade, shade, shade + 10)
    cv2.rectangle(rgba, (4, int(h * 0.04)), (w - 4, int(h * 0.58)), (0, 0, 0), thickness=1)

    # 둥근 펜촉(따뜻한 색상, 시뮬레이션 잉크)
    tip_cy = int(h * 0.70)
    cv2.circle(rgba, (w // 2, tip_cy), max(3, w // 4), (70, 90, 230), thickness=-1)

    # 둥근 머리를 사용하세요 + 펜통 외부 윤곽 합성 alpha 마스크
    body_mask = np.zeros((h, w), dtype=np.uint8)
    cv2.rectangle(body_mask, (3, int(h * 0.04)), (w - 3, tip_cy), 255, thickness=-1)
    cv2.circle(body_mask, (w // 2, tip_cy), max(3, w // 4), 255, thickness=-1)
    body_mask = cv2.GaussianBlur(body_mask, (7, 7), 0)

    hand = rgba[:, :, :3]
    mask = np.maximum(rgba[:, :, 3], body_mask).astype(np.float32) / 255.0
    hand[mask <= 0] = 0
    return hand, mask


class TipOverlay:
    """부리/캔버스에 손을 대고 지정된 "펜촉 앵커 포인트"를 잉크 드롭 포인트에 맞춥니다. alpha 혼합."""

    def __init__(
        self,
        hand: np.ndarray,
        mask: np.ndarray,
        tip_anchor_x: float = 0.0,
        tip_anchor_y: float = 0.0,
    ) -> None:
        self.hand = hand
        self.mask = mask
        self.h, self.w = hand.shape[:2]
        self.mask_inv = 1.0 - mask
        # 재료에 있는 펜촉의 픽셀 좌표(잉크 드롭 포인트가 정렬되어야 함)
        # Map normalized anchors exactly onto the source image's pixel range.
        self.tip_px = int(round((self.w - 1) * np.clip(tip_anchor_x, 0.0, 1.0)))
        self.tip_py = int(round((self.h - 1) * np.clip(tip_anchor_y, 0.0, 1.0)))

    def stamp(self, canvas: np.ndarray, x: int, y: int) -> np.ndarray:
        """소재의 펜촉 기준점을 캔버스 좌표에 맞춥니다 (x, y)(즉, 잉크 반점이 떨어지는 것입니다."""
        # 재료의 왼쪽 상단 = 떨어지는 잉크 반점 - 펜촉 오프셋
        anchor_x = x - self.tip_px
        anchor_y = y - self.tip_py
        h_canvas, w_canvas = canvas.shape[:2]

        x0 = max(0, anchor_x)
        y0 = max(0, anchor_y)
        x1 = min(w_canvas, anchor_x + self.w)
        y1 = min(h_canvas, anchor_y + self.h)
        if x1 <= x0 or y1 <= y0:
            return canvas

        sx0 = x0 - anchor_x
        sy0 = y0 - anchor_y
        sx1 = sx0 + (x1 - x0)
        sy1 = sy0 + (y1 - y0)

        region = canvas[y0:y1, x0:x1]
        hand_region = self.hand[sy0:sy1, sx0:sx1]
        mask_region = self.mask[sy0:sy1, sx0:sx1]
        inv_region = self.mask_inv[sy0:sy1, sx0:sx1]

        for c in range(3):
            region[:, :, c] = (
                region[:, :, c] * inv_region + hand_region[:, :, c] * mask_region
            )
        canvas[y0:y1, x0:x1] = region
        return canvas


# ──────────────────────────────────────────────────────────────
# 잉크 브러시
# ──────────────────────────────────────────────────────────────
def _feathered_disk(radius: int) -> np.ndarray:
    """반경 생성 r、가장자리 가우스 페더링을 위한 원형 마스크, 값 범위 0..1."""
    y, x = np.ogrid[-radius:radius + 1, -radius:radius + 1]
    dist = np.sqrt(x * x + y * y).astype(np.float32)
    return np.clip(1.0 - (dist - radius * 0.75) / (radius * 0.25), 0.0, 1.0)


# ──────────────────────────────────────────────────────────────
# contour-wipe 색칠 도구
# ──────────────────────────────────────────────────────────────
def _ease_in_out_sine(t: float | np.ndarray) -> float | np.ndarray:
    """사인 이징: 느린 시작 및 중지, 중간에서는 빠르게. 입력은 스칼라 또는 배열이고 출력은 동일한 모양입니다."""
    return -(np.cos(np.pi * t) - 1.0) / 2.0


def _build_wipe_wave(width: int) -> np.ndarray:
    """
    이중 주파수 사인파 경계를 미리 계산하여 전면이 직선이 아니라 기복이 있는 물결임을 나타냅니다.
    반품 (W,) float32 배열, 대략적인 값 범위 [-1.35, 1.35].
    """
    wave_px1 = max(24.0, width / 20.0)
    wave_px2 = max(8.0, width / 72.0)
    xs = np.arange(width, dtype=np.float32)
    return np.sin(xs / wave_px1) + 0.35 * np.sin(xs / wave_px2 + 1.7)


# ──────────────────────────────────────────────────────────────
# 뼈대 수준의 스트로크 추적(에서 포팅됨) whiteboard-video-engine preprocess.py)
# Zhang-Suen 다듬다 → 8인접한 가장 직선형 가장자리 추적 → 픽셀 수준의 정렬된 스트로크
# ──────────────────────────────────────────────────────────────
_SKEL_NEIGHBORS_8 = [
    (-1, -1), (0, -1), (1, -1),
    (-1, 0),           (1, 0),
    (-1, 1),  (0, 1),  (1, 1),
]


def _zhang_suen_skeleton(mask: np.ndarray, max_iterations: int = 160) -> np.ndarray:
    """
    Zhang-Suen 두 가지 하위 반복 개선을 통해 바이너리 전경 마스크를 다음과 같이 개선합니다. 1px 넓은 프레임.
    입력하다:bool/uint8 2D 배열(True/1 = 전경에 필기).
    산출:bool 뼈대 다이어그램, 동형.
    """
    img = np.pad(mask.astype(np.uint8), 1, mode="constant")
    for _ in range(max_iterations):
        changed = False
        for step in (0, 1):
            p2, p3, p4 = img[:-2, 1:-1], img[:-2, 2:], img[1:-1, 2:]
            p5, p6, p7 = img[2:, 2:], img[2:, 1:-1], img[2:, :-2]
            p8, p9 = img[1:-1, :-2], img[:-2, :-2]
            center = img[1:-1, 1:-1]
            neighbors = [p2, p3, p4, p5, p6, p7, p8, p9]
            # 0→1 전환 번호(시계 방향으로 줄 바꿈)
            transitions = sum(
                (neighbors[i] == 0) & (neighbors[(i + 1) % 8] == 1) for i in range(8)
            )
            count = sum(neighbors)
            if step == 0:
                marker = (
                    (center == 1) & (count >= 2) & (count <= 6)
                    & (transitions == 1)
                    & ((p2 * p4 * p6) == 0) & ((p4 * p6 * p8) == 0)
                )
            else:
                marker = (
                    (center == 1) & (count >= 2) & (count <= 6)
                    & (transitions == 1)
                    & ((p2 * p4 * p8) == 0) & ((p2 * p6 * p8) == 0)
                )
            if np.any(marker):
                center[marker] = 0
                changed = True
        if not changed:
            break
    return img[1:-1, 1:-1].astype(bool)


def _skel_neighbors(skel: np.ndarray, point: tuple[int, int]) -> list[tuple[int, int]]:
    """
    스켈레톤 포인트 반환 point 효과적인 8 인접한 이웃.
    키: 대각선 이웃과 현재 지점 사이에 직교 브리지가 있는 경우 대각선 이웃을 건너뜁니다.
    피하다 T 유형/진정한 순수 대각선 중심선을 유지하면서 교차점에서 삼각형의 파단 선을 그립니다.
    """
    x, y = point
    h, w = skel.shape
    result: list[tuple[int, int]] = []
    for dx, dy in _SKEL_NEIGHBORS_8:
        nx, ny = x + dx, y + dy
        if not (0 <= nx < w and 0 <= ny < h and skel[ny, nx]):
            continue
        if dx != 0 and dy != 0 and (skel[y, nx] or skel[ny, x]):
            continue  # 직교 브리지 연결, 중복 대각선 건너뛰기
        result.append((nx, ny))
    return result


def _edge_key(a: tuple[int, int], b: tuple[int, int]) -> tuple[tuple[int, int], tuple[int, int]]:
    """방향이 지정되지 않은 가장자리 정규화:(A,B) 그리고 (B,A) 동일하게 매핑됨 key."""
    return (a, b) if a <= b else (b, a)


def _choose_next(
    prev: tuple[int, int],
    cur: tuple[int, int],
    candidates: list[tuple[int, int]],
    visited_edges: set,
) -> tuple[int, int] | None:
    """
    교차점에서 선택"방문하지 않은 가장 직선적인 가장자리"계속 걸어보세요.
    현재 이동 방향과 후보 방향 간의 코사인 유사도로 측정됩니다."직진성",최대값을 취하세요.
    """
    fresh = [p for p in candidates if _edge_key(cur, p) not in visited_edges and p != prev]
    if not fresh:
        return None
    vx, vy = cur[0] - prev[0], cur[1] - prev[1]
    vlen = math.hypot(vx, vy)
    return max(
        fresh,
        key=lambda p: (
            (vx * (p[0] - cur[0]) + vy * (p[1] - cur[1]))
            / (vlen * math.hypot(p[0] - cur[0], p[1] - cur[1]) or 1.0)
        ),
    )


def trace_8connected(skel: np.ndarray, min_points: int = 8) -> list[list[tuple[int, int]]]:
    """
    묶음 1px 뼈대는 순서대로 된 스트로크 순서로 추적됩니다.

    - 시작점 우선순위: 학위=1 끝점 → 경비>2 교차점 → 다른
    - 교차점에서 방문하지 않은 가장 곧은 가장자리를 따라 계속합니다(각 가지를 짧은 스트로크로 나누는 대신).
    - 방향이 지정되지 않은 에지 세트로 액세스 표시(픽셀은 재사용 가능, 에지는 반복될 수 없음)
    - 막다른 골목(아니요 fresh 가장자리), 나머지 가지들은 다음 시작점부터 채워집니다.
    - 길이 < min_points 버려진 조각들

    반품 list[list[(x,y)]],각 막대는 스트로크 방향을 따라 정렬된 픽셀 좌표입니다.
    """
    ys, xs = np.nonzero(skel)
    points = [(int(x), int(y)) for x, y in zip(xs, ys)]
    if not points:
        return []
    degrees = {p: len(_skel_neighbors(skel, p)) for p in points}
    starts = (
        [p for p in points if degrees[p] == 1]
        + [p for p in points if degrees[p] > 2]
        + points
    )
    visited_edges: set = set()
    strokes: list[list[tuple[int, int]]] = []
    for start in starts:
        for nb in _skel_neighbors(skel, start):
            edge = _edge_key(start, nb)
            if edge in visited_edges:
                continue
            path = [start]
            prev, cur = start, nb
            visited_edges.add(edge)
            while True:
                path.append(cur)
                next_pt = _choose_next(prev, cur, _skel_neighbors(skel, cur), visited_edges)
                if next_pt is None:
                    break
                visited_edges.add(_edge_key(cur, next_pt))
                prev, cur = cur, next_pt
            if len(path) >= min_points:
                strokes.append(path)
    return strokes


# ── 뼈대 스트로크 후처리(리샘플링 + 매끄러운 + 종류)──
def _stroke_cumulative_length(points: list[tuple[float, float]]) -> list[float]:
    """각 점의 누적 호 길이 [0, d01, d012, ...]."""
    cum = [0.0]
    for a, b in zip(points, points[1:]):
        cum.append(cum[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
    return cum


def _resample_stroke_points(
    points: list[tuple[float, float]], spacing: float
) -> list[tuple[float, float]]:
    """호를 따라 길게 누르세요. spacing 아이소메트릭 리샘플링, 앨리어싱 제거 픽셀."""
    if len(points) < 2:
        return list(points)
    cum = _stroke_cumulative_length(points)
    total = cum[-1]
    if total < spacing:
        return [points[0], points[-1]]
    n = max(2, int(round(total / spacing)))
    result: list[tuple[float, float]] = []
    for i in range(n + 1):
        target = total * i / n
        # 바이너리 포지셔닝
        lo, hi = 0, len(cum) - 1
        while lo < hi:
            mid = (lo + hi) // 2
            if cum[mid] < target:
                lo = mid + 1
            else:
                hi = mid
        if lo == 0:
            result.append(points[0])
            continue
        seg_start = cum[lo - 1]
        seg_len = cum[lo] - seg_start
        t = (target - seg_start) / seg_len if seg_len > 0 else 0.0
        ax, ay = points[lo - 1]
        bx, by = points[lo]
        result.append((ax + (bx - ax) * t, ay + (by - ay) * t))
    return result


def _chaikin_smooth(
    points: list[tuple[float, float]], iterations: int = 1
) -> list[tuple[float, float]]:
    """Chaikin 코너 스무딩: 각 세그먼트에 사용 0.25/0.75 두 개의 점이 교체되고 시작점과 끝점은 유지됩니다."""
    pts = list(points)
    for _ in range(iterations):
        if len(pts) < 3:
            break
        smoothed = [pts[0]]
        for a, b in zip(pts, pts[1:]):
            smoothed.append((a[0] * 0.75 + b[0] * 0.25, a[1] * 0.75 + b[1] * 0.25))
            smoothed.append((a[0] * 0.25 + b[0] * 0.75, a[1] * 0.25 + b[1] * 0.75))
        smoothed.append(pts[-1])
        pts = smoothed
    return pts


def _order_skeleton_strokes(strokes: list[list[tuple[float, float]]]) -> list[list[tuple[float, float]]]:
    """
    스트로크 정렬: 위에서 아래로, 왼쪽에서 오른쪽으로, 긴 스트로크가 우선적으로 적용됩니다.
    단순화된 버전①order_strokes——경계 상자의 왼쪽 위 모서리 사용 + 음수 길이는 사전순으로 사용됩니다.
    """
    def sort_key(s):
        if not s:
            return (0, 0, 0, 0)
        xs = [p[0] for p in s]
        ys = [p[1] for p in s]
        length = _stroke_cumulative_length(s)[-1]
        return (min(ys) // 12, min(xs), min(ys), -length)
    return sorted(strokes, key=sort_key)


# ──────────────────────────────────────────────────────────────
# 지속 / 단락 분할
# ──────────────────────────────────────────────────────────────
@dataclass
class PhasePlan:
    ink_frames: int
    color_frames: int
    gaze_frames: int
    ratio_label: str


def plan_phases(total_ms: int, cfg: Config) -> PhasePlan:
    """
    총 기간을 다음으로 줄이세요./색상 추가/세 문단을 살펴보세요.
    시선 세그먼트는 먼저 기본 초 수로 점유되고 나머지 지속 시간은 색상 시작 및 추가에 대한 가중치에 따라 나뉩니다.
    나머지를 가중 합계로 나눌 수 없는 경우 나머지는 정확도 손실을 방지하기 위해 시선 세그먼트에 제공됩니다.
    """
    weight_sum = cfg.ink_weight + cfg.color_weight
    gaze_ms = int(cfg.gaze_seconds * 1000)
    anim_ms = total_ms - gaze_ms
    remainder = anim_ms % weight_sum
    if remainder:
        anim_ms -= remainder
        gaze_ms += remainder

    ink_frames = round(anim_ms * cfg.ink_weight / weight_sum * cfg.fps / 1000)
    color_frames = round(anim_ms * cfg.color_weight / weight_sum * cfg.fps / 1000)
    gaze_frames = round(gaze_ms * cfg.fps / 1000)
    if ink_frames <= 0 and color_frames <= 0:
        ink_frames = color_frames = 0
    return PhasePlan(ink_frames, color_frames, gaze_frames, f"{cfg.ink_weight}:{cfg.color_weight}")


# ──────────────────────────────────────────────────────────────
# 렌더러 본체
# ──────────────────────────────────────────────────────────────
class StreamBoardRenderer:
    """단일 렌더링의 모든 상태를 보유하며 메소드가 인스턴스에 정지됩니다."""

    def __init__(
        self,
        image_bgr: np.ndarray,
        cfg: Config,
        hand_png: Path | None,
        bare_tip: bool,
    ) -> None:
        self.cfg = cfg
        self.canvas_bgr = _hex_to_bgr(cfg.canvas_hex)

        # 출력 크기 계산: 긴 쪽 제한 cap,그리고 정렬 grid_edge 짝수 배수(인코딩에는 짝수 필요)
        h0, w0 = image_bgr.shape[:2]
        scale = cfg.cap_long_edge / max(h0, w0)
        w = int(round(w0 * scale))
        h = int(round(h0 * scale))
        align = cfg.grid_edge if cfg.grid_edge % 2 == 0 else cfg.grid_edge * 2
        w = (w // align) * align
        h = (h // align) * align
        self.out_w = max(align, w)
        self.out_h = max(align, h)

        self.color_img = cv2.resize(image_bgr, (self.out_w, self.out_h), interpolation=cv2.INTER_AREA)
        gray = cv2.cvtColor(self.color_img, cv2.COLOR_BGR2GRAY)
        self.thresh_map = cv2.adaptiveThreshold(
            gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 15, 10
        )
        self.active = _active_mask(self.thresh_map, cfg.grid_edge, cfg.ink_threshold)
        self.grid_blocks = _to_grid_blocks(self.thresh_map, cfg.grid_edge)
        self.ink_pixels = self.thresh_map < cfg.ink_threshold
        self.ink_paint = np.repeat(self.thresh_map[:, :, None], 3, axis=2).astype(np.float32)

        # 원본 이미지 배경을 캔버스 배경색으로 염색합니다. color_img,만지지 마세요 ink_pixels / ink_paint).
        # 이렇게 색칠해보세요/응시단계의 배경과 시작점(선 그리기)배경 색상이 갑자기 변경되지 않도록 스테이지는 일관성을 유지해야 합니다.
        # 입다 ink_pixels 계산 후 선화의 품질에는 전혀 영향을 미치지 않습니다.
        if cfg.match_bg:
            self._match_original_background()

        # 격자 공간 클러스터링(grid 패턴 필기 경로 + contour-wipe 저항장은 여전히 ​​필요함)
        self.ink_streams = cluster_ink_streams(self.active)

        # 필기 경로: Press ink_path_mode 선택하다 grid(그리드 중심 보간) 또는 skeleton(뼈대 추적)
        if cfg.ink_path_mode == "skeleton":
            self.skeleton_strokes = self._build_skeleton_path()
            if self.skeleton_strokes:
                self.stroke_path = [pt for stroke in self.skeleton_strokes for pt in stroke]
            else:
                # 획 없는 뼈대 추적: 빈 공간을 남기지 않고 실제로 그리드의 중앙 경로로 후퇴합니다. path
                self.stroke_path = flatten_streams(self.ink_streams)
        else:
            self.skeleton_strokes = []
            self.stroke_path = flatten_streams(self.ink_streams)

        # 캔버스(잉크 브러시의 축적 및 혼합을 용이하게 하는 부동 소수점 캐시 포함)
        self.drawn = np.zeros((self.out_h, self.out_w, 3), dtype=np.float32)
        self.drawn[...] = self.canvas_bgr.astype(np.float32)

        # 펜촉 범위
        self.tip: TipOverlay | None = None
        if not bare_tip:
            hand_data = _load_hand(hand_png, cfg.target_hand_height) if hand_png else None
            tip_anchor_x = cfg.tip_anchor_x
            tip_anchor_y = cfg.tip_anchor_y
            if hand_data is None:
                hand_data = _procedural_tip(cfg.target_hand_height)
                tip_anchor_x = 0.5
                tip_anchor_y = 0.70
            self.tip = TipOverlay(
                hand_data[0], hand_data[1],
                tip_anchor_x=tip_anchor_x,
                tip_anchor_y=tip_anchor_y,
            )

    # ── 원본 이미지 배경을 캔버스 배경색으로 염색합니다. color_img,선화, 잉크자국을 만지지 마세요)──
    def _match_original_background(self) -> None:
        """
        원본 이미지의 네 모서리를 배경색 기준으로 샘플링하고 차이점 비교 < 임계값 픽셀은 다음으로 대체됩니다. canvas_hex.
        색칠하다/응시단계의 배경과 시작점(선 그리기)배경 색상이 갑자기 변경되지 않도록 스테이지는 일관성을 유지해야 합니다.
        색상이 지정된 콘텐츠(배경과 크게 다름)는 원래 색상을 유지하며 영향을 받지 않습니다.
        """
        img = self.color_img
        h, w = img.shape[:2]
        margin = max(3, min(h, w) // 50)
        samples = [
            img[:margin, :margin], img[:margin, -margin:],
            img[-margin:, :margin], img[-margin:, -margin:],
        ]
        bg_color = np.median(np.concatenate([s.reshape(-1, 3) for s in samples]), axis=0)
        diff = np.abs(img.astype(np.int16) - bg_color.astype(np.int16)).sum(axis=2)
        bg_mask = diff < self.cfg.match_bg_threshold
        img[bg_mask] = self.canvas_bgr

    # ── 필기 중심점(픽셀 좌표)──
    def _cell_center(self, cell: tuple[int, int]) -> tuple[int, int]:
        r, c = cell
        e = self.cfg.grid_edge
        return (c * e + e // 2, r * e + e // 2)  # (x, y)

    # ── 뼈대 수준 필기 경로(Zhang-Suen 다듬다 + 8인접한 가장 곧은 가장자리 추적)──
    def _build_skeleton_path(self) -> list[list[tuple[int, int]]]:
        """
        그리드 중심 보간 대신 뼈대 추적을 사용하여 픽셀 수준의 정렬된 스트로크 시퀀스를 생성합니다.
        펜촉은 실제 뼈대를 따르며 그리드 중앙보다 원본 그림의 선에 더 잘 맞습니다.
        삼각형의 부러진 선을 피하면서 교차점에서 가장 직선인 가장자리를 따라 계속하십시오.
        """
        cfg = self.cfg
        skel = _zhang_suen_skeleton(self.ink_pixels, max_iterations=160)
        raw_strokes = trace_8connected(skel, min_points=cfg.skeleton_min_points)
        if not raw_strokes:
            print("  [warn] 스트로크 없이 뼈대 추적, 그리드 중심 경로로 다시 이동")
            return []

        spacing = cfg.skeleton_resample_spacing
        processed: list[list[tuple[int, int]]] = []
        for stroke in raw_strokes:
            pts = [(float(x), float(y)) for x, y in stroke]
            pts = _resample_stroke_points(pts, spacing)
            pts = _chaikin_smooth(pts, iterations=1)
            pts = _resample_stroke_points(pts, spacing)
            if len(pts) >= 2 and _stroke_cumulative_length(pts)[-1] > 2.0:
                processed.append([(int(round(x)), int(round(y))) for x, y in pts])

        processed = _order_skeleton_strokes(processed)
        total_pts = sum(len(s) for s in processed)
        print(f"  뼈대 추적: {len(processed)} 바 스트로크, {total_pts} 샘플링 포인트")
        return processed

    # ── contour-wipe 저항 필드(게으른 구성, 채색 단계 전체에서 재사용)──
    def _build_resistance_field(self) -> np.ndarray:
        """
        선화 잉크로 구성"저항장":윤곽선의 저항≈1,한줄씩 눌러주세요 decay 지수적 붕괴.
        이는 리딩 에지가 높은 저항에 직면할 때 픽셀 수가 차감됨을 나타냅니다."먼저 윤곽선에 갇힌 다음 천천히 가로질러 이동하세요.".

        저항장은 전체적으로 정적이며 채색 진행과 관련이 없으므로 한 번만 캐시됩니다. self._resistance.
        """
        if getattr(self, "_resistance", None) is not None:
            return self._resistance

        h, w = self.out_h, self.out_w
        cfg = self.cfg

        # 1) 잉크 라인 바이너리 맵(uint8 0/255)
        ink_u8 = (self.ink_pixels.astype(np.uint8)) * 255

        # 2) 확장: 원형 구조 요소는 윤곽을 더 두껍게 만들고 장벽 영역을 형성합니다.
        spread = int(np.clip(min(w, h) // 64, 3, 17))
        if spread % 2 == 0:  # 구조 요소의 반경은 양의 홀수여야 합니다.
            spread = max(3, spread - 1)
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (spread, spread))
        dilated = cv2.dilate(ink_u8, kernel, iterations=1)

        # 3) 가우시안 블러: 단단한 가장자리를 그래디언트 밴드로 바꿉니다(반경은 양의 홀수여야 함).
        blur_r = max(1, int(round(min(w, h) / 220.0)))
        if blur_r % 2 == 0:
            blur_r += 1
        resistance = cv2.GaussianBlur(dilated, (blur_r, blur_r), 0).astype(np.float32)

        # 4) 정규화 [0,1]
        peak = float(resistance.max())
        if peak > 1e-6:
            resistance /= peak
        else:
            # 잉크 라인 없음(전체 흰색 그림): 저항 필드 상수 0,contour-wipe 플랫 스캔으로 변질
            resistance = np.zeros((h, w), dtype=np.float32)

        # 5) 행별 하향 인과 전파 decay:각 윤곽선이 기하급수적으로 감소하는 그림자를 아래로 드리우도록 합니다.
        decay = cfg.wipe_decay
        for row in range(1, h):
            resistance[row] = np.maximum(resistance[row], resistance[row - 1] * decay)

        self._resistance = resistance
        return resistance

    # ── 착지점에 "잉크 도트"를 배치합니다. 선 그리기 단계에서 임계값 맵을 배치하고 색상 추가 단계에서 원색을 배치합니다. ──
    def _reveal_ink_segment(
        self, start: tuple[int, int], end: tuple[int, int]
    ) -> None:
        """Reveal only the original line-art pixels touched by one pen movement."""
        segment = np.zeros((self.out_h, self.out_w), dtype=np.uint8)
        thickness = max(1, self.cfg.ink_reveal_radius * 2 + 1)
        cv2.line(segment, start, end, 255, thickness=thickness, lineType=cv2.LINE_AA)
        revealed = (segment > 0) & self.ink_pixels
        self.drawn[revealed] = self.ink_paint[revealed]

    def _ink_stamp(self, cell: tuple[int, int]) -> None:
        r, c = cell
        e = self.cfg.grid_edge
        block = self.grid_blocks[r, c]
        ink_region = block < self.cfg.ink_threshold
        # 임계값 맵은 단일 채널이며 3채널 캔버스에 복사됩니다.
        paint = np.repeat(block[:, :, None], 3, axis=2)
        target = self.drawn[r * e:r * e + e, c * e:c * e + e]
        target[ink_region] = paint[ink_region]

    def _color_stamp(self, px: int, py: int, disk: np.ndarray) -> None:
        radius = self.cfg.brush_radius
        h, w = self.out_h, self.out_w
        y0, y1 = max(0, py - radius), min(h, py + radius + 1)
        x0, x1 = max(0, px - radius), min(w, px + radius + 1)
        if y1 <= y0 or x1 <= x0:
            return
        by0, by1 = y0 - (py - radius), disk.shape[0] - ((py + radius + 1) - y1)
        bx0, bx1 = x0 - (px - radius), disk.shape[1] - ((px + radius + 1) - x1)
        m = disk[by0:by1, bx0:bx1]
        inv = 1.0 - m
        target = self.drawn[y0:y1, x0:x1]
        source = self.color_img[y0:y1, x0:x1].astype(np.float32)
        for ch in range(3):
            target[:, :, ch] = target[:, :, ch] * inv + source[:, :, ch] * m

    # ── 현재 캔버스 스냅샷에 여러 프레임 쓰기(펜촉 포함) ──
    def _snapshot_with_tip(self, px: int, py: int) -> np.ndarray:
        snap = self.drawn.astype(np.uint8)  # astype 새 배열이 반환되었습니다. 그럴 필요가 없습니다. copy
        if self.tip is not None:
            self.tip.stamp(snap, px, py)
        return snap

    def _build_stroke_samples(
        self, path: list[tuple[int, int]]
    ) -> tuple[list[tuple[int, int]], set[int], list[int]]:
        """
        필기 폴리라인을 연속적인 펜촉 픽셀 좌표 시퀀스로 보간합니다.
        인접한 셀의 중심 사이를 누르세요. sample_step 픽셀은 균일하게 샘플링되어 일관된 슬라이딩 궤적을 형성합니다.

        반품 (samples, pen_lifts, sample_cell_index):
          samples         —— 펜촉 픽셀 좌표 목록
          pen_lifts       —— “"리프트 펜" 샘플링 포인트 인덱스 수집(인접하지 않은 그리드 전환 포인트)
          sample_cell_index —— 각 샘플링 포인트는 다음에 속합니다. cell 존재하다 path 인덱스 인,
                              "잉크 제거 진행 상황"과 "펜촉 위치"를 엄격하게 동기화하는 데 사용됩니다.
        """
        samples: list[tuple[int, int]] = []
        pen_lifts: set[int] = set()
        sample_cell_index: list[int] = []
        for idx, cell in enumerate(path):
            cx, cy = self._cell_center(cell)
            if idx == 0:
                samples.append((cx, cy))
                sample_cell_index.append(idx)
                continue
            prev_cell = path[idx - 1]
            prev = self._cell_center(prev_cell)
            cell_distance = math.hypot(cell[0] - prev_cell[0], cell[1] - prev_cell[1])
            if cell_distance > math.sqrt(2):
                pen_lifts.add(len(samples))
                samples.append((cx, cy))
                sample_cell_index.append(idx)
                continue
            steps = max(
                1, int(math.hypot(cx - prev[0], cy - prev[1]) / self.cfg.sample_step)
            )
            for s in range(1, steps + 1):
                samples.append(
                    (int(prev[0] + (cx - prev[0]) * s / steps),
                     int(prev[1] + (cy - prev[1]) * s / steps))
                )
                sample_cell_index.append(idx)
        return samples, pen_lifts, sample_cell_index

    def _frame_progress_indices(self, n_steps: int, target_frames: int) -> list[int]:
        """
        주어진 n_steps 닙 위치와 target_frames 대상 프레임,
        각 대상 프레임에 대해 가져와야 하는 펜촉 위치 인덱스를 반환합니다(전체 궤적을 포괄하는 균일한 매핑).
        target_frames <= n_steps 다운샘플링 중이고,> 반복 샘플링입니다.
        target_frames <= 0(총 소요시간 등≤시선 세그먼트로 인해 이 세그먼트에 프레임이 없으면 null을 반환하고 프레임이 생성되지 않습니다.
        """
        if n_steps == 0 or target_frames <= 0:
            return []
        if target_frames == 1:
            return [n_steps - 1]
        return [
            round(f * (n_steps - 1) / (target_frames - 1))
            for f in range(target_frames)
        ]

    def _pause_frame_indices(
        self, target_frames: int, n_cells: int
    ) -> set[int]:
        """
        적응형 일시정지: 콘텐츠 밀도에 따라 일시정지 비율을 결정한 다음 타임라인에 일시정지 프레임을 균등하게 배포합니다.
        반품"정지 필요(이전 프레임의 진행을 반복)"프레임 인덱스 모음입니다.

        비닝 지표의 경우"프레임당 프레임" frames_per_cell = target_frames / n_cells:
        그리드보다 프레임 수가 더 많습니다(큰 값). 이는 콘텐츠에 비해 애니메이션 지속 시간이 충분함을 나타냅니다. → 펜을 교체하는 동안 여러 번의 일시 중지로 호흡을 시뮬레이션합니다.
        그리드보다 프레임 수가 적으면(작은 값) 콘텐츠가 조밀하고 지속 시간이 빡빡함을 나타냅니다. → 일시 정지가 없습니다.

        pause_mode 강제로 재정의할 수 있습니다."off" 폐쇄,"light"/"heavy" 고정파일,"auto" 오토매틱.
        """
        mode = self.cfg.pause_mode
        if mode == "off" or target_frames < 8 or n_cells <= 0:
            return set()

        if mode == "light":
            ratio = self.cfg.pause_ratio_light
        elif mode == "heavy":
            ratio = self.cfg.pause_ratio_heavy
        else:  # auto:~에 따르면"프레임당 프레임"자동 비닝
            fpc = target_frames / n_cells
            if fpc >= self.cfg.pause_heavy_fpc:
                ratio = self.cfg.pause_ratio_heavy
            elif fpc >= self.cfg.pause_light_fpc:
                ratio = self.cfg.pause_ratio_light
            else:
                return set()  # 밀도 높은 콘텐츠: 빠른 속도, 일시 정지 없음

        # 최소 스톨 프레임 수 0;잡았다 target_frames-2 첫 번째 및 마지막 프레임 일시중지 방지
        pause_count = min(
            max(0, int(round(target_frames * ratio))),
            max(0, target_frames - 2),
        )
        if pause_count <= 0:
            return set()

        # 동일하게 삽입하다: 넣다 target_frames 로 나누어 pause_count+1 동일한 부분, 일시 중지는 내부 지점에 해당합니다.
        # 시작하거나 끝낼 필요가 없습니다.(1/(n+1) 분자 1 증가),시작이나 끝 부분에 방해가 없는지 확인하세요.
        return {
            max(1, min(target_frames - 2,
                       round((idx + 1) * target_frames / (pause_count + 1))))
            for idx in range(pause_count)
        }

    # ── 시작 구간: 따라 stroke_path 선 초안을 배치할 때 펜촉이 미끄러지며 잉크 제거와 엄격하게 동기화됩니다. ──
    def lay_down_ink(self, writer: cv2.VideoWriter, target_frames: int) -> None:
        """시작 구역 입구: 누르기 ink_path_mode 뼈대 추적이나 그리드 경로에 배포합니다."""
        if self.cfg.ink_path_mode == "skeleton" and self.skeleton_strokes:
            return self._lay_down_ink_skeleton(writer, target_frames)
        return self._lay_down_ink_grid(writer, target_frames)

    # ── grid 모드: 그리드 중심 보간 경로를 따라 잉크 표시(원래 논리)──
    def _lay_down_ink_grid(self, writer: cv2.VideoWriter, target_frames: int) -> None:
        path = self.stroke_path
        n = len(path)
        if n == 0:
            print("  잉크 표시가 없습니다. 시작 단락을 건너뜁니다.")
            for _ in range(target_frames):
                writer.write(self._snapshot_with_tip(self.out_w // 2, self.out_h // 2))
            return

        samples, pen_lifts, sample_cell_index = self._build_stroke_samples(path)
        sample_idx_for_frame = self._frame_progress_indices(len(samples), target_frames)

        # 적응형 일시 중지: 밀도 비닝에 따라 선택됨"프레임 정지"(펜촉이 움직이지 않고 잉크가 진행되지 않습니다),
        # 실제 사람이 쓸 때 펜 변경을 시뮬레이션합니다./호흡 리듬.
        pause_frames = self._pause_frame_indices(target_frames, n)
        if pause_frames:
            print(f"  적응형 일시정지: {len(pause_frames)} 프레임 정지 (모델={self.cfg.pause_mode})")

        written = 0
        cells_revealed = 0  # 한 조각에서 밝혀진 셀의 수(증분, 엄격하게 펜촉의 진행을 따릅니다)
        last_sample_idx: int | None = None
        for fi, si in enumerate(sample_idx_for_frame):
            # 프레임 일시 중지: 잉크를 제거하지 않고 이전 프레임의 펜촉 위치와 진행 상황을 재사용하고 프레임의 스냅샷만 작성합니다(펜촉이 멈춤).
            if fi in pause_frames and last_sample_idx is not None:
                sx, sy = samples[last_sample_idx]
                writer.write(self._snapshot_with_tip(sx, sy))
                written += 1
                if (fi + 1) % max(1, target_frames // 10) == 0:
                    print(f"  쓰기 진행: {int((fi + 1) / target_frames * 100)}%")
                continue

            # 펜촉은 선을 따라 드러납니다(필체의 흐름을 유지함)
            if last_sample_idx is None:
                self._reveal_ink_segment(samples[si], samples[si])
            else:
                for sample_idx in range(last_sample_idx + 1, si + 1):
                    if sample_idx in pen_lifts:
                        continue
                    self._reveal_ink_segment(
                        samples[sample_idx - 1], samples[sample_idx]
                    )

            # 전체 블록 공개: 엄격하게 공개됨"현재 펜촉 위치 cell",펜촉과 페인팅이 동기화되어 텍스트가 완성되었는지 확인하십시오.
            # sample_cell_index[si] 현재 프레임의 펜촉이 드러나기 전까지 속하는 그리드 인덱스입니다.
            target_cell = sample_cell_index[si]
            while cells_revealed <= target_cell and cells_revealed < n:
                self._ink_stamp(path[cells_revealed])
                cells_revealed += 1

            sx, sy = samples[si]
            writer.write(self._snapshot_with_tip(sx, sy))
            written += 1
            last_sample_idx = si
            if (fi + 1) % max(1, target_frames // 10) == 0:
                print(f"  쓰기 진행: {int((fi + 1) / target_frames * 100)}%")

        # 최종 마무리: 소유 잉크가 완전히 드러나는지 확인하고 프레임 수를 완성하세요.
        while cells_revealed < n:
            self._ink_stamp(path[cells_revealed])
            cells_revealed += 1
        last = samples[-1]
        while written < target_frames:
            writer.write(self._snapshot_with_tip(*last))
            written += 1
        print(f"  완성된 글쓰기: {n} 그리드, {written} 액자")

    # ── skeleton 모드: 뼈대 픽셀 경로를 따라 잉크 표시(펜촉이 실제 뼈대를 따릅니다)──
    def _lay_down_ink_skeleton(self, writer: cv2.VideoWriter, target_frames: int) -> None:
        """
        스켈레톤 모드에서 펜 시작: 스켈레톤 픽셀을 따라 펜촉을 밀어서 사용합니다. _reveal_ink_segment 원본 그림의 잉크 자국을 드러냅니다.
        전체 블록 공개를 수행하지 않음(_ink_stamp),뼈대는 픽셀 단위로 정확하기 때문에 프레임이 완전한지 확인할 필요가 없습니다.
        스트로크에 걸쳐 펜 리프트를 표시합니다(pen_lifts),보간을 건너뜁니다.
        """
        strokes = self.skeleton_strokes
        if not strokes:
            return self._lay_down_ink_grid(writer, target_frames)

        # 여러 스트로크를 일련의 연속 샘플링 포인트로 병합하고 스트로크 전체에 스트로크를 표시합니다.
        samples: list[tuple[int, int]] = []
        pen_lifts: set[int] = set()
        for si, stroke in enumerate(strokes):
            if si > 0:
                pen_lifts.add(len(samples))  # 스트로크 사이에 펜을 들어 올리십시오.
            samples.extend(stroke)

        n = len(samples)
        if n == 0:
            print("  골격 없는 스트로크, 시작 섹션 건너뛰기")
            for _ in range(target_frames):
                writer.write(self._snapshot_with_tip(self.out_w // 2, self.out_h // 2))
            return

        sample_idx_for_frame = self._frame_progress_indices(n, target_frames)

        # 적응형 일시 정지(밀도 결정을 위해 그리드 번호 대신 스트로크 번호 사용)
        pause_frames = self._pause_frame_indices(target_frames, len(strokes))
        if pause_frames:
            print(f"  적응형 일시정지: {len(pause_frames)} 프레임 정지 (모델={self.cfg.pause_mode})")

        written = 0
        last_sample_idx: int | None = None
        report_step = max(1, target_frames // 10)
        for fi, si in enumerate(sample_idx_for_frame):
            # 정지 프레임: 펜 끝 고정
            if fi in pause_frames and last_sample_idx is not None:
                sx, sy = samples[last_sample_idx]
                writer.write(self._snapshot_with_tip(sx, sy))
                written += 1
                if (fi + 1) % report_step == 0:
                    print(f"  쓰기 진행: {int((fi + 1) / target_frames * 100)}%")
                continue

            # 뼈대를 따라 잉크 표시: 이전 프레임의 샘플링 지점부터 현재 프레임의 샘플링 지점까지 원본 이미지의 잉크를 세그먼트별로 표시합니다.
            if last_sample_idx is None:
                self._reveal_ink_segment(samples[si], samples[si])
            else:
                for idx in range(last_sample_idx + 1, si + 1):
                    if idx in pen_lifts:
                        continue
                    self._reveal_ink_segment(samples[idx - 1], samples[idx])

            sx, sy = samples[si]
            writer.write(self._snapshot_with_tip(sx, sy))
            written += 1
            last_sample_idx = si
            if (fi + 1) % report_step == 0:
                print(f"  쓰기 진행: {int((fi + 1) / target_frames * 100)}%")

        # 최종 마무리: 프레임 수 보충
        last = samples[-1]
        while written < target_frames:
            writer.write(self._snapshot_with_tip(*last))
            written += 1
        print(f"  완성된 글쓰기(해골): {n} 샘플링 포인트, {written} 액자")

    # ── 색상 섹션 추가 입구: 누르기 color_fill 해당 스타일에 배포 ──
    def wash_color(self, writer: cv2.VideoWriter, target_frames: int) -> None:
        if self.cfg.color_fill == "contour-wipe":
            return self.wash_color_contour(writer, target_frames)
        return self.wash_color_brush(writer, target_frames)

    # ── brush:획 궤적을 따라 둥근 잉크 브러시를 사용하여 기본 색상을 펼칩니다(기본 스타일).──
    def wash_color_brush(self, writer: cv2.VideoWriter, target_frames: int) -> None:
        path = self.stroke_path
        n = len(path)
        disk = _feathered_disk(self.cfg.brush_radius)
        if n == 0:
            print("  잉크가 없습니다. 색칠 섹션을 건너뛰세요.")
            gaze = self.color_img
            for _ in range(target_frames):
                writer.write(gaze)
            return

        centers = [self._cell_center(cell) for cell in path]
        cell_idx_for_frame = self._frame_progress_indices(n, target_frames)

        written = 0
        last_cell_idx: int | None = None
        for fi, ci in enumerate(cell_idx_for_frame):
            # 현재 프레임의 진행에 따른 색상: 이전 프레임의 그리드부터 현재 그리드까지,
            # 기본 색상의 연속성을 보장하기 위해 다운샘플링으로 건너뛸 수 있는 중간 셀을 칠합니다.
            if last_cell_idx is None:
                self._color_stamp(*centers[ci], disk)
            else:
                for cell_idx in range(last_cell_idx + 1, ci + 1):
                    self._color_stamp(*centers[cell_idx], disk)

            cx, cy = centers[ci]
            writer.write(self._snapshot_with_tip(cx, cy))
            written += 1
            last_cell_idx = ci
            if (fi + 1) % max(1, target_frames // 10) == 0:
                print(f"  색상 진행 추가: {int((fi + 1) / target_frames * 100)}%")

        # 닫는 부대
        last = centers[-1]
        while written < target_frames:
            writer.write(self._snapshot_with_tip(*last))
            written += 1
        print(f"  색상 추가가 완료되었습니다: {n} 그리드, {written} 액자")

    # ── contour-wipe:윤곽 인식 하향식 스캐닝 및 색상 지정 ──
    def wash_color_contour(self, writer: cv2.VideoWriter, target_frames: int) -> None:
        """
        색상은 획 궤적을 따라 브러싱되지 않고 위쪽에서 아래쪽으로 스윕되어 앞쪽 가장자리가 드러납니다.
        윤곽(저항)을 만날 때 앞쪽 가장자리가 먼저 막힙니다.≈1 공제 delay_px),그러다가 그 아래 옅어지는 그림자가 천천히 지나가고,
        형태"선을 따라 색상이 퍼집니다."지각. 펜촉을 수평으로 앞뒤로 쓸어 핸드 페인팅을 시뮬레이션합니다.
        """
        cfg = self.cfg
        h, w = self.out_h, self.out_w

        if target_frames <= 0:
            print("  컬러 프레임 없음, 건너뛰기 contour-wipe 부분")
            return

        # 일회성 사전 계산: 저항장, 물결 경계, 픽셀 공제, 행 좌표 그리드
        resistance = self._build_resistance_field()
        wave = _build_wipe_wave(w)
        delay_px = int(np.clip(h * cfg.wipe_delay_ratio, 12, 52))
        blocks = max(1, cfg.wipe_blocks)
        ys = np.arange(h, dtype=np.float32)[:, None]   # (H,1),프레임별 다중화

        # 묶음 self.drawn 재설정"선 그리기가 완료되었습니다."상태 (brush 존재하다 lay_down_ink 나중에 계속, 여기서도 계속)
        # color_img 목표를 밝히는 것입니다
        color_src = self.color_img.astype(np.float32)

        print(f"  contour-wipe: {w}x{h}, delay_px={delay_px}, 운행횟수={blocks}")

        written = 0
        # 국경을 공개하세요 -delay_px 주사 h+delay_px,전체 범위
        sweep = h + 2 * delay_px
        report_step = max(1, target_frames // 10)

        for fi in range(target_frames):
            # 글로벌 진행(정현파 완화 포함):0 → 1
            if target_frames == 1:
                progress = 1.0
            else:
                progress = fi / (target_frames - 1)
            lead = _ease_in_out_sine(progress) * sweep - delay_px

            # 마스크 공개:y <= lead + wave[x] - resistance[y,x]*delay_px
            threshold = lead + wave[None, :] - resistance * delay_px  # (H,W)
            reveal = ys <= threshold                        # (H,W) bool

            # 원색을 드러내다 drawn 은닉처
            self.drawn[reveal] = color_src[reveal]

            # 펜촉을 수평으로 스윕합니다.blocks 왕복, 역방향으로 홀수 운행
            lane = (fi / blocks * 2.0) % 1.0               # 단일 여행 정규화 진행 0..1
            lane = _ease_in_out_sine(lane)
            forward = (int(fi // blocks) % 2 == 0)         # 짝수일 경우 전진, 홀수일 경우 후진
            cursor_x = int(lane * w) if forward else int((1.0 - lane) * w)
            cursor_x = max(0, min(w - 1, cursor_x))

            # 커서 y = 현재 열에는 맨 아래 픽셀 행이 표시되었습니다.
            col_revealed = np.where(reveal[:, cursor_x])[0]
            cursor_y = int(col_revealed[-1]) if col_revealed.size > 0 else 0

            writer.write(self._snapshot_with_tip(cursor_x, cursor_y))
            written += 1
            if (fi + 1) % report_step == 0:
                print(f"  색상 진행 추가(contour-wipe): {int((fi + 1) / target_frames * 100)}%")

        # 최종 마무리: 전체 이미지가 공개되었는지 확인합니다(진행의 마지막 프레임=1 시간 lead≈h+delay_px,이론적으로 전체 범위)
        full_reveal = np.ones((h, w), dtype=bool)
        self.drawn[full_reveal] = color_src[full_reveal]
        last = self._snapshot_with_tip(w // 2, h - 1)
        while written < target_frames:
            writer.write(last)
            written += 1
        print(f"  contour-wipe 마치다: {written} 액자")

    def render_to(self, raw_path: Path, total_ms: int) -> Path:
        cfg = self.cfg
        plan = plan_phases(total_ms, cfg)
        ink_cells = len(self.stroke_path)

        fourcc = cv2.VideoWriter_fourcc(*"mp4v")
        writer = cv2.VideoWriter(str(raw_path), fourcc, cfg.fps, (self.out_w, self.out_h))

        print(f"  잉크 흐름: {len(self.ink_streams)} 조각, 잉크 그리드: {ink_cells}")
        print(
            f"  지속: {total_ms}ms -> 글쓰기 시작 {plan.ink_frames}f / "
            f"색상 추가 {plan.color_frames}f / 시선 {plan.gaze_frames}f (무게 {plan.ratio_label})"
        )

        started = time.time()
        self.lay_down_ink(writer, plan.ink_frames)
        self.wash_color(writer, plan.color_frames)
        # 시선: 원본 이미지 완성
        gaze_img = self.color_img
        for _ in range(plan.gaze_frames):
            writer.write(gaze_img)
        writer.release()
        print(f"  렌더링에는 시간이 걸립니다: {time.time() - started:.1f}s")
        return raw_path


# ──────────────────────────────────────────────────────────────
# 트랜스코딩(시스템 ffmpeg 우선 사항,PyAV 대안, 둘 다 아니라면 유지 mp4v)
# ──────────────────────────────────────────────────────────────
def transcode_h264(src: Path, dst: Path) -> Path:
    """
    묶음 mp4v 원본 비디오는 다음으로 트랜스코딩됩니다. H.264(yuv420p),플레이어 호환성을 향상시킵니다.

    우선 사항:
      1. 체계 ffmpeg 하위 프로세스(최고의 코딩 효율성, 최소 크기,CRF=20)
      2. PyAV(순수한 pip 설치, 시스템 필요 없음 ffmpeg;코딩 효율성은 약간 덜 효율적입니다. CRF=28 볼륨 조절)
      3. 둘 다 아님: 원본 유지 mp4v 코드 및 경고
    """
    # 길1:체계 ffmpeg(권장, 최적의 볼륨)
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is not None:
        cmd = [
            ffmpeg, "-y", "-loglevel", "error",
            "-i", str(src),
            "-c:v", "libx264",
            "-crf", "20",
            "-pix_fmt", "yuv420p",
            str(dst),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode == 0:
            src.unlink(missing_ok=True)
            print(f"  H.264 트랜스코딩 완료(ffmpeg): {dst}")
            return dst
        print(f"  [warn] ffmpeg 트랜스코딩 실패: {res.stderr.strip()}")

    # 길2:PyAV(대안, 순수 pip 설치하다)
    try:
        return _transcode_with_pyav(src, dst)
    except ImportError:
        pass
    except Exception as e:
        print(f"  [warn] PyAV 트랜스코딩 실패: {e}")

    # 길3:없음, 유지 mp4v
    print(f"  [warn] 찾을 수 없음 ffmpeg 그리고 PyAV,원본을 유지하다 mp4v 코딩: {src}")
    print(f"         무엇이든 설치해서 얻으세요 H.264: pip install av  또는 시스템을 설치 ffmpeg")
    return src


def _transcode_with_pyav(src: Path, dst: Path) -> Path:
    """
    사용 PyAV 존재하다 Python 안에서 하세요 H.264 트랜스코딩.PyAV 설치되지 않은 경우 폐기 ImportError.
    PyAV 함께 제공됩니다 libx264 코딩 효율성이 시스템보다 낮습니다. ffmpeg(같은 CRF 낮은 볼륨은 몇 배 더 큽니다),
    따라서 사용 CRF=28 크기와 이미지 품질의 균형을 유지하세요.
    """
    import av
    input_container = av.open(str(src), mode="r")
    in_stream = input_container.streams.video[0]
    width = in_stream.codec_context.width
    height = in_stream.codec_context.height
    fps = in_stream.average_rate

    output_container = av.open(str(dst), mode="w")
    out_stream = output_container.add_stream("h264", rate=fps)
    out_stream.width = width
    out_stream.height = height
    out_stream.pix_fmt = "yuv420p"
    out_stream.options = {"crf": "28", "preset": "medium"}

    for frame in input_container.decode(video=0):
        packet = out_stream.encode(frame)
        if packet:
            output_container.mux(packet)
    # flush
    packet = out_stream.encode(None)
    if packet:
        output_container.mux(packet)

    output_container.close()
    input_container.close()
    src.unlink(missing_ok=True)
    print(f"  H.264 트랜스코딩 완료(PyAV): {dst}")
    return dst


# ──────────────────────────────────────────────────────────────
# CLI
# ──────────────────────────────────────────────────────────────
def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="이미지를 스트리밍 필기 화이트보드 애니메이션 비디오로 렌더링"
    )
    p.add_argument("image", help="이미지 경로를 입력하세요 (PNG/JPG/JPEG/BMP/TIFF)")
    p.add_argument("--out-dir", default="./out", help="출력 디렉터리 (기본: ./out)")
    p.add_argument("--total-ms", type=int, default=10000, help="비디오의 총 재생 시간(밀리초) (기본: 10000)")
    p.add_argument("--bare-tip", action="store_true", help="펜촉 쌓기 없음/손을 가리는 것")
    p.add_argument(
        "--pen-image", default=str(DEFAULT_HAND_PNG),
        help="커스텀 펜촉/손 재료 경로 (기본: skill 내장 drawing-hand.png)",
    )
    p.add_argument("--fps", type=int, default=None, help="기본 프레임 속도 재정의")
    p.add_argument("--grid-edge", type=int, default=None, help="기본 그리드 측면 길이 재정의")
    p.add_argument("--brush-radius", type=int, default=None, help="기본 브러시 반경 재정의")
    p.add_argument(
        "--color-fill", default="contour-wipe", choices=["brush", "contour-wipe"],
        help="컬러 스테이지 컬러링 스타일 추가: contour-wipe 윤곽 인식 하향식 스캐닝 (기본); brush 획 경로를 따라 브러시",
    )
    p.add_argument(
        "--wipe-decay", type=float, default=None,
        help="contour-wipe: 저항장의 라인별 하향 감쇠 계수 (기본 0.86,작을수록 윤곽선을 더 빨리 통과합니다.)",
    )
    p.add_argument(
        "--wipe-delay-ratio", type=float, default=None,
        help="contour-wipe: 등고선의 앞 가장자리 공제 비율×h (기본 0.04,윤곽이 클수록 유지 기간이 길어집니다.)",
    )
    p.add_argument(
        "--wipe-blocks", type=int, default=None,
        help="contour-wipe: 펜촉이 앞뒤로 수평으로 획을 긋는 횟수 (기본 18)",
    )
    p.add_argument(
        "--pause", default="heavy", choices=["auto", "off", "light", "heavy"],
        help="리듬 시작 및 일시 정지: heavy 분명한(기본); auto 밀도별 자동 비닝; off 폐쇄; light 소량",
    )
    p.add_argument(
        "--ink-path", default="grid", choices=["grid", "skeleton"],
        help="시작 스트로크 경로: grid 그리드 중심 보간(기본); skeleton 뼈대 수준 픽셀 추적(선을 더 정확하게 맞춥니다)",
    )
    return p.parse_args(argv)


def _build_cfg(args: argparse.Namespace) -> Config:
    kw: dict = {}
    if args.fps is not None:
        kw["fps"] = args.fps
    if args.grid_edge is not None:
        kw["grid_edge"] = args.grid_edge
    if args.brush_radius is not None:
        kw["brush_radius"] = args.brush_radius
    if args.color_fill is not None:
        kw["color_fill"] = args.color_fill
    if args.wipe_decay is not None:
        kw["wipe_decay"] = args.wipe_decay
    if args.wipe_delay_ratio is not None:
        kw["wipe_delay_ratio"] = args.wipe_delay_ratio
    if args.wipe_blocks is not None:
        kw["wipe_blocks"] = args.wipe_blocks
    if args.pause is not None:
        kw["pause_mode"] = args.pause
    if args.ink_path is not None:
        kw["ink_path_mode"] = args.ink_path
    return Config(**kw)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    cfg = _build_cfg(args)

    print("=" * 56)
    print("스트리밍 필기 애니메이션 렌더러")
    print("=" * 56)

    image_bgr = _imread_any(args.image)
    if image_bgr is None:
        print(f"[err] 이미지를 읽을 수 없습니다: {args.image}")
        return 1

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    raw_path = out_dir / f"stream_{ts}.mp4"
    h264_path = out_dir / f"stream_{ts}_h264.mp4"

    pen_png = Path(args.pen_image) if args.pen_image else None
    renderer = StreamBoardRenderer(image_bgr, cfg, pen_png, args.bare_tip)
    print(f"  입력하다: {args.image}")
    print(f"  출력 크기: {renderer.out_w}x{renderer.out_h}, 프레임 속도: {cfg.fps}")

    renderer.render_to(raw_path, args.total_ms)
    final = transcode_h264(raw_path, h264_path)

    size_mb = final.stat().st_size / (1024 * 1024)
    print(f"\n최종 영상: {final}")
    print(f"  파일 크기: {size_mb:.2f} MB")
    print("=" * 56)
    print("마치다")
    # 마지막 줄은 상위 계층의 캡처를 용이하게 하기 위한 최종 경로를 출력합니다.
    print(f"OUTPUT={final}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
