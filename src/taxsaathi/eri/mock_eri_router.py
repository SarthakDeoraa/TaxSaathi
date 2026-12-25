"""Standalone Mock Type-2 ERI Microservice Router simulating the 6 official ITD ERI endpoints."""

from __future__ import annotations

import threading
import uuid
from collections import OrderedDict
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

mock_eri_router = APIRouter(prefix="/mock-eri/v1.1", tags=["Mock ERI (Demo Mode)"])

_MAX_MOCK_ENTRIES = 500
_MOCK_LOCK = threading.Lock()
_MOCK_SESSIONS: OrderedDict[str, dict[str, Any]] = OrderedDict()
_MOCK_SUBMISSIONS: OrderedDict[str, dict[str, Any]] = OrderedDict()


def _bounded_set(store: OrderedDict[str, dict[str, Any]], key: str, value: dict[str, Any]) -> None:
    with _MOCK_LOCK:
        store[key] = value
        store.move_to_end(key)
        while len(store) > _MAX_MOCK_ENTRIES:
            store.popitem(last=False)


class LoginRequest(BaseModel):
    eri_user_id: str = "DEMO_ERI_001"
    password: str = "demo"


class AddClientRequest(BaseModel):
    pan: str
    dob: str
    otp_source: str = "AADHAAR"


class PrefillRequest(BaseModel):
    pan: str
    assessment_year: str = "2026-27"


class SubmitReturnRequest(BaseModel):
    pan: str
    assessment_year: str = "2026-27"
    itr_json: dict[str, Any]


class EVerifyRequest(BaseModel):
    acknowledgement_no: str
    otp: str = "123456"


@mock_eri_router.post("/login")
def api_login_v1_1(req: LoginRequest) -> dict[str, Any]:
    token = f"MOCK_TOKEN_{uuid.uuid4().hex[:12].upper()}"
    _bounded_set(_MOCK_SESSIONS, token, {"eri_user_id": req.eri_user_id, "created_at": datetime.now(UTC).isoformat()})
    return {"status": "SUCCESS", "api": "API_Login_v1.1", "authToken": token}


@mock_eri_router.post("/add-client")
def api_add_client_v1_1(req: AddClientRequest) -> dict[str, Any]:
    return {
        "status": "SUCCESS",
        "api": "API_AddClientFlow_v1.1",
        "pan": req.pan.upper(),
        "clientAdded": True,
        "consentId": f"CONSENT_{uuid.uuid4().hex[:8].upper()}",
    }


@mock_eri_router.post("/prefill")
def api_prefill_v1_1(req: PrefillRequest) -> dict[str, Any]:
    return {
        "status": "SUCCESS",
        "api": "API_Prefill_v1.1",
        "pan": req.pan.upper(),
        "assessmentYear": req.assessment_year,
        "prefillAvailable": True,
    }


@mock_eri_router.post("/submit")
def api_submit_v1_1(req: SubmitReturnRequest) -> dict[str, Any]:
    ack_no = f"MOCK{datetime.now(UTC).strftime('%Y%m%d')}{uuid.uuid4().int % 10_000_000:07d}"
    _bounded_set(
        _MOCK_SUBMISSIONS,
        ack_no,
        {
            "pan": req.pan.upper(),
            "assessment_year": req.assessment_year,
            "submitted_at": datetime.now(UTC).isoformat(),
            "everified": False,
        },
    )
    return {
        "status": "SUCCESS",
        "api": "API_SubmitFlow_v1.1",
        "acknowledgementNo": ack_no,
    }


@mock_eri_router.post("/everify")
def api_everify_v1_1(req: EVerifyRequest) -> dict[str, Any]:
    sub = _MOCK_SUBMISSIONS.get(req.acknowledgement_no)
    if not sub:
        raise HTTPException(status_code=404, detail="Acknowledgement number not found in mock store")
    sub["everified"] = True
    sub["everified_at"] = datetime.now(UTC).isoformat()
    return {
        "status": "SUCCESS",
        "api": "API_Everify_Return_v1.1",
        "acknowledgementNo": req.acknowledgement_no,
        "eVerificationStatus": "VERIFIED",
    }


@mock_eri_router.get("/acknowledgement/{ack_no}")
def api_acknowledgement_flow(ack_no: str) -> dict[str, Any]:
    sub = _MOCK_SUBMISSIONS.get(ack_no)
    if not sub:
        raise HTTPException(status_code=404, detail="Acknowledgement number not found in mock store")
    return {
        "status": "SUCCESS",
        "api": "API_AcknowledgementFlow",
        "acknowledgementNo": ack_no,
        **sub,
    }
