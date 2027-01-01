# Gearbox · PHP 버전 관리자

> 제품명 **Gearbox**; 기술 식별자 / CLI / 설치 파일 이름은 여전히 `phpvm`입니다 (예: `phpvm.bat`, `~/.phpvm`, `.phpvm.json`).

[简体中文](README.md) · [繁體中文](README.zh-TW.md) · [English](README.en.md) · [日本語](README.ja.md) · **한국어**

크로스 플랫폼(Windows / macOS / Linux) 데스크톱 도구로, 로컬 PHP 개발 환경을 한 화면에서 관리합니다:
**여러 버전의 PHP, Nginx, Redis, MySQL, SQLite, 사이트, HTTPS**. 각 PHP 버전을 포트 단위로 정확히 시작·중지하므로
서로 간섭하지 않습니다 (기존 `start_phpXX.bat`처럼 `taskkill /IM php-cgi.exe`로 한꺼번에 종료하지 않습니다).

- 로컬 전용, 로그인 불필요; 순수 Python 표준 라이브러리(tkinter), 코어에 **서드파티 의존성 없음** (SSH 관리만 선택적으로 `paramiko`)
- GUI와 명령줄(`cli.py`)이 동일한 `core/*` 기능을 공유
- 내장 5개 언어(간체 중국어 / 번체 중국어 / English / 日本語 / 한국어) + 다운로드 가능한 언어 팩(Español / Português (Brasil) / Deutsch / Français), 라이트 / 다크 / 오로라 / 시스템 연동 테마
- 환경 루트: Windows는 `C:\wnrp`, 기타 플랫폼은 `~/wnrp` (`WNRP_ROOT`로 재정의 가능)

> 이 문서는 **구현된** 기능만 설명합니다. 개발 로드맵은 [ROADMAP.md](ROADMAP.md),
> 아키텍처와 흐름은 [docs/](docs/README.md), AI / 스크립트용 CLI 계약은 [AGENTS.md](AGENTS.md)를 참고하세요.

## 주요 기능

**진단 및 가시성**

- **원클릭 진단 / 502 진단**: 사이트별로 Nginx 실행, include, hosts, 포트 매핑, PHP 실행, 프로젝트 루트, 인증서, 오류 로그를 점검하고 사람이 읽을 수 있는 결론을 출력
- **개요 대시보드**: 상태 배너 + 서비스 상태 카드(해당 페이지로 이동 가능) + 사이트 경고 + 최근 충돌 / 실행 로그를 한 화면에 표시하고 원클릭으로 모두 시작·중지 가능; `Cmd/Ctrl+R`은 현재 페이지 새로고침, `Cmd/Ctrl+1/2/3`은 개요 / PHP / 사이트로 이동
- **로그 페이지**: Nginx / PHP / 사이트 로그를 통합 조회(증분 팔로우, 색상, 필터); phpvm 자체의 "실행 로그"도 조회·내보내기 가능
- **상태 표시줄 시스템 메모리 슬롯**: 하단 상태 표시줄에 **시스템 전체** 메모리 사용률과 "사용 / 전체"를 상시 표시(8초마다 새로고침; Windows / Linux / macOS 지원, 가져올 수 없으면 "메모리 —" 표시). 개요 페이지의 "서비스 상태"는 phpvm이 관리하는 프로세스만 집계한다는 점이 다릅니다

**사이트**

