from __future__ import annotations

from contracts import (
    FootageDescriptorV2,
    FootageMetadataV0,
    FootageQueryV0,
    MoodType,
    Orientation,
    SceneItem,
    SceneVisualQueryV2,
    SearchProfileV1,
    ShotType,
    TopicConfig,
    compute_completeness,
    compute_descriptor_hash,
    lint_descriptor,
    normalize_list,
    normalize_text,
    parse_search_profile,
    render_embedding_text,
    upgrade_metadata_v0_to_descriptor_v2,
    upgrade_query_v0_to_v2,
    validate_footage_query,
)
from contracts.api import FootageSearchItem, SceneSingleSearchRequest

VALID_VISUAL = "A hand plugs a charging cable into a smartphone beside a wooden desk"


def make_descriptor(**changes: object) -> FootageDescriptorV2:
    data: dict[str, object] = {
        "canonical": {
            "visual": VALID_VISUAL,
            "subjects": ["hand", "smartphone"],
            "actions": ["plugging in"],
            "setting": "bright home office",
            "keywords": ["charging", "smartphone", "cable"],
        },
        "original": {
            "lang": "en",
            "title": "Charging a smartphone",
            "visual": VALID_VISUAL,
            "summary": "A close view of charging a phone.",
            "keywords": ["charging", "smartphone"],
        },
        "shot_type": "close_up",
        "mood": "calm",
        "topic_tags": ["technology"],
        "facets": {"device": ["smartphone"]},
        "canonical_reviewed": True,
    }
    data.update(changes)
    return FootageDescriptorV2.model_validate(data)


def make_query(**changes: object) -> dict[str, object]:
    data: dict[str, object] = {
        "schema_version": "0.2",
        "visual": VALID_VISUAL,
        "subjects": ["hand", "smartphone"],
        "actions": ["plugging in"],
        "keywords": ["charging", "smartphone"],
        "shot_type": "close_up",
        "mood": "calm",
    }
    data.update(changes)
    return data


def codes(result: dict[str, object], key: str) -> set[str]:
    return {item["code"] for item in result[key]}  # type: ignore[index]


def test_normalization_is_unicode_safe_idempotent_and_preserves_order():
    decomposed = "Café\t\n  phone"
    assert normalize_text(decomposed) == "Café phone"
    assert normalize_text(normalize_text(decomposed)) == "Café phone"
    assert normalize_list([" hand ", "HAND", "", "phone", "hand"]) == ["hand", "phone"]


def test_render_embedding_text_is_symmetric_for_both_variants():
    fields = {
        "visual": "  Close-up of a phone. ",
        "subjects": [" hand", "HAND", "phone"],
        "actions": ["plugging in", "plugging in"],
        "setting": "  home office.  ",
    }
    assert render_embedding_text(**fields) == (
        "Close-up of a phone. Subjects: hand, phone. Actions: plugging in. "
        "Setting: home office."
    )
    assert render_embedding_text(**fields, variant="labeled") == (
        "[VISUAL] Close-up of a phone\n"
        "[SUBJECTS] hand, phone\n"
        "[ACTIONS] plugging in\n"
        "[SETTING] home office"
    )
    descriptor = make_descriptor()
    query = SceneVisualQueryV2.model_validate(
        make_query(setting=descriptor.canonical.setting)
    )
    for variant in ("natural", "labeled"):
        assert render_embedding_text(
            descriptor.canonical.visual,
            descriptor.canonical.subjects,
            descriptor.canonical.actions,
            descriptor.canonical.setting,
            variant,
        ) == render_embedding_text(
            query.visual, query.subjects, query.actions, query.setting, variant
        )


def test_render_embedding_text_rejects_unknown_variant():
    try:
        render_embedding_text("view", [], [], "", "unexpected")
    except ValueError as exc:
        assert "unknown template variant" in str(exc)
    else:
        raise AssertionError("unknown template variant must raise ValueError")


def test_validate_footage_query_accepts_valid_pydantic_model():
    query = SceneVisualQueryV2.model_validate(make_query())
    assert validate_footage_query(query) == {"valid": True, "errors": [], "warnings": []}


def test_validate_query_reports_enum_visual_language_dialogue_and_limits():
    query = make_query(
        visual='"Buy now" then a phone',
        shot_type="close_shot",
        mood="happy",
        orientation="diagonal",
        keywords=[str(i) for i in range(9)],
        subjects=[str(i) for i in range(6)],
    )
    result = validate_footage_query(query)
    assert not result["valid"]
    assert {"ENUM", "VISUAL_LEN", "DIALOGUE_IN_VISUAL", "LIMIT_EXCEEDED"} <= codes(
        result, "errors"
    )
    enum_issues = [item for item in result["errors"] if item["code"] == "ENUM"]
    assert any(
        item["path"] == "shot_type" and "close_up" in item["allowed"] for item in enum_issues
    )
    assert "MULTI_SCENE_VISUAL" in codes(result, "warnings")


