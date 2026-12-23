"""IL2CPP 版本档：TypeInfo RVA + 字段偏移。

与原版 C++ 的 ``pvztools.addr`` profile 平行：那套是 SexyAppFramework 的
固定结构偏移；这套是 IL2CPP 的 "TypeInfo RVA（相对 GameAssembly.dll）+
对象内字段偏移"。改版只需对新版本重跑 Il2CppDumper 生成新表。

偏移全部来自对游戏自身文件的 Il2CppDumper（dump.cs / script.json），是
事实性数字，不含游戏代码；生成/使用请遵守游戏 EULA，自负其责。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Optional

__all__ = ["Il2CppProfile", "REPLANTED"]


@dataclass(frozen=True)
class Il2CppProfile:
    id: str
    name: str
    module: str                      # 主 IL2CPP 模块名
    exe: str                         # 进程名
    #: 类名 -> TypeInfo 槽的 RVA（[module_base+rva] = Il2CppClass*）
    type_info: Dict[str, int]
    #: 类名 -> {字段名: 偏移}
    fields: Dict[str, Dict[str, int]]
    #: 函数名 -> RVA（module_base+rva = 运行地址），操作层远程调用用
    functions: Dict[str, int] = field(default_factory=dict)

    def ti(self, cls: str) -> Optional[int]:
        return self.type_info.get(cls)

    def off(self, cls: str, name: str) -> Optional[int]:
        return self.fields.get(cls, {}).get(name)


# PVZ Replanted（Steam, IL2CPP, 64-bit）——忠实移植原版, 字段名与原版一致。
# TypeInfo RVA 来自 Il2CppDumper script.json 的 ScriptMetadata；
# 字段偏移来自 dump.cs；泛型内部布局（MultiplayerType/DataArray）实测。
REPLANTED = Il2CppProfile(
    id="replanted_il2cpp",
    name="PVZ Replanted (Unity IL2CPP)",
    module="GameAssembly.dll",
    exe="Replanted.exe",
    type_info={
        "Board": 0x4CA88B8,
        "MultiplayerType<Sun>": 0x4C4B330,
        "Sun": 0x4C7F8B8,
        "Plant": 0x4C3BB70,
        "Zombie": 0x4CB18A0,
    },
    fields={
        # Board : Widget（TypeDefIndex 5000）
        "Board": {
            "m_zombies": 0x70,          # DataArray<Zombie>
            "m_plants": 0x78,           # DataArray<Plant>
            "m_projectiles": 0x80,
            "m_coins": 0x88,
            "m_lawnMowers": 0x90,
            "m_gridItems": 0x98,
            "mCursorObject": 0xA8,
            "CursorObjects": 0xB8,      # MultiplayerType<CursorObject>（点击时读这个）
            "mSeedBank": 0xE0,
            "mPaused": 0x118,           # 待核实
            "mPlantRow": 0x158,
            "mBackground": 0x1B4,       # BackgroundType，决定 y 的格子高度
            "mPrevMouseX": 0x1D0,       # MultiplayerType<int>：鼠标的棋盘坐标
            "mPrevMouseY": 0x1D8,
            "mZombiesInWave": 0x190,
            "mZombieAllowed": 0x198,
            "mSunCountDown": 0x1A0,
            "mNumSunsFallen": 0x1A4,
            "mLevel": 0x1B8,
            "mSunMoney": 0x1E0,         # MultiplayerType<Sun>*
            "mNumWaves": 0x1E8,
            "mCurrentWave": 0x200,
            "mTotalSpawnedWaves": 0x204,
            "mApp": 0x310,
        },
        # MultiplayerType<T>（引用类型，头 0x10）——实测布局
        "MultiplayerType": {
            "m_values": 0x10,          # T[]（单人时用 [0]）
            "m_mainValue": 0x18,       # 单人为 null
        },
        # il2cpp 数组：max_length 在 +0x18，元素数据从 +0x20
        "Array": {"max_length": 0x18, "data": 0x20},
        # DataArray<T> 对象池（实测）：m_list 数组 +0x20，m_count +0x28；
        # 每个 DataArrayItem<T,T> 步长 0x10，mItem(T*) 在槽 +0x00。
        "DataArray": {"m_list": 0x20, "m_count": 0x28, "item_stride": 0x10,
                      "item_ptr": 0x0},
        # Sun（TypeDefIndex 4995）
        "Sun": {"Amount": 0x10},
        # Plant（mRow 在 ReloadedObject 基类 0x34）
        "Plant": {
            "mRow": 0x34, "mSeedType": 0x70, "mPlantCol": 0x74, "mState": 0x88,
            "mPlantHealth": 0x8C, "mPlantMaxHealth": 0x90, "mDead": 0x135,
            "mIsAsleep": 0x136,   # 白天种夜间植物会睡着，要咖啡豆或调 SetSleeping
        },
        # Zombie（mRow 0x34；血在 0x120）
        "Zombie": {
            "mRow": 0x34, "mZombieType": 0x70, "mPosX": 0x78, "mPosY": 0x7C,
            "mBodyHealth": 0x120, "mBodyMaxHealth": 0x124, "mDead": 0x144,
        },
        # SeedBank / SeedPacket（选卡：点包 -> 点格子）
        "SeedBank": {"mNumPackets": 0x70, "mSeedPackets": 0x78},
        "SeedPacket": {
            "mRefreshCounter": 0x70,    # 0 = 冷却好了
            "mRefreshTime": 0x74, "mIndex": 0x78, "mOffsetX": 0x7C,
            "mPacketType": 0x80, "mTargetPositionX": 0x94, "mTargetPositionY": 0x98,
            "mActive": 0x9C, "mTimesUsed": 0xA0,
        },
        # CursorObject（游戏的光标状态机，原版保留）
        "CursorObject": {
            "mSeedBankIndex": 0x70, "mType": 0x74, "mImitaterType": 0x78,
            "mCursorType": 0x7C,     # 1 = PlantFromBank
        },
    },
    #: **不要**从外部线程远程调用这些：AddPlant 会走到
    #: UnityEngine.Object.Instantiate / Transform.set_parent，那是硬性主线程
    #: 限定，从外来线程调会破坏场景图（即使先 il2cpp_thread_attach 也没用）。
    #: 两条合法路径：① SendInput 模拟点击，让游戏自己在主线程完成；
    #: ② :mod:`pvztools.il2cpp.mainthread` 的调用门——hook ``Board::Update``，
    #: 在游戏主线程上代调。
    functions={
        #: 调用门的 hook 点：Widget 虚方法，每帧被主线程调一次，
        #: 且 RCX 就是当前 Board*。头 6 字节是 ``push rbx`` + ``sub rsp,0x40``，
        #: 位置无关，可整体搬进 shellcode（反汇编确认）。
        "Board::Update": 0x676420,
        "Board::AddPlant": 0x6553E0,
        "Board::AddSunMoney": 0x655740,
        "Board::TakeSunMoney": 0x672310,
        "Board::CanTakeSunMoney": 0x656E00,
        "Board::GridToPixelX": 0x65F590,
        "Board::GridToPixelY": 0x65F630,
        "Board::MouseDown": 0x667120,
        "Board::IsPlantInCursor": 0x661EA0,
        "Board::RemoveAllPlants": 0x66DAD0,
        "Plant::SetSleeping": 0x6B5700,
        "Plant::Die": 0x6ACD40,
        "Plant::CobCannonFire": 0x6AC470,   # 参数是棋盘像素坐标，不是格号
    },
)

#: 已知 IL2CPP 版本表（将来多版本 / 改版扫描时扩充）
PROFILES = {REPLANTED.id: REPLANTED}