- **사이트 매핑 매트릭스**: 도메인 / 설정 파일 / 포트 / PHP 버전 / 프로젝트 루트 / hosts 상태를 한눈에 확인하고, 비정상 항목은 강조 및 원인 설명
- **새 사이트 마법사**: 15개 템플릿(Laravel / WordPress / ThinkPHP / Symfony / CodeIgniter / Yii / Drupal / Hyperf / Slim / 일반 PHP / 정적 / SPA / Typecho / Z-BlogPHP / emlog), include 자동 보완, `nginx -t`, hosts 기록, 무중단 리로드까지 수행하며 실패 시 원클릭 롤백
- **원클릭 HTTPS**: 새 사이트와 **기존** 사이트 모두 활성화 / 비활성화 가능(mkcert 우선, openssl 자체 서명 폴백; 변경 전 백업, 검증 실패 시 롤백)
- **디스크 할당량 프로브(P2a, 읽기 전용)**: `site quota-disk-probe --docroot /www/app.test`는 docroot 파일 시스템이 project quota를 지원하는지(XFS/ext4 + `prjquota` 마운트 옵션 + 도구 존재 여부) 읽기 전용으로 보고하며, `site quota-disk-status`는 사용량 리포트를 읽기 전용으로 조회합니다. **fstab 기록, chattr, setquota는 하지 않습니다**; 지원하지 않으면 이유를 명시하며 마운트 변경은 운영자가 직접 해야 합니다(ADR 32). P2b 실제 설정은 미구현
- **cgroup 하드 제한(선택, 기본 꺼짐)**: 사이트 전용 unit에 CPU / 메모리 상한 설정(`--cpu-quota 50% --memory-max 512M`). **unit을 패키징하지 않고 phpvm을 root로 실행하지 않습니다**: 사이트 unit은 운영자가 준비해 `settings.quota_units`에 기록하고, phpvm은 `sudo -n`으로 매우 좁은 helper `tools/phpvm_quota_helper.py`를 호출합니다(화이트리스트 unit과 두 속성만 허용). `settings.quota_backend=hard` 명시 설정과 helper / sudoers 설치 필요. `site quota-hard-status`로 읽기 전용 확인 가능(ADR 31)
- **Linux 서버 systemd 적응**: systemd가 있고 배포판에 nginx / php-fpm / redis / mysql unit이 있으면 서비스 시작·중지와 상태 조회가 자동으로 `systemctl`을 사용(CLI / GUI / 일괄 오케스트레이션 모두 일관됨). unit 이름은 `settings.service_units`로 재정의 가능(예: MariaDB), `settings.service_backend`로 `native` / `systemd` 강제 가능. 배포판 `redis-server`는 Redis 인스턴스 목록에 나타납니다. **unit 패키징도 sudo도 하지 않습니다**——권한이 없는 쓰기 작업은 사실대로 오류를 반환하고 root / polkit을 안내합니다; 비 root로 배포판 `nginx -t`를 실행하면 구문은 통과해도 pid / 로그 / 특권 포트 권한 부족은 설정 오류로 보지 않습니다(ADR 30 / 53). `services systemd-status`로 현재 백엔드와 각 unit 상태를 읽기 전용으로 조회
- **Linux 배포판 사이트 레이아웃 + 시스템 PHP-FPM**: 시스템 패키지 nginx는 Debian `sites-available`/`sites-enabled` 또는 RHEL `conf.d`를 자동 인식(`settings.nginx_site_layout`로 강제 가능); 사이트 생성 시 해당 디렉터리에 기록하며 Debian은 symlink로 활성화; **배포판 nginx.conf는 변경하지 않습니다**. 현재 사용자가 사이트 디렉터리에 쓸 수 없으면 사이트 생성 시 "누가", "어떤 경로에", "그 디렉터리 쓰기 권한이 필요"를 먼저 설명합니다; `site create --dry-run`은 기록할 설정을 보여주고 같은 설명을 경고에 포함합니다. 시스템 `php-fpm`은 버전 목록에 나타나며 사이트 생성 / PHP 전환은 `unix:` socket을 사용합니다. `php check`는 CLI로 FPM의 php.ini를 로드하고, 확장 목록은 Debian `conf.d`를 읽습니다; systemd가 없으면 php-fpm 프로세스로 실행 여부를 판단합니다. 비 root로 배포판 Nginx를 시작하거나 Redis 설정을 읽지 못하면 현재 사용자와 경로를 설명합니다(ADR 43 / 53 / 54). **보타(BT) 클론이 아닙니다**: FTP / 방화벽 / cron / 원클릭 스택 설치는 하지 않습니다
- **사이트별 FPM pool + 관리 인증서 갱신**: `settings.fpm_pool_backend=file`이면 사이트 전용 `pool.d` 설정과 unix socket을 기록할 수 있습니다(systemd unit은 생성하지 않음); `certs renew`는 phpvm 관리 디렉터리의 로컬 인증서만 갱신합니다(ADR 44)
- **사이트 리소스 할당량(소프트 제한)**: 사이트에 대역폭 상한, 요청 속도, 동시 연결 수, 업로드 크기, PHP 메모리, 실행 시간 제한을 설정; 사이트 생성 시 `--rate-limit 1m --req-limit 10r/s …`를 직접 지정할 수 있고 기존 사이트는 `site quota-set` / `quota-get` / `quota-clear` / `quota-list`로 조작. 기존 수동 설정을 유지한 채 vhost에 인라인 주입하며 `limit_req_zone` / `limit_conn_zone`은 메인 설정에 기록됩니다. **변경 전 백업 → `nginx -t` → 실패 시 롤백**; 할당량은 `config.json → settings.site_quotas`에 저장되고 백업과 함께 이전됩니다(ADR 29). 이는 HTTP 측 소프트 제한이며 **CPU / 메모리 / 디스크의 하드 격리가 아닙니다**(하드 격리는 위 cgroup 항목 참조)
- **검색 및 우클릭 작업**: 실시간 필터링; 우클릭으로 PHP 전환, 사이트 활성화 / 비활성화, 터미널에서 열기, 도메인 / URL 복사, 사이트 진단, hosts 정리, 프로젝트 설정 적용
- **프로젝트 수준 설정 `.phpvm.json`**: 프로젝트 루트에서 PHP 버전 / 도메인 / 서비스를 선언하고 `project apply`로 한 번에 정렬(fastcgi_pass 전환, hosts 기록, 서비스 시작)

**서비스**

- **PHP**: 여러 버전 자동 탐색(Homebrew 포함), 포트 단위 시작 / 중지 / 재시작, 포트 편집과 원클릭 vhost 동기화, ini 폼 편집과 권장 설정, 확장 관리 및 온라인 설치, 새 버전 온라인 다운로드(다운로드 전 공식 업데이트 로그 확인 가능: 설치 버전 → 최신 버전 사이의 누적 변경과 CVE / GHSA 보안 수정 건수 집계; CLI `php changelog`, 읽기 전용 네트워크 요청), 버전 자가 점검, Composer 탐지, 터미널 `php` 전환, **Xdebug 원클릭 디버그 토글**, **버전별 로그인 시 자동 시작**(목록의 "로그인 시 자동 시작" 열 클릭, 설정 영역의 "PHP 페이지 선택에 따름" 정책과 연동), **macOS / Linux 다중 worker 병렬 처리**(`settings.php_workers`, 기본 4개 php-cgi worker가 같은 포트 공유; Windows php-cgi는 fork 미지원이라 단일 프로세스 유지)
- **Nginx**: 시작 / 중지 / 무중단 리로드 / 설정 검사 / 권장 설정
- **Redis**: 다중 인스턴스 탐색과 시작·중지, 명령 실행(위험 명령은 재확인), DB 키스페이스 차트
- **MySQL**: 인스턴스 탐색과 시작·중지(Windows는 서비스 우선; 환경 루트의 `mysql*` 외에 서비스 / PATH / 일반 설치 위치 자동 탐색, `settings.mysql_dirs`로 명시 지정 가능), 설정 및 오류 로그
- **SQLite**: 테이블 구조 읽기 전용 조회와 쿼리 실행
- **데이터베이스 연결 / 조회 및 읽기·쓰기**: MySQL / SQLite 연결 통합 관리(자격 증명은 별도 `db_connections.json`, 0600); DB / 테이블 / 컬럼 조회, 컬럼 필터 페이징, 통제된 읽기 전용 SQL, 감사 조회(ADR 28). **기본 읽기 전용**이며 "연결 편집"에서 특정 연결을 읽기·쓰기 모드로 전환 가능(목록에 ⚠와 "읽기·쓰기" 표시, SQL 편집기 상단에 배지). 읽기·쓰기 모드에서는 선택한 행 편집 / 삭제와 단일 INSERT / UPDATE / DELETE 실행 가능; 모든 쓰기는 먼저 감사 로그를 기록하며 WHERE 없는 전체 테이블 작업은 추가 확인 필요; DDL 미지원(ADR 47). CLI `db` 그룹(`write sql`, `row update/delete`) + "데이터베이스" 패널(모듈 비활성화 가능)

**데이터 및 운영**

- **환경 백업 및 이전**: config.json / vhost / nginx.conf / php.ini를 zip으로 원클릭 내보내기, 원클릭 복원(변경 전 백업, `nginx -t` 실패 시 전체 롤백; 데이터베이스 데이터는 제외)
- **Adminer 데이터베이스 GUI**: 단일 파일을 다운로드해 `adminer.test`로 호스트(드라이버 의존성 없음, 로컬 개발 전용)
- **메일 캡처**: PHP `mail()` 메일을 `.eml`로 저장하고 "메일" 페이지에서 조회 —— Unix는 `sendmail_path` 심 스크립트(외부 의존성 없음), Windows는 내장 SMTP sink(`127.0.0.1:1025`, phpvm과 함께 실행, "메일" 페이지 참조)
- **충돌 감지 및 자동 복구**: php-cgi 충돌을 감지해 경고하고 선택적 독립 워치독이 자동 재기동(디바운스 + 횟수 제한); 감시 목록은 재시작을 거쳐 로그인 시 자동 시작 범위로 잘려 지난 실행의 다른 버전이 "복귀"되지 않음; 수동 또는 일괄 중지 시 감시도 해제되어 중지 후 워치독이 다시 띄우지 않음
- **자동 업데이트**(설치판), **로그인 시 자동 시작**, **시스템 트레이**(Windows)

**플러그인**

