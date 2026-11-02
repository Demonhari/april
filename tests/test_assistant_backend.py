"""Offline contracts for April's new Core assistant routes and hosted policies.

No network calls, model files, microphones, speakers or real credentials.
"""
from __future__ import annotations

import io
import wave
from datetime import datetime
from pathlib import Path

import anyio
import pytest
from fastapi.testclient import TestClient

from services.api.server import create_app
from services.brain.reminder_intents import parse_reminder_intent
from services.capabilities.navigation import resolve_navigation
from services.capabilities.registry import capability_inventory
from services.tri_triag.paid_ledger import PaidUsageLedger, SpendCapReached
from tests.test_core_api import auth, make_container


def _client(settings_tmp):
    container=anyio.run(make_container,settings_tmp)
    return TestClient(create_app(container)),container


def test_assistant_capability_registry_never_advertises_local_models() -> None:
    rows={item["id"]:item for item in capability_inventory()}
    assert "models.load" not in rows
    assert "models.unload" not in rows
    assert "voice.local_setup" not in rows
    assert "projects.switch" in rows
    assert rows["reminders.create"]["effect"]=="write"
    assert rows["approvals.approve"]["availability"]=="backend_missing"


def test_model_free_navigation_is_anchored_and_safe() -> None:
    assert resolve_navigation("April, show my projects").target=="drawer/projects"
    assert resolve_navigation("open my Swico project").project_name=="swico"
    assert resolve_navigation("Please show my memory").target=="settings/memory"
    assert resolve_navigation("approve everything")==None
    assert resolve_navigation("open settings and delete data")==None


def test_reminder_intent_extracts_london_due_at_without_guessing() -> None:
    now=datetime.fromisoformat("2026-11-02T10:00:00+00:00")
    result=parse_reminder_intent("Remind me tomorrow at 9 to call Arun",now=now)
    assert result is not None
    assert result[0]=="call Arun"
    assert result[1]=="2026-11-03T09:00:00+00:00"
    assert parse_reminder_intent("remind me in the future to call Arun",now=now) is None


def test_paid_usage_requires_consent_caps_and_reserves_before_requests(tmp_path:Path) -> None:
    ledger=PaidUsageLedger(tmp_path/"data"/"usage.db")
    with pytest.raises(SpendCapReached,match="paid_consent_required"):
        ledger.reserve("claude_api",0.1)
    ledger.consent(True)
    with pytest.raises(SpendCapReached,match="spend_cap_reached"):
        ledger.reserve("claude_api",0.1)
    ledger.limits(0.2,1.0)
    reservation=ledger.reserve("claude_api",0.15)
    assert reservation>0
    with pytest.raises(SpendCapReached,match="spend_cap_reached"):
        ledger.reserve("claude_api",0.1)
    ledger.record("claude_api",paid=True,input_tokens=12,output_tokens=6,
                  reservation_id=reservation)
    report=ledger.report("day")
    assert report["lanes"][0]["cost_usd"] is None
    assert report["lanes"][0]["requests"]==1


def test_core_capabilities_history_and_usage_do_not_use_network(settings_tmp)->None:
    client,_=_client(settings_tmp)
    headers=auth(settings_tmp)
    with client:
        assert client.get("/capabilities").status_code in {403,401}
        found=client.get("/capabilities",headers=headers)
        assert found.status_code==200,found.text
        data=found.json()
        assert data["version"]==1
        assert data["features"]["chat_origin"] is True
        assert data["features"]["conversations"] is True
        assert data["features"]["active_project"] is True
        assert isinstance(data["capabilities"],list)
        assert client.get("/conversations",headers=headers).json()["conversations"]==[]
        assert client.get("/session/active-project",headers=headers).json()=={"project_id":None}
        assert client.get("/work",headers=headers).status_code==200
        c=client.get("/connections",headers=headers)
        assert c.status_code==200,c.text
        assert c.json()["paid_api_allowed"] is False
        assert all(item["verified_at"] is None for item in c.json()["lanes"])
        r=client.get("/usage",headers=headers)
        assert r.status_code==200,r.text
        assert r.json()["limits"]["daily_usd"]==0
        hosted=client.get("/readiness?profile=hosted",headers=headers)
        assert hosted.status_code==200,hosted.text
        assert all("gguf" not in str(x).lower() for x in hosted.json()["checks"])


