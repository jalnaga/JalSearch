# JalSearch

JalSearch는 지정한 로컬 폴더에서 Markdown 문서를 검색합니다. 문서별 목차를 보고 검색에 적중한 절을 열거나, 읽기를 허용한 첨부의 참조 위치와 파일 해시를 확인할 수 있습니다.

## 설치

Python 3.9 이상과 FTS5를 지원하는 SQLite가 필요합니다. 소스 디렉터리에서 가상 환경을 만들고 일반 설치합니다.

Windows PowerShell

```powershell
python -m venv .venv
& ./.venv/Scripts/python.exe -m pip install .
```

macOS와 Linux

```sh
python3 -m venv .venv
./.venv/bin/python -m pip install .
```

wheel이 있다면 `.` 대신 wheel 경로를 지정합니다. 소스 빌드에는 setuptools 77.0.0 이상이 필요합니다. Python 3.9와 3.10에서는 TOML을 읽기 위해 tomli가 함께 설치됩니다.

가상 환경을 활성화하면 `jalsearch`와 `python -m jalsearch`를 같은 방식으로 사용할 수 있습니다. 활성화 없이 실행하려면 해당 가상 환경의 Python에 `-m jalsearch`를 전달합니다.

## JalKnowledge 자동 탐색

0.2.0부터 JalKnowledge로 초기화한 프로젝트와 하위 폴더에서 다음 명령을 실행할 수 있습니다.

```sh
jalsearch map
jalsearch search "cooling calibration"
```

`--source`를 생략하면 현재 폴더부터 상위로 올라가며 가장 가까운 `.jal-knowledge/config.toml`을 읽습니다. 첫 번째 `.git`이 있는 디렉터리까지 확인합니다. 다음은 프로젝트 설정 예입니다.

```toml
schema = 1
role = "project"
knowledge = "knowledge"

[central]
repository = "https://example.org/team/wiki"
```

`project`는 설정 루트 안의 지식 폴더입니다. 링크를 경유하거나 상위로 이동하는 경로는 거부합니다. 선택 항목인 `[central]`을 지정하면 사용자 홈의 `.jal-knowledge/locations.json`에서 저장소 식별자에 등록된 중앙 루트 절대 경로를 찾습니다. `JAL_KNOWLEDGE_HOME`에 절대 경로를 설정하면 그 안의 `locations.json`을 사용합니다. 중앙 설정은 최상위에 `role = "central"`, 같은 `repository`, `schema = 1` 및 `knowledge`를 지정합니다. 중앙에서 직접 실행하면 `central` 출처만 조회합니다.

연결이 누락되거나 설정이 잘못되면 종료 코드 2로 중단합니다. `--source`를 하나 이상 지정하면 지정한 출처만 조회합니다. 중앙 저장소는 로컬 체크아웃을 사용합니다.

## 정류 결과와 이력 검색

0.3.0부터 자동 탐색으로 찾은 지식 폴더의 `.jal-curation.json`을 읽습니다. JalKnowledge가 정류한 문서(`curated`)를 먼저, 미등록 문서를 다음에, 검토 대기(`pending`)를 마지막에 표시합니다. 같은 상태에서는 기존 순위를 유지합니다. 기본 지도와 검색에서 퇴역 문서(`retired`)를 제외합니다.

사본(`alias`)은 현재 결과에 정류된 대표 문서가 있고 두 문서의 SHA-256이 장부와 서로 일치할 때만 접습니다. 이때 CRLF를 LF로 맞춥니다. 프로젝트와 중앙의 대표 문서는 프로젝트 장부의 `central_repository`가 현재 중앙과 일치하고 `central_copies`에 연결된 두 원문과 해시가 모두 확인될 때 프로젝트 원본을 표시합니다. 정류 관계가 없는 별도 관찰은 내용이 같아도 각각 표시합니다. 원문이나 연결이 달라져 확인할 수 없는 관계는 적용하지 않습니다.

이전 사본과 근거를 찾을 때는 명령 앞에 `--include-history`를 붙입니다. 이력 모드에서는 전체 지도와 원래 검색 순위를 사용하므로 열람·첨부 검증도 같은 옵션과 해당 화면의 번호를 사용하세요.

