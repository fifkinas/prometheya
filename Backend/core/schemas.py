from enum import Enum
from pydantic import BaseModel, EmailStr

class WorkerRole(str, Enum):
    WELDER = "welder"
    SOLDERER = "solderer"

class WorkerRegistration(BaseModel):
    session_id: str
    full_name: str
    email: EmailStr
    phone: str

class PrintRequest(BaseModel):
    worker_id: str
    role: WorkerRole
    amount: int
    start_from: int = 1