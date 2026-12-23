"""Tests for pvztools.saves（存档系列化备份 / 局部回档）。"""
import datetime as dt
import json

import pytest

from pvztools.saves import (
    PROGRESS_FILES,
    Backup,
    SaveError,
    SaveStore,
    candidate_userdata_dirs,
    find_userdata_dir,
)


@pytest.fixture
def userdata(tmp_path):
    d = tmp_path / "game" / "userdata"
    d.mkdir(parents=True)
    (d / "users.dat").write_bytes(b"users-v1")
    (d / "user1.dat").write_bytes(b"player-v1")
    (d / "game1.dat").write_bytes(b"level-v1")
    return d


@pytest.fixture
def store(tmp_path):
    return SaveStore(tmp_path / "store")


def _at(n):
    return dt.datetime(2026, 8, 26, 0, 0, n)


def test_backup_copies_every_file_and_records_meta(store, userdata):
    b = store.backup(userdata, "1.0.0.1051", "空炸十六炮", "刚布完阵", now=_at(1))
    assert b.files == ("game1.dat", "user1.dat", "users.dat")
    assert (b.path / "game1.dat").read_bytes() == b"level-v1"
    meta = json.loads((b.path / "meta.json").read_text(encoding="utf-8"))
    assert meta["series"] == "空炸十六炮" and meta["note"] == "刚布完阵"
    assert store.versions() == ("1.0.0.1051",)
    assert store.series("1.0.0.1051") == ("空炸十六炮",)


def test_backups_are_newest_first(store, userdata):
    store.backup(userdata, "v", "s", "早", now=_at(1))
    store.backup(userdata, "v", "s", "晚", now=_at(9))
    assert [b.note for b in store.backups("v")] == ["晚", "早"]


def test_same_second_does_not_overwrite(store, userdata):
    a = store.backup(userdata, "v", "s", now=_at(5))
    b = store.backup(userdata, "v", "s", now=_at(5))
    assert a.path != b.path
    assert len(store.backups("v", "s")) == 2


def test_full_restore_puts_everything_back(store, userdata):
    b = store.backup(userdata, "v", "s", now=_at(1))
    for name in ("users.dat", "user1.dat", "game1.dat"):
        (userdata / name).write_bytes(b"clobbered")
    written = store.restore(b, userdata)
    assert written == ("game1.dat", "user1.dat", "users.dat")
    assert (userdata / "game1.dat").read_bytes() == b"level-v1"


def test_partial_restore_only_touches_named_files(store, userdata):
    """局部回档：只退关卡进度，玩家档保持现状。

    整目录盖回去会把解锁、图鉴、金币一起退掉，而实际想退的往往只是打到第几波。
    """
    b = store.backup(userdata, "v", "s", now=_at(1))
    (userdata / "game1.dat").write_bytes(b"level-v2")
    (userdata / "user1.dat").write_bytes(b"player-v2")   # 新解锁的东西
    written = store.restore(b, userdata, only=PROGRESS_FILES)
    assert written == ("game1.dat",)
    assert (userdata / "game1.dat").read_bytes() == b"level-v1"   # 退回去了
    assert (userdata / "user1.dat").read_bytes() == b"player-v2"  # 没被动


def test_restore_auto_backups_current_state_first(store, userdata):
    """回档是破坏性的，覆盖前必须自动留一个回退点。"""
    b = store.backup(userdata, "v", "s", now=_at(1))
    (userdata / "game1.dat").write_bytes(b"level-v2")
    store.restore(b, userdata)
    autos = store.backups("v", "auto-before-restore")
    assert len(autos) == 1
    assert (autos[0].path / "game1.dat").read_bytes() == b"level-v2"


def test_restore_can_skip_the_safety_backup(store, userdata):
    b = store.backup(userdata, "v", "s", now=_at(1))
    store.restore(b, userdata, safety_backup=False)
    assert store.backups("v", "auto-before-restore") == ()


def test_partial_restore_refuses_files_the_backup_lacks(store, userdata):
    """点名的文件缺一个就整体失败，不能悄悄少写。"""
    (userdata / "game1.dat").unlink()
    b = store.backup(userdata, "v", "s", now=_at(1))
    with pytest.raises(SaveError, match="game1.dat"):
        store.restore(b, userdata, only=("game1.dat",))


def test_backup_rejects_missing_or_empty_dir(store, tmp_path):
    with pytest.raises(SaveError, match="不存在"):
        store.backup(tmp_path / "nope", "v", "s")
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(SaveError, match="空的"):
        store.backup(empty, "v", "s")


def test_series_rename_delete_and_note(store, userdata):
    b = store.backup(userdata, "v", "旧名", now=_at(1))
    store.rename_series("v", "旧名", "新名")
    assert store.series("v") == ("新名",)
    with pytest.raises(SaveError, match="不存在"):
        store.rename_series("v", "旧名", "别的")
    b2 = store.backups("v", "新名")[0]
    store.set_note(b2, "180 波")
    assert store.backups("v", "新名")[0].note == "180 波"
    store.delete_series("v", "新名")
    assert store.series("v") == ()


def test_prune_keeps_the_newest(store, userdata):
    for i in range(5):
        store.backup(userdata, "v", "s", note=str(i), now=_at(i))
    dropped = store.prune("v", "s", keep=2)
    assert [b.note for b in dropped] == ["2", "1", "0"]
    assert [b.note for b in store.backups("v", "s")] == ["4", "3"]


def test_slug_keeps_chinese_but_drops_path_separators(store, userdata):
    b = store.backup(userdata, "年度版", "神之六炮/改", now=_at(1))
    assert b.path.parent.name == "神之六炮_改"
    assert store.series("年度版") == ("神之六炮_改",)


def test_locator_only_returns_existing_dirs(tmp_path):
    exe = tmp_path / "pvz"
    (exe / "userdata").mkdir(parents=True)
    assert exe / "userdata" in candidate_userdata_dirs(exe)
    assert find_userdata_dir(exe) == exe / "userdata"
    # 不存在就不列
    assert all(p.is_dir() for p in candidate_userdata_dirs(tmp_path / "none"))
