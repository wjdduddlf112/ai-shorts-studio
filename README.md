# AI Shorts Studio

한국어 롱폼 동영상에서 독립적으로 볼 수 있는 구간을 골라 세로 MP4와 한국어 자막을 만드는 로컬 CLI입니다. Windows 10/11과 Python 3.11을 기준으로 구성했습니다. 동영상과 대본은 로컬에서 처리합니다. 의존성과 모델을 처음 받을 때 인터넷 연결이 필요하며, 실행에 유료 AI API 키는 필요하지 않습니다.

## Windows 설치

PowerShell에서 프로젝트 폴더로 이동한 뒤 실행합니다.

```powershell
powershell -ExecutionPolicy Bypass -File scripts/setup.ps1
```

설치 스크립트는 Python 3.11, FFmpeg·FFprobe, Ollama를 확인합니다. 빠진 도구는 Windows App Installer의 `winget`으로 설치합니다. 수동 설치 시 Python Launcher(`py`), FFmpeg와 FFprobe, Ollama를 PATH에 추가한 뒤 다시 실행합니다. FFmpeg 빌드에 `ass` 필터와 `libx264` 인코더가 있어야 합니다. 한글 폰트에는 Windows 기본 맑은 고딕이나 Noto Sans CJK KR을 사용할 수 있습니다.

스크립트는 `.venv`를 만들고 선택된 Whisper와 Qwen 가중치를 받습니다. 설치만 하려면 `-SkipModelDownloads`, 규칙 기반 편집으로 시작하려면 `-WithoutOllama`를 붙입니다. 후자의 경우 Whisper는 정상적으로 준비됩니다.

```powershell
.\.venv\Scripts\Activate.ps1
python -m app.main doctor
python -m app.main process "input/sample.mp4"
python -m app.main process "input"
python -m app.main watch
```

가상환경 활성화 없이 아래 래퍼를 사용할 수 있습니다. `run.ps1`에는 파일이나 폴더를 넘깁니다. 배치 처리에는 해당 폴더 바로 아래의 동영상이 포함됩니다.

```powershell
powershell -ExecutionPolicy Bypass -File scripts/run.ps1 "input/sample.mp4"
powershell -ExecutionPolicy Bypass -File scripts/watch.ps1
```

MP4, MOV, MKV, M4V, WebM, AVI를 입력할 수 있습니다. 파일 형식별 디코딩 범위는 설치된 FFmpeg 빌드에 따릅니다. 음성 트랙이 여러 개면 기본 트랙을 사용하고, 기본 트랙 표시가 없으면 첫 번째 트랙을 사용합니다.

### Linux에서 개발 및 테스트