- **내장 플러그인 프레임워크**: 플러그인은 버전과 함께 배포되며 "설정 → 기능 모듈"에서 일괄 활성화 / 비활성화; 비활성화하면 탐색 항목을 만들지 않고 코드도 로드하지 않으며 백그라운드 기록 프로세스도 시작하지 않습니다. **새 설치에서는 내장 플러그인이 모두 기본 비활성화**이며 설정 페이지에서 다시 켤 수 있습니다; 이미 `config.json`에 `disabled_modules`가 있는 업그레이드 사용자는 기존 스위치를 유지하며 기본값으로 덮어쓰지 않습니다
- **키보드·마우스 통계**(Windows / macOS): 독립 백그라운드 프로세스가 키 입력 횟수와 시각을 기록하고 오늘 / 이번 주 / 이번 달 / 올해 / 전체로 집계 —— 큰 숫자 카드(총 키 입력과 일평균, 타이핑 속도와 피크 / 평균), 키별 Top 10 가로 막대, 24시간 활동 막대 차트; 일시 정지 / 계속, 리포트 보기, CSV 내보내기, 기록 지우기, 로그인 후 자동 실행 지원. **어떤 키를 눌렀는지만 기록하며 입력 내용, 창 제목, 클립보드는 기록하지 않습니다**; phpvm 메인 창을 닫아도 계속 기록합니다. macOS는 첫 사용 시 "시스템 설정 → 개인정보 보호 및 보안 → 입력 모니터링"에서 권한 허용 필요(패널에서 안내), 허용 후 백그라운드 기록을 재시작하면 됩니다
- **프로젝트 실행기**: 로컬 프로젝트를 자동 수집(`<WNRP_ROOT>/www/*` + 사이트 root 중복 제거, `.phpvm.json`의 PHP 버전 / 도메인 등 메타 정보 읽기), 사이트 매핑(vhost)의 `server_name`에서 접속 주소 생성: 프로젝트를 선택해 "브라우저에서 열기"를 클릭하거나 행을 더블 클릭, 또는 우클릭으로 구체적 도메인 선택 / URL 복사. `composer.json` / `artisan` / `package.json` 등 표식 파일로 자주 쓰는 명령도 추천하며, 원클릭으로 해당 PHP 버전 PATH를 앞에 붙인 터미널을 엽니다. 명령은 내장 화이트리스트 또는 사용자가 직접 추가한 설정 항목에서만 나오며, **자동 실행되지 않고 프로젝트 내 설정을 명령으로 실행하지도 않습니다**; URL 역시 `.phpvm.json`의 도메인을 신뢰하지 않습니다. 사용자 정의 명령 추가 / 삭제(단일 프로젝트 제한 가능) 지원; 사이트가 없는 프로젝트는 디렉터리 / 터미널만 열 수 있고 브라우저 버튼은 비활성화됩니다
- **액세스 로그 집계**: nginx `access.log`(`.log.N` 로테이트 파일 포함)를 읽기 전용으로 파싱해 상태 코드 분포, Top 경로 / IP / UA, 시간별 요청 수, 최근 4xx/5xx 상세를 집계하며 "오류 요청만 보기"로 빠르게 확인 가능. 로그는 후보 파일 이름에서만 선택할 수 있고 프로젝트 내 파일은 읽지 않으며, 결과는 저장하거나 업로드하지 않습니다(ADR 17)
- **침입 탐지**: 사이트 디렉터리의 의심스러운 스크립트를 스캔하고 액세스 로그의 공격 패턴을 검사; 파일 격리와 출처 IP 차단은 확인이 필요하며 nginx 검증 실패 시 롤백됩니다(ADR 49)
- **약한 네트워크 시뮬레이션**: 사이트 모드는 로컬 포트에서 nginx로 전달하며 낮은 대역폭, 지연, 패킷 손실을 근사(시스템 네트워크는 변경하지 않음); 시스템 모드는 확인 후 머신 전체의 외부 통신을 제한하고 타이머 종료 시 자동 복원. CLI는 `netsim`(ADR 48)
- **사이트 순찰**: nginx vhost의 `server_name`에서 대상 도메인을 생성하고 `GET /`만 1회 보내 상태 코드, 응답 시간, 페이지 크기, 인증서 남은 일수를 계산(로컬 자체 서명 사이트는 검증을 완화해 재시도하고 "자체 서명" 표시); 자동 새로고침은 60초 스로틀. 주소는 vhost에서만 가져오고 리디렉션을 따르지 않으며 쿠키를 보내지 않고 시스템 프록시를 우회하며 결과를 저장하지 않습니다(ADR 20)
- **포트 사용 현황**: 로컬 TCP 리스닝 포트, 프로세스 이름, PID를 읽기 전용으로 나열하며 프로세스를 종료하지 않습니다. CLI는 `ports list`(ADR 25)
- **PHP 오류 로그**: 각 버전의 `error_log`와 사이트 로그 끝부분을 읽기 전용으로 집계하며 로그를 지우지 않습니다. CLI는 `errors report`(ADR 26)
- **인증서 만료**: vhost의 `ssl_certificate`를 읽기 전용으로 파싱해 남은 일수를 표시. 네트워크 연결도 갱신도 하지 않습니다. CLI는 `certs list`(ADR 27)
- **프론트엔드 개발 상태**: 사이트별로 Vite 핫 리로드, 빌드 산출물, `public/hot` 잔존, 프론트엔드 산출물 누락 여부를 확인하고 프로젝트가 Livewire에 의존하는지도 표시. `hot`, 빌드 매니페스트, 로컬 루프백 포트만 읽고 npm / Vite를 시작하지 않습니다. CLI는 `front report`(ADR 55)
- **PWA 준비 상태**: 문서 루트에 이미 있는 manifest와 Service Worker를 확인하고 vhost 도메인에 GET 요청을 보내 보안 컨텍스트와 캐시 헤더를 확인. 리디렉션 미추적, 시스템 프록시 미사용, nginx 미변경. CLI는 `pwa report`(ADR 55)
- **Laravel 워커**: `queue:work` / `schedule:work` / `horizon` 프로세스를 읽기 전용으로 나열하고 작업 디렉터리 기준으로 `artisan`이 있는 사이트에 연결. 프로세스를 시작·중지하지 않으며 `.env`를 읽지 않습니다. CLI는 `workers list`(ADR 55)
- **SPA API 페어링**: PHP가 없는 정적 프론트엔드를 찾아 같은 프로젝트의 Laravel과 짝을 이루는지, vhost가 `/api`를 리버스 프록시하는지 보고. 보고만 하며 설정은 바꾸지 않습니다. CLI는 `spa report`(ADR 55)
- **Git 워크스페이스**: 로컬 프로젝트의 Git 상태를 한 화면에 집계 —— 현재 브랜치, 미커밋 파일 수(스테이지 / 변경 / 미추적 / 충돌), 업스트림과의 앞섬 / 뒤처짐, 마지막 커밋 시각과 제목; 더블 클릭으로 해당 디렉터리에서 터미널을 엽니다. 저장소 출처는 "프로젝트 실행기"의 스캔 디렉터리와 환경 루트 아래 저장소이며, **`git status` / `git log` 두 개의 읽기 전용 명령만 실행**: fetch, pull, commit, index 쓰기는 하지 않습니다; 자동 새로고침은 60초 스로틀(ADR 22)
- **SSH 관리**: 호스트 목록(이름 / 주소 / 포트 / 사용자 / 비밀번호 또는 개인 키 + 패스프레이즈 / 태그 / 메모)과 명령 스니펫 라이브러리(여러 호스트에 연결하거나 공용으로 설정, 호스트와 태그로 필터·복사). "연결 테스트"는 실제 핸드셰이크를 하고 소요 시간, 서버 식별자, 지문을 표시 —— **처음에는 지문을 수동으로 확인**한 뒤에만 신뢰로 기록하며 조용히 신뢰하지 않습니다; "터미널 열기"는 시스템 터미널로 세션을 열고 비밀번호는 터미널 창 안에서 입력합니다; 선택한 스니펫은 원격에서 실행해 stdout / stderr과 종료 코드를 표시(기본 30초 타임아웃, 각 스트림 256 KB 상한과 잘림 표시). 자격 증명은 별도 `ssh_hosts.json`에 저장(POSIX 0600, `config.json`과 백업 내보내기에 포함되지 않음), 스니펫은 설정에 저장되어 백업과 함께 이전됩니다; 스니펫은 **절대 자동 실행되지 않습니다**. **저장은 연결 가능 여부와 무관합니다**: 호스트 정보를 입력하고 "확인"을 누르면 저장되며, 그때 연결이 안 되거나 비밀번호·개인 키가 아직 없어도 됩니다 —— 이런 호스트는 상세에서 "자격 증명 미설정"으로 표시되며 실제 자격 증명이 생기면 편집해 채웁니다. 개인 키 인증에서 파일을 선택하지 않으면 `~/.ssh`에서 `id_ed25519` → `id_ecdsa` → `id_rsa` → `id_dsa` 순으로 기존 키를 골라 폼에 채웁니다(초기값일 뿐이며 경로는 보이고 수정 가능, ssh-agent는 활성화하지 않음). 스니펫 라이브러리에는 기본 운영 명령 20개(부하 / 메모리 / 디스크 / 포트 / Nginx / PHP-FPM / Redis / MySQL / Docker 등, 모두 읽기 전용 조사이며 호스트에 연결되지 않음)가 처음 열 때 기록되어 수정·삭제 가능하고 삭제해도 자동으로 돌아오지 않습니다(ADR 23 / 24); 호스트를 클릭하면 상세 영역에서 필요 시 한 번 읽기 전용 시스템 개요(가동 시간 / 부하 / 메모리 / 스왑 / 각 파티션 디스크 / 네트워크 누적 송수신)를 가져올 수 있고 에이전트 설치나 이력 저장은 하지 않습니다. 최신 상태를 보려면 "상태 새로고침"을 누릅니다(ADR 23 / 24 ⑦). SSH 패널 Notebook에는 "원격 파일" 페이지가 있으며(호스트 선택 → 새로고침·탐색 / 미리보기 / 다운로드·업로드 / 디렉터리 생성 / 빈 디렉터리나 파일 삭제, 덮어쓰기와 삭제는 확인 필요); CLI에도 대칭적으로 `ssh file ls|stat|cat|get|put|mkdir|rm` 제공(ADR 45)
- **Signal RSS (讯脉 · RSS)**: "기타 → Signal RSS"에서 제공하는 로컬 우선, 이벤트 기반 RSS / Atom 리더. 피드 URL, 사이트 홈(`link rel="alternate"` 자동 발견), OPML 가져오기를 지원하며 공개 HTTP(S)만 허용하고 소스당 4 MiB로 제한합니다. 계정·클라우드·상주 프로세스가 필요 없습니다. 여러 소스의 기사를 이벤트로 묶고 사용자가 확인한 "알고 있음" 스냅샷을 기준으로 실질적 변화만 표시합니다. 조건부 추적(정식 버전, 지정 버전, 공식 확인, 원문 개정, 알림), 읽기 시간 예산 기반 "오늘의 추천"과 근거를 보여주는 추천, 로컬 PHP 버전 및 허용된 프로젝트 의존성과의 연관 분석을 제공합니다. FTS5 / 부분 문자열 검색, 피드백, 북마크, 음소거 규칙, 주제 및 공유 주제 패키지, 전체 아카이브 / 병합 가져오기, 정기 새로고침, 패널 "피드 발견", `rss` 명령 그룹도 포함합니다. 선택적 OpenAI 호환 AI는 기본 비활성화(API 키는 `PHPVM_RSS_AI_KEY`에서만 읽음)이며 `feedparser`가 없어도 캐시된 기사는 읽을 수 있습니다

