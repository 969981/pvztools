"""钉住种子卡 CD 表——它曾经错了 20 项，而当时没有任何测试能发现。

数据源：年度版 1.2.0.1096 的 ``gPlantDefs.mRefreshTime``
（结构体基址 0x00726978，stride 0x24，字段偏移 +0x14）。
全表只有三档 750 / 3000 / 5000，对应游戏里的快 7.5s / 慢 30s / 极慢 50s。
"""
import os
import struct

import pytest

from pvztools.schema.enums import PlantType as P
from pvztools.schema.timing import (
    CARD_CD,
    FODDER_CD,
    REPLANT_EXTRA,
    card_cd,
    replant_interval,
)

#: 只有这 10 种是 3000。**曾经我们把另外 20 种也记成了 3000。**
SLOW_30S = {
    P.WALL_NUT, P.POTATO_MINE, P.HYPNO_SHROOM, P.SQUASH, P.TANGLE_KELP,
    P.TALL_NUT, P.SEA_SHROOM, P.PLANTERN, P.PUMPKIN, P.MARIGOLD,
}

#: 曾被错记成 3000、实为 750 的 20 种。单列出来，防止再退回去。
WAS_WRONGLY_3000 = {
    P.SNOW_PEA, P.CHOMPER, P.REPEATER, P.FUME_SHROOM, P.GRAVE_BUSTER,
    P.SCAREDY_SHROOM, P.THREEPEATER, P.SPIKEWEED, P.TORCHWOOD, P.CACTUS,
    P.BLOVER, P.SPLIT_PEA, P.STARFRUIT, P.MAGNET_SHROOM, P.CABBAGE_PULT,
    P.KERNEL_PULT, P.COFFEE_BEAN, P.GARLIC, P.UMBRELLA_LEAF, P.MELON_PULT,
}

SLOW_50S = {
    P.CHERRY_BOMB, P.ICE_SHROOM, P.DOOM_SHROOM, P.JALAPENO, P.GATLING_PEA,
    P.TWIN_SUNFLOWER, P.GLOOM_SHROOM, P.CATTAIL, P.WINTER_MELON,
    P.GOLD_MAGNET, P.SPIKEROCK, P.COB_CANNON,
}


def test_only_three_tiers():
    assert set(CARD_CD.values()) == {750, 3000, 5000}
    assert len(CARD_CD) == 49                      # PlantType 0..48


def test_tier_membership():
    assert {p for p, cd in CARD_CD.items() if cd == 3000} == SLOW_30S
    assert {p for p, cd in CARD_CD.items() if cd == 5000} == SLOW_50S
    assert len([p for p, cd in CARD_CD.items() if cd == 750]) == 27


def test_the_twenty_that_were_wrong_are_fast():
    """回归钉子：这 20 种是快速冷却，不是 30 秒。"""
    assert len(WAS_WRONGLY_3000) == 20
    assert not (WAS_WRONGLY_3000 & SLOW_30S)
    for plant in WAS_WRONGLY_3000:
        assert card_cd(plant) == FODDER_CD, plant.name


def test_imitater_uses_the_imitated_plants_cd():
    """模仿卡的 CD = 被模仿植物的 CD，不是模仿者自己那一行的 750。"""
    assert CARD_CD[P.IMITATER] == 750            # 表里确实是 750
    assert card_cd(P.IMITATER, P.ICE_SHROOM) == 5000
    assert card_cd(P.IMITATER, P.WALL_NUT) == 3000
    assert card_cd(P.IMITATER) == 750            # 不给被模仿者时退回表值


def test_replant_interval_is_table_plus_one():
    """两次种植的最小间隔 = 表值 + 1（计数器从 0 上数，判定用严格大于）。"""
    assert REPLANT_EXTRA == 1
    assert replant_interval(P.ICE_SHROOM) == 5001
    assert replant_interval(P.PEASHOOTER) == 751
    assert replant_interval(P.SQUASH) == 3001
    assert replant_interval(P.IMITATER, P.ICE_SHROOM) == 5001


# 年度版 exe 不随仓库分发：设环境变量 PVZ_GOTY_EXE 指向本机的 popcapgame1.exe（1.2.0.1096）才跑
_EXE = os.environ.get("PVZ_GOTY_EXE", "")