def test_conversation_is_project_scoped_and_never_reveals_tools(settings_tmp)->None:
    client,container=_client(settings_tmp)
    conversation=anyio.run(container.memory.create_conversation)
    anyio.run(container.memory.add_message,conversation,"user","Hello")
    anyio.run(container.memory.add_message,conversation,"tool","secret tool output")
    anyio.run(container.memory.add_message,conversation,"assistant","Hi")
    with client:
        headers=auth(settings_tmp)
        rows=client.get("/conversations",headers=headers)
        assert rows.status_code==200,rows.text
        assert rows.json()["conversations"][0]["message_count"]==2
        result=client.get(f"/conversations/{conversation}/messages",headers=headers)
        assert result.status_code==200,result.text
        assert [m["role"] for m in result.json()["messages"]]==["user","assistant"]
        assert "secret tool output" not in result.text
        deleted=client.delete(f"/conversations/{conversation}",headers=headers)
        assert deleted.status_code==200
        assert client.get(f"/conversations/{conversation}/messages",headers=headers).status_code==404


def test_core_action_refuses_spoken_approval_without_model(settings_tmp)->None:
    client,_=_client(settings_tmp)
    with client:
        res=client.post("/actions/invoke",headers=auth(settings_tmp),json={
            "capability":"approvals.approve",
            "origin":"voice",
            "params":{"approval_id":"approval123"},
        })
        assert res.status_code==403


def test_session_project_edit_and_reminder_updates(settings_tmp,tmp_path:Path)->None:
    client,container=_client(settings_tmp)
    project=anyio.run(container.memory.add_project,str(tmp_path/"repo"),"MyProject")
    reminder=anyio.run(container.memory.create_reminder,"call Arun")
    headers=auth(settings_tmp)
    with client:
        selected=client.put("/session/active-project",headers=headers,json={
            "project_id":project.id
        })
        assert selected.status_code==200,selected.text
        assert selected.json()["project_id"]==project.id
        edited=client.patch(f"/projects/{project.id}",headers=headers,json={
            "frontend_dir":"client/ui","backend_dir":"server/api",
            "default_branch":"feat/new-ui",
        })
        assert edited.status_code==200,edited.text
        assert edited.json()["frontend_dir"]=="client/ui"
        patch=client.patch(f"/reminders/{reminder.id}",headers=headers,json={
            "content":"call Arun about April",
            "due_at":"2026-11-04T09:00:00+00:00",
        })
        assert patch.status_code==200,patch.text
        assert patch.json()["reminder"]["content"]=="call Arun about April"
        invalid=client.patch(f"/reminders/{reminder.id}",headers=headers,json={
            "due_at":"2026-11-04T09:00:00",
        })
        assert invalid.status_code==400


def _sample_wav()->bytes:
    result=io.BytesIO()
    with wave.open(result,"wb") as f:
        f.setnchannels(1)
        f.setframerate(16000)
        f.setsampwidth(2)
        f.writeframes(b"\x00\x00" * 3200)
    return result.getvalue()


def test_hosted_speech_returns_409_without_provider(settings_tmp)->None:
    client,_=_client(settings_tmp)
    with client:
        headers={**auth(settings_tmp),"Content-Type":"audio/wav"}
        res=client.post("/voice/transcribe",headers=headers,content=_sample_wav())
        assert res.status_code==409,res.text
        assert res.json()["error"]["code"]=="speech_not_configured"
        assert client.get("/voice/voices",headers=auth(settings_tmp)).json()=={
            "voices":[],"selected":None
        }
        res=client.post("/voice/speak",headers=auth(settings_tmp),json={"text":"hello"})
        assert res.status_code==409
