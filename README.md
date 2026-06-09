# DLIO Benchmark GUI

DLIO(Deep Learning I/O) 벤치마크를 웹 브라우저에서 쉽게 실행하고 결과를 시각화할 수 있는 GUI 환경입니다.

> 원본 프로젝트: [argonne-lcf/dlio_benchmark](https://github.com/argonne-lcf/dlio_benchmark)

---

## 주요 기능

| 기능 | 설명 |
|------|------|
| Workload 선택 | 사전 정의된 workload YAML 중 선택 |
| 실행 모드 | 데이터 생성 / 벤치마크 / 생성+벤치마크 |
| 사용자 데이터셋 | 직접 보유한 데이터 경로·포맷·크기 설정 |
| Command Preview | 실행 전 CLI 명령어 미리 확인 |
| 실시간 로그 | 벤치마크 진행 상황 실시간 출력 |
| Results 시각화 | epoch별 Throughput·AU%·I/O 차트 |
| Preset 저장 | 자주 쓰는 설정 브라우저에 저장 |

---

## 빠른 시작 (Docker)

### 요구사항
- Docker, Docker Compose

### 실행

```bash
git clone <이 저장소 URL>
cd dlio_benchmark
docker compose up --build
```

브라우저에서 `http://<서버IP>:7860` 접속

### 사용자 데이터셋 마운트

`docker-compose.yml`에서 volumes 항목의 주석을 해제하고 경로를 수정하세요:

```yaml
volumes:
  - ./output:/workspace/output
  - /로컬/데이터경로:/data/my_dataset   # ← 주석 해제
```

GUI의 **사용자 데이터셋 설정** 섹션에서 컨테이너 내부 경로(`/data/my_dataset`)를 입력하면 됩니다.

---

## 로컬 설치 (venv)

```bash
git clone <이 저장소 URL>
cd dlio_benchmark
python3 -m venv .venv && source .venv/bin/activate
pip install .
pip install -r requirements.txt
python3 -m dlio_benchmark.gui.server --port 7860
```

---

## 벤치마크 실행 순서

1. **Workload** 선택 (예: `unet3d_v100`)
2. **실행 모드** → `데이터 생성` → **실행** (최초 1회)
3. **실행 모드** → `벤치마크 실행` → **실행**
4. 완료 후 **Results 탭**에서 결과 차트 확인

---

## 결과 시각화

벤치마크 완료 후 Results 탭에서 다음 지표를 확인할 수 있습니다:

- Accelerator Utilization (AU%)
- Throughput (samples/s)
- I/O Bandwidth (MB/s)
- Epoch별 처리 시간

---

## 프로젝트 구조

```
dlio_benchmark/
├── gui/
│   ├── server.py          # 웹 서버 (표준 라이브러리 기반)
│   └── static/
│       └── index.html     # 단일 페이지 GUI
├── configs/workload/      # workload YAML 파일들
├── postprocessor.py       # 결과 후처리
└── main.py                # 벤치마크 진입점
docker-compose.yml
```
