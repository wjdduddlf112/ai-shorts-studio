## 1.0.1

- Synthesize whole-video context from chronological section summaries, retaining section context on synthesis failure.

## 1.0.0

- Bound highlight context using chronological overview and nearby sections. Other planned quality improvements remain pending.

## 0.9.3

- Persist thumbnail registration results and allow explicit retry from upload history.

## 0.9.2

- Attempt thumbnail registration after video upload; report processing pending or failure separately.

## 0.9.1

- Display analysis counters, retry and title stages.

## 0.9.0

- Semantic transcript section analysis before highlight discovery.

## 0.8.6

- Separate title analysis, generation and verification.

# 변경 이력

## v0.8.4

- Enable a short opening whoosh by default; independent ending sound is opt-in.
- Replace tonal beeps with original CC0 percussive impact, pop and whoosh sounds.
- Default automatic mid-video effects off for new settings; preserve explicit existing settings and limit automatic effects to two, spaced at least eight seconds apart.
- Keep music, custom sound files and signature controls. New default effect level is -18 dB.

## v0.8.3

- 작업 대기열 영상 제거, 개별 쇼츠 및 완료된 작업 전체의 목록 제거·복원을 추가했습니다. 원본, 생성 파일, 편집본 및 게시 이력은 보존합니다.
- 게시 이력 관리에서 안전하게 미완료된 업로드 신청의 설정 수정·삭제 및 완료 이력 숨김·복원을 지원합니다. 설정 변경은 다음 수동 업로드에 적용되며 마지막 전송이 불확실한 업로드는 중복 방지를 위해 보호합니다.
- 이미 업로드·예약된 영상은 해당 YouTube Studio 편집 화면에서 수정·삭제할 수 있습니다. 로컬 게시 이력은 Studio의 변경 내용을 자동 동기화하지 않습니다.

## v0.8.2

- 짧은 제목의 클릭·시청 유도 점수 비중을 65%로 높이고, 실제 구간에서 해소되는 궁금증·반전·대비를 우선합니다. 내용 충실도 15%, 가독성 10%, 자연스러운 한국어 10%를 적용하며 근거와 충실도 검증은 유지합니다.

- 화면용 AI 제목은 6~14자 권장, 최대 18자로 제한하고 게시 제목은 최대 45자로 별도 생성합니다. 대본 문장 복사 제외, 유효한 AI 후보가 한 개만 있어도 유지, 실패 시 짧은 주제 문구로 대체합니다. 수동 제목 편집은 기존대로 유지합니다.

- 쇼츠 제작 개수 기본값을 자동으로 전환했습니다. 기존 5개 상한 및 전체 후보 12개 제한을 제거하고, 품질·중복 검사를 통과한 후보를 12개씩 재비교합니다. 제작 설정에서 최대 3·5·10·20개 고정 모드도 선택 가능합니다. 로컬 AI 호출당 후보 수 제한은 유지하며 실제 선정 수는 모델 판단에 따라 달라집니다.

- 쇼츠 선정 및 전체 후보 재비교 기준을 흥미·재미 40%, 몰입도 35%, 기억에 남는 맥락·표현 20%, 완결성 5%로 변경했습니다. 독립성과 원문 의미 보존은 필수 조건입니다.
- 평범한 설명 및 흥미·몰입 기준 미달을 제외하고, AI 평가 성공 시 규칙 기반 후보로 개수를 채우지 않습니다. 기존 외부 SRT 우선 입력과 원문 보존은 유지합니다. 실제 선정 품질은 사용자 영상 비교가 필요합니다.

## v0.8.1

- 긴 발화 자막이 세로 영상의 좌우 밖으로 잘리는 문제를 수정했습니다. 외부 SRT와 Whisper·편집 자막 모두 출력 시 안전 폭에 맞춰 최대 두 줄로 배치하고, 두 줄로도 부족하면 해당 자막 글자 크기만 줄입니다. 자막 원문 및 시간은 보존합니다.

- 개별 쇼츠 자막 문구·줄바꿈 편집, 자막 분할(추정 시각 조정 가능)·연속 병합, 찾기·바꾸기 및 직전 도구 작업 취소를 추가했습니다.
- 안전 폭 안의 두 줄 수동 줄바꿈을 재렌더링에서 유지하고, 기존 자막 원본 및 이전 결과를 보존합니다.

## v0.8.0