```sh
jalsearch --include-history search "cooling calibration"
jalsearch --include-history search "cooling calibration" --open 1
jalsearch --include-history map
jalsearch --include-history verify-attachment 1:2:1
```

명시적 `--source`, 역참조 조회와 Python API는 지정된 출처의 전체 원문을 사용합니다. 정류 상태는 표시와 순위를 정합니다. 출처와 근거의 열람 범위는 기존 접근 설정을 따릅니다.

## 지도, 검색, 첨부 확인

아래 명령은 소스 디렉터리의 [합성 냉각 점검 문서](examples/library/cooling.md)와 [첨부 기록](examples/proofs/calibration.txt)을 사용합니다.

```sh
jalsearch --cache-dir .example-cache --source library=examples/library --evidence-root library=examples/proofs map
jalsearch --cache-dir .example-cache --source library=examples/library --evidence-root library=examples/proofs search "cooling calibration"
jalsearch --cache-dir .example-cache --source library=examples/library --evidence-root library=examples/proofs search "cooling calibration" --open 1
jalsearch --cache-dir .example-cache --source library=examples/library --evidence-root library=examples/proofs map --open 1:2
jalsearch --cache-dir .example-cache --source library=examples/library --evidence-root library=examples/proofs backlinks library ../proofs/calibration.txt
jalsearch --cache-dir .example-cache --source library=examples/library --evidence-root library=examples/proofs verify-attachment 1:2:1
```

`map`과 `search`는 문서의 제목·설명·적용 조건·위치·버전을 표시합니다. 목차에는 원문 줄 번호, 제목 계층, 직접 적중 및 확인 가능한 첨부가 표시됩니다. `map --open 1:2`는 지도의 첫 번째 문서에서 두 번째 목차 절을 엽니다. `search --open 1:2`는 검색 결과의 문서와 절 번호를 사용합니다. `search --open 1`은 순위가 가장 높은 절을 엽니다.

`backlinks`는 첨부를 참조하는 절을 찾습니다. `verify-attachment 1:2:1`은 지도에서 첫 번째 문서, 두 번째 절, 첫 번째 첨부를 다시 확인한 뒤 파일의 SHA-256을 출력합니다. 번호는 1부터 시작하며, 목록이 바뀌면 다시 확인하십시오. 첨부 경로는 출처 기준이며 Windows에서도 `/`로 구분합니다.

`--source 이름=디렉터리`를 반복해 여러 문서 출처를 지정할 수 있습니다. 기본 첨부 읽기 범위는 문서 출처 내부입니다. 출처 밖에서 첨부를 읽으려면 서브명령 앞에 `--evidence-root 출처=디렉터리`를 근거 디렉터리마다 지정하십시오. 예제의 `examples/proofs`에는 첨부 읽기만 허용되며 지도와 검색은 `examples/library`에서 생성됩니다. 로컬 링크는 현재 허용 범위에서 확인하고 외부 URL은 접속 없이 상태만 표시합니다.

지도와 검색은 출처별 `ok` 또는 `unavailable` 상태를 표준 오류에 표시합니다. 정상과 무일치는 종료 코드 0, 일부 출처 실패는 3, 전체 실패나 선택 오류는 1, 명령 구문 오류는 2입니다. 확인 가능한 역참조가 없으면 `backlinks`는 안내와 종료 코드 0을 반환합니다. FTS5를 제공하지 않는 SQLite에서는 색인 조회가 실패합니다.

## Python API

```python
from pathlib import Path

from jalsearch import Index

sources = {"library": Path("examples/library")}
evidence = {"library": [Path("examples/proofs")]}
index = Index(Path(".example-cache"))
result = index.search_documents("cooling calibration", sources, evidence_roots=evidence)
print(result["status"], result["sources"])
for document in result["documents"]:
    print(document["title"], document["relative_path"], document["matches"])
    for section in document["toc"]:
        if section["line"] in document["matches"]:
            print(index.open_section(document, section, sources, evidence_roots=evidence))
        for attachment in section["attachments"]:
            if attachment["status"] == "available":
                print(attachment["kind"], attachment["relative_path"])
```

