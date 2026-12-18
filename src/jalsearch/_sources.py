"""허용된 원본 경로와 로컬 Git 버전을 확인합니다."""

from contextlib import contextmanager
from hashlib import sha1, sha256
import os
from pathlib import Path
import shutil
import stat
import subprocess


if os.name == "nt":
    import ctypes
    from ctypes import wintypes
    import msvcrt

    class _FileBasicInfo(ctypes.Structure):
        _fields_ = [
            ("creation_time", ctypes.c_int64),
            ("access_time", ctypes.c_int64),
            ("write_time", ctypes.c_int64),
            ("change_time", ctypes.c_int64),
            ("attributes", wintypes.DWORD),
        ]

    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _final_path = _kernel.GetFinalPathNameByHandleW
    _final_path.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
    _final_path.restype = wintypes.DWORD
    _file_info = _kernel.GetFileInformationByHandleEx
    _file_info.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
    _file_info.restype = wintypes.BOOL


def _is_link(info):
    attributes = getattr(info, "st_file_attributes", 0)
    return stat.S_ISLNK(info.st_mode) or bool(attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _identity(info):
    return info.st_dev, info.st_ino


def _reserved(part):
    if hasattr(os.path, "isreserved"):
        return os.path.isreserved(part)
    return Path(part).is_reserved()


def _windows_path(fd):
    handle = msvcrt.get_osfhandle(fd)
    buffer = ctypes.create_unicode_buffer(32768)
    size = _final_path(handle, buffer, len(buffer), 0)
    if not size or size >= len(buffer):
        raise ctypes.WinError(ctypes.get_last_error())
    path = buffer.value
    if path.startswith("\\\\?\\UNC\\"):
        return "\\\\" + path[8:]
    return path.removeprefix("\\\\?\\")


def fingerprint(file):
    info = os.fstat(file.fileno())
    changed = info.st_ctime_ns
    if os.name == "nt":
        # Windows의 stat 생성 시각 대신 핸들에서 실제 변경 시각을 가져옵니다.
        basic = _FileBasicInfo()
        if not _file_info(msvcrt.get_osfhandle(file.fileno()), 0, ctypes.byref(basic), ctypes.sizeof(basic)):
            raise ctypes.WinError(ctypes.get_last_error())
        changed = basic.change_time
    return ":".join(map(str, (*_identity(info), info.st_mode, info.st_size, info.st_mtime_ns, changed)))


def content_ids(data):
    blobs = set()
    for content in {data, data.replace(b"\r\n", b"\n")}:
        blob = b"blob %d\0" % len(content) + content
        blobs.add(sha1(blob, usedforsecurity=False).hexdigest())
        blobs.add(sha256(blob).hexdigest())
    return sha256(data).hexdigest(), " ".join(sorted(blobs))


def _directory_identity(path):
    for directory in (*reversed(path.parents), path):
        info = directory.lstat()
        if _is_link(info):
            raise PermissionError(f"디렉터리 경로에 링크가 있습니다. {directory}")
        if not stat.S_ISDIR(info.st_mode):
            raise NotADirectoryError(directory)
    return _identity(info)


def _parts(relative, *, attachment=False):
    parts = relative.split("/")
    if any(part in {"", ".", ".."} or part.casefold() == ".git" for part in parts):
        raise ValueError("일반 파일의 상대 경로가 필요합니다." if attachment else "출처 내부의 Markdown 경로가 필요합니다.")
    if os.name == "nt" and any(
        "\\" in part or ":" in part or part.endswith((".", " ")) for part in parts
    ):
        raise ValueError("일반 파일의 상대 경로가 필요합니다.")
    if attachment and any(
        any(char in "\\:" or ord(char) < 32 or ord(char) == 127 for char in part)
        or (os.name == "nt" and _reserved(part))
        for part in parts
    ):
        raise ValueError("일반 파일의 상대 경로가 필요합니다.")
    if not attachment and Path(parts[-1]).suffix.casefold() not in {".md", ".markdown"}:
        raise ValueError("Markdown 경로가 필요합니다.")
    return parts


class _Directory:
    def __init__(self, root):
        self.root = root
        self.identity = _directory_identity(root)

    def _check_root(self):
        if _directory_identity(self.root) != self.identity:
            raise PermissionError(f"조회 중 디렉터리가 교체되었습니다. {self.root}")

    def _open_descriptor(self, parts):
        if os.name == "nt":
            return os.open(self.root.joinpath(*parts), os.O_RDONLY | os.O_BINARY)

        access = getattr(os, "O_PATH", getattr(os, "O_SEARCH", os.O_RDONLY))
        dir_flags = access | os.O_DIRECTORY | os.O_NOFOLLOW
        directory = os.open(self.root.anchor, dir_flags)
        try:
            for part in self.root.parts[1:]:
                child = os.open(part, dir_flags, dir_fd=directory)
                os.close(directory)
                directory = child
            if _identity(os.fstat(directory)) != self.identity:
                raise PermissionError("조회 중 출처 디렉터리가 교체되었습니다.")
            for part in parts[:-1]:
                child = os.open(part, dir_flags, dir_fd=directory)
                os.close(directory)
                directory = child
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            return os.open(parts[-1], flags, dir_fd=directory)
        finally:
            os.close(directory)

    def _check_directories(self, parts):
        self._check_root()
        path = self.root
        for part in parts:
            path = path / part
            info = path.lstat()
            if _is_link(info):
                return False
            if not stat.S_ISDIR(info.st_mode):
                raise NotADirectoryError(path)
        return True

    def _check_path(self, parts):
        path = self.root.joinpath(*parts)
        if not self._check_directories(parts[:-1]):
            raise PermissionError(f"원문 경로에 링크가 있습니다. {path}")
        info = path.lstat()
        if _is_link(info) or not stat.S_ISREG(info.st_mode):
            raise PermissionError(f"일반 파일만 열 수 있습니다. {path}")
        return info

    @contextmanager
    def _open_regular(self, parts):
        path = self.root.joinpath(*parts)
        self._check_path(parts)
        with os.fdopen(self._open_descriptor(parts), "rb") as file:
            opened = os.fstat(file.fileno())
            if os.name == "nt" and os.path.normcase(_windows_path(file.fileno())) != os.path.normcase(str(path)):
                raise PermissionError(f"허용된 경로의 파일만 열 수 있습니다. {path}")
            if not stat.S_ISREG(opened.st_mode) or _identity(opened) != _identity(self._check_path(parts)):
                raise PermissionError(f"조회 중 원문이 교체되었습니다. {path}")
            before = fingerprint(file)
            yield file, before
            if before != fingerprint(file) or _identity(opened) != _identity(self._check_path(parts)):
                raise OSError(f"조회 중 원문이 변경되었습니다. {path}")


def _evidence_directories(roots):
    if not isinstance(roots, (list, tuple)):
        return
    for root in roots:
        try:
            if not os.fspath(root):
                continue
            path = Path.cwd() / Path(root)
            if ".." in path.parts:
                # 허용 경로 자체에 있는 링크도 상위 이동으로 건너뛸 수 없습니다.
                identity = _directory_identity(path)
                directory = _Directory(Path(os.path.abspath(path)))
                if directory.identity == identity:
                    yield directory
            else:
                yield _Directory(path)
        except (OSError, ValueError, TypeError):
            # 한 허용 디렉터리의 오류가 다른 첨부나 출처 문서를 가리지 않습니다.
            continue


class Source(_Directory):
    def __init__(self, name, root, *, evidence_roots=()):
        super().__init__(Path(os.path.abspath(root)))
        self.name = name
        key = f"{name}\0{os.path.normcase(str(self.root))}"
        self.cache_key = sha256(os.fsencode(key)).hexdigest()
        self.evidence = tuple(_evidence_directories(evidence_roots))

    def path(self, relative):
        return self.root.joinpath(*_parts(relative))

    def _attachment_directory(self, path):
        for directory in (self, *self.evidence):
            if path != directory.root and path.is_relative_to(directory.root):
                return directory, path.relative_to(directory.root).parts
        raise PermissionError("현재 허용 범위에서만 첨부를 열 수 있습니다.")

    def attachment_relative(self, document, path):
        """디코딩된 링크를 문서 기준으로 해석하고 출처 기준 경로를 돌려줍니다."""
        target = self.path(document).parent
        destination = path.split("/")
        if destination[-1] in {".", ".."}:
            raise ValueError("일반 파일의 상대 경로가 필요합니다.")
        stepped_over = []
        left_source = False
        for part in destination:
            if part == ".":
                continue
            if part == "..":
                if target == target.parent or (target == self.root and not self.evidence):
                    raise PermissionError("현재 허용 범위에서만 첨부를 열 수 있습니다.")
                left_source = left_source or target == self.root
                stepped_over.append(target)
                target = target.parent
            else:
                target = target.joinpath(*_parts(part, attachment=True))
        if left_source and target.is_relative_to(self.root):
            raise PermissionError("출처 밖을 거쳐 되돌아오는 첨부 경로는 사용할 수 없습니다.")
        self._attachment_directory(target)
        # 실제 접합점이나 심볼릭 링크를 정규화로 건너뛰지 않습니다.
        for directory in stepped_over:
            _directory_identity(directory)
        return Path(os.path.relpath(target, self.root)).as_posix()

    def open_attachment(self, relative):
        """출처 기준 첨부를 열고 종료할 때 경로와 파일 상태를 다시 확인합니다."""
        root = self.root
        while relative.startswith("../"):
            if not self.evidence or root == root.parent:
                raise PermissionError("현재 허용 범위에서만 첨부를 열 수 있습니다.")
            root = root.parent
            relative = relative[3:]
        path = root.joinpath(*_parts(relative, attachment=True))
        if root != self.root and path.is_relative_to(self.root):
            raise ValueError("출처 기준의 상대 경로가 필요합니다.")
        directory, parts = self._attachment_directory(path)
        return directory._open_regular(parts)

    def documents(self):
        pending = [self.root]
        while pending:
            directory = pending.pop()
            if not self._check_directories(directory.relative_to(self.root).parts):
                continue
            with os.scandir(directory) as entries:
                for entry in entries:
                    if entry.name.casefold() == ".git":
                        continue
                    info = entry.stat(follow_symlinks=False)
                    if _is_link(info):
                        continue
                    path = Path(entry.path)
                    if stat.S_ISDIR(info.st_mode):
                        pending.append(path)
                    elif stat.S_ISREG(info.st_mode) and path.suffix.casefold() in {".md", ".markdown"}:
                        yield path.relative_to(self.root).as_posix()

    def open_document(self, relative):
        return self._open_regular(_parts(relative))

    def git_versions(self):
        self._check_root()
        git = shutil.which("git", path=os.pathsep.join(path for path in os.get_exec_path() if os.path.isabs(path)))
        if git is None:
            return "", {}

        def run(*args):
            return subprocess.run(
                [git, "-C", str(self.root), "--no-optional-locks", *args],
                env=environment, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                check=True, timeout=10,
            ).stdout

        environment = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
        environment.update(GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1")
        try:
            revision = run("rev-parse", "--verify", "HEAD").decode("ascii").strip()
            tree = run("ls-tree", "-rz", revision, "--", ".")
        except (OSError, subprocess.SubprocessError):
            return "", {}

        blobs = {}
        for entry in tree.split(b"\0"):
            if not entry:
                continue
            info, path = entry.split(b"\t", 1)
            mode, kind, blob = info.split()
            if kind == b"blob" and mode in {b"100644", b"100755"}:
                blobs[path.decode("utf-8", errors="surrogateescape")] = blob.decode("ascii")
        return revision, blobs


def version_for(relative, digest, object_ids, revision, blobs):
    if revision and blobs.get(relative) in object_ids.split():
        return revision
    prefix = f"{revision}+" if revision else ""
    return f"{prefix}sha256:{digest}"
