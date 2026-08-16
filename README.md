# SRT 화이트보드 애니메이션 스킬

[English](README.en.md)

SRT 자막을 설명 순서대로 그려진 화이트보드 손으로 그린 ​​비디오로 변환하는 기술입니다. **파티션 마스크 배열**과 **스트리밍 필기 드로잉**을 결합합니다. 각 요소는 자막에 이어 순서대로 나타나고 펜촉은 해당 영역에 잉크를 지속적으로 떨어뜨린 다음 점차 색상을 추가하고 최종적으로 MP4로 내보냅니다.

지식 설명, 이야기 이야기, 코스 자막 또는 짧은 비디오 카피를 따뜻한 베이지색 종이에 손으로 그린 ​​애니메이션으로 만드는 데 적합합니다.

## 효과 예시

**장면: 원숭이산이 바나나를 잡는 장면** - 자막의 서사적 순서를 따라 바위산과 꼬마원숭이, 바나나를 잡는 큰원숭이, 구경꾼의 모습이 차례로 그려집니다.

![몽키 마운틴 잡기 바나나: SRT 화이트보드 애니메이션 시연](examples/scene-01-monkey-mountain-stream.gif)

원본 라인 아트: [PNG 보기](examples/scene-01-monkey-mountain.png).

## 핵심역량

- SRT 자막을 구문 분석하고 장면을 권장 지속 시간인 25~35초로 분할합니다.
- 먼저 각 장면이 하나의 핵심 의미만 표현하도록 스토리보드와 일러스트레이션 전략을 출력합니다.
- 화면 좌표가 아닌 자막 이벤트를 기반으로 요소에 대한 의미적 그리기 순서 설정
- `annotation.json`를 사용하여 지역, 타이밍, 자막 상관 관계 및 중복 보호 영역을 관리합니다.
- 각 영역은 연속 흐름 필기를 사용합니다. 먼저 `ink`로 선 초안을 배치한 다음 `color`로 색상을 추가합니다.
- 영역, 순서, 시간 및 자막 연결을 조정할 수 있는 브라우저 미리보기 지원
- 장면별 렌더링 및 다중 장면 병합 지원, 완전한 MP4 출력

## 일하는 방법

이 스킬의 핵심은 '자막 중심의 단계별 확인'이다. 스토리보드, 선화 또는 주석이 아직 마무리되지 않은 경우 렌더링 비용 낭비를 방지하려면 각 단계가 완료된 후 확인을 기다립니다.

1. SRT를 분석하고 스토리보드와 일러스트레이션 전략을 출력합니다.
2. 확인 후 통일된 스타일의 선화가 생성됩니다.
3. 라인 초안을 확인한 후 자막과 원본 이미지를 기반으로 주석을 생성하고 미리보기 플랫폼에 로드합니다.
4. 주석을 확인한 후 파티션 및 방향 검사 맵을 생성합니다.
5. 미리보기 플랫폼에서 영역, 설명 순서, 타이밍 및 자막 연결을 조정하고 저장합니다.
6. 최종 주석을 확인한 후 MP4 장면을 장면별로 렌더링합니다.
7. 다중 막 프로젝트는 각 막의 완료가 확인된 후 병합됩니다.

## 시각적 사양

- 따뜻한 베이지색 종이 배경: `#F5EBD7` 추천
- 빨간색, 주황색, 파란색으로 몇 가지 개념적 장식만 있는 어두운 회색 스케치 선
- 손으로 그린 ​​미니멀한 배경, 깔끔한 배경, 넉넉한 여백
- 장면 텍스트, 라벨, 사진, 3D 효과 또는 복잡한 텍스처가 없습니다.

## 설치 및 환경

Skill에는 별도의 Python 가상 환경 준비 스크립트가 함께 제공됩니다. 첫 번째 실행 시 실행됨:

```bash
python scripts/prepare_env.py --check
python scripts/prepare_env.py
```

성공 후 첫 번째 명령은 `ENV_PY=<경로>`를 출력합니다. 종속성 격리를 보장하려면 후속 렌더링에 이 인터프리터를 사용하세요.

## 프로젝트 재료 구조

```text
자산/화이트보드/<프로젝트 이름>/
├── 장면-01-<이름>.png
├── scene-01-<이름>.annotation.json
├── scene-01-<이름>-whiteboard.mp4
└── scene-01-<이름>-preview.mp4
```

그림과 라벨의 이름은 동일해야 합니다. 예를 들어 `scene-01-demo.png`는 `scene-01-demo.annotation.json`에 해당합니다.

## 주석 형식

각 요소는 원본 이미지의 정수 픽셀 좌표를 사용하며 `sequence`, `subtitle` 및 `narrativeRole`를 통해 자막의 이벤트와 연결됩니다. 영역은 "장면설정 → 핵심인물/대상 → 행위 또는 변화 → 반응/결과" 순으로 정렬되어야 한다.

