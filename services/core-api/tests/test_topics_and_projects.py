from httpx import AsyncClient


def _topic_payload(
    *,
    writing_skill: str = "Write punchy vertical short videos.",
    extra_fields: list[dict] | None = None,
) -> dict:
    return {
        "name": "Coffee Facts",
        "config": {
            "writing_skill": writing_skill,
            "structure_hint": ["hook", "body", "cta"],
            "scene_rules": {
                "min_scenes": 3,
                "max_scenes": 8,
                "scene_duration_range_s": [2.0, 12.0],
            },
            "extra_fields": extra_fields
            or [
                {
                    "key": "product_name",
                    "label": "Product Name",
                    "type": "text",
                    "required": True,
                },
                {
                    "key": "format_style",
                    "label": "Style",
                    "type": "select",
                    "required": False,
                    "options": ["story", "tips"],
                },
                {
                    "key": "promo_days",
                    "label": "Promo Days",
                    "type": "number",
                    "required": False,
                },
            ],
        },
    }


async def test_topic_crud_and_versioning(client: AsyncClient) -> None:
    create_resp = await client.post("/api/topics", json=_topic_payload())
    assert create_resp.status_code == 201
    topic = create_resp.json()
    assert topic["current_version"] == 1
    assert topic["is_active"] is True
    topic_id = topic["id"]

    list_resp = await client.get("/api/topics")
    assert list_resp.status_code == 200
    assert len(list_resp.json()) == 1

    get_resp = await client.get(f"/api/topics/{topic_id}")
    assert get_resp.status_code == 200
    assert get_resp.json()["name"] == "Coffee Facts"

    update_resp = await client.put(
        f"/api/topics/{topic_id}",
        json={
            "name": "Coffee Facts v2",
            "config": _topic_payload(writing_skill="Updated writing skill v2.")["config"],
        },
    )
    assert update_resp.status_code == 200
    updated = update_resp.json()
    assert updated["current_version"] == 2
    assert updated["name"] == "Coffee Facts v2"
    assert updated["config"]["writing_skill"] == "Updated writing skill v2."


async def test_project_creation_validates_extra_fields_and_pins_topic_version(
    client: AsyncClient,
) -> None:
    topic = (await client.post("/api/topics", json=_topic_payload())).json()
    topic_id = topic["id"]

    # Missing required extra field -> 422
    bad_resp = await client.post(
        "/api/projects",
        json={
            "name": "Morning Brew",
            "topic_id": topic_id,
            "params": {"extra": {}},
        },
    )
    assert bad_resp.status_code == 422
    err = bad_resp.json()["error"]
    assert err["code"] == "VALIDATION_ERROR"
    assert err["details"][0]["field"] == "params.extra.product_name"
    assert err["details"][0]["reason"] == "REQUIRED_EXTRA_FIELD"

    # Invalid select option & number -> 422
    bad_type_resp = await client.post(
        "/api/projects",
        json={
            "name": "Morning Brew",
            "topic_id": topic_id,
            "params": {
                "extra": {
                    "product_name": "Cold Brew",
                    "format_style": "invalid_opt",
                    "promo_days": "not_a_number",
                }
            },
        },
    )
    assert bad_type_resp.status_code == 422
    reasons = {d["reason"] for d in bad_type_resp.json()["error"]["details"]}
    assert "INVALID_SELECT_OPTION" in reasons
    assert "INVALID_NUMBER_EXTRA_FIELD" in reasons

    # Valid project creation initializes scripting + script v1 draft
    ok_resp = await client.post(
        "/api/projects",
        json={
            "name": "Morning Brew",
            "topic_id": topic_id,
            "params": {
                "target_duration_s": 30,
                "extra": {"product_name": "Cold Brew", "format_style": "tips", "promo_days": 5},
            },
        },
    )
    assert ok_resp.status_code == 201
    detail = ok_resp.json()
    assert detail["project"]["status"] == "scripting"
    assert detail["project"]["topic_version"] == 1
    assert detail["project"]["current_script_version"] == 1
    assert detail["script"]["version"] == 1
    assert detail["script"]["status"] == "draft"
    assert detail["script"]["created_by"] == "system"
    assert detail["script"]["data"]["scenes"] == []

    # Update topic to v2; existing project still pins v1
    await client.put(
        f"/api/topics/{topic_id}",
        json={"config": _topic_payload(writing_skill="Skill v2")["config"]},
    )
    fetched = (await client.get(f"/api/projects/{detail['project']['id']}")).json()
    assert fetched["project"]["topic_version"] == 1
    assert fetched["topic"]["config"]["writing_skill"] == "Write punchy vertical short videos."

    list_projects = (await client.get("/api/projects")).json()
    assert len(list_projects) == 1