시스템에 Python 3.11 이상, FFmpeg, FFprobe, 한글 폰트를 설치한 뒤 프로젝트 루트에서 실행합니다. Debian에서는 `ffmpeg`와 `fonts-noto-cjk` 패키지를 사용할 수 있습니다.

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m app.main doctor
python -m app.main prepare
python -m pytest -q
```

LLM을 사용하려면 별도 터미널에서 `ollama serve`를 시작하고, `ollama pull qwen2.5:1.5b`로 모델을 준비합니다. Ollama의 클라우드 기능을 끄려면 서버를 시작하기 전에 `OLLAMA_NO_CLOUD=1`을 설정합니다. Windows PowerShell에서는 `$env:OLLAMA_NO_CLOUD = '1'`을 사용합니다. 이미 동작하는 Ollama를 사용할 때도 이 CLI는 루프백 주소와 설치된 로컬 모델만 대상으로 삼습니다.

## 설정

기본 처리 설정은 `config/default.yaml`, 제목·자막·로고 디자인은 `config/brand.yaml`입니다. 상대 경로는 프로젝트 루트를 기준으로 해석합니다. 별도 설정을 선택할 때는 서브명령 앞에 옵션을 둡니다.

```powershell
python -m app.main --config config/custom.yaml --brand config/brand.yaml process "input/sample.mp4"
```

| 설정 | 기본 동작 |
| --- | --- |
| `whisper.model`, `whisper.device` | CUDA를 사용할 수 있으면 Small을 선택합니다. 감지된 NVIDIA VRAM이 약 8GB 이상이면 Medium을 선택합니다. CPU는 RAM 8GiB 이상에서 Small, 그 아래에서 Base를 사용합니다. CUDA 초기화 또는 추론 실패 시 동일 모델로 CPU int8을 재시도합니다. |
| `highlights.mode`, `highlights.ollama_model` | `auto`에서 로컬 Qwen 2.5 1.5B를 기본으로 사용합니다. VRAM 약 8GB 이상, RAM 8GiB 이상이면 7B를 우선합니다. 선택 가능한 로컬 모델이 없거나 응답 검증에 실패하면 규칙 기반 결과를 사용하고 이유를 기록합니다. `rules`는 모델 호출을 생략합니다. |
| `highlights.max_clips`, `highlights.min_score` | 영상당 최대 5개입니다. 30~60초를 선호하며 15~90초를 허용합니다. 점수가 낮거나 이미 선택된 구간과 상당 부분 겹치는 후보를 제외합니다. |
| `layout.mode` | `auto`, `face_focus`, `presentation`, `original_fit` 중 선택합니다. 안정적인 얼굴이나 PIP를 찾기 어려우면 `original_fit`을 사용합니다. |
| `layout.pip_region`, `layout.slides_region` | 수동 박스를 지정합니다. 가로·세로를 각각 0~1로 정규화한 `x`, `y`, `width`, `height`를 씁니다. PIP만 지정하면 상단에 원본 화면이 들어갑니다. |
| `render` | 1080×1920, 30fps, H.264, AAC, yuv420p MP4입니다. 해상도를 변경할 때는 9:16의 짝수 픽셀 크기를 사용합니다. |
| `brand` | 기본은 흰 자막, 파란 키워드, 어두운 외곽선, 2줄 이내입니다. 폰트, 글자 크기, 색, 위치, 강조 단어, 상단 제목과 로고를 조정할 수 있습니다. `font_dir`을 사용하면 포함할 TTF·OTF·TTC를 지정할 수 있습니다. |
| `watch` | 기본적으로 2초마다 입력 폴더를 확인합니다. 파일 크기와 수정 시간이 15초 동안 유지되면 시작하며, Windows에서는 쓰기 핸들이 열려 있는지도 확인합니다. |

Whisper 모델명을 `small`이나 `medium`처럼 명시하거나, 이미 받은 CTranslate2 모델 폴더의 절대 경로 또는 `models/…` 경로를 지정할 수 있습니다. 로컬 캐시를 먼저 확인합니다. `doctor`의 CUDA 표시는 CTranslate2의 장치 감지 결과입니다. Windows에서 NVIDIA GPU를 사용하려면 설치한 CTranslate2 버전에 맞는 NVIDIA 드라이버, CUDA 및 cuDNN 런타임이 PATH에서 로드되어야 합니다. GPU가 감지돼도 런타임이 맞지 않으면 CPU로 재시도합니다.

## 하이라이트와 자막

FFprobe로 입력 메타데이터를 읽고, Faster-Whisper가 VAD를 적용해 발화와 단어별 타임스탬프를 추출합니다. 대본 JSON에는 단어 확률, 구간 평균 로그 확률, 무음 확률이 포함됩니다. 대본은 원본의 SHA-256, Whisper 모델과 분석 옵션을 기준으로 캐시합니다.

긴 대본은 겹치는 창으로 나눠 분석합니다. Qwen은 프로그램이 추린 발화 경계 후보를 평가합니다. 각 후보는 도입 3초의 흥미, 독립성, 완결성, 정보 전달, 시청자 관심도, 맥락 보존, 간결성의 점수를 받습니다. 프로그램이 구간 ID와 제목·요약에 쓸 문장 번호를 원본 대본과 대조합니다. 제목, 핵심 요약, 해시태그에는 대본에서 추출한 표현을 사용합니다. 규칙 기반 후보는 `method: rules`로 기록됩니다. 적합한 구간이 없으면 대본, 빈 후보 목록, 처리 보고서를 저장합니다.

Face Focus는 OpenCV가 반복 감지한 얼굴 위치를 평활화해 크롭합니다. Presentation은 화면을 상하로 나누고 코너의 PIP 얼굴을 하단에 확대합니다. 자동 모드의 상단에는 원본 전체를 보존하므로 작은 PIP가 함께 보일 수 있습니다. 원하는 발표 영역만 보이게 하려면 `slides_region`을 지정합니다. Original Fit은 화면 비율을 유지하고 블러 또는 단색 배경으로 여백을 채웁니다.

SRT와 ASS 시각은 각 클립 시작점을 기준으로 합니다. FFmpeg와 libass가 ASS 자막을 영상에 삽입합니다. SRT에는 표시 텍스트가, ASS에는 스타일과 강조가 포함됩니다. ASS에서 제어 문자로 해석될 수 있는 역슬래시와 중괄호는 전각 글리프로 표시합니다. 음성 인식 오류와 전문용어는 게시 전에 확인하세요.

## 자동 처리와 결과

`watch` 실행 후 `input/`에 동영상을 복사합니다. 대용량 파일은 다른 곳에서 복사를 마친 뒤 입력 폴더로 이동하거나, 복사 중에는 `.partial` 확장자를 쓰고 끝난 뒤 원래 확장자로 바꾸면 즉시 준비 여부를 구분할 수 있습니다. `watch --once`는 시작 시 발견한 안정된 파일을 처리한 뒤 종료합니다.

성공 결과는 `output/<파일명>--<원본해시>-<설정해시>/`에 저장됩니다.

```text
transcript.json
highlights.json
report.json
short_01.mp4
short_01.srt
short_01.ass
```

클립이 더 있으면 같은 형식으로 번호를 추가합니다. `report.json`에 처리 시간, 모델, 캐시 사용 여부, 후보 결과, 실제 화면 구성 및 FFprobe 검증 정보가 있습니다. 로그는 `logs/studio.log`와 `logs/jobs/`에 남습니다. 처리에 실패한 파일은 원본을 그대로 둡니다. 오류를 수정한 뒤 같은 명령을 다시 실행할 수 있습니다. 성공 결과를 강제로 다시 만들려면 `process "input/sample.mp4" --force`를 쓰세요. 대본은 재사용하고 이전 결과도 보존합니다.

동일한 원본과 설정의 결과를 이미 생성했다면 작업 인덱스에서 기존 결과를 반환합니다. 이름이 다른 동일 파일에도 적용됩니다. 새 결과는 모든 클립의 검증과 원본 무결성 확인이 끝난 뒤 공개됩니다.

## 검증 범위

자동화 테스트는 FFmpeg로 생성한 영상과 한국어 가상 대본으로 레이아웃별 렌더링, 해상도·코덱, 자막 시간, 폴더 안정성, 중복 감지 및 오류 기록을 재현합니다. 이 테스트는 음성 인식 모델을 실행하지 않습니다.

별도 종단 간 실행에서는 공개 한국어 녹음과 화면 공유 강의로 Faster-Whisper, 로컬 Qwen 및 1080×1920 렌더링을 실행했습니다. 실제 얼굴이 있는 공개 영상으로 Face Focus도 검증했습니다. 이 빌드의 검증 환경은 Debian CPU입니다. Windows에서는 PowerShell 설치와 CUDA의 실기 검증이 남아 있습니다. 사용자의 발표·화면 공유·PIP 원본에 대한 편집 품질 검증이 남아 있습니다.

장시간 원본에서의 인식 정확도, 촬영 환경에 따른 자동 얼굴 감지, 문맥을 이해하는 제목의 품질은 후속 검증 대상입니다. 이 버전에는 CLI와 폴더 감시를 포함합니다. 계정, 웹 UI, 클라우드 서버, 소셜 자동 게시 및 조회수 분석은 후속 범위입니다.