## 실행 방법

**설치 파일(권장)**

- macOS: `phpvm-<버전>-macos.dmg`를 다운로드하고 `phpvm.app`을 "응용 프로그램"으로 드래그(첫 실행 시 개발자 확인 경고가 나오면 우클릭 → "열기"). 같은 패키지가 Apple Silicon과 Intel 모두 지원
- Windows: `phpvm-<버전>-windows-setup.exe`를 다운로드해 더블 클릭으로 설치
- 설치판은 실행 후 조용히 새 버전을 확인하며 "About" 페이지에서 원클릭 업그레이드 가능

**소스 / 포터블 버전**

```bash
python3 main.py                # macOS / Linux (phpvm.command 더블 클릭도 가능)
phpvm.bat                      # Windows (pythonw로 백그라운드 실행, 콘솔 창 없음)
python3 main.py --start-all    # 로그인 시 자동 시작 스크립트용 헤드리스 전체 서비스 시작
```

Python 3.10+와 tkinter 필요(macOS는 `brew install python-tk@3.13`), **코어에 서드파티 패키지 불필요**.
선택 의존성은 SSH 관리용 `paramiko`와 RSS 새로고침용 `feedparser`: 소스 실행 시 `pip install -r requirements.txt`, 설치판에는 `vendor/`가 포함(macOS는 추가로 `vendor-arm64`와 `vendor-x86_64`).
미설치 시 "SSH 관리" 탭과 `ssh` 명령 그룹, RSS 새로고침에 설치 안내를 표시합니다. 캐시된 RSS 기사는 계속 읽을 수 있으며 나머지 기능은 영향받지 않습니다.

