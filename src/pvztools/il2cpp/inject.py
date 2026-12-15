"""注入式操作：借主线程调用门直接调游戏自己的函数。

与 :mod:`pvztools.il2cpp.board_input` 的**模拟点击**路线并行——那条路是
"装成玩家"，受冷却、阳光、二级植物必须叠在底座上等一切游戏规则约束，
布一个 22 格的阵实测要 100 秒；这条路直接调 ``Board::AddPlant``，
**绕过冷却、阳光和升级流程**，一格一帧。

代价是要往游戏进程里写一段 shellcode（见 :mod:`~pvztools.il2cpp.mainthread`）。
所以它是**可选**的：不开注入，点击路线照常能用。
"""

from __future__ import annotations

import time
from typing import List, Optional

from .mainthread import GateError, MainThreadGate

__all__ = ["Injector", "GateError"]


class Injector:
    """直接种植 / 唤醒等——全部在游戏主线程上调游戏自己的函数。

    用法::

        with Injector(game.reader) as inj:
            inj.add_plant(row=2, col=3, seed_type=47)   # 玉米加农炮，秒种
    """

    #: ``AddPlant`` 的 imitaterType 参数：-1 = SeedType.NONE（游戏自己就传这个）
    NO_IMITATER = -1

    def __init__(self, reader) -> None:
        self.reader = reader
        self.proc = reader.proc
        self.profile = reader.profile
        base = reader.base
        if base is None:
            raise GateError("拿不到 GameAssembly.dll 基址")
        self.base = base
        hook = self.profile.functions.get("Board::Update")
        if hook is None:
            raise GateError("版本档里没有 Board::Update 的 RVA，无法安装调用门")
        self.gate = MainThreadGate(self.proc, base, hook)

    # -- 生命周期 --------------------------------------------------------------
    def open(self, *, require_alive: bool = True, wait: float = 1.5) -> None:
        """装上调用门。

        ``require_alive`` 时会确认心跳真的在跳——跳不动说明游戏不在关卡里
        （``Board::Update`` 压根没被调用），这时候直接卸掉，免得把补丁
        留在那儿。
        """
        self.gate.install()
        if not require_alive:
            return
        deadline = time.time() + wait
        while time.time() < deadline:
            if self.gate.heartbeat:
                return
            time.sleep(0.05)
        self.gate.uninstall()
        raise GateError("调用门装上了但没有心跳——游戏可能不在关卡里，已自动卸载")

    def close(self) -> None:
        self.gate.uninstall()

    def __enter__(self) -> "Injector":
        self.open()
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    @property
    def installed(self) -> bool:
        return self.gate.installed

    @property
    def heartbeat(self) -> int:
        return self.gate.heartbeat

    def alive(self, wait: float = 0.35) -> bool:
        return self.gate.alive(wait)

    # -- Board -----------------------------------------------------------------
    def board(self) -> Optional[int]:
        """当前 Board*。

        优先用调用门每帧抄下来的那个——那是 ``Board::Update`` 的 ``this``，
        由游戏自己给出，比扫堆可靠（堆里常留着上一关的 Board）。
        """
        b = self.gate.board
        if b:
            return b
        return self.reader.board()

    def _fn(self, name: str) -> int:
        rva = self.profile.functions.get(name)
        if rva is None:
            raise GateError("版本档里没有 %s 的 RVA" % name)
        return self.base + rva

    # -- 种植 ------------------------------------------------------------------
    def add_plant(self, row: int, col: int, seed_type: int, *,
                  imitater: Optional[int] = None,
                  timeout: float = 3.0) -> Optional[int]:
        """在 ``(row, col)`` 直接生成一株植物，返回 ``Plant*``（失败为 ``None``）。

        行列都是 **0 基**。``AddPlant(theGridX=列, theGridY=行)``——注意
        游戏的 X 是列、Y 是行。后三个参数（imitaterType / forceDecember /
        forceNormal / MethodInfo）与游戏自己的调用点逐字节一致。
        """
        b = self.board()
        if not b:
            return None
        imit = self.NO_IMITATER if imitater is None else int(imitater)
        ret = self.gate.call(self._fn("Board::AddPlant"),
                             b, int(col), int(row), int(seed_type),
                             imit, 0, 0, 0, timeout=timeout)
        return ret or None

    def wake(self, plant_addr: int, *, timeout: float = 3.0) -> bool:
        """叫醒一株睡着的植物（调游戏的 ``Plant::SetSleeping(false)``）。

        比直接写 ``mIsAsleep`` 干净：游戏会顺手把"Zzz"动画收掉。
        """
        ret = self.gate.call(self._fn("Plant::SetSleeping"),
                             int(plant_addr), 0, 0, timeout=timeout)
        return ret is not None

    def wake_all(self) -> int:
        """叫醒场上所有睡着的植物；返回处理数。

        白天关卡里种夜间植物（喷菇类）会直接睡着，本来要靠咖啡豆。
        """
        off = self.profile.off("Plant", "mIsAsleep")
        if off is None:
            return 0
        pool = self.reader._pool("m_plants", "Plant")
        n = 0
        for pl in self.reader._live_items(pool or 0, "Plant"):
            if not self.proc.u8(pl + off):
                continue
            if self.wake(pl):
                n += 1
        return n

    # -- 玉米加农炮 ------------------------------------------------------------
    COB = 47
    #: ``Plant.mState`` 的炮状态（实测）：35 = 刚种下未装填，37 = 装填完毕，
    #: 38 = 正在发射。``AddPlant`` 生成的炮从 35 起步，约 5 秒后到 37。
    #: （若一直停在 35，多半是**不在关卡里**——选卡界面下游戏逻辑不推进。）
    COB_UNARMED = 35
    COB_READY = 37

    def cobs(self, *, ready_only: bool = False) -> List[dict]:
        """场上的玉米加农炮：``[{addr, row, col, ready}, ...]``。"""
        po = self.profile.fields["Plant"]
        pool = self.reader._pool("m_plants", "Plant")
        out = []
        for pl in self.reader._live_items(pool or 0, "Plant"):
            if self.proc.i32(pl + po["mSeedType"]) != self.COB:
                continue
            if self.proc.u8(pl + po["mDead"]):
                continue
            ready = self.proc.i32(pl + po["mState"]) == self.COB_READY
            if ready_only and not ready:
                continue
            out.append({"addr": pl, "row": self.proc.i32(pl + po["mRow"]),
                        "col": self.proc.i32(pl + po["mPlantCol"]), "ready": ready})
        return out

    def fire_cob(self, cob_addr: int, row: int, col: int, *,
                 timeout: float = 3.0) -> bool:
        """让一门炮打向格子 ``(row, col)``（0 基）。

        点击路线在这一步一直卡着：炮就是进不了瞄准态。这里直接调游戏的
        ``Plant::CobCannonFire``——它要的是**棋盘像素坐标**（和植物自身的
        坐标系一致），正好由 :func:`~pvztools.il2cpp.board_input.grid_to_board`
        换算，所以完全绕过了那套光标状态机。
        """
        from .board_input import grid_to_board

        bx, by = grid_to_board(int(row), int(col), self._background())
        return self.gate.call(self._fn("Plant::CobCannonFire"),
                              int(cob_addr), int(bx), int(by), 0,
                              timeout=timeout) is not None

    def _background(self) -> int:
        b = self.board()
        off = self.profile.off("Board", "mBackground")
        if not b or off is None:
            return 0
        return self.proc.i32(b + off) or 0

    def fire_all_cobs(self, targets, *, gap: float = 0.1) -> int:
        """按顺序把每门**已装填**的炮打到 ``targets`` 里的一个格子。

        ``targets`` 是 ``[(row, col), ...]``；炮不够就打前几个。返回发射数。
        """
        ready = self.cobs(ready_only=True)
        n = 0
        for cob, (row, col) in zip(ready, list(targets)):
            if self.fire_cob(cob["addr"], row, col):
                n += 1
            if gap:
                time.sleep(gap)
        return n

    # -- 清除 ------------------------------------------------------------------
    def remove_plant(self, plant_addr: int, *, timeout: float = 3.0) -> bool:
        """让一株植物按游戏自己的流程消失（``Plant::Die``）。"""
        return self.gate.call(self._fn("Plant::Die"), int(plant_addr), 0,
                              timeout=timeout) is not None

    def clear_plants(self, *, timeout: float = 5.0) -> bool:
        """清掉场上所有植物（``Board::RemoveAllPlants``）。

        重新布阵前先清一遍，比一株株 ``Die`` 快，也不留残渣。
        """
        b = self.board()
        if not b:
            return False
        return self.gate.call(self._fn("Board::RemoveAllPlants"), b, 0,
                              timeout=timeout) is not None

    # -- 布阵 ------------------------------------------------------------------
    def place_lineup(self, lineup, *, on_event=None, skip_existing: bool = True,
                     wake: bool = True, gap: float = 0.03) -> dict:
        """把整个阵型直接种到场上。

        顺序仍是"底座（荷叶/花盆）→ 植物 → 玉米加农炮 → 外壳（南瓜）"——
        不是为了绕冷却（这条路没有冷却），而是因为游戏自己就要求容器先在。
        但**不需要**点击路线那套二级植物升级流程：``AddPlant`` 直接就能
        生成加农炮之类。

        返回 ``{"placed": n, "failed": [...], "woke": k, "seconds": s}``。
        """
        t0 = time.monotonic()
        base, normal, cobs, shells = [], [], [], []
        for c in getattr(lineup, "cells", ()):
            if c.container is not None:
                base.append((c.row - 1, c.col - 1, int(c.container)))
            if c.plant is not None:
                (cobs if int(c.plant) == 47 else normal).append(
                    (c.row - 1, c.col - 1, int(c.plant)))
            if c.shell is not None:
                shells.append((c.row - 1, c.col - 1, int(c.shell)))

        placed, failed = 0, []
        # **开工前**就有的植物。只快照一次，绝不把我们自己放下去的东西加
        # 进来——否则同一格的"荷叶 + 荷叶上的植物"会被自己的底座挡掉。
        preexisting = set()
        if skip_existing:
            preexisting = {(p["row"], p["col"]) for p in self.reader.plants()}

        def emit(kind: str, **kw) -> None:
            if on_event:
                try:
                    on_event({"event": kind, **kw})
                except Exception:  # noqa: BLE001
                    pass

        def do(row: int, col: int, ptype: int, tag: str) -> None:
            nonlocal placed
            # 外壳（南瓜）本来就要盖在别的植物上，不能因为"格子有人"跳过
            if tag != "shell" and (row, col) in preexisting:
                return
            if self.add_plant(row, col, ptype):
                placed += 1
                emit(tag, row=row, col=col, type=ptype)
            else:
                failed.append((row, col, ptype, tag))
            if gap:
                time.sleep(gap)

        for group, tag in ((base, "base"), (normal, "plant"),
                           (cobs, "cob"), (shells, "shell")):
            for row, col, t in group:
                do(row, col, t, tag)

        woke = self.wake_all() if wake else 0
        return {"placed": placed, "failed": failed, "woke": woke,
                "seconds": round(time.monotonic() - t0, 1)}

    def plant_many(self, cells: List[tuple], *, gap: float = 0.03) -> int:
        """批量种 ``[(row, col, seed_type), ...]``，返回成功数。"""
        n = 0
        for row, col, t in cells:
            if self.add_plant(row, col, int(t)):
                n += 1
            if gap:
                time.sleep(gap)
        return n
