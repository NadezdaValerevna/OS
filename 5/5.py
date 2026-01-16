from __future__ import annotations

import argparse
import math
import struct
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import List, Tuple


@dataclass
class DirectoryEntry:
    used: bool
    entry_type: int
    name: str
    start: int
    end: int

    ENTRY_STRUCT = struct.Struct("<BB16sII")

    @classmethod
    def empty(cls) -> "DirectoryEntry":
        return cls(False, 0, "", 0, 0)

    @classmethod
    def from_bytes(cls, data: bytes) -> "DirectoryEntry":
        used, entry_type, raw_name, start, end = cls.ENTRY_STRUCT.unpack(data)
        name = raw_name.split(b"\x00", 1)[0].decode("ascii", errors="ignore")
        return cls(bool(used), entry_type, name, start, end)

    def to_bytes(self) -> bytes:
        raw_name = self.name.encode("ascii", errors="ignore")[:16]
        raw_name = raw_name.ljust(16, b"\x00")
        return self.ENTRY_STRUCT.pack(
            1 if self.used else 0,
            self.entry_type,
            raw_name,
            self.start,
            self.end,
        )


@dataclass
class FSMetadata:
    total_clusters: int
    bitmap_size: int
    root_dir_offset: int
    data_offset: int


@dataclass
class ResolvedEntry:
    path: str
    entry: DirectoryEntry
    dir_offset: int
    index: int