```json
{
  "sceneId": "scene-01",
  "canvas": { "width": 1672, "height": 941 },
"storyBasis": "작은 원숭이가 원숭이 산에서 바나나를 들고 있었습니다. 아이들이 지켜보는 가운데 큰 원숭이가 바나나를 빼앗아갔습니다.",
  "sceneDurationMs": 9000,
  "elements": [
    {
      "id": "rockery",
"label": "원숭이 산 장면",
      "sequence": 1,
"narrativeRole": "이야기의 장면",
"subtitle": "작은 원숭이가 원숭이 산 꼭대기에 앉아 손에 바나나를 들고 있습니다.",
      "type": "structure",
      "region": { "x": 20, "y": 120, "width": 540, "height": 780 },
      "reveal": {
        "direction": "top_to_bottom",
        "startMs": 300,
        "durationMs": 2600,
        "maskPaddingPx": 22,
        "protectedRegions": []
      },
      "handPath": { "start": [290, 130], "end": [290, 890], "easing": "easeInOut" }
    }
  ]
}
```

`direction` 및 `handPath`는 미리보기 테이블의 직사각형 프록시입니다. 실제 손글씨의 마지막 부분은 스트리밍 페인터에 의해 자동으로 생성됩니다. 서로를 차단하는 객체의 경우 앞선 요소의 `protectedRegions`에 지연이 필요한 영역을 표시하여 후속 콘텐츠가 미리 노출되지 않도록 합니다.

## 일반적인 명령

자막을 구문 분석하고 추천 스토리보드를 생성합니다.

```bash
파이썬 scripts/parse_srt.py <자막.srt> --target-sec 30 --min-sec 25 --max-sec 35
```

영역 검사 지도 생성:

```bash
python scripts/render_annotation_preview.py <그림 경로> <주석 경로> <미리보기 이미지 출력 경로>
```

`assets/preview.html`를 열고 "폴더 열기"를 사용하여 장면 디렉터리를 로드하면 영역, 시퀀스, 시간 및 자막 연결을 편집할 수 있습니다.

단일 장면 렌더링:

```bash
<ENV_PY> scripts/render_stream_whiteboard.py <그림 경로> <주석 경로> <Output.mp4> assets/drawing-hand.png \
  --ink-path grid --color-fill contour-wipe
```

여러 막 병합:

```bash
<ENV_PY> scripts/merge_scenes.py --inputs 막 1.mp4 막 2.mp4 막 3.mp4 --output final.mp4
```

## 품질 확인

- 첫 번째 프레임은 미리 선이 노출되지 않은 깨끗하고 따뜻한 베이지색 종이 배경입니다.
- `canvas`는 원본 이미지와 동일한 크기이며 모든 영역은 캔버스 내 정수 픽셀 좌표입니다.
- `sequence`, `startMs`는 자막의 서술 순서와 일치합니다.
- 중간 프레임에서는 시작되지 않은 영역과 보호된 영역이 미리 나타나지 않습니다.
- 펜촉은 현재 흐르는 손글씨에 가깝습니다. 선 그리기가 명확하면 `--ink-path skeleton`를 선택할 수 있습니다
- 각 막이 끝난 후 최소 0.5초 동안 전체 그림 속에 머물러 보세요. 여러 막을 병합하는 순서는 자막 스토리보드와 일치합니다.

## 창고 콘텐츠

```text
srt-whiteboard-animation/
├── SKILL.md # 완전한 작업 흐름 및 제약 조건
├── assets/
│ ├── drawing-hand.png # 손 재료
│ ├── preview.html # 로컬 편집 미리보기 플랫폼
├── 예시/ # README 케이스 자료
├── scripts/
│ ├── parse_srt.py # 자막 분석 및 스토리보드 제안
│ ├── render_annotation_preview.py # 마크 검사 차트
│ ├── render_stream_whiteboard.py # 스트리밍 필기 MP4 렌더러
│ ├── merge_scenes.py # 여러 장면 병합
│ └── prepare_env.py # 종속성 환경 준비
└── Agents/openai.yaml # 코덱스 메타데이터
```

## 기여하다

이슈나 풀 요청(Pull Request)을 제출하실 수 있습니다. 그리기 논리와 관련된 모든 변경 사항은 실제 자막, 주석 및 완성된 장면을 사용하여 마스크 보호, 타이밍 및 최종 이미지를 확인해야 합니다.

## 라이센스

이 프로젝트는 MIT 라이선스를 기반으로 한 오픈 소스입니다. 자세한 내용은 [LICENSE](LICENSE)를 참조하세요.

## 작가 소개

양어를 좋아하는 노인 / AI 빌더 / AI 팀을 활용해 1인 기업을 만들어 보세요.

Douyin, Bilibili, 공개 계정: Jiang 형제는 Laodeng입니다.
