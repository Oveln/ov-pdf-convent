"""Directory binding must fail closed rather than cut a different archive volume."""
from app.core.volumes import VolumeStream, bind_volumes


def test_missing_same_name_directory_is_not_bound_by_order():
    streams = [VolumeStream("卷B", "卷B", pages=12)]
    plan = bind_volumes([("卷A", 5, 1), ("卷B", 6, 1)], streams)
    assert not plan.ok
    assert "同名目录" in plan.errors[0] and "不会按目录顺序代绑" in plan.errors[0]
    assert [row["dir"] for row in plan.volumes[:2]] == ["", "卷B"]
    assert plan.bindings["卷B"].stream.name == "卷B"


def test_normalized_same_name_directory_is_accepted():
    streams = [VolumeStream(" 卷A ", "卷A", pages=7)]
    plan = bind_volumes([("卷a", 5, 1)], streams)
    assert plan.ok
    assert plan.bindings["卷a"].stream is streams[0]