class SimpleFS:
    HEADER_STRUCT = struct.Struct("<II")
    BITMAP_OFFSET = HEADER_STRUCT.size

    CLUSTER_SIZE = 1
    MAX_NAME_LEN = 16
    DIR_CAPACITY = 16
    DIRECTORY_BYTES = DirectoryEntry.ENTRY_STRUCT.size * DIR_CAPACITY

    TYPE_FILE = 0
    TYPE_DIR = 1

    class FSError(Exception):
        pass

    class NotFoundError(FSError):
        pass

    class AlreadyExistsError(FSError):
        pass

    class DirectoryFullError(FSError):
        pass

    class NoSpaceError(FSError):
        pass

    def __init__(self, image_path: str):
        self.image_path = Path(image_path)

    # ------------------------------------------------------------------ utils
    def _open(self):
        mode = "r+b"
        return self.image_path.open(mode)

    @staticmethod
    def _ensure_ascii_name(name: str) -> str:
        try:
            encoded = name.encode("ascii")
        except UnicodeEncodeError as exc:
            raise SimpleFS.FSError("Имя должно содержать только ASCII-символы") from exc
        if len(encoded) == 0:
            raise SimpleFS.FSError("Имя не может быть пустым")
        if len(encoded) > SimpleFS.MAX_NAME_LEN:
            raise SimpleFS.FSError(
                f"Имя слишком длинное (макс {SimpleFS.MAX_NAME_LEN} символов)"
            )
        return name

    @staticmethod
    def _normalize_path(path: str | None) -> str:
        if not path:
            return "/"
        posix = PurePosixPath(path)
        parts: List[str] = []
        for part in posix.parts:
            if part in ("", "/"):
                continue
            if part == ".":
                continue
            if part == "..":
                if parts:
                    parts.pop()
                continue
            parts.append(part)
        return "/" + "/".join(parts)

    @staticmethod
    def _join_path(parent: str, name: str) -> str:
        if parent == "/":
            return f"/{name}"
        return f"{parent.rstrip('/')}/{name}"

    def _load_metadata(self, fp) -> FSMetadata:
        fp.seek(0)
        total_clusters, bitmap_size = self.HEADER_STRUCT.unpack(fp.read(8))
        root_dir_offset = self.BITMAP_OFFSET + bitmap_size
        data_offset = root_dir_offset + self.DIRECTORY_BYTES
        return FSMetadata(total_clusters, bitmap_size, root_dir_offset, data_offset)

    def _read_bitmap(self, fp, meta: FSMetadata) -> bytearray:
        fp.seek(self.BITMAP_OFFSET)
        return bytearray(fp.read(meta.bitmap_size))

    def _write_bitmap(self, fp, meta: FSMetadata, bitmap: bytearray) -> None:
        fp.seek(self.BITMAP_OFFSET)
        fp.write(bitmap)

    @staticmethod
    def _get_bit(bitmap: bytearray, index: int) -> int:
        byte_index, bit_index = divmod(index, 8)
        return (bitmap[byte_index] >> bit_index) & 1

    @staticmethod
    def _set_bit(bitmap: bytearray, index: int, value: int) -> None:
        byte_index, bit_index = divmod(index, 8)
        mask = 1 << bit_index
        if value:
            bitmap[byte_index] |= mask
        else:
            bitmap[byte_index] &= ~mask

    def _find_free_run(
        self, bitmap: bytearray, total_clusters: int, length: int
    ) -> int:
        consecutive = 0
        start_index = 0
        for idx in range(total_clusters):
            if self._get_bit(bitmap, idx) == 0:
                if consecutive == 0:
                    start_index = idx
                consecutive += 1
                if consecutive == length:
                    return start_index
            else:
                consecutive = 0
        raise self.NoSpaceError("Недостаточно свободных кластеров")

    def _allocate_clusters(
        self, fp, meta: FSMetadata, bitmap: bytearray, length: int
    ) -> int:
        if length == 0:
            return 0
        start = self._find_free_run(bitmap, meta.total_clusters, length)
        for idx in range(start, start + length):
            self._set_bit(bitmap, idx, 1)
        self._write_bitmap(fp, meta, bitmap)
        return start

    def _free_clusters(
        self, fp, meta: FSMetadata, bitmap: bytearray, start: int, end: int
    ) -> None:
        length = max(0, end - start)
        if length == 0:
            return
        for idx in range(start, end):
            self._set_bit(bitmap, idx, 0)
        self._write_bitmap(fp, meta, bitmap)

    # ----------------------------------------------------------- directories
    def _read_directory(self, fp, offset: int) -> List[DirectoryEntry]:
        fp.seek(offset)
        entries = []
        for _ in range(self.DIR_CAPACITY):
            data = fp.read(DirectoryEntry.ENTRY_STRUCT.size)
            entries.append(DirectoryEntry.from_bytes(data))
        return entries

    def _write_entry(self, fp, dir_offset: int, index: int, entry: DirectoryEntry):
        fp.seek(dir_offset + index * DirectoryEntry.ENTRY_STRUCT.size)
        fp.write(entry.to_bytes())

    def _resolve_directory(self, fp, meta: FSMetadata, path: str) -> Tuple[int, str]:
        norm = self._normalize_path(path)
        if norm == "/":
            return meta.root_dir_offset, norm
        components = [part for part in norm.strip("/").split("/") if part]
        dir_offset = meta.root_dir_offset
        traversed = []
        for comp in components:
            entries = self._read_directory(fp, dir_offset)
            match = next(
                (entry for entry in entries if entry.used and entry.name == comp), None
            )
            if not match or match.entry_type != self.TYPE_DIR:
                raise self.NotFoundError(f"Каталог '{comp}' не найден")
            traversed.append(comp)
            dir_offset = meta.data_offset + match.start
        return dir_offset, "/" + "/".join(traversed)

    def _resolve_entry(self, fp, meta: FSMetadata, path: str) -> ResolvedEntry:
        norm = self._normalize_path(path)
        if norm == "/":
            raise self.FSError("Корневой каталог не является записью")
        parent_path = self._normalize_path(str(PurePosixPath(norm).parent))
        dir_offset, _ = self._resolve_directory(fp, meta, parent_path)
        entries = self._read_directory(fp, dir_offset)
        for index, entry in enumerate(entries):
            if entry.used and entry.name == PurePosixPath(norm).name:
                return ResolvedEntry(norm, entry, dir_offset, index)
        raise self.NotFoundError(f"Запись '{norm}' не найдена")

    def _ensure_slot_free(
        self, entries: List[DirectoryEntry], name: str
    ) -> int:
        for entry in entries:
            if entry.used and entry.name == name:
                raise self.AlreadyExistsError(f"'{name}' уже существует")
        for index, entry in enumerate(entries):
            if not entry.used:
                return index
        raise self.DirectoryFullError("Каталог переполнен (16 записей)")

    def _prepare_destination(
        self, fp, meta: FSMetadata, fs_path: str, default_name: str
    ) -> Tuple[int, str, str]:
        norm = self._normalize_path(fs_path)
        try:
            dir_offset, dir_path = self._resolve_directory(fp, meta, norm)
            return dir_offset, dir_path, default_name
        except self.NotFoundError:
            pass

        try:
            self._resolve_entry(fp, meta, norm)
        except self.NotFoundError:
            parent_path = self._normalize_path(str(PurePosixPath(norm).parent))
            if parent_path == "":
                parent_path = "/"
            dir_offset, dir_path = self._resolve_directory(fp, meta, parent_path)
            name = PurePosixPath(norm).name or default_name
            return dir_offset, dir_path, name
        else:
            raise self.AlreadyExistsError(
                f"Запись по пути '{norm}' уже существует"
            )

    def _reserve_entry_slot(
        self, fp, meta: FSMetadata, full_path: str
    ) -> Tuple[int, str, str, int]:
        norm = self._normalize_path(full_path)
        if norm == "/":
            raise self.FSError("Необходимо указать имя файла или каталога")
        parent_posix = PurePosixPath(norm).parent
        parent_path = self._normalize_path(str(parent_posix))
        if parent_path == "":
            parent_path = "/"
        dir_offset, dir_path = self._resolve_directory(fp, meta, parent_path)
        name = PurePosixPath(norm).name
        if not name:
            raise self.FSError("Некорректный путь")
        name = self._ensure_ascii_name(name)
        entries = self._read_directory(fp, dir_offset)
        slot = self._ensure_slot_free(entries, name)
        return dir_offset, dir_path, name, slot

    @classmethod
    def _format_empty_directory(cls) -> bytes:
        empty = DirectoryEntry.empty().to_bytes()
        return empty * cls.DIR_CAPACITY

    def _init_directory_body(
        self, fp, meta: FSMetadata, start: int, end: int
    ) -> None:
        fp.seek(meta.data_offset + start)
        fp.write(self._format_empty_directory())

    def _read_entry_data(
        self, fp, meta: FSMetadata, entry: DirectoryEntry
    ) -> bytes:
        length = max(0, entry.end - entry.start)
        if length == 0:
            return b""
        fp.seek(meta.data_offset + entry.start)
        return fp.read(length)

    # --------------------------------------------------------------- commands
    @classmethod
    def create_image(cls, image_path: str, size_in_clusters: int) -> None:
        if size_in_clusters <= 0:
            raise cls.FSError("Размер должен быть положительным числом")
        bitmap_size = math.ceil(size_in_clusters / 8)
        root_dir_size = cls.DIRECTORY_BYTES
        total_size = cls.HEADER_STRUCT.size + bitmap_size + root_dir_size + size_in_clusters
        path = Path(image_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("wb") as fp:
            fp.write(cls.HEADER_STRUCT.pack(size_in_clusters, bitmap_size))
            fp.write(b"\x00" * bitmap_size)
            fp.write(cls._format_empty_directory())
            fp.write(b"\x00" * size_in_clusters)
        print(
            f"Образ '{image_path}' создан: {size_in_clusters} кластеров, "
            f"размер файла {total_size} байт"
        )

    def copy_in(self, host_path: str, target_path: str) -> None:
        host = Path(host_path)
        if not host.exists():
            raise self.FSError(f"Файл '{host_path}' не найден")
        with self._open() as fp:
            meta = self._load_metadata(fp)
            bitmap = self._read_bitmap(fp, meta)
            if host.is_dir():
                self._copy_directory_in(fp, meta, bitmap, host, target_path)
            else:
                self._copy_file_in(fp, meta, bitmap, host, target_path)

    def _copy_file_in(self, fp, meta, bitmap, host: Path, target_path: str) -> None:
        data = host.read_bytes()
        dir_offset, dir_path, name = self._prepare_destination(
            fp, meta, target_path, host.name
        )
        name = self._ensure_ascii_name(name)
        entries = self._read_directory(fp, dir_offset)
        slot = self._ensure_slot_free(entries, name)
        start = self._allocate_clusters(fp, meta, bitmap, len(data))
        end = start + len(data)
        if data:
            fp.seek(meta.data_offset + start)
            fp.write(data)
        new_entry = DirectoryEntry(True, self.TYPE_FILE, name, start, end)
        self._write_entry(fp, dir_offset, slot, new_entry)
        dest = self._join_path(dir_path, name)
        print(f"Файл '{host.name}' помещён в '{dest}' ({len(data)} байт)")

    def _copy_directory_in(
        self,
        fp,
        meta,
        bitmap,
        host_dir: Path,
        target_path: str,
    ) -> None:
        dir_offset, dir_path, name = self._prepare_destination(
            fp, meta, target_path, host_dir.name
        )
        name = self._ensure_ascii_name(name)
        entries = self._read_directory(fp, dir_offset)
        slot = self._ensure_slot_free(entries, name)
        start = self._allocate_clusters(fp, meta, bitmap, self.DIRECTORY_BYTES)
        end = start + self.DIRECTORY_BYTES
        self._init_directory_body(fp, meta, start, end)
        new_entry = DirectoryEntry(True, self.TYPE_DIR, name, start, end)
        self._write_entry(fp, dir_offset, slot, new_entry)
        dest_path = self._join_path(dir_path, name)
        print(f"Каталог '{dest_path}' создан и заполнен из '{host_dir}'")
        for child in host_dir.iterdir():
            sub_target = dest_path
            if child.is_dir():
                self._copy_directory_in(fp, meta, bitmap, child, sub_target)
            else:
                self._copy_file_in(fp, meta, bitmap, child, sub_target)

    def create_file(self, fs_path: str, data: bytes | None = None) -> None:
        data = data or b""
        with self._open() as fp:
            meta = self._load_metadata(fp)
            bitmap = self._read_bitmap(fp, meta)
            dir_offset, dir_path, name, slot = self._reserve_entry_slot(
                fp, meta, fs_path
            )
            length = len(data)
            if length:
                start = self._allocate_clusters(fp, meta, bitmap, length)
                fp.seek(meta.data_offset + start)
                fp.write(data)
                end = start + length
            else:
                start = end = 0
            new_entry = DirectoryEntry(True, self.TYPE_FILE, name, start, end)
            self._write_entry(fp, dir_offset, slot, new_entry)
            print(
                f"Файл '{self._join_path(dir_path, name)}' создан "
                f"({length} байт)"
            )

    def create_directory(self, fs_path: str) -> None:
        with self._open() as fp:
            meta = self._load_metadata(fp)
            bitmap = self._read_bitmap(fp, meta)
            dir_offset, dir_path, name, slot = self._reserve_entry_slot(
                fp, meta, fs_path
            )
            start = self._allocate_clusters(
                fp, meta, bitmap, self.DIRECTORY_BYTES
            )
            end = start + self.DIRECTORY_BYTES
            self._init_directory_body(fp, meta, start, end)
            new_entry = DirectoryEntry(True, self.TYPE_DIR, name, start, end)
            self._write_entry(fp, dir_offset, slot, new_entry)
            print(f"Каталог '{self._join_path(dir_path, name)}' создан")

    def copy_out(self, fs_path: str, host_path: str) -> None:
        with self._open() as fp:
            meta = self._load_metadata(fp)
            resolved = self._resolve_entry(fp, meta, fs_path)
            if resolved.entry.entry_type != self.TYPE_FILE:
                raise self.FSError("Копировать на компьютер можно только файлы")
            data = self._read_entry_data(fp, meta, resolved.entry)
            dest = Path(host_path)
            if dest.is_dir():
                dest = dest / PurePosixPath(resolved.path).name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
            print(
                f"Файл '{resolved.path}' сохранён как '{dest}' "
                f"({len(data)} байт)"
            )

    def list_dir(self, fs_path: str) -> None:
        with self._open() as fp:
            meta = self._load_metadata(fp)
            dir_offset, norm = self._resolve_directory(fp, meta, fs_path)
            entries = self._read_directory(fp, dir_offset)
            print(f"Содержимое каталога '{norm}':")
            has_entries = False
            for entry in entries:
                if not entry.used:
                    continue
                has_entries = True
                entry_type = "DIR " if entry.entry_type == self.TYPE_DIR else "FILE"
                size = entry.end - entry.start
                print(f"{entry_type:4} {entry.name:<16} {size:>8} байт")
            if not has_entries:
                print("(пусто)")

    def delete_file(self, fs_path: str) -> None:
        with self._open() as fp:
            meta = self._load_metadata(fp)
            bitmap = self._read_bitmap(fp, meta)
            resolved = self._resolve_entry(fp, meta, fs_path)
            if resolved.entry.entry_type != self.TYPE_FILE:
                raise self.FSError("По этому пути находится каталог, а не файл")
            self._free_clusters(
                fp, meta, bitmap, resolved.entry.start, resolved.entry.end
            )
            self._write_entry(fp, resolved.dir_offset, resolved.index, DirectoryEntry.empty())
            print(f"Файл '{resolved.path}' удалён")

    def delete_dir(self, fs_path: str) -> None:
        with self._open() as fp:
            meta = self._load_metadata(fp)
            bitmap = self._read_bitmap(fp, meta)
            resolved = self._resolve_entry(fp, meta, fs_path)
            if resolved.entry.entry_type != self.TYPE_DIR:
                raise self.FSError("По этому пути находится файл, а не каталог")
            self._delete_dir_recursive(fp, meta, bitmap, resolved)
            print(f"Каталог '{resolved.path}' удалён вместе с содержимым")

    def _delete_dir_recursive(self, fp, meta, bitmap, resolved: ResolvedEntry) -> None:
        dir_offset = meta.data_offset + resolved.entry.start
        entries = self._read_directory(fp, dir_offset)
        for index, entry in enumerate(entries):
            if not entry.used:
                continue
            child_path = self._join_path(resolved.path, entry.name)
            if entry.entry_type == self.TYPE_FILE:
                self._free_clusters(fp, meta, bitmap, entry.start, entry.end)
                self._write_entry(fp, dir_offset, index, DirectoryEntry.empty())
            else:
                child_resolved = ResolvedEntry(
                    path=child_path, entry=entry, dir_offset=dir_offset, index=index
                )
                self._delete_dir_recursive(fp, meta, bitmap, child_resolved)
        self._free_clusters(fp, meta, bitmap, resolved.entry.start, resolved.entry.end)
        self._write_entry(fp, resolved.dir_offset, resolved.index, DirectoryEntry.empty())

    def rename(self, fs_path: str, new_name: str) -> None:
        new_name = self._ensure_ascii_name(new_name)
        with self._open() as fp:
            meta = self._load_metadata(fp)
            resolved = self._resolve_entry(fp, meta, fs_path)
            entries = self._read_directory(fp, resolved.dir_offset)
            for idx, entry in enumerate(entries):
                if idx != resolved.index and entry.used and entry.name == new_name:
                    raise self.AlreadyExistsError("Запись с таким именем уже существует")
            updated = DirectoryEntry(
                True, resolved.entry.entry_type, new_name, resolved.entry.start, resolved.entry.end
            )
            self._write_entry(fp, resolved.dir_offset, resolved.index, updated)
            print(f"'{resolved.path}' переименован в '{self._join_path(self._normalize_path(str(PurePosixPath(fs_path).parent)), new_name)}'")

    def move(self, src_path: str, dst_path: str) -> None:
        with self._open() as fp:
            meta = self._load_metadata(fp)
            src = self._resolve_entry(fp, meta, src_path)
            dest_norm = self._normalize_path(dst_path)
            try:
                dest_dir_offset, dest_dir_path = self._resolve_directory(fp, meta, dest_norm)
                dest_name = src.entry.name
            except self.NotFoundError:
                try:
                    dest_entry = self._resolve_entry(fp, meta, dest_norm)
                except self.NotFoundError:
                    parent_path = self._normalize_path(str(PurePosixPath(dest_norm).parent))
                    dest_name = PurePosixPath(dest_norm).name or src.entry.name
                    dest_dir_offset, dest_dir_path = self._resolve_directory(fp, meta, parent_path)
                else:
                    if dest_entry.entry.entry_type != self.TYPE_DIR:
                        raise self.AlreadyExistsError("Путь назначения уже занят файлом")
                    dest_dir_offset = self._get_directory_offset(meta, dest_entry.entry)
                    dest_dir_path = dest_norm
                    dest_name = src.entry.name
            dest_name = self._ensure_ascii_name(dest_name)
            target_full_path = self._join_path(dest_dir_path, dest_name)
            if (
                src.entry.entry_type == self.TYPE_DIR
                and target_full_path.startswith(f"{src.path}/")
            ):
                raise self.FSError("Нельзя переместить каталог внутрь самого себя")
            if dest_dir_offset == src.dir_offset:
                if dest_name == src.entry.name:
                    print("Запись уже находится в нужном каталоге")
                    return
                entries = self._read_directory(fp, src.dir_offset)
                for idx, entry in enumerate(entries):
                    if idx != src.index and entry.used and entry.name == dest_name:
                        raise self.AlreadyExistsError("Запись с таким именем уже существует")
                updated = DirectoryEntry(
                    True, src.entry.entry_type, dest_name, src.entry.start, src.entry.end
                )
                self._write_entry(fp, src.dir_offset, src.index, updated)
            else:
                dest_entries = self._read_directory(fp, dest_dir_offset)
                slot = self._ensure_slot_free(dest_entries, dest_name)
                dest_entry = DirectoryEntry(
                    True, src.entry.entry_type, dest_name, src.entry.start, src.entry.end
                )
                self._write_entry(fp, dest_dir_offset, slot, dest_entry)
                self._write_entry(fp, src.dir_offset, src.index, DirectoryEntry.empty())
            print(f"'{src.path}' перемещён в '{target_full_path}'")

    def _get_directory_offset(self, meta: FSMetadata, entry: DirectoryEntry) -> int:
        return meta.data_offset + entry.start

    def cat(self, fs_path: str, as_hex: bool) -> None:
        with self._open() as fp:
            meta = self._load_metadata(fp)
            resolved = self._resolve_entry(fp, meta, fs_path)
            if resolved.entry.entry_type != self.TYPE_FILE:
                raise self.FSError("Просматривать можно только файлы")
            data = self._read_entry_data(fp, meta, resolved.entry)
            if as_hex:
                if not data:
                    print("(пустой файл)")
                    return
                bytes_per_line = 16
                for offset in range(0, len(data), bytes_per_line):
                    chunk = data[offset : offset + bytes_per_line]
                    hex_part = " ".join(f"{b:02X}" for b in chunk)
                    ascii_part = "".join(
                        chr(b) if 32 <= b < 127 else "." for b in chunk
                    )
                    print(f"{offset:08X}  {hex_part:<47}  {ascii_part}")
            else:
                if not data:
                    print("(пустой файл)")
                    return
                try:
                    text = data.decode("utf-8")
                except UnicodeDecodeError:
                    text = data.decode("utf-8", errors="replace")
                print(text, end="" if text.endswith("\n") else "\n")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Минимальная файловая система (кластер = 1 байт)"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    create = subparsers.add_parser("create", help="Создать новый образ ФС")
    create.add_argument("image", help="Путь к файлу-образу")
    create.add_argument(
        "size",
        type=int,
        help="Размер в кластерах (кластер = 1 байт данных)",
    )

    cin = subparsers.add_parser("copy-in", help="Поместить файл/каталог в образ")
    cin.add_argument("image")
    cin.add_argument("source", help="Путь к файлу/каталогу в ОС")
    cin.add_argument("target", help="Путь в образе")

    cout = subparsers.add_parser("copy-out", help="Скопировать файл из образа")
    cout.add_argument("image")
    cout.add_argument("source", help="Путь в образе")
    cout.add_argument("target", help="Путь в ОС")

    ls = subparsers.add_parser("ls", help="Показать содержимое каталога")
    ls.add_argument("image")
    ls.add_argument("path", nargs="?", default="/")

    rm = subparsers.add_parser("rm", help="Удалить файл из образа")
    rm.add_argument("image")
    rm.add_argument("path")

    rmdir = subparsers.add_parser("rmdir", help="Удалить каталог рекурсивно")
    rmdir.add_argument("image")
    rmdir.add_argument("path")

    mkdir = subparsers.add_parser("mkdir", help="Создать каталог в образе")
    mkdir.add_argument("image")
    mkdir.add_argument("path")

    mkfile = subparsers.add_parser("mkfile", help="Создать файл в образе")
    mkfile.add_argument("image")
    mkfile.add_argument("path")
    mkfile.add_argument(
        "--text",
        help="ASCII-содержимое файла (если не указано, файл пустой)",
    )
    mkfile.add_argument(
        "--size",
        type=int,
        default=None,
        help="Размер файла из нулевых байт (если --text не задан)",
    )

    mv = subparsers.add_parser("mv", help="Переместить файл/каталог")
    mv.add_argument("image")
    mv.add_argument("source")
    mv.add_argument("destination")

    rename = subparsers.add_parser("rename", help="Переименовать файл/каталог")
    rename.add_argument("image")
    rename.add_argument("path")
    rename.add_argument("new_name")

    cat = subparsers.add_parser("cat", help="Показать содержимое файла")
    cat.add_argument("image")
    cat.add_argument("path")
    cat.add_argument(
        "--hex",
        action="store_true",
        help="Выводить в шестнадцатеричном виде",
    )

    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()

    try:
        if args.command == "create":
            SimpleFS.create_image(args.image, args.size)
            return

        fs = SimpleFS(args.image)
        if args.command == "copy-in":
            fs.copy_in(args.source, args.target)
        elif args.command == "copy-out":
            fs.copy_out(args.source, args.target)
        elif args.command == "ls":
            fs.list_dir(args.path)
        elif args.command == "rm":
            fs.delete_file(args.path)
        elif args.command == "rmdir":
            fs.delete_dir(args.path)
        elif args.command == "mkdir":
            fs.create_directory(args.path)
        elif args.command == "mkfile":
            if args.text is not None and args.size is not None:
                parser.exit(status=1, message="Ошибка: используйте либо --text, либо --size\n")
            if args.text is not None:
                try:
                    data = args.text.encode("ascii")
                except UnicodeEncodeError:
                    parser.exit(status=1, message="Ошибка: --text допускает только ASCII\n")
            else:
                size = args.size or 0
                if size < 0:
                    parser.exit(status=1, message="Ошибка: --size не может быть отрицательным\n")
                data = b"\x00" * size
            fs.create_file(args.path, data)
        elif args.command == "mv":
            fs.move(args.source, args.destination)
        elif args.command == "rename":
            fs.rename(args.path, args.new_name)
        elif args.command == "cat":
            fs.cat(args.path, as_hex=args.hex)
    except SimpleFS.FSError as err:
        parser.exit(status=1, message=f"Ошибка: {err}\n")


if __name__ == "__main__":
    main()
