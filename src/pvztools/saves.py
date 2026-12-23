"""存档的系列化备份与回档。

对标植吧 a526026058 的《PVZ 存档管理器》（见
``docs/research/tool-feature-survey.md``）：按**游戏版本**加**存档系列**组织带
时间戳的备份，支持**回档（全部 / 局部）**、备注、系列的增删改。

为什么值得单独做一层：跑无尽解要反复从同一个点重来，而 PvZ 的存档就是
``userdata/`` 里几个 ``.dat``。手动复制目录很快就会乱成一团——哪份是「空炸
十六炮打到 180 波」、哪份是「刚布完阵」，靠文件夹名字记不住。系列 + 备注 +
时间戳解决的就是这件事。

**局部回档**是这里最要紧的能力。整目录盖回去会把「打到第几波」和「解锁了什么、
图鉴、金币」一起退回；而实际想要的往往只是退回关卡进度，保留其余。
:meth:`SaveStore.restore` 的 ``only`` 就是干这个的。

安全：:meth:`SaveStore.restore` **永远先给当前状态自动存一份**（系列
``auto-before-restore``）再覆盖。回档是破坏性操作，没有回退点的破坏性操作不该
存在。要关掉得显式传 ``safety_backup=False``。
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import pathlib
import shutil
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

__all__ = [
    "SAVE_FILES",
    "PROGRESS_FILES",
    "SaveError",
    "Backup",
    "SaveStore",
    "candidate_userdata_dirs",
    "find_userdata_dir",
]

#: ``userdata/`` 里我们认识的文件。备份整个目录，这份表只用于 ``only=`` 过滤。
SAVE_FILES = ("users.dat", "user1.dat", "game1.dat")
#: 「关卡进度」那一组——局部回档的默认目标。
#: ``game1.dat`` 是正在进行的那一关的完整快照（无尽打到第几波在这里），
#: ``user1.dat`` 是玩家档（解锁、图鉴、金币、各模式最好成绩）。
PROGRESS_FILES = ("game1.dat",)

_STAMP = "%Y%m%d-%H%M%S"
_META = "meta.json"
_AUTO_SERIES = "auto-before-restore"


class SaveError(RuntimeError):
    """备份或回档失败。"""


def candidate_userdata_dirs(exe_dir: Optional[os.PathLike] = None) -> Tuple[pathlib.Path, ...]:
    """可能的 ``userdata/`` 位置，按常见程度排序。

    - ``<exe 目录>/userdata`` —— 1.0.0.1051 等绿色版就放在自己旁边
    - ``%ProgramData%\\PopCap Games\\PlantsVsZombies\\userdata`` —— 安装版 / 年度版
    - ``%ProgramData%\\Steam\\PlantsVsZombies\\userdata`` —— Steam 1.2.0.1096

    只列出**存在**的目录；一个都没有就返回空元组。
    """
    out: List[pathlib.Path] = []
    if exe_dir is not None:
        out.append(pathlib.Path(exe_dir) / "userdata")
    pd = os.environ.get("ProgramData") or r"C:\ProgramData"
    out.append(pathlib.Path(pd) / "PopCap Games" / "PlantsVsZombies" / "userdata")
    out.append(pathlib.Path(pd) / "Steam" / "PlantsVsZombies" / "userdata")
    return tuple(p for p in out if p.is_dir())


def find_userdata_dir(exe_dir: Optional[os.PathLike] = None) -> Optional[pathlib.Path]:
    """第一个存在的 ``userdata/``，找不到返回 ``None``。"""
    found = candidate_userdata_dirs(exe_dir)
    return found[0] if found else None


@dataclass(frozen=True)
class Backup:
    """一份备份。``path`` 下就是 ``userdata/`` 的内容加一个 ``meta.json``。"""

    path: pathlib.Path
    version: str
    series: str
    stamp: str
    note: str = ""
    source: str = ""

    @property
    def when(self) -> _dt.datetime:
        return _dt.datetime.strptime(self.stamp, _STAMP)

    @property
    def files(self) -> Tuple[str, ...]:
        return tuple(sorted(p.name for p in self.path.iterdir()
                            if p.is_file() and p.name != _META))

    def __str__(self) -> str:
        head = "%s / %s / %s" % (self.version, self.series, self.stamp)
        return "%s  %s" % (head, self.note) if self.note else head


def _slug(name: str) -> str:
    """把系列/版本名变成安全的目录名，同时保留中文。"""
    bad = '<>:"/\\|?*'
    out = "".join("_" if c in bad or ord(c) < 32 else c for c in name).strip(" .")
    if not out:
        raise SaveError("名字不能为空")
    return out


class SaveStore:
    """备份仓库：``<root>/<版本>/<系列>/<时间戳>/``。"""

    def __init__(self, root: os.PathLike) -> None:
        self.root = pathlib.Path(root)

    # --- 查询 ---------------------------------------------------------------
    def versions(self) -> Tuple[str, ...]:
        if not self.root.is_dir():
            return ()
        return tuple(sorted(p.name for p in self.root.iterdir() if p.is_dir()))

    def series(self, version: str) -> Tuple[str, ...]:
        d = self.root / _slug(version)
        if not d.is_dir():
            return ()
        return tuple(sorted(p.name for p in d.iterdir() if p.is_dir()))

    def backups(self, version: str, series: Optional[str] = None) -> Tuple[Backup, ...]:
        """某个版本（可再限定系列）下的全部备份，**新的在前**。"""
        names = (series,) if series is not None else self.series(version)
        out: List[Backup] = []
        for s in names:
            d = self.root / _slug(version) / _slug(s)
            if not d.is_dir():
                continue
            for stamp_dir in d.iterdir():
                if not stamp_dir.is_dir():
                    continue
                b = self._read(stamp_dir, version, s)
                if b is not None:
                    out.append(b)
        return tuple(sorted(out, key=lambda b: b.stamp, reverse=True))

    def _read(self, stamp_dir: pathlib.Path, version: str, series: str) -> Optional[Backup]:
        meta: Dict[str, str] = {}
        mp = stamp_dir / _META
        if mp.is_file():
            try:
                meta = json.loads(mp.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                meta = {}
        stamp = meta.get("stamp") or stamp_dir.name
        try:
            _dt.datetime.strptime(stamp, _STAMP)
        except ValueError:
            return None  # 不是我们建的目录，跳过
        return Backup(path=stamp_dir, version=version, series=series, stamp=stamp,
                      note=meta.get("note", ""), source=meta.get("source", ""))

    # --- 备份 ---------------------------------------------------------------
    def backup(
        self,
        userdata: os.PathLike,
        version: str,
        series: str,
        note: str = "",
        *,
        now: Optional[_dt.datetime] = None,
    ) -> Backup:
        """把整个 ``userdata/`` 复制进 ``<版本>/<系列>/<时间戳>/``。

        ``now`` 只为测试可复现而存在；平时留空取当前时间。
        """
        src = pathlib.Path(userdata)
        if not src.is_dir():
            raise SaveError("存档目录不存在：%s" % src)
        files = [p for p in src.iterdir() if p.is_file()]
        if not files:
            raise SaveError("存档目录是空的：%s" % src)

        stamp = (now or _dt.datetime.now()).strftime(_STAMP)
        dest = self.root / _slug(version) / _slug(series) / stamp
        if dest.exists():
            # 同一秒内连备两次：加后缀而不是覆盖
            n = 1
            while (dest.parent / ("%s_%d" % (stamp, n))).exists():
                n += 1
            dest = dest.parent / ("%s_%d" % (stamp, n))
        dest.mkdir(parents=True)
        for p in files:
            shutil.copy2(p, dest / p.name)
        (dest / _META).write_text(json.dumps({
            "stamp": stamp, "version": version, "series": series,
            "note": note, "source": str(src),
        }, ensure_ascii=False, indent=1), encoding="utf-8")
        return Backup(path=dest, version=version, series=series, stamp=stamp,
                      note=note, source=str(src))

    # --- 回档 ---------------------------------------------------------------
    def restore(
        self,
        backup: Backup,
        userdata: os.PathLike,
        only: Optional[Sequence[str]] = None,
        *,
        safety_backup: bool = True,
    ) -> Tuple[str, ...]:
        """把 ``backup`` 写回 ``userdata/``，返回实际覆盖了哪些文件。

        ``only=None`` 是整份回档；``only=PROGRESS_FILES`` 就是「局部回档」——
        只退关卡进度，保留玩家档里的解锁与图鉴。``only`` 里点名了但备份里没有
        的文件会报错，**不会**悄悄少写一个。

        除非 ``safety_backup=False``，覆盖前先把当前状态存进
        ``auto-before-restore`` 系列。
        """
        dst = pathlib.Path(userdata)
        if not dst.is_dir():
            raise SaveError("存档目录不存在：%s" % dst)
        have = {p.name for p in backup.path.iterdir() if p.is_file() and p.name != _META}
        if only is None:
            names = sorted(have)
        else:
            names = sorted(only)
            missing = [n for n in names if n not in have]
            if missing:
                raise SaveError("备份里没有这些文件：%s" % "、".join(missing))
        if not names:
            raise SaveError("这份备份里没有可回档的文件")

        if safety_backup:
            try:
                self.backup(dst, backup.version, _AUTO_SERIES,
                            note="回档 %s 之前" % backup.stamp)
            except SaveError:
                pass  # 当前目录是空的（首次运行）——没什么可保护的
        for n in names:
            shutil.copy2(backup.path / n, dst / n)
        return tuple(names)

    # --- 系列维护 -----------------------------------------------------------
    def rename_series(self, version: str, old: str, new: str) -> None:
        src = self.root / _slug(version) / _slug(old)
        dst = self.root / _slug(version) / _slug(new)
        if not src.is_dir():
            raise SaveError("系列不存在：%s" % old)
        if dst.exists():
            raise SaveError("系列已存在：%s" % new)
        src.rename(dst)

    def delete_series(self, version: str, series: str) -> None:
        d = self.root / _slug(version) / _slug(series)
        if not d.is_dir():
            raise SaveError("系列不存在：%s" % series)
        shutil.rmtree(d)

    def delete_backup(self, backup: Backup) -> None:
        if not backup.path.is_dir():
            raise SaveError("备份不存在：%s" % backup.path)
        shutil.rmtree(backup.path)

    def set_note(self, backup: Backup, note: str) -> Backup:
        mp = backup.path / _META
        meta = json.loads(mp.read_text(encoding="utf-8")) if mp.is_file() else {}
        meta.update({"stamp": backup.stamp, "version": backup.version,
                     "series": backup.series, "note": note})
        mp.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
        return Backup(path=backup.path, version=backup.version, series=backup.series,
                      stamp=backup.stamp, note=note, source=backup.source)

    def prune(self, version: str, series: str, keep: int) -> Tuple[Backup, ...]:
        """只留最新的 ``keep`` 份，返回被删掉的那些。"""
        if keep < 0:
            raise ValueError("keep must be >= 0")
        olds = self.backups(version, series)[keep:]
        for b in olds:
            shutil.rmtree(b.path)
        return olds