def test_validate_query_detects_non_english_and_can_disable_language_check():
    query = make_query(visual="Người đàn ông cầm điện thoại và bước qua con phố đông người")
    strict = validate_footage_query(query)
    assert "NOT_ENGLISH" in codes(strict, "errors")
    assert "NOT_ENGLISH" not in codes(validate_footage_query(query, strict_lang=False), "errors")


def test_validate_query_warns_for_abstract_missing_fields_and_normalizes_keywords():
    result = validate_footage_query(
        make_query(
            visual="A beautiful professional view of a smartphone on a wooden office desk",
            subjects=[],
            actions=[],
            keywords=[" #Phone ", "phone", "Charging"],
        )
    )
    assert result["valid"]
    assert {"ABSTRACT_WORDS", "NO_SUBJECT_OR_ACTION", "NORMALIZED"} <= codes(result, "warnings")


def test_lint_descriptor_applies_clip_specific_warnings_and_normalization():
    descriptor = make_descriptor(
        canonical={
            "visual": "đẹp hiện đại văn phòng",  # under eight words and non-English
            "subjects": [],
            "actions": [],
            "keywords": [" #Phone ", "phone"],
        },
        original={"lang": "vi", "title": "Mô tả clip", "keywords": ["#PHONE", "phone"]},
        topic_tags=[" #Technology ", "technology"],
    )
    result = lint_descriptor(descriptor)
    assert result["valid"]
    expected_warnings = {
        "VISUAL_LEN",
        "NOT_ENGLISH",
        "ABSTRACT_WORDS",
        "NO_SUBJECT_OR_ACTION",
        "NORMALIZED",
    }
    assert expected_warnings <= codes(result, "warnings")
    normalized_paths = {
        item["path"] for item in result["warnings"] if item["code"] == "NORMALIZED"
    }
    assert normalized_paths == {"canonical.keywords", "original.keywords", "topic_tags"}


def test_lint_descriptor_reports_invalid_raw_enum_and_limit_errors():
    raw = make_descriptor().model_dump()
    raw["shot_type"] = "close_shot"
    raw["canonical"]["keywords"] = [str(index) for index in range(16)]
    result = lint_descriptor(raw)
    assert not result["valid"]
    assert {"ENUM", "LIMIT_EXCEEDED"} <= codes(result, "errors")


def test_completeness_scores_full_and_empty_rubric_cases():
    assert compute_completeness(make_descriptor()) == (100, [])
    descriptor = make_descriptor(
        canonical={
            "visual": "A phone charges",
            "subjects": [],
            "actions": [],
            "keywords": ["phone", "charging"],
        },
        original={"lang": "en", "title": "Phone", "summary": ""},
        shot_type=ShotType.UNKNOWN,
        mood=MoodType.UNKNOWN,
        canonical_reviewed=False,
    )
    score, missing = compute_completeness(descriptor)
    assert score == 0
    assert missing == [
        "canonical.visual",
        "canonical_reviewed",
        "canonical.keywords",
        "canonical.subjects",
        "canonical.actions",
        "canonical.setting",
        "shot_type",
        "mood",
        "original.summary",
    ]


def test_descriptor_hash_uses_only_normalized_index_fields():
    baseline = make_descriptor(
        canonical={
            "visual": "A hand plugs a cable into a phone",
            "subjects": ["Hand"],
            "actions": ["plugging in"],
            "setting": "desk",
            "keywords": [" #Phone", "Cable"],
        },
        topic_tags=[" #Tech", "tech"],
        facets={"Device ": [" PHONE ", "phone"]},
    )
    same_index_data = baseline.model_dump()
    same_index_data["original"]["title"] = "Different user-facing title"
    same_index_data["on_screen_text"] = "Do not hash this"
    same_index_data["canonical"]["keywords"] = ["phone", "cable"]
    same_index_data["topic_tags"] = ["tech"]
    same_index_data["facets"] = {"device": ["phone"]}
    same_index = FootageDescriptorV2.model_validate(same_index_data)
    assert compute_descriptor_hash(baseline) == compute_descriptor_hash(same_index)

    changed = same_index.model_copy(
        update={"mood": MoodType.ENERGETIC},
    )
    assert compute_descriptor_hash(baseline) != compute_descriptor_hash(changed)


