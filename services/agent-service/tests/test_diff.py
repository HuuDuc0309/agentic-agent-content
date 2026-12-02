from agent_service.diff import compute_script_diff

from .conftest import make_scene, make_script


def test_diff_none_when_unchanged_and_same_version():
    s1 = make_script()
    assert compute_script_diff(s1, s1, prev_version=3, curr_version=3) is None


def test_diff_version_bump_with_no_field_changes():
    s1 = make_script()
    diff = compute_script_diff(s1, s1, prev_version=3, curr_version=4)
    assert diff is not None
    assert "[USER_SCRIPT_DIFF]" in diff
    assert "v3 -> v4" in diff


def test_diff_detects_top_level_scene_edits_adds_removes_and_reorders():
    sc1 = make_scene("sc_1", order=1, narration="Lời thoại cũ 1", est_duration_s=4.0)
    sc2 = make_scene("sc_2", order=2, narration="Lời thoại cũ 2", est_duration_s=5.0)
    sc3 = make_scene("sc_3", order=3, narration="Lời thoại cũ 3", est_duration_s=6.0)
    prev = make_script(scenes=[sc1, sc2, sc3], hook="Hook cũ")

    sc1_mod = make_scene("sc_1", order=2, narration="Lời thoại mới 1", est_duration_s=4.5)
    sc2_reordered = make_scene("sc_2", order=1, narration="Lời thoại cũ 2", est_duration_s=5.0)
    sc4_added = make_scene("sc_4", order=3, narration="Scene mới thêm", est_duration_s=3.5)
    curr = make_script(scenes=[sc2_reordered, sc1_mod, sc4_added], hook="Hook mới")

    diff = compute_script_diff(prev, curr, prev_version=2, curr_version=5)
    assert diff is not None
    assert "[USER_SCRIPT_DIFF]" in diff
    assert "v2 -> v5" in diff
    assert "hook: 'Hook cũ' -> 'Hook mới'" in diff
    assert "scene_order:" in diff
    assert "- removed scene sc_3" in diff
    assert "+ added scene sc_4" in diff
    assert "* modified scene sc_1:" in diff
    assert "narration: 'Lời thoại cũ 1' -> 'Lời thoại mới 1'" in diff

    # Deterministic check
    assert diff == compute_script_diff(prev, curr, prev_version=2, curr_version=5)
