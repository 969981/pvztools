"""从 IL2CPP 进程读取 Board 状态（外部只读）。

策略（见 PoC）：从 ``GameAssembly.dll+RVA`` 取 Board 的 Il2CppClass*，
在堆里扫描持有该指针的对象、用第二个 TypeInfo 交叉验证，得到 Board 实例。
IL2CPP 用 Boehm 非移动 GC，Board 指针在关卡内稳定：**只扫一次、缓存**，
失效（首 8 字节不再等于 Board 类指针）才重扫。
"""

from __future__ import annotations

from typing import Optional

from .memory import Process64, ProcessNotFound
from .profile import REPLANTED, Il2CppProfile

__all__ = ["BoardReader", "detect_profile"]


def detect_profile(exe_name: str) -> Optional[Il2CppProfile]:
    """按进程名匹配 IL2CPP 版本档。"""
    from .profile import PROFILES

    for prof in PROFILES.values():
        if prof.exe.lower() == exe_name.lower():
            return prof
    return None


class BoardReader:
    """解析并读取一个 IL2CPP PvZ 进程的 Board 状态。"""

    def __init__(self, proc: Process64, profile: Il2CppProfile = REPLANTED) -> None:
        self.proc = proc
        self.profile = profile
        self._base: Optional[int] = None
        self._board_klass: Optional[int] = None
        self._board: Optional[int] = None       # 缓存的 Board 实例地址

    # -- 基址 / 类指针 ---------------------------------------------------------
    @property
    def base(self) -> Optional[int]:
        if self._base is None:
            b, _size = self.proc.module_base(self.profile.module)
            self._base = b
        return self._base

    def _klass(self, cls: str) -> Optional[int]:
        rva = self.profile.ti(cls)
        if rva is None or self.base is None:
            return None
        return self.proc.u64(self.base + rva)

    # -- Board 定位（扫描 + 缓存） ---------------------------------------------
    def _board_valid(self, addr: int) -> bool:
        if not addr:
            return False
        if self._board_klass is None:
            self._board_klass = self._klass("Board")
        if not self._board_klass:
            return False
        # 对象首 8 字节 = Il2CppClass*；再用 mSunMoney 的类型交叉验证
        if self.proc.u64(addr) != self._board_klass:
            return False
        off = self.profile.off("Board", "mSunMoney")
        msun = self.proc.u64(addr + off) if off is not None else None
        if not msun:
            return False
        return self.proc.u64(msun) == self._klass("MultiplayerType<Sun>")

    def board(self, *, rescan: bool = False) -> Optional[int]:
        """返回 Board 实例地址（缓存；失效自动重扫）。"""
        if not rescan and self._board and self._board_valid(self._board):
            return self._board
        self._board = None
        klass = self._klass("Board")
        if not klass:
            return None
        self._board_klass = klass
        # 先走**权威来源**：任一 Board 的 mApp(GameplayActivity) 里存着
        # 当前 Board 的引用。堆里常同时躺着好几关的 Board（IL2CPP 非移动
        # GC 不会马上回收），只靠"谁在变"会挑错——刚结束的关卡也还在跳。
        authoritative = self._board_from_app(klass)
        if authoritative is not None:
            self._board = authoritative
            return self._board
        # 收集全部候选：IL2CPP 用非移动 GC，**上一关的 Board 常常还留在堆里**，
        # 类指针也还有效——只取第一个会读到过期数据（实测踩过）。
        it = getattr(self.proc, "iter_qword", None)
        cands = it(klass, min_region=0x40000) if it else self.proc.scan_qword(klass)
        valid = []
        for cand in cands:
            if self._board_valid(cand):
                valid.append(cand)
                if len(valid) >= 8:
                    break
        if not valid:
            return None
        self._board = valid[0] if len(valid) == 1 else self._pick_live(valid)
        return self._board

    #: ``GameplayActivity`` 里指向**当前** Board 的字段偏移（实测）
    APP_BOARD_OFF = 0x100

    def _board_from_app(self, klass: int):
        """经 ``Board.mApp``(GameplayActivity) 拿到当前 Board。

        随便找一个 Board 候选取出 ``mApp``，再从 ``mApp+0x100`` 读回当前的
        Board——这个引用是游戏自己维护的，换关卡会跟着更新。
        """
        it = getattr(self.proc, "iter_qword", None)
        if it is None:
            return None
        app = None
        for cand in it(klass, min_region=0x40000):
            if not self._board_valid(cand):
                continue
            app = self.proc.u64(cand + self.profile.off("Board", "mApp"))
            if app:
                break
        if not app:
            return None
        cur = self.proc.u64(app + self.APP_BOARD_OFF)
        return cur if self._board_valid(cur) else None

    def _probe(self, addr: int):
        """随时间变化的探针（活的 Board 才会变）。"""
        p = self.profile
        plants = self.proc.u64(addr + p.off("Board", "m_plants"))
        zombies = self.proc.u64(addr + p.off("Board", "m_zombies"))
        cnt = p.fields["DataArray"]["m_count"]
        return (
            self.proc.i32(addr + p.off("Board", "mSunCountDown")),
            self.proc.i32(addr + p.off("Board", "mCurrentWave")),
            self.proc.i32(plants + cnt) if plants else None,
            self.proc.i32(zombies + cnt) if zombies else None,
        )

    def _pick_live(self, cands, delay: float = 0.35):
        """多个候选时，挑**正在变化**的那个（旧关卡的 Board 是静止的）。

        全都静止（游戏暂停 / 在菜单）时，退回波次最靠前的那个。
        """
        import time

        first = [self._probe(c) for c in cands]
        time.sleep(delay)
        for c, before in zip(cands, first):
            if self._probe(c) != before:
                return c
        # 都没变：取推进最多的（波次 + 植物数）
        def rank(c):
            pr = self._probe(c)
            return ((pr[1] or 0), (pr[2] or 0))
        return max(cands, key=rank)

    # -- 读取 ------------------------------------------------------------------
    def in_level(self) -> bool:
        return self.board() is not None

    def _bi(self, field: str) -> Optional[int]:
        b = self.board()
        off = self.profile.off("Board", field)
        if b is None or off is None:
            return None
        return self.proc.i32(b + off)

    def sun_addr(self) -> Optional[int]:
        """当前阳光整数的绝对地址（Board→mSunMoney→m_values[0]→Sun.Amount）。"""
        b = self.board()
        if b is None:
            return None
        p = self.profile
        msun = self.proc.u64(b + p.off("Board", "mSunMoney"))
        if not msun:
            return None
        arr = self.proc.u64(msun + p.off("MultiplayerType", "m_values"))
        if not arr:
            return None
        el0 = self.proc.u64(arr + p.off("Array", "data"))
        if not el0:
            return None
        return el0 + p.off("Sun", "Amount")

    @property
    def sun(self) -> Optional[int]:
        addr = self.sun_addr()
        return self.proc.i32(addr) if addr else None

    def set_sun(self, value: int) -> bool:
        """写阳光（需以 write=True 附加）。"""
        addr = self.sun_addr()
        if addr is None:
            return False
        return self.proc.write_i32(addr, int(value))

    @property
    def level(self) -> Optional[int]:
        return self._bi("mLevel")

    @property
    def wave(self) -> Optional[int]:
        return self._bi("mCurrentWave")

    @property
    def total_waves(self) -> Optional[int]:
        return self._bi("mNumWaves")

    @property
    def sun_countdown(self) -> Optional[int]:
        return self._bi("mSunCountDown")

    @property
    def paused(self) -> Optional[bool]:
        b = self.board()
        off = self.profile.off("Board", "mPaused")
        if b is None or off is None:
            return None
        v = self.proc.u8(b + off)
        return None if v is None else bool(v)

    # -- 对象池迭代（DataArray<T>） -------------------------------------------
    def _live_items(self, dataarray_ptr: int, cls: str):
        """遍历 DataArray<T> 里所有活对象地址（按类型校验、跳空槽）。"""
        p = self.profile
        da = p.fields["DataArray"]
        klass = self._klass(cls)
        if not dataarray_ptr or not klass:
            return
        arr = self.proc.u64(dataarray_ptr + da["m_list"])
        count = self.proc.i32(dataarray_ptr + da["m_count"])
        if not arr or not count:
            return
        cap = self.proc.i32(arr + p.off("Array", "max_length")) or 0
        data = arr + p.off("Array", "data")
        stride = da["item_stride"]
        seen = 0
        for i in range(min(cap, 4096)):
            item = self.proc.u64(data + i * stride + da["item_ptr"])
            if not item:
                continue
            if self.proc.u64(item) != klass:  # 校验类指针
                continue
            yield item
            seen += 1
            if seen >= count:
                break

    def _pool(self, board_field: str, cls: str):
        b = self.board()
        off = self.profile.off("Board", board_field)
        if b is None or off is None:
            return None
        return self.proc.u64(b + off)

    def plants(self, include_dead: bool = False):
        """场上植物：[{row,col,type,hp,max_hp,dead}, ...]。"""
        pool = self._pool("m_plants", "Plant")
        out = []
        po = self.profile.fields["Plant"]
        for pl in self._live_items(pool or 0, "Plant"):
            dead = bool(self.proc.u8(pl + po["mDead"]))
            if dead and not include_dead:
                continue
            out.append({
                "row": self.proc.i32(pl + po["mRow"]),
                "col": self.proc.i32(pl + po["mPlantCol"]),
                "type": self.proc.i32(pl + po["mSeedType"]),
                "hp": self.proc.i32(pl + po["mPlantHealth"]),
                "max_hp": self.proc.i32(pl + po["mPlantMaxHealth"]),
                "dead": dead,
            })
        return out

    def zombies(self, include_dead: bool = False):
        """场上僵尸：[{row,type,x,y,hp,dead}, ...]。"""
        pool = self._pool("m_zombies", "Zombie")
        out = []
        zo = self.profile.fields["Zombie"]
        for zb in self._live_items(pool or 0, "Zombie"):
            dead = bool(self.proc.u8(zb + zo["mDead"]))
            if dead and not include_dead:
                continue
            out.append({
                "row": self.proc.i32(zb + zo["mRow"]),
                "type": self.proc.i32(zb + zo["mZombieType"]),
                "x": self.proc.f32(zb + zo["mPosX"]),
                "y": self.proc.f32(zb + zo["mPosY"]),
                "hp": self.proc.i32(zb + zo["mBodyHealth"]),
                "dead": dead,
            })
        return out

    def kill_zombies(self) -> int:
        """把场上僵尸血量清零，让游戏自己走死亡流程。返回处理数。

        只写数据、不调游戏函数——死亡由游戏主线程在下一帧处理，安全。
        需要以 ``write=True`` 附加。
        """
        if not getattr(self.proc, "writable", False):
            return 0
        p = self.profile
        zo = p.fields["Zombie"]
        pool = self._pool("m_zombies", "Zombie")
        n = 0
        for zb in self._live_items(pool or 0, "Zombie"):
            if self.proc.u8(zb + zo["mDead"]):
                continue
            self.proc.write_i32(zb + zo["mBodyHealth"], 0)
            self.proc.write_i32(zb + 0x128, 0)   # mHelmHealth
            self.proc.write_i32(zb + 0x134, 0)   # mShieldHealth
            n += 1
        return n

    def snapshot(self) -> dict:
        return {
            "in_level": self.in_level(),
            "sun": self.sun,
            "level": self.level,
            "wave": self.wave,
            "total_waves": self.total_waves,
            "sun_countdown": self.sun_countdown,
            "plants": len(self.plants()),
            "zombies": len(self.zombies()),
        }