## 명령줄 진입점(`cli.py`)

GUI 외에 AI 도구 / 운영 스크립트용 **헤드리스·완전 비대화형** 명령줄 진입점을 제공합니다(tkinter를 import하지 않아 SSH / CI에서 실행 가능):

```bash
python3 cli.py env --json       # 환경 및 전체 서비스 스냅샷
python3 cli.py schema --json    # 모든 명령 / 인자 / 기본값의 자기 기술 계약
```

- 어떤 명령에든 `--json`을 붙이면 stdout에는 `{"ok", "command", "data", "warnings"}` 문서 하나만 출력(필드 이름은 영어의 안정된 계약)
- 종료 코드: `0` 성공 / `1` 업무 실패(`data.error` 참조) / `2` 인자 사용법 오류
- 안전한 기본값: 쓰기 작업은 `--dry-run` 지원, 삭제는 `--yes` 필수, Redis 위험 명령은 `--force` 필수, 변경 전 자동으로 `.bak` 백업
- PHP / Nginx / 사이트 / hosts / Redis / MySQL / SQLite / 데이터베이스 연결(`db`) / 서비스 오케스트레이션 / 진단 / 로그 / 백업 / 프로젝트 설정 / Adminer / 플러그인(`plugin`) / 키보드·마우스 통계(`keymouse`) / 프로젝트 실행기(`launcher`) / 액세스 로그 집계(`insights`) / 사이트 순찰(`health`) / Git 워크스페이스(`repos`) / 포트 사용 현황(`ports`) / PHP 오류 로그(`errors`) / 인증서(`certs`) / 약한 네트워크 시뮬레이션(`netsim`) / 침입 탐지(`guard`) / 프론트엔드 상태(`front`) / PWA 준비(`pwa`) / Laravel 워커(`workers`) / SPA 페어링(`spa`) / SSH 관리(`ssh`) / 언어 팩(`langpack`) / Signal RSS(`rss`) 등 그룹 포함

