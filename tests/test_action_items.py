import uuid

import pytest

from app.pipeline.graph import run_pipeline


@pytest.fixture
async def items(client, upload, auth, deps):
    await run_pipeline(uuid.UUID((await upload()).json()["id"]), deps)
    return (await client.get("/action-items", headers=auth)).json()


async def test_filters(client, auth, items):
    async def tasks(query):
        response = await client.get(f"/action-items?{query}", headers=auth)
        return [item["task"] for item in response.json()]

    assert await tasks("priority=low") == ["Book a room"]
    assert await tasks("owner=ASHA") == ["Send the budget"]
    assert await tasks("owner=%25") == []
    assert await tasks("status=done") == []
    assert len(await tasks("status=open")) == 2


async def test_patch_updates_only_the_given_fields(client, auth, items):
    url = f"/action-items/{items[0]['id']}"
    response = await client.patch(url, json={"status": "done", "priority": "low"}, headers=auth)
    assert response.status_code == 200
    assert response.json() == {**items[0], "status": "done", "priority": "low"}

    response = await client.patch(url, json={"owner": "Ben", "deadline": None}, headers=auth)
    assert (response.json()["owner"], response.json()["deadline"]) == ("Ben", None)
    assert response.json()["status"] == "done"


@pytest.mark.parametrize(
    "body", [{"status": "nope"}, {"priority": None}, {"deadline": "soon"}, {"task": "x"}]
)
async def test_patch_validation(client, auth, items, body):
    response = await client.patch(f"/action-items/{items[0]['id']}", json=body, headers=auth)
    assert response.status_code == 422