`map_documents(sources)`도 같은 응답 구조를 사용합니다. `matches`에는 직접 일치한 절의 시작 줄이 들어갑니다. 문서 메타데이터만 일치하면 `matches`가 비어 있습니다. 목차에서 고른 절과 첨부를 각각 `open_section(document, section, sources)`, `verify_attachment(document, section, attachment, sources)`에 전달합니다. `backlinks(source, relative_path, sources)`는 `document`, `section`, `attachment`가 있는 항목의 목록을 반환합니다. 모든 호출에 그 시점에 허용된 출처를 전달합니다.

기존 `map`, `search`, `open`도 사용할 수 있습니다. `map`은 문서별 목록, `search`는 순위가 적용된 절별 목록을 반환합니다. 문서 메타데이터만 일치하면 기존 `search`에는 열 수 있는 대표 절 하나가 반환됩니다. `open`에는 `search`가 반환한 항목을 그대로 전달합니다. 기존 지도·검색은 출처가 실패하면 예외를 발생시킵니다.

모든 `Index` 조회·열람·검증 메서드는 선택적 키워드 인자 `evidence_roots`를 받습니다. 근거 허용은 호출과 출처 이름별로 적용됩니다. `backlinks`에는 첨부의 `relative_path`를, `verify_attachment`에는 첨부 항목 전체를 전달하십시오. 근거를 생략하거나 빈 매핑을 전달하면 문서 출처 내부의 첨부만 사용할 수 있습니다.

## 원문과 캐시

색인 대상은 UTF-8 `.md`와 `.markdown`입니다. ATX와 일반적인 Setext 제목, OKF 필드와 스킬 메타데이터를 읽고 코드 예시는 텍스트로 처리합니다. Git에서 확인되는 버전 또는 원문의 내용 해시를 표시합니다.

근거 디렉터리는 첨부 대상의 읽기만 허용합니다. 문서 검색과 지도는 `sources` 범위에서만 생성하며 첨부 원본은 지속 캐시에 저장하지 않습니다. 새 호출에서 허용 범위를 줄이면 해당 링크 문구와 대상 경로도 결과에서 숨겨집니다.

기본 캐시는 Windows의 `%LOCALAPPDATA%\jalsearch`, 다른 운영체제의 `$XDG_CACHE_HOME/jalsearch`입니다. 해당 환경 변수가 비어 있으면 `~/.cache/jalsearch`를 사용합니다. 다른 위치는 서브명령 앞의 `--cache-dir`로 지정합니다.

- `v3-<해시>.sqlite3` 파일은 출처 이름과 경로의 조합마다 하나씩 생성됩니다. 같은 출처 하나를 빈 임시 캐시로 조회하면 대응하는 파일명을 확인할 수 있습니다. JalSearch가 실행 중이지 않을 때 해당 출처의 SQLite 파일과 대응하는 저널 파일을 삭제하면 다음 조회가 원본에서 새 색인을 만듭니다.
- 이전 `v2-<해시>.sqlite3` 파일은 새 검색에서 사용하지 않습니다. 이전 버전으로 돌아갈 목적이라면 승인된 비공개 위치에 보존하십시오. 그 외에는 이전 버전도 종료한 뒤 해당 파일과 대응하는 저널을 삭제하십시오. 이전 파일에는 가려야 할 링크 문구가 남아 있을 수 있습니다.
- 일반 Markdown의 검색용 텍스트가 디스크에 저장되므로 캐시 디렉터리는 사용자 개인 위치에 두십시오. 출처 철회는 다음 호출의 원문과 결과 접근을 막습니다. 디스크 보존과 폐기는 호출자가 출처 정책에 맞춰 처리합니다. 캐시 보존을 허용할 수 없는 자료는 별도 승인된 임시 위치에서 조회하고 작업이 끝나면 폐기하십시오.

## 검증

설치한 가상 환경의 Python으로 소스 디렉터리에서 실행합니다. Git 버전 관련 회귀를 실행하려면 `git`이 경로에 있어야 합니다. 파일 링크를 생성할 권한이 없는 환경에서는 관련 검사를 건너뛸 수 있습니다.

```sh
python -I -B -m unittest discover -s tests -v
```

## 라이선스

JalSearch는 MIT 라이선스로 배포합니다. [라이선스 전문](LICENSE) · [프로젝트 저장소](https://github.com/jalnaga/JalSearch)
