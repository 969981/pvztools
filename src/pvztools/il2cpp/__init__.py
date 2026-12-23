"""pvztools IL2CPP / Unity 后端（实验性）。

用于基于 Unity(IL2CPP) 引擎的 PvZ 重制/改版（如 Steam「重植版」
Replanted）。三层，越往下越有侵入性，按需取用：

1. **纯外部只读** —— 附加进程，读阳光/关卡/波数/植物/僵尸。
2. **外部写 + 模拟点击**（``game.input``）—— 改阳光、清场、布阵。
   装成玩家操作，受冷却和阳光约束，但不往游戏里写一行代码。
3. **注入**（``game.inject``）—— 往游戏里装一段 shellcode，在它自己的
   主线程上调 ``Board::AddPlant`` 之类。绕过冷却/阳光，秒种。**可选**。

与原版 C++ 后端（``pvztools.attach``）平行，不冲突：

    from pvztools.il2cpp import attach_unity
    g = attach_unity()            # 找到 Replanted 进程并解析
    print(g.sun, g.level, g.wave)
"""

from __future__ import annotations

from typing import Optional

from .memory import Process64, ProcessNotFound
from .profile import PROFILES, REPLANTED, Il2CppProfile
from .reader import BoardReader, detect_profile

__all__ = [
    "attach_unity", "UnityGame", "Il2CppProfile", "REPLANTED",
    "Process64", "ProcessNotFound",
]


class UnityGame:
    """IL2CPP PvZ 的只读外部句柄（原版 Game 的 Unity 平行版）。"""

    def __init__(self, proc: Process64, profile: Il2CppProfile) -> None:
        self.proc = proc
        self.profile = profile
        self.reader = BoardReader(proc, profile)
        self._input = None
        self._injector = None

    @property
    def version(self) -> str:
        return self.profile.id

    @property
    def pid(self) -> int:
        return self.proc.pid

    @property
    def in_level(self) -> bool:
        return self.reader.in_level()

    @property
    def writable(self) -> bool:
        return self.proc.writable

    @property
    def sun(self) -> Optional[int]:
        return self.reader.sun

    @sun.setter
    def sun(self, value: int) -> None:
        if not self.proc.writable:
            raise PermissionError("以只读附加；改阳光需 attach_unity(write=True)")
        self.reader.set_sun(value)

    def set_sun(self, value: int) -> bool:
        """写阳光（需 write=True）。返回是否成功。"""
        return self.reader.set_sun(value)

    @property
    def level(self) -> Optional[int]:
        return self.reader.level

    @property
    def wave(self) -> Optional[int]:
        return self.reader.wave

    @property
    def total_waves(self) -> Optional[int]:
        return self.reader.total_waves

    @property
    def countdown(self) -> Optional[int]:
        return self.reader.sun_countdown

    @property
    def paused(self) -> Optional[bool]:
        return self.reader.paused

    @property
    def input(self):
        """操作层（格子坐标换算 + 模拟点击种植）。"""
        if getattr(self, "_input", None) is None:
            from .board_input import BoardInput
            self._input = BoardInput(self.reader)
        return self._input

    @property
    def inject(self):
        """注入式操作层：在游戏主线程上直接调游戏函数（秒种、唤醒……）。

        与 :attr:`input` 的模拟点击路线并行，**默认不启用**——要显式
        ``open()``（或用 ``with``）才会往游戏里装调用门::

            with game.inject as inj:
                inj.add_plant(2, 3, 47)
        """
        if getattr(self, "_injector", None) is None:
            if not self.proc.writable:
                raise PermissionError("注入需要 attach_unity(write=True)")
            from .inject import Injector
            self._injector = Injector(self.reader)
        return self._injector

    @property
    def seeds(self):
        """卡槽里的种子包（含冷却状态）。"""
        return self.input.seed_packets()

    @property
    def plants(self):
        return self.reader.plants()

    @property
    def zombies(self):
        return self.reader.zombies()

    def kill_zombies(self) -> int:
        """清场：僵尸血量清零（需 write=True）。"""
        return self.reader.kill_zombies()

    def snapshot(self) -> dict:
        return self.reader.snapshot()

    def close(self) -> None:
        self.proc.close()

    @property
    def closed(self) -> bool:
        return self.proc.closed

    def __enter__(self) -> "UnityGame":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def __repr__(self) -> str:
        return "<UnityGame %s pid=%d>" % (self.profile.id, self.proc.pid)


def attach_unity(pid: Optional[int] = None,
                 profile: Optional[Il2CppProfile] = None,
                 *, write: bool = False) -> UnityGame:
    """附加到一个 IL2CPP PvZ 进程（默认 Replanted）。

    默认只读；``write=True`` 才能改（如改阳光）。
    """
    # 坐标必须是物理像素：在任何窗口/坐标查询之前开 DPI 感知
    try:
        from .._win.sendinput import ensure_dpi_aware
        ensure_dpi_aware()
    except Exception:  # noqa: BLE001
        pass
    prof = profile or REPLANTED
    proc = Process64.open_by_name(prof.exe, pid, write=write)
    # 确认主模块在（是 IL2CPP 进程）
    base, _ = proc.module_base(prof.module)
    if base is None:
        proc.close()
        raise ProcessNotFound(
            "进程 %s 里没有找到 %s（可能不是 IL2CPP 版本）" % (prof.exe, prof.module)
        )
    return UnityGame(proc, prof)
