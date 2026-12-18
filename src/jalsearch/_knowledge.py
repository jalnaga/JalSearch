"""현재 작업 위치와 사용자 등록 정보에서 검색 범위를 결정합니다."""

import json
import os
from pathlib import Path

try:
    import tomllib
except ImportError:
    import tomli as tomllib

from ._sources import _is_link, _reserved


CONFIG = Path(".jal-knowledge/config.toml")


def _project_root():
    start = Path.cwd()
    for root in (start, *start.parents):
        if os.path.lexists(root / CONFIG):
            return root
        if os.path.lexists(root / ".git"):
            break
    raise ValueError("JalKnowledge 설정을 찾지 못했습니다. --source 이름=디렉터리를 지정해 주세요.")


def _read_config(root):
    path = root / CONFIG
    if _is_link(path.parent.lstat()) or _is_link(path.lstat()) or not path.is_file():
        raise ValueError("JalKnowledge 설정은 저장소 안의 일반 파일이어야 합니다.")
    with path.open("rb") as stream:
        config = tomllib.load(stream)
    if type(config.get("schema")) is not int or config["schema"] != 1:
        raise ValueError("JalKnowledge 설정의 schema는 정수 1이어야 합니다.")
    if config.get("role") not in ("project", "central"):
        raise ValueError("JalKnowledge 설정의 role을 확인해 주세요.")
    return config


def _knowledge_directory(root, config):
    value = config.get("knowledge")
    if not isinstance(value, str) or not value.strip():
        raise ValueError("JalKnowledge 설정에 knowledge 경로가 필요합니다.")
    relative = Path(value)
    if relative.anchor or not relative.parts or ".." in relative.parts:
        raise ValueError("knowledge는 저장소 안의 하위 디렉터리여야 합니다.")
    path = root
    for part in relative.parts:
        if Path(part).anchor or _reserved(part):
            raise ValueError("knowledge에 사용할 수 없는 경로 구성 요소가 있습니다.")
        path = path / part
        if _is_link(path.lstat()) or not path.is_dir():
            raise ValueError("knowledge 경로에는 실제 디렉터리만 지정해 주세요.")
    return path


def _central_directory(link):
    repository = link.get("repository") if isinstance(link, dict) else None
    if not isinstance(repository, str) or not repository.strip():
        raise ValueError("중앙 연결의 repository를 확인해 주세요.")
    home = Path(os.environ.get("JAL_KNOWLEDGE_HOME") or Path.home() / ".jal-knowledge")
    if not home.is_absolute():
        raise ValueError("JAL_KNOWLEDGE_HOME에는 절대 경로가 필요합니다.")
    try:
        locations = json.loads((home / "locations.json").read_text(encoding="utf-8"))
        location = locations.get(repository) if isinstance(locations, dict) else None
        if not isinstance(location, str) or not Path(location).is_absolute():
            raise ValueError
        root = Path(location).resolve(strict=True)
        config = _read_config(root)
        if config["role"] != "central" or config.get("repository") != repository:
            raise ValueError
        return _knowledge_directory(root, config)
    except (OSError, ValueError, RuntimeError):
        raise ValueError("중앙 연결을 확인할 수 없습니다. locations.json과 중앙 설정을 확인해 주세요.") from None


def discover_sources():
    """허용된 로컬 출처와 확인한 중앙 저장소 식별자를 반환합니다."""
    try:
        root = _project_root()
        config = _read_config(root)
        sources = {config["role"]: _knowledge_directory(root, config)}
        if config["role"] == "project" and "central" in config:
            sources["central"] = _central_directory(config["central"])
        return sources, config["central"]["repository"] if len(sources) == 2 else None
    except (OSError, RuntimeError, tomllib.TOMLDecodeError, UnicodeError):
        raise ValueError("JalKnowledge 설정 또는 지식 디렉터리를 읽을 수 없습니다.") from None
