# AI Shorts Studio

한국어 롱폼 동영상에서 독립적으로 볼 수 있는 구간을 골라 세로 MP4와 한국어 자막을 만드는 로컬 데스크톱 프로그램과 CLI입니다. Windows 10/11 x64와 Python 3.11 x64를 기준으로 구성했습니다. 동영상과 대본은 로컬에서 처리합니다. 의존성과 모델을 처음 받을 때 인터넷 연결이 필요하며, 실행에 유료 AI API 키는 필요하지 않습니다.

## Windows 데스크톱

1. GitHub Releases에서 `AI-Shorts-Studio-0.7.1-win-x64.exe`를 내려받아 실행합니다. 설치 프로그램은 사용자 계정의 `%LOCALAPPDATA%\Programs\AI Shorts Studio`에 설치합니다. 기존 설치를 업데이트할 때는 앱을 닫고 같은 폴더에 설치하세요. 설정, 입출력 영상, 모델, 캐시와 로컬 채널 인증을 보존합니다. EXE는 코드 서명 없이 제공되며, 함께 제공되는 SHA-256으로 확인할 수 있습니다. [GitHub Releases](https://github.com/wjdduddlf112/ai-shorts-studio/releases/latest)
2. 완료 화면이나 시작 메뉴에서 **AI Shorts Studio**를 실행합니다. 첫 실행은 Windows App Installer의 `winget`으로 필요한 Python·FFmpeg·Ollama를 설치하고, 메모리와 CUDA 상태에 맞는 Whisper·Ollama 모델을 준비합니다. 처음에는 인터넷 연결과 모델을 내려받을 디스크 공간이 필요합니다. 호환 CUDA를 쓸 수 없으면 Whisper는 CPU로 동작합니다.
3. 시작 메뉴의 **AI Shorts Studio Diagnose**로 도구·GPU 상태를 확인하고, **AI Shorts Studio Repair**로 설치를 복구할 수 있습니다. 복구 작업은 입력 영상, 생성된 쇼츠, 캐시와 모델을 보존합니다. 설치·복구 로그는 설치 폴더의 `logs/windows-bootstrap.log`에 기록됩니다.

소스에서 설치할 때는 프로젝트 폴더에서 아래 명령을 실행한 뒤 **AI Shorts Studio.cmd**를 더블클릭하세요.

```powershell
powershell -ExecutionPolicy Bypass -File scripts/setup.ps1 -Desktop
```

- 영상이나 폴더를 드래그 앤 드롭하거나 선택한 뒤 **AI 분석 시작**을 누릅니다. **자동 처리**를 켜면 설정된 `input` 폴더를 감시합니다.
- **생성된 쇼츠**에서 영상을 골라 재생합니다. 제목, 원본 기준 시작·종료 시각, 자막, 화면 구성을 수정하고 **선택 쇼츠 재렌더링**을 누릅니다. 편집본은 해당 작업의 `edits/`에 새 버전으로 저장됩니다.
- **편집 강도**로 무음과 인접한 완전 반복 발언의 자동 정리를 조절합니다. **속도**에서 자동 추천 또는 1.00~1.50배속을 선택합니다. 도입부 확대와 자막 강조도 선택할 수 있습니다. 편집 표는 원본 시간, MP4·SRT·ASS는 출력 시간을 표시합니다. 미리보기 위에 하이라이트 선정 방식과 적용·추천 속도가 표시됩니다.
- 범위를 늘렸다면 **구간 자막 불러오기**로 원본 대본에서 새 범위의 자막을 채울 수 있습니다. 이 동작은 편집 표의 자막을 교체합니다.
- **설정**에서 Whisper·Ollama 모델, 연산 장치, 자막 글꼴·색·여백을 바꿀 수 있습니다. 설정은 GUI에 저장됩니다. 실행 오류는 `logs/desktop.log`에서 확인하세요.

직접 실행하려면 `.\.venv\Scripts\python.exe -m app.desktop`를 사용하세요. GUI 의존성은 `-Desktop`을 지정할 때만 설치됩니다.

### 작업 중단

분석·렌더링 중에는 하단의 **작업 중단**을 누르거나 창을 닫을 때 중단 여부를 선택할 수 있습니다. 정리가 끝나면 원본과 완료 결과는 유지되고 작업 이력에는 **사용자 중단**으로 기록됩니다. 중단한 영상은 파일을 다시 추가해 수동으로 처리할 수 있습니다. 자동 처리에서는 같은 원본 버전을 건너뜁니다. Google 업로드 요청이 이미 전송됐다면 마지막 서버 응답이나 게시 이력을 확인하세요.

### 채널 브랜드

- **채널 브랜드 → 상단 타이틀**은 1080×1920 기준 기본 100px, 20~250px를 지원합니다. 본편 전체, 지정 시간(1~180초), 숨김 중에서 고를 수 있습니다. 글꼴, 색, 정렬, 안전 여백, 줄 간격, 외곽선과 자동 맞춤을 조절하면 실제 ASS 렌더러로 배치를 미리 보여줍니다. 저장한 구버전 프리셋의 크기와 표시 시간은 유지됩니다.
- **쇼츠 편집**에서 상단 타이틀과 YouTube 게시 제목을 따로 지정합니다. 표시 방식은 기본적으로 현재 채널 브랜드를 따릅니다. 개별 쇼츠에서 표시 방식을 바꾸면 해당 쇼츠에 적용됩니다. **타이틀 미리보기**에서 배치를 확인한 뒤 **선택 쇼츠 재렌더링**으로 반영하세요.
- **영상과 믹스**에서 각각 30초 이하의 인트로·아웃트로와 배경음악을 선택합니다. 배경음악과 효과음의 음량은 별도로 설정하고, 덕킹 강도를 조절해 발언이 있는 동안 배경음악을 낮출 수 있습니다. 인트로가 있으면 본편의 타이틀과 SRT·ASS도 그 길이만큼 이동합니다.
- **효과음 등록**에서 시작·종료, 핵심 발언, 통계, 반전, 장면 전환에 쓸 파일을 바꿀 수 있습니다. 등록한 효과음은 처음 약 0.54초를 사용합니다. **기본 효과음 6종 WAV 저장**으로 프로그램이 합성한 소리를 CC0 WAV로 내보낼 수 있습니다. [CC0](https://creativecommons.org/publicdomain/zero/1.0/)
- 채널 이름을 입력한 뒤 **프리셋 저장 및 적용**을 누릅니다. 다른 채널 작업은 저장한 프리셋을 불러와 적용하세요. 이 화면에서 연결된 YouTube 채널 이름을 가져올 수도 있습니다. 미디어는 선택한 경로에서 읽으므로 원본을 이동한 경우 파일을 다시 지정하세요.

### YouTube 다운로드와 게시

- **YouTube URL 추가**에 동영상 한 개의 주소를 붙여 넣고 소유권 또는 다운로드·편집 권한을 확인합니다. 다운로드가 끝나면 `input/youtube/`의 MP4에 기존 분석이 이어집니다. 재생 목록과 진행 중인 라이브는 처리 대상에서 제외됩니다.
- Google Cloud 프로젝트에서 **YouTube Data API v3**를 사용 설정하고, Google Auth Platform에서 **데스크톱 앱** 유형의 OAuth 클라이언트를 만듭니다. 테스트 상태라면 연결할 계정을 테스트 사용자로 추가하세요. **YouTube 채널 → OAuth JSON 파일로 채널 연결**에서 해당 파일을 선택하고 브라우저에서 본인 채널을 승인합니다. Windows는 사용자별 DPAPI로 연결 정보와 업로드 기록을 보호합니다. 원본 OAuth JSON은 저장소 밖에 보관하세요. [Google 데스크톱 OAuth 안내](https://developers.google.com/identity/protocols/oauth2/native-app)
- **선택 쇼츠 게시**에서 로컬 모델이 작성한 제목·설명·해시태그를 검토하고, 시청 대상과 비공개·일부 공개·공개 범위를 선택합니다. 예약 시에는 현재 PC의 현지 시각을 입력합니다. **YouTube 채널**에서 게시 이력과 연결 해제를 확인할 수 있습니다. 중단된 업로드는 같은 쇼츠를 선택해 이어서 시도할 수 있습니다. 마지막 요청의 결과가 불확실하면 YouTube Studio에서 게시 여부를 확인하세요.
- 자동 업로드는 기본값이 꺼짐입니다. **YouTube 채널**에서 직접 활성화하면 새로 생성된 쇼츠에만 적용됩니다. YouTube의 API 할당량과 프로젝트 공개 심사 상태에 따라 공개 설정 또는 예약 게시가 제한될 수 있습니다. [YouTube 업로드 API](https://developers.google.com/youtube/v3/docs/videos/insert)

## Windows 설치

PowerShell에서 프로젝트 폴더로 이동한 뒤 실행합니다.

```powershell
powershell -ExecutionPolicy Bypass -File scripts/setup.ps1
```

설치 스크립트는 Python 3.11 x64, FFmpeg·FFprobe, Ollama를 확인합니다. 빠진 도구는 Windows App Installer의 `winget`으로 설치합니다. 수동 설치 시 Python Launcher(`py`), FFmpeg와 FFprobe, Ollama를 PATH에 추가한 뒤 다시 실행합니다. FFmpeg 빌드에 `ass` 필터와 `libx264` 인코더가 있어야 합니다. 한글 폰트에는 Windows 기본 맑은 고딕이나 Noto Sans CJK KR을 사용할 수 있습니다.

스크립트는 프로젝트의 `.venv`에 버전을 고정한 주요 패키지의 바이너리 휠을 설치하고, 의존성 검사와 네이티브 라이브러리 로드 확인을 실행합니다. `-SkipModelDownloads`는 Whisper와 Qwen 모델 다운로드를 생략합니다. `-WithoutOllama`는 Ollama 설치·시작과 Qwen 다운로드를 생략합니다. Ollama가 이미 실행 중인 환경에서 규칙 기반 처리만 하려면 설정 파일의 `highlights.mode`를 `rules`로 지정합니다.

```powershell
.\.venv\Scripts\python.exe -m app.main doctor
.\.venv\Scripts\python.exe -m app.main process "input/sample.mp4"
.\.venv\Scripts\python.exe -m app.main process "input"
.\.venv\Scripts\python.exe -m app.main watch
```

아래 래퍼는 새 PowerShell 창에서도 Windows의 사용자 및 시스템 PATH를 읽어 실행 파일을 찾습니다. `run.ps1`에는 파일이나 폴더를 넘깁니다. 상대 입력 경로는 명령을 실행한 폴더 기준입니다. 공백이나 한글이 들어간 경로는 따옴표로 감쌉니다. 배치 처리에는 해당 폴더 바로 아래의 동영상이 포함됩니다.

```powershell
powershell -ExecutionPolicy Bypass -File scripts/run.ps1 "input/sample.mp4"
powershell -ExecutionPolicy Bypass -File scripts/watch.ps1
```

MP4, MOV, MKV, M4V, WebM, AVI를 입력할 수 있습니다. 파일 형식별 디코딩 범위는 설치된 FFmpeg 빌드에 따릅니다. 음성 트랙이 여러 개면 기본 트랙을 사용하고, 기본 트랙 표시가 없으면 첫 번째 트랙을 사용합니다.

### Windows 문제 해결

| 증상 | 확인 및 조치 |
| --- | --- |
| Python 3.11 x64를 찾을 수 없음 | `py -0p`로 설치된 버전과 경로를 확인합니다. Microsoft Store 별칭이 먼저 선택되면 Python 3.11 x64와 Python Launcher를 설치한 뒤 새 PowerShell을 엽니다. |
| `.venv`가 깨졌거나 다른 Python으로 만들어짐 | **AI Shorts Studio Repair**를 실행합니다. 소스 설치에서는 `powershell -ExecutionPolicy Bypass -File scripts/start-windows.ps1 -Action Repair`로 같은 복구를 실행할 수 있습니다. |
| 네이티브 라이브러리 또는 DLL 로드 오류 | Windows 10/11 x64와 Python 3.11 x64인지 확인하고 Microsoft Visual C++ Redistributable x64를 설치합니다. `winget install --id Microsoft.VCRedist.2015+.x64 --exact`를 사용할 수 있습니다. |
| FFmpeg가 설치됐지만 찾지 못하거나 렌더링이 실패함 | `where.exe ffmpeg`, `where.exe ffprobe`와 `doctor`의 `ffmpeg_path`, `ffprobe_path`를 비교합니다. Gyan FFmpeg처럼 `ass`와 `libx264`가 포함된 빌드의 `bin`을 PATH 앞쪽에 두고 새 PowerShell을 엽니다. |
| Ollama 또는 Qwen 다운로드 오류 | `doctor`의 `ollama_url`과 `ollama_running`을 확인합니다. 기본 주소에서 로컬 서버를 시작한 뒤 `ollama pull qwen2.5:1.5b`를 실행합니다. 설치만 마치려면 `-SkipModelDownloads` 또는 `-WithoutOllama`를 사용합니다. |
| 한글 자막이 깨지거나 렌더링할 폰트가 없음 | `doctor`의 `korean_font`를 확인합니다. 맑은 고딕 또는 Noto Sans CJK KR을 설치하고 필요하면 `config/brand.yaml`에 폰트 이름을 지정합니다. |
| 처리 실패 | `logs/studio.log`, `logs/jobs/`에서 원인을 확인합니다. 원인을 해결한 뒤 같은 `process` 명령을 재실행합니다. |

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
.\.venv\Scripts\python.exe -m app.main --config config/custom.yaml --brand config/brand.yaml process "input/sample.mp4"
```

| 설정 | 기본 동작 |
| --- | --- |
| `whisper.model`, `whisper.device` | 자동 모드는 RAM 8GiB 이상에서 FP16 CUDA 및 VRAM 6000MiB 이상 또는 CPU 논리 코어 3개 이상이면 Large-v3 Turbo를 우선합니다. 그 밖의 CUDA 장치와 제한된 CPU에는 Medium·Small·Base 중 해당 조건에 맞는 모델을 사용합니다. CUDA 초기화·추론 실패 시 같은 모델을 CPU int8로 재시도합니다. |
| `whisper.glossary`, `brand.review_with_ollama` | 사전의 키를 Whisper 인식 힌트로 사용합니다. 자막 교정을 켜면 로컬 Ollama가 사전에 등록된 오인식 표기를 문맥에 맞는 전문용어로 교체할지만 판단합니다. 원본 대본과 타임스탬프는 보존하고 승인된 변경을 `report.json`에 기록합니다. |
| `highlights.mode`, `highlights.ollama_model` | `auto`에서 로컬 Qwen 2.5 1.5B를 기본으로 사용합니다. VRAM 약 8GB 이상, RAM 8GiB 이상이면 7B를 우선합니다. 선택 가능한 로컬 모델이 없거나 응답 검증에 실패하면 규칙 기반 결과를 사용하고 이유를 기록합니다. `rules`는 후보 선정에 Ollama를 사용하지 않습니다. |
| `highlights.max_clips`, `highlights.min_score` | 영상당 최대 5개입니다. 30~60초를 선호하며 15~90초를 허용합니다. 점수가 낮거나 이미 선택된 구간과 상당 부분 겹치는 후보를 제외합니다. |
| `layout.mode` | `auto`, `face_focus`, `presentation`, `original_fit` 중 선택합니다. 안정적인 얼굴이나 PIP를 찾기 어려우면 `original_fit`을 사용합니다. |
| `layout.pip_region`, `layout.slides_region` | 가로·세로를 각각 0~1로 정규화한 `x`, `y`, `width`, `height`로 영역을 지정합니다. PIP만 지정하면 상단에 원본 화면이 들어갑니다. `slides_share`는 슬라이드에 배정할 높이 비율입니다. |
| `render` | 기본 1080×1920, 30fps, H.264, AAC, yuv420p MP4입니다. 제작 설정의 출력 해상도에서 1080×1920 또는 1440×2560을 선택할 수 있으며 기존 사용자 지정 해상도도 보존합니다. 높은 해상도는 렌더링 시간과 파일 크기를 늘릴 수 있고 YouTube 화질 향상을 보장하지 않습니다. 제작 설정의 출력 화질에서 빠름(CRF 20/veryfast), 고화질(CRF 18/medium), 최고화질(CRF 16/slow)을 선택합니다. 신규 설치 기본은 고화질이며 기존 설정은 유지됩니다. 전경은 Lanczos 보간을 사용합니다. 결과 보고서의 `render_quality`에서 원본·출력 비트레이트, 파일 크기, 크롭/필터 및 렌더링 조건을 확인할 수 있습니다. `burn_captions`(기본 켜짐)는 제작 설정에서 쇼츠 발화 자막을 영상에 삽입할지 선택합니다. 끄더라도 SRT와 상단 제목은 유지하며, 원본에 이미 합성된 자막은 제거하지 않습니다. 기존 영상에는 재렌더링이 필요합니다. `normalize_audio`는 기본 활성화되며 `integrated_lufs` −16, `true_peak_dbtp` −1.5를 목표로 FFmpeg 이중 패스 정규화를 적용합니다. |
| `brand` | 기본은 흰 자막, 파란 키워드, 어두운 외곽선, 2줄 이내입니다. 폰트, 글자 크기, 색, 위치, 강조 단어, 상단 제목과 로고를 조정할 수 있습니다. `font_dir`을 사용하면 포함할 TTF·OTF·TTC를 지정할 수 있습니다. |
| `watch` | 기본적으로 2초마다 입력 폴더를 확인합니다. 파일 크기와 수정 시간이 15초 동안 유지되면 시작하며, Windows에서는 쓰기 핸들이 열려 있는지도 확인합니다. |

제작 설정의 자막 입력은 외부 SRT 우선(기본), 외부 SRT 필수, Whisper 자동 음성 인식 중 선택할 수 있습니다. 예: `lecture.mp4`와 `lecture.srt`를 같은 폴더에 넣으면 정상 SRT의 원문 및 구간 시간을 사용하고 Whisper를 생략합니다. 손상된 SRT는 자동으로 무시하지 않으며, 필요하면 Whisper 모드를 명시적으로 선택하세요. UTF-8/BOM, UTF-16 BOM, CP949를 지원하며 SRT 변경 시 새 분석으로 처리합니다. 원본 자막은 변경하지 않습니다. 단어별 실측 타임스탬프가 없는 자막은 구간 단위로 처리합니다.

Whisper 모델명을 `small`이나 `medium`처럼 명시하거나, 이미 받은 CTranslate2 모델 폴더의 절대 경로 또는 `models/…` 경로를 지정할 수 있습니다. 로컬 캐시를 먼저 확인합니다. 여러 NVIDIA 카드가 있으면 자동 모델 선택에서 감지한 카드의 최소 VRAM을 사용합니다.

### CUDA 진단과 CPU 전환

GPU를 사용하려면 CUDA 12.8을 지원하는 NVIDIA 드라이버와 CUDA 12용 cuBLAS가 필요합니다. 현재 고정한 CTranslate2 4.9.2의 Windows x64 휠은 CUDA 12.8로 빌드되며 cuDNN을 링크하지 않습니다. `CUDA_PATH\bin` 또는 PATH에서 `cublas64_12.dll`을 찾을 수 있어야 합니다. CUDA 12.8과 지원 드라이버 버전은 NVIDIA 릴리스 노트를 참고하세요. [CTranslate2 Windows 휠 빌드 설정](https://github.com/OpenNMT/CTranslate2/blob/v4.9.2/python/tools/prepare_build_environment_windows.sh) · [CUDA 12.8 릴리스 노트](https://docs.nvidia.com/cuda/archive/12.8.1/cuda-toolkit-release-notes/index.html)

- `nvidia-smi`는 GPU와 드라이버를 확인합니다. `doctor`는 별도 프로세스에서 CTranslate2의 장치 수, GPU 0의 연산 형식, cuBLAS 컨텍스트 초기화를 확인합니다. `cuda_visible`은 장치 감지 여부이며, `cuda.compute_type`과 `cuda.detail`에 런타임 검사 결과가 나옵니다.
- 런타임 검사를 통과하지 못하면 CPU int8을 사용합니다. CUDA 모델 초기화나 음성 디코딩 중 CUDA 예외가 발생하면 같은 모델을 CPU int8로 한 번 재시도합니다. 이유는 로그와 대본·처리 보고서의 `cuda_fallback_reason`에서 확인할 수 있습니다.
- GPU와 CPU를 재검증하려면 이전 음성 인식 캐시가 없는 새 입력을 사용하세요. `--force`는 렌더링을 다시 실행하며 호환되는 대본 캐시를 재사용합니다. CPU를 지정하려면 `whisper.device: cpu`를 사용하세요.

## 하이라이트와 자막

FFprobe로 입력 메타데이터를 읽고, Faster-Whisper가 VAD를 적용해 발화와 단어별 타임스탬프를 추출합니다. VAD의 음성 임계값, 최소 쉼 길이, 앞뒤 여유 시간을 설정할 수 있습니다. 대본 JSON에는 단어 확률, 구간 평균 로그 확률, 무음 확률이 포함됩니다. 원본 SHA-256, 모델, 인식 옵션이 일치하면 대본 캐시를 재사용합니다.

`whisper.glossary`는 `{크롬: [크럼], 위키문헌: []}`처럼 올바른 표기를 키로, 검토할 오인식을 목록으로 지정합니다. `review_with_ollama`를 켰을 때에만 오인식 교체를 검토합니다. 제목, 핵심 요약, 해시태그에는 대본에서 추출한 표현을 사용합니다.

긴 대본은 겹치는 창으로 나눠 분석합니다. 이어진 한국어 발화 조각을 합치고 미완성 문장, 큰 공백, 반복 설명을 걸러냅니다. Qwen은 도입 3초의 흥미와 독립성, 완결성, 정보 전달, 관심도, 맥락, 간결성을 평가합니다. 프로그램은 구간 ID와 근거 문장을 대조한 뒤 문맥 점수가 낮거나 내용이 겹치는 후보를 제외합니다. 규칙 기반 후보는 `method: rules`로 기록됩니다. 적합한 구간이 없으면 대본, 빈 후보 목록, 처리 보고서를 저장합니다.

Face Focus는 OpenCV가 반복 감지한 얼굴 위치를 평활화해 크롭합니다. 얼굴이 오래 사라지거나 추적이 갑자기 바뀌면 Original Fit으로 전환합니다. Presentation은 슬라이드와 PIP를 자막 안전 영역 위에 배치합니다. 자동 모드는 상단에 원본 전체를 보존하므로 작은 PIP가 함께 보일 수 있습니다. 원하는 발표 영역만 보이게 하려면 `slides_region`을 지정합니다. Original Fit은 화면 비율을 유지하고 블러 또는 단색 배경으로 여백을 채웁니다.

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

초기 종단 간 검증에서는 Debian CPU 환경의 공개 한국어 녹음과 화면 공유 강의로 Faster-Whisper, 로컬 Qwen 및 1080×1920 렌더링을 실행했습니다. 실제 얼굴이 있는 공개 영상으로 Face Focus도 검증했습니다.

Phase 1.1은 Linux에서 기존 합성 영상 테스트를 재실행하고, CUDA 장치는 감지되지만 cuBLAS를 로드할 수 없는 경우와 추론 도중 CPU로 전환하는 경우를 모의 테스트했습니다. PowerShell 스크립트 구문, 공백·한글이 포함된 경로 전달, Windows x64용 Python 휠 해석을 확인했습니다. Windows의 실제 WinGet 설치, DLL 로드 및 NVIDIA GPU에서의 추론은 실기 확인이 필요합니다.

Phase 2에서는 동일한 FLEURS 한국어 테스트 발화 6개에 Small과 Large-v3 Turbo를 CPU int8로 실행했습니다. 공백과 문장부호를 제외한 문자 오류율은 Small 3.54%, Turbo 2.65%였습니다. 약 92초에 대한 소규모 측정입니다. 별도의 공개 화면 공유 강의에서는 동일 구간의 자막과 MP4를 비교하고 로컬 Qwen 후보 선정과 음량 정규화를 검증했습니다. [FLEURS 한국어 테스트 데이터](https://huggingface.co/datasets/google/fleurs)

Phase 4의 [Windows 데스크톱 워크플로](https://github.com/wjdduddlf112/ai-shorts-studio/actions/workflows/windows.yml)는 Windows Server 2022 x64에서 회귀 테스트 36개, NSIS EXE 빌드, 공백·한글 경로 설치, 가상환경 복구, 진단, 합성 쇼츠 렌더링, 설치된 GUI 미리보기와 결과를 보존하는 제거를 검사합니다. 호스팅 러너에는 Python과 FFmpeg가 준비되어 있으며 테스트 쇼츠는 합성 영상과 가상 대본으로 만듭니다. Windows 10/11 실기에서 WinGet으로 처음부터 도구를 설치하고 AI 모델을 내려받는 과정과 NVIDIA GPU 추론은 실기 검증이 필요합니다.

### 맥락 기반 제목 후보

하이라이트 선정 이후 구간 전체 대본과 인접 문맥으로 로컬 Ollama에 제목 후보 5쌍을 요청합니다. 근거 인용, 숫자, 중복 및 자체 평가를 검증하고 점수순 저장합니다. 모델이 실패하면 근거가 명확한 완결 문장만 규칙 기반 후보로 제공하여 5개 미만일 수 있습니다. 미리보기의 제목 후보 선택 / AI 제목 다시 생성으로 저장된 대본을 사용하며 음성 인식 및 하이라이트 분석은 반복하지 않습니다. 상단 타이틀과 게시 제목은 각각 수정할 수 있습니다. AI 제목의 의미 왜곡 여부는 사용자 확인이 필요합니다.

### YouTube 업로드 준비 및 해결 버튼

YouTube 업로드를 눌렀을 때 쇼츠 미선택, 채널 미연결, 미반영 편집 또는 MP4 누락 사유를 함께 표시하고 쇼츠 선택, 채널 연결, 재렌더링, 결과 폴더 확인으로 이동할 수 있습니다. 업로드 요청 시에만 백그라운드에서 MP4 스트림·게시 이력·OAuth 인증을 검사하며, 이미 게시되었거나 결과가 불확실한 영상은 기존 게시 이력을 안내합니다. 인증 실패에는 다시 인증, 네트워크 실패에는 다시 확인 버튼을 제공합니다. 게시 확인 창에서 입력 오류 항목에 바로 이동할 수 있습니다. 해결 버튼은 업로드를 자동으로 시작하지 않으며, 기존 게시 확인·중복 방지·재개·취소 흐름을 유지합니다.

### 저장된 게시 설정으로 간편 업로드

YouTube 채널에서 기본 공개 범위(비공개 기본), 시청 대상, 설명 템플릿(`{title}`, `{description}`), 기본 해시태그를 저장하면 자동 게시를 활성화하지 않아도 사용할 수 있습니다. 같은 채널의 유효한 설정 및 영상·인증·이력 검사 후 **업로드 준비 완료** 창에서 바로 업로드, 게시 정보 수정, 취소를 선택합니다. 비공개 외 공개 범위 및 예약은 최종 확인을 거칩니다. 이전 업로드 재개 시 기존 설정을 유지하며, 설정 누락 또는 템플릿 오류 시 수동 게시 확인으로 전환합니다. 예약은 게시 정보 수정에서 지정합니다.

### 영상별 외부 SRT 연결

영상과 SRT를 함께 선택하거나 드래그 앤 드롭하면 같은 이름의 파일을 연결합니다. 같은 폴더의 영상이 우선이며 후보가 여러 개라면 자동 연결하지 않습니다. 대기열에서 영상을 선택한 후 **SRT 연결·변경**으로 다른 폴더 또는 다른 이름의 SRT를 지정하고, **Whisper 사용**으로 해당 영상만 외부 자막을 해제하거나 **자동 매칭**으로 공통 설정을 복원할 수 있습니다. 대기열에서 연결 상태와 파일명을 표시하며 마우스를 올리면 연결 경로를 확인할 수 있습니다. 수동 지정과 Whisper 사용 선택은 사용자 설정에 저장되어 프로그램을 재실행한 뒤 같은 영상을 다시 추가하면 복원됩니다. 영상 경로·크기·수정 시각으로 기존 연결을 확인하고 원본이 변경되면 다시 선택하도록 안내합니다. SRT가 이동하거나 삭제되면 자동으로 Whisper로 바꾸지 않으며 원본 파일을 변경하지 않습니다. 자동 매칭으로 복원하면 저장된 개별 지정이 삭제됩니다. 자동 감시 모드에는 수동 연결 저장을 적용하지 않습니다. 수동 지정이 공통 설정보다 우선하고, 연결된 파일이 누락되거나 손상된 경우 오류로 처리합니다. 자동 감시 모드의 늦게 도착한 SRT는 자동 재처리하지 않습니다.

### 쇼츠별 게시 상태 확인

생성된 쇼츠 목록에서 **게시 상태 확인**을 누르면 현재 작업의 최신 MP4를 연결된 채널의 로컬 게시 이력과 SHA-256으로 대조합니다. 확인한 기록은 비공개/일부 공개/공개 완료, 예약 기록, 실패/재시도, 중단, 결과 확인 필요로 표시합니다. 현재 업로드 중이거나 편집 후 렌더링이 필요한 영상도 구분합니다. YouTube 서버의 현재 상태를 실시간 조회하는 기능은 아니며 파일이 달라지거나 채널이 바뀌면 이전 확인 결과를 사용하지 않습니다. **YouTube Studio**는 확인된 영상 ID의 편집 페이지를 열고, ID가 없으면 Studio 홈을 엽니다.

### 프로그램 내 업데이트 확인

상단 **업데이트 확인**을 누르면 설치된 버전과 공식 GitHub 정식 릴리스를 비교합니다. 새 버전이 있으면 릴리스 내용을 열거나 저장 폴더를 선택해 Windows 설치 EXE를 내려받을 수 있습니다. 파일 크기와 함께 제공되는 SHA-256이 일치해야 파일을 저장하며, 다운로드 중단이나 검증 실패 시 임시 파일을 삭제합니다. 같은 이름의 기존 파일을 덮어쓰지 않습니다. 설치 파일은 코드 서명되지 않았으며 SHA-256은 파일 무결성 검증용입니다. 앱을 종료한 후 내려받은 설치 파일을 직접 실행해 같은 폴더에 업데이트하세요. 자동 설치하지 않으며 영상 작업·자동 감시 중에는 업데이트 확인을 제한합니다.

### 개별 쇼츠 발화 자막 설정

쇼츠 편집의 자막 영역에서 공통 설정 사용 / 발화 자막 삽입 / 발화 자막 숨김을 선택하고 재렌더링하면 해당 쇼츠에만 적용됩니다. 개별 설정은 편집 버전에 저장되며 다른 쇼츠와 제작 공통 설정은 바뀌지 않습니다. 발화 자막을 숨겨도 출력 SRT, 상단 타이틀 및 자막 편집 데이터는 유지됩니다. 원본 영상에 이미 입혀진 자막은 제거되지 않습니다.

### 개선된 쇼츠 구간 발굴

AI 자동 선정에서는 기존 규칙 기반 추천 목록에만 의존하지 않고, 대본의 유효한 시작·종료 후보 전체를 검토합니다. 통념 반박, 구체적 사례, 비교, 전술·통계, 사건의 인과관계, 과학적 원리, 영화 해석 등 실제 정보와 통찰을 우선하도록 프롬프트를 보완했습니다. 타임코드는 실제 대본 경계에서만 선택하며 기존 완결성·길이·중복 제거 조건을 유지합니다. 구조화 응답 오류에는 간소한 후보 목록으로 한 번 재시도하고, 단일 구간 실패 시 이후 구간의 AI 평가를 계속합니다. 연속 세 구간 실패 시 나머지는 규칙 기반으로 처리합니다. AI 분석 시간과 메모리 사용량이 늘어날 수 있으며 실제 모델별 선정 품질은 사용자 영상에서 별도 검증이 필요합니다.

### SRT 문장 경계 및 범용 AI 선정

외부 SRT 분석은 문장부호가 생략된 구어체 종결 표현과 이어지는 자막 조각을 별도로 처리합니다. 문장 도중 시작하거나 끝나는 쇼츠를 줄이기 위해 실제 자막 구간 시작·종료 시각만 사용하며, 원문 SRT 또는 단어 시간을 변경하지 않습니다. 로컬 LLM은 대본과 전체 영상 개요를 바탕으로 주제, 영상 형식, 예상 시청자와 목적을 추론하고, 정보·이야기·유머·감정·설명 등 해당 콘텐츠에 적합한 구간을 자동 선정합니다. 고정된 장르 분류나 사용자별 분야 설정은 요구하지 않습니다. 현재 분석은 대본에 기반하며 영상 이미지나 음향의 직접 이해는 포함하지 않습니다. AI를 사용하지 못하는 경우 일반 규칙 기반 선정을 유지합니다. 실제 영상에서 선정 품질 비교가 필요합니다.

### 영상 전체 후보 재평가

자동 선정에서 로컬 AI가 성공적으로 구간을 평가한 경우, 초기 품질 기준과 중복 검사를 통과한 최대 12개 후보를 영상 전체 개요와 함께 한 번 더 비교합니다. 장르를 가정하지 않고 실제 내용의 가치, 독립성, 흥미, 완결성, 소재 다양성을 검토하며 최대 설정 개수까지만 선택합니다. 충분한 후보가 없거나 로컬 AI가 연속 실패한 경우 추가 호출을 생략하고, 재평가 응답에 오류가 있으면 기존 결과를 그대로 사용합니다. 긴 후보는 원문 일부를 발췌하여 비교하므로 완전한 영상·음향 분석은 아닙니다. 기존 점수·타임코드·원문을 수정하지 않으며 실제 선정 성능은 실영상 비교가 필요합니다.