@pytest.mark.skipif(not os.path.exists(_EXE), reason="需要年度版 exe（设 PVZ_GOTY_EXE）")
def test_table_matches_the_binary():
    """有 exe 时直接对二进制核对整张表。

    这是这张表的**一手依据**；平时跑不到（exe 不在仓库里），但只要机器上有，
    CI/本地就会真的比对一遍。
    """
    data = open(_EXE, "rb").read()
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    nsec = struct.unpack_from("<H", data, pe + 6)[0]
    optsz = struct.unpack_from("<H", data, pe + 20)[0]
    base = struct.unpack_from("<I", data, pe + 24 + 28)[0]
    secs = []
    for i in range(nsec):
        o = pe + 24 + optsz + i * 40
        secs.append((struct.unpack_from("<I", data, o + 12)[0],
                     struct.unpack_from("<I", data, o + 16)[0],
                     struct.unpack_from("<I", data, o + 20)[0]))

    def file_off(va):
        rva = va - base
        for v, rawsize, ptr in secs:
            if v <= rva < v + rawsize:
                return ptr + (rva - v)
        raise AssertionError("VA %#x 不在任何节里" % va)

    off = file_off(0x0072698C)          # gPlantDefs + 0x14 (mRefreshTime)
    for plant in PlantType_all():
        want = struct.unpack_from("<i", data, off + int(plant) * 0x24)[0]
        assert CARD_CD[plant] == want, (plant.name, CARD_CD[plant], want)


def PlantType_all():
    return [p for p in P if 0 <= int(p) <= 48]


# --- 炮弹飞行时间（同样曾无测试保护）-----------------------------------------

def test_cob_flight_roof_equals_land():
    """屋顶斜坡**不影响**玉米炮飞行时间——曾错记为 387（AvZ 的 1051 值）。

    机制（年度版 1.2.0.1096）：抛物线弹体每帧把地形高度差同时加到 mPosY、
    从 mPosZ 减掉（@0x475CA0），落地判定看 mPosZ，所以斜坡本
    会改变飞行时间——但玉米炮弹被显式排除：弹体类型（+0x5C）是 0xB 时 delta 置 0。
    0xB 即玉米炮弹：植物开火（@0x46D2A0）里玉米加农炮（0x2F）发的弹体是 0xB。
    """
    from pvztools.schema.enums import Scene
    from pvztools.schema.timing import (
        COB_FLIGHT_LAND, COB_FLIGHT_ROOF, COB_FLIGHT_ROOF_AVZ,
        COB_FLIGHT_WATER, cob_flight,
    )
    assert COB_FLIGHT_ROOF == COB_FLIGHT_LAND == 373
    assert COB_FLIGHT_ROOF_AVZ == 387           # 保留对照，但不是年度版的值
    assert cob_flight(Scene.ROOF) == 373
    assert cob_flight(Scene.MOON) == 373


def test_cob_flight_water_is_land_plus_five():
    """+5 来自落地阈值在泳池行 +40.0，40px ÷ 8px/帧 = 5 帧。"""
    from pvztools.schema.enums import Scene
    from pvztools.schema.timing import COB_FLIGHT_LAND, COB_FLIGHT_WATER, cob_flight
    assert COB_FLIGHT_WATER - COB_FLIGHT_LAND == 5
    pool = Scene.POOL
    water = sorted(pool.water_rows)[0]
    assert cob_flight(pool, water) == COB_FLIGHT_WATER
    assert cob_flight(pool, 1) == COB_FLIGHT_LAND


def test_jack_timer_constants_follow_the_formula():
    """440-754 / 1322-2268 = (int)(distance / speed) * 2 at the ends of both ranges."""
    from pvztools.schema import timing as T
    from pvztools.schema.threats import THREATS

    def counter(distance, speed):
        return int(distance / speed) * 2

    assert T.JACK_OPEN_NORMAL == (counter(450, 0.68), counter(749, 0.66))
    assert T.JACK_OPEN_EARLY == (counter(450 // 3, 0.68), counter(749 // 3, 0.66))
    assert T.JACK_EARLY_ONE_IN == 20 and T.JACK_POP_CS == 110
    jack = [t for t in THREATS if t.zombie == "小丑" and t.what == "爆炸"][0]
    assert jack.moment_cs == T.JACK_OPEN_EARLY[0] + T.JACK_POP_CS == 550
