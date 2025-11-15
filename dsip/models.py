from enum import Enum
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class MessageType(str, Enum):
    TASK_BROADCAST = "TASK_BROADCAST"
    TASK_BID = "TASK_BID"
    CONTEXT_SHARE = "CONTEXT_SHARE"
    WORK_SUBMIT = "WORK_SUBMIT"
    VERIFY_REQUEST = "VERIFY_REQUEST"
    TASK_UPDATE = "TASK_UPDATE"
    CANCEL_TASK = "CANCEL_TASK"
    PING = "PING"
    PONG = "PONG"
    LEASE_ACCEPTED = "LEASE_ACCEPTED"
    LEASE_RENEW = "LEASE_RENEW"
    ACK = "ACK"
    NAK = "NAK"
    ERROR = "ERROR"
    HELLO = "HELLO"
    WELCOME = "WELCOME"


class Envelope(BaseModel):
    msg_id: str
    type: MessageType
    from_: str = Field(alias="from")
    to: Optional[str] = None
    timestamp: str
    ttl: Optional[int] = None
    correlation_id: Optional[str] = None
    reply_to: Optional[str] = None
    payload: Dict[str, Any]
    signature: Optional[str] = None

    class Config:
        populate_by_name = True


class Hello(BaseModel):
    agent_id: str
    name: str
    version: str
    capabilities: List[str]
    meta: Optional[Dict[str, Any]] = None


class Welcome(BaseModel):
    server_id: str
    session_id: str
    accepted: bool
    reason: Optional[str] = None
    features: List[str] = []


class TaskBroadcast(BaseModel):
    task_id: str
    goal: str
    requirements: List[str] = []
    artifacts: List[str] = []


class TaskBid(BaseModel):
    task_id: str
    bidder_id: str
    confidence: float
    estimated_cost: Optional[float] = None
    estimated_time_sec: Optional[int] = None
    rationale: Optional[str] = None


class ContextShare(BaseModel):
    task_id: str
    context: Dict[str, Any]
    artifacts: List[str] = []


class WorkSubmit(BaseModel):
    task_id: str
    stage: str
    result: Dict[str, Any]
    artifacts: List[str] = []


class VerifyRequest(BaseModel):
    task_id: str
    criteria: List[str]
    target_msg_id: str


class Ack(BaseModel):
    ok: bool
    note: Optional[str] = None


class ErrorMsg(BaseModel):
    code: str
    message: str
    details: Optional[Dict[str, Any]] = None


class TaskUpdate(BaseModel):
    task_id: str
    stage: str
    message: str


class CancelTask(BaseModel):
    task_id: str
    reason: Optional[str] = None


class Ping(BaseModel):
    nonce: str


class Pong(BaseModel):
    nonce: str


class LeaseAccepted(BaseModel):
    task_id: str
    stage: str
    assignee: str
    ttl_sec: Optional[int] = None


class Nak(BaseModel):
    code: str
    message: str


class LeaseRenew(BaseModel):
    task_id: str
    stage: str
    assignee: str