SSH 관리 주요 명령(비밀번호는 stdin에서만 읽으며 명령줄에 절대 넣지 않음):

```bash
python3 cli.py ssh host add --name demo --host 10.0.0.8 --user deploy \
    --auth key --key-path ~/.ssh/id_ed25519 --tags prod --dry-run --json
python3 cli.py ssh host test demo --json              # 첫 연결은 지문 검증으로 거부됨
python3 cli.py ssh host test demo --trust-host --json # 지문을 확인한 뒤 신뢰
python3 cli.py ssh host connect demo --dry-run --json # 실행될 ssh 명령줄만 표시
python3 cli.py ssh snippet add --name "디스크 사용량" --command-text "df -h" --host demo
python3 cli.py ssh snippet run snip-xxxx --host demo --dry-run --json
python3 cli.py ssh snippet run snip-xxxx --host demo --yes --json
python3 cli.py ssh file ls --host demo /var/www --json
python3 cli.py ssh file cat --host demo /etc/hosts --json
python3 cli.py ssh file get --host demo /etc/hosts ./hosts.copy --dry-run --json
python3 cli.py ssh file rm --host demo /tmp/old --yes --dry-run --json
```

전체 명령 참고는 [docs/CLI.md](docs/CLI.md)(`cli.py`에서 자동 생성되어 어긋나지 않음).

### AI 클라이언트(MCP)

```bash
python3 cli.py mcp serve      # stdio + JSON-RPC 2.0
```

읽기 전용 기능(환경 스냅샷 / 사이트 목록과 상세 / 502 진단 / 사이트 순찰 / 액세스 로그 집계 / 설정 읽기)을 MCP 지원 클라이언트(Claude Desktop, Cursor 등)에 노출합니다. 생성, 삭제, 시작·중지, 설정 쓰기는 **MCP에 노출되지 않으며** 여전히 사람이 명시적으로 CLI를 실행합니다.

## 포트 매핑(기본값)

| 버전 디렉터리 | 기본 포트 | 설명 |
|---|---|---|
| php | 9001 | `fund.conf` / `type_test.conf` 호환 |
| php56 | 9056 | |
| php72 | 9072 | |
| php73 | 9073 | |
| php74 | 9074 | |
| php8 | 9080 | |
| php81 | 9081 | |
| php82 | 9000 | 메인 버전, vhost 기본 대상 |
| php85 | 9085 | |
| php83 / php84 | — | 온라인 설치한 새 버전은 `9000 + 버전 번호`로 유도해 `config.json`에 기록 |

vhost의 `fastcgi_pass 127.0.0.1:<포트>`가 사이트를 처리할 PHP 버전을 결정합니다. 포트를 바꾼 뒤 "원클릭 동기화"로 vhost를 교체하고 무중단 리로드하면 반영됩니다.

## 설정 및 데이터 디렉터리