def test_upgrade_metadata_is_idempotent_and_uses_injected_language_detector():
    metadata = FootageMetadataV0(
        title="Cảnh sạc điện thoại",
        description="Bàn tay cắm cáp sạc vào điện thoại trên bàn gỗ.",
        summary="Cận cảnh thao tác sạc.",
        tags=[" #Sạc ", "sạc", "điện thoại"],
    )
    first = upgrade_metadata_v0_to_descriptor_v2(metadata, lang_detector=lambda _: "vi")
    second = upgrade_metadata_v0_to_descriptor_v2(metadata, lang_detector=lambda _: "vi")
    assert first == second
    assert first.original.lang == "vi"
    assert first.original.visual == metadata.description
    assert first.original.keywords == ["sạc", "điện thoại"]
    assert first.canonical_source == "auto_translated"
    assert not first.canonical_reviewed
    assert first.shot_type == ShotType.UNKNOWN
    assert first.mood == MoodType.UNKNOWN


def test_upgrade_metadata_marks_english_original_as_reviewed():
    metadata = FootageMetadataV0(
        title="Phone charging",
        description="A hand plugs a cable into a phone on a wooden desk.",
        tags=["phone", "cable"],
    )
    descriptor = upgrade_metadata_v0_to_descriptor_v2(metadata, lang_detector=lambda _: "en")
    assert descriptor.original.lang == "en"
    assert descriptor.canonical_source == "user"
    assert descriptor.canonical_reviewed


def test_upgrade_query_carries_v0_fields_and_can_translate_non_english_visual():
    query = FootageQueryV0(
        visual="Người cầm điện thoại ngoài trời",
        keywords=[" #Phone", "phone", "ngoài trời"],
        min_duration_s=3.5,
        orientation=Orientation.VERTICAL,
        ext={"legacy": "kept by old document"},
    )
    upgraded = upgrade_query_v0_to_v2(
        query,
        translator=lambda _: "A person holds a smartphone outdoors in afternoon sunlight",
    )
    assert upgraded.schema_version == "0.2"
    assert upgraded.visual == "A person holds a smartphone outdoors in afternoon sunlight"
    assert upgraded.keywords == ["phone", "ngoài trời"]
    assert upgraded.min_duration_s == 3.5
    assert upgraded.orientation == Orientation.VERTICAL


def test_parse_search_profile_typed_legacy_empty_and_mapping_inputs():
    typed = SearchProfileV1(preferred_terms=["phone"], orientation_mode="strict")
    assert parse_search_profile(typed) == typed

    topic = TopicConfig(
        writing_skill="Clear and concise",
        footage_hints={"brands": ["Example"], "exclude": ["watermark"]},
    )
    legacy = parse_search_profile(topic)
    assert legacy.legacy_hints == {"brands": ["Example"], "exclude": ["watermark"]}

    typed_topic = TopicConfig(
        writing_skill="Clear and concise",
        footage_hints={"schema_version": "0.2", "boost_topic_tags": ["technology"]},
    )
    assert parse_search_profile(typed_topic).boost_topic_tags == ["technology"]
    assert parse_search_profile({}).model_dump() == SearchProfileV1().model_dump()


def _scene_with_query(query: dict) -> SceneItem:
    return SceneItem(
        scene_id="sc_1",
        order=1,
        narration="Close up of coffee being poured.",
        est_duration_s=4.0,
        footage_query=query,
    )


def test_versionless_mvp1_query_stays_v0_but_v2_signals_route_to_v2():
    legacy = {"visual": "Close up pouring coffee", "keywords": ["coffee"]}

    scene = _scene_with_query(legacy)
    assert isinstance(scene.footage_query, FootageQueryV0)
    assert scene.footage_query.schema_version == "0.1"

    explicit_v2 = _scene_with_query({"schema_version": "0.2", **legacy})
    assert isinstance(explicit_v2.footage_query, SceneVisualQueryV2)
    assert explicit_v2.footage_query.schema_version == "0.2"

    v2_only_key = _scene_with_query({**legacy, "subjects": ["hand"]})
    assert isinstance(v2_only_key.footage_query, SceneVisualQueryV2)

    explicit_v1 = _scene_with_query({"schema_version": "0.1", **legacy, "ext": {"note": "old"}})
    assert isinstance(explicit_v1.footage_query, FootageQueryV0)

    # The same rule must hold for the API search DTOs, not only SceneItem.
    assert isinstance(FootageSearchItem(scene_id="sc_1", query=legacy).query, FootageQueryV0)
    assert isinstance(SceneSingleSearchRequest(query=legacy).query, FootageQueryV0)
    assert isinstance(
        SceneSingleSearchRequest(query={**legacy, "subjects": ["hand"]}).query,
        SceneVisualQueryV2,
    )
