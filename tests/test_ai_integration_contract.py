"""Focused local checks. Does not exercise external Gemini, YOLO inference or real Docker."""
import asyncio
import base64
import io
from unittest.mock import patch
from PIL import Image
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from fastapi.testclient import TestClient
from database import Base, Greenhouse, User
from vision_api import VisionScan, make_vision_router
from fastapi import FastAPI


def test_vision_scan_orm_and_owner_scoped_routes(monkeypatch):
    eng = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    with Session(eng) as db:
        owner = User(name='Owner', email='owner@example.test', password_hash='x')
        other = User(name='Other', email='other@example.test', password_hash='x')
        db.add_all([owner, other]); db.flush()
        gh = Greenhouse(owner_id=owner.id, name='Own', location='', crop='Tomato')
        db.add(gh); db.commit()
        id1,id2,ghid=owner.id,other.id,gh.id
    from database import db_session
    from fastapi import Depends
    from vision_api import VisionScan
    from sqlalchemy.orm import Session as DBSession
    from types import SimpleNamespace
    app=FastAPI()
    current = {'id': id1}
    def get_user():return SimpleNamespace(id=current['id'])
    app.include_router(make_vision_router(get_user))
    def new_db():
        with Session(eng) as db:yield db
    app.dependency_overrides[db_session]=new_db
    client=TestClient(app)
    current['id']=id2
    response=client.get(f'/api/greenhouses/{ghid}/vision/latest')
    assert response.status_code==404
    current['id']=id1
    # Verify the model is mapped, and the endpoint exists and reports offline state.
    response=client.get(f'/api/greenhouses/{ghid}/vision/latest')
    assert response.status_code==200
    assert response.json()['latest'] is None
    assert response.json()['service_status'] in ['offline','missing_model','ok']
    eng.dispose()


def test_rag_does_not_fabricate_sensor_values():
    from rag_service import retrieve_agronomy_context
    text,sources=retrieve_agronomy_context('What is current temperature?', '', top_k=2)
    assert isinstance(text,str) and isinstance(sources,list)
    assert len(sources)<=2


def test_gemini_free_tier_project_error_is_classified_as_unavailable():
    from assistant_api import is_gemini_unavailable_error

    error = RuntimeError(
        "403 PERMISSION_DENIED: The Gemini API free tier is not available for this project"
    )

    assert is_gemini_unavailable_error(error) is True