- **config.json**은 포트 매핑과 설정(자동 복구 스위치, 언어, 테마, 자동 시작 범위와 각 버전 선택 목록 등)을 저장합니다. 프로그램 디렉터리가 쓰기 가능하면 그곳에 두고, 읽기 전용 설치 위치(`.app` / `Program Files`)에서는 자동으로 `~/.phpvm`을 사용하므로 프로그램 파일을 업그레이드해도 **설정을 잃지 않습니다**; `PHPVM_HOME`으로 데이터 디렉터리를 강제 지정 가능
- 설정이 손상되거나 JSON 파싱에 실패하면 내장 기본값으로 되돌려 덮어 저장
- **플러그인 설정과 데이터**: 플러그인 설정은 `settings.plugin_settings.<플러그인 key>`에 통일 저장 —— 키보드·마우스 통계의 보관 일수는 `retention_days`, 프로젝트 실행기의 사용자 정의 명령은 `project_launcher.custom_commands`; 키보드·마우스 통계 데이터는 `<데이터 디렉터리>/plugins/keymouse/` —— `stats.db`(SQLite / WAL 집계 테이블)와 `daemon.lock` / `daemon.heartbeat` / `daemon.stop` / `paused` / `daemon.log`. 모두 실행 시 파일이며 저장소에도 업로드에도 포함되지 않습니다
- CLI로도 읽고 쓰기 가능: `cli.py config get settings.theme` / `cli.py config set settings.theme dark`
- **언어 팩**: 5개 내장 언어는 설치 파일에 포함됩니다. es / pt_BR / de / fr은 다운로드 가능한 언어 팩으로 제공되며, 설정 페이지의 "언어 팩 다운로드…" 또는 `cli.py langpack install <code>`로 설치할 수 있습니다(SHA-256 검증 후 `<데이터 디렉터리>/langpacks/installed/`에 저장). 전환 후 Gearbox를 다시 시작하면 적용됩니다

## 문서

| 문서 | 내용 |
|---|---|
| [AGENTS.md](AGENTS.md) | AI / 자동화 스크립트용 명령 계약(유일한 진입점 `cli.py`) |
| [docs/CLI.md](docs/CLI.md) | 전체 명령 참고(자동 생성) |
| [docs/MODULES.md](docs/MODULES.md) | 기능 → UI 진입점 → core 구현 위치 대응표 |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 레이어, 동시성 모델, 데이터 위치, 쓰기 작업 철칙 |
| [docs/FLOWS.md](docs/FLOWS.md) | 시작 / 사이트 생성 / 포트 동기화 / 자동 시작 / 자동 복구 / 업그레이드 흐름 |
| [docs/DECISIONS.md](docs/DECISIONS.md) | 주요 설계 결정 기록 |
| [docs/GOVERNANCE.md](docs/GOVERNANCE.md) | 아키텍처 거버넌스 장부: 기준선 조사, 배치 진행, 완료 항목과 남은 결정 사항 |
| [ROADMAP.md](ROADMAP.md) | 기능 격차 조사와 개발 로드맵 |

## 자주 묻는 질문

- **포트를 바꾼 뒤 사이트가 502 / 404**: 포트를 저장한 뒤 "원클릭 동기화" 대화상자에서 교체와 Nginx 리로드를 실행하거나 "사이트 매핑" 페이지에서 강조된 비정상 항목을 확인
- **php-cgi가 반복 충돌(사이트 502)**: 상태 표시줄에 경고가 뜨며 열어보면 오류 모듈 / 예외 코드 / 오프셋을 확인 가능; `0xc0000005`는 opcache JIT에서 흔하며 "PHP 버전 관리 → 설정 편집"에서 `opcache.jit`을 끌 수 있음
- **FastCGI가 쓰는 ini는 어느 것인가**: 항상 버전 디렉터리 안의 `php.ini`이며 **CLI와 FastCGI가 같은 설정을 공유**
- **포트가 사용 중이어 시작 실패**: UI가 점유 프로세스(이름 + PID)를 알려주므로 중지하거나 포트를 바꾼 뒤 vhost를 동기화

## macOS / Linux 지원

- 환경 루트 기본값 `~/wnrp`; PHP는 Homebrew keg를 스캔(Apple Silicon은 `/opt/homebrew`, Intel은 `/usr/local`), Nginx / Redis는 brew 설치를 인식, 터미널 `php` 전환은 `~/.zshrc`와 `~/.bash_profile`의 관리 블록을 유지
- hosts 기록은 `osascript`로 시스템 승인을 요청; 충돌 감지는 `~/Library/Logs/DiagnosticReports` 아래 `php-cgi-*.ips`를 파싱
- 설치 파일: `python3 packaging/build.py macos`로 `.dmg`를 생성하며 같은 패키지에 두 Mac CPU용 SSH 의존성을 모두 포함; 사용자 데이터는 `~/.phpvm`에 있어 업그레이드해도 설정 유지
- 아직 미지원: macOS 메뉴 바 트레이; Mac에서 PHP / 확장 온라인 설치는 brew / pecl 안내로 대체

## 오픈 소스 라이선스

이 프로젝트는 [MIT 라이선스](LICENSE)로 배포됩니다: 자유롭게 사용, 수정, 재배포할 수 있으며 폐쇄 소스 상용 제품에도 사용 가능합니다; 유일한 조건은 저작권과 라이선스 고지를 유지하는 것입니다. 선택 배경은 [ADR 50](docs/DECISIONS.md) 참조.