- 로컬 LLM의 유효 구간 직접 탐색 및 장르 제한 없는 평가를 개선했습니다. 구간별 오류 복구와 전체 후보 최대 12개 재평가를 지원합니다.
- 외부 SRT의 구어체 문장 경계를 개선하고 원본 자막의 시간과 내용을 보존합니다.
- 선택형 렌더링 전 후보 검토를 추가했습니다. 기본 자동 제작 및 감시 폴더 동작을 유지하고 수동 검토 모드에서는 자동 업로드하지 않습니다.
- 설치된 Qwen2.5 1.5B/3B/7B 모델의 메모리 기반 자동 선택을 개선했습니다. 기존 명시적 모델 지정은 유지합니다.
- 기본 비활성화된 로컬 길이 선호도 학습을 추가했습니다. 변경한 수동 선택의 성공 렌더링 후 집계만 저장하고 초기화할 수 있습니다.
- 실제 사용자 PC에서의 속도, 메모리 사용량, 영상별 선정 품질 및 YouTube 실제 업로드는 별도 검증이 필요합니다. 영상 프레임과 음향의 직접적인 의미 분석은 포함되지 않습니다.

## v0.7.1

- 쇼츠별 로컬 게시 이력 확인 및 YouTube Studio 바로가기를 추가했습니다.
- 앱에서 최신 정식 버전 확인과 SHA-256 검증된 설치 파일 다운로드를 지원합니다. 설치는 직접 실행합니다.
- 영상별 SRT 연결 및 Whisper 사용 선택을 재실행 후 복원하고 원본 변경 시 재확인을 요구합니다.
- 개별 쇼츠별 발화 자막 표시 설정을 추가했습니다. 상단 제목, SRT, 원본 영상 및 공통 설정을 보존합니다.

## v0.7.0

- 화질 프리셋(고화질 신규 기본), Lanczos 스케일링, 원본·출력 화질 진단 및 1080p/1440p 세로 출력 선택을 추가했습니다.
- 원본에 자막이 삽입된 영상에 대비해 쇼츠 발화 자막만 끌 수 있습니다. SRT·상단 타이틀은 유지됩니다.
- 외부 SRT 자동·수동 연결, 교체·해제, 영상별 상태·경로 표시 및 정상 SRT 입력 시 Whisper 생략을 지원합니다. 원본은 보존합니다.
- 하이라이트와 독립된 로컬 AI 제목 생성, 후보 저장·선택·재생성, 화면용/게시용 제목 분리를 개선했습니다. 모델 실패 시 근거 있는 규칙 기반 후보를 제공하며 5개 미만일 수 있습니다.
- YouTube 업로드 버튼과 준비 상태, 해결 바로가기, 게시 이력·MP4·인증 사전 검사, 채널별 기본 게시 설정 및 간편 업로드를 추가했습니다.
- 공개 및 예약 게시 확인과 기존 중복 방지·업로드 재개를 유지합니다.
- 수동 SRT 지정은 현재 대기열에 적용됩니다. 실제 YouTube 업로드 및 사용자 PC의 화질·로컬 모델 품질 검증은 별도로 필요합니다.

## v0.6.1

- 제작 설정에 출력 화질 프리셋 3종을 추가하고 신규 기본 설정을 CRF 18/medium으로 변경했습니다. 기존 설정 및 사용자 지정 값은 보존합니다.
- 전경 영상·크롭·확대 및 브랜드 영상에 Lanczos 보간을 적용합니다.
- 원본과 출력의 비트레이트·파일 크기·화질 설정·레이아웃·필터·렌더링 시간을 결과 보고서에 기록합니다.

## v0.6.0

- 작업 중단 및 작업 중 종료 확인을 추가했습니다. 분석·재렌더링 중단을 별도로 기록하고, 미완성 렌더와 임시 파일을 정리합니다. 자동 처리는 중단된 원본 버전을 건너뜁니다.
- 상단 타이틀을 기본 100px, 20~250px, 최대 세 줄로 확장했습니다. 본편 전체·지정 시간·숨김, 안전 여백·정렬·자동 맞춤을 추가했습니다.
- 채널 브랜드와 개별 쇼츠에 libass 미리보기를 추가하고, 상단 타이틀과 YouTube 게시 제목을 분리했습니다. 기존 프리셋과 완료 결과를 읽을 수 있습니다.
