"""
main.py - the whole backend in ONE file (database + login + APIs).
Run with:  python -m uvicorn main:app --host 127.0.0.1 --port 8000
Then open: http://127.0.0.1:8000/docs
"""
import os
import json
import hmac
import hashlib
from datetime import date, datetime, timedelta, timezone
from typing import List, Optional

import jwt  # type: ignore[import-not-found]
from fastapi import FastAPI, Depends, HTTPException  # type: ignore[import-not-found]
from fastapi.middleware.cors import CORSMiddleware  # type: ignore[import-not-found]
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials  # type: ignore[import-not-found]
from pydantic import BaseModel, Field  # type: ignore[import-not-found]
from sqlalchemy import create_engine, Column, Integer, String, Float, Date, DateTime, Text, ForeignKey  # type: ignore[import-not-found]
from sqlalchemy.orm import declarative_base, sessionmaker, relationship, Session  # type: ignore[import-not-found]

from logic import (CHECKLIST, check_odometer, calculate_score, risk_level, forecast_costs)

# ----------------------------------------------------------------------------
# 1. DATABASE SETUP  (SQLite = one file called trustgap.db, no installation needed)
# ----------------------------------------------------------------------------
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./trustgap.db")
connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=connect_args)
SessionLocal = sessionmaker(bind=engine, autoflush=False)
Base = declarative_base()


def get_db():
    """Gives each request its own database session, closes it afterwards."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# ----------------------------------------------------------------------------
# 2. TABLES (each class = one table, each Column = one column)
# ----------------------------------------------------------------------------
class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)
    email = Column(String, unique=True, nullable=False)
    password_hash = Column(String, nullable=False)
    role = Column(String, nullable=False)  # "buyer" or "mechanic"


class Vehicle(Base):
    __tablename__ = "vehicles"
    id = Column(Integer, primary_key=True)
    reg_no = Column(String, unique=True, nullable=False)   # e.g. DL8CAB1234
    vin = Column(String)
    make = Column(String)
    model = Column(String)
    year = Column(Integer)
    fuel = Column(String)
    owners = relationship("OwnershipRecord")
    claims = relationship("InsuranceClaim")
    services = relationship("ServiceRecord")


class OwnershipRecord(Base):          # stands in for RTO / VAHAN data
    __tablename__ = "ownership_records"
    id = Column(Integer, primary_key=True)
    vehicle_id = Column(Integer, ForeignKey("vehicles.id"), nullable=False)
    owner_no = Column(Integer)
    from_date = Column(Date)
    odometer = Column(Integer)        # km at the time of ownership transfer


class InsuranceClaim(Base):           # stands in for insurer data
    __tablename__ = "insurance_claims"
    id = Column(Integer, primary_key=True)
    vehicle_id = Column(Integer, ForeignKey("vehicles.id"), nullable=False)
    claim_date = Column(Date)
    claim_type = Column(String)
    amount = Column(Integer)
    severity = Column(String)         # "minor" / "major" / "flood"


class ServiceRecord(Base):            # stands in for garage service history
    __tablename__ = "service_records"
    id = Column(Integer, primary_key=True)
    vehicle_id = Column(Integer, ForeignKey("vehicles.id"), nullable=False)
    service_date = Column(Date)
    odometer = Column(Integer)
    description = Column(String)
    cost = Column(Integer)


class Inspection(Base):
    __tablename__ = "inspections"
    id = Column(Integer, primary_key=True)
    vehicle_id = Column(Integer, ForeignKey("vehicles.id"), nullable=False)
    buyer_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    mechanic_id = Column(Integer, ForeignKey("users.id"))
    status = Column(String, default="booked")   # "booked" -> "completed"
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    vehicle = relationship("Vehicle")
    items = relationship("InspectionItem")
    report = relationship("Report", uselist=False)


class InspectionItem(Base):
    __tablename__ = "inspection_items"
    id = Column(Integer, primary_key=True)
    inspection_id = Column(Integer, ForeignKey("inspections.id"), nullable=False)
    part = Column(String)
    rating = Column(Integer)          # 1 (bad) to 5 (excellent)
    notes = Column(String)


class Report(Base):
    __tablename__ = "reports"
    id = Column(Integer, primary_key=True)
    inspection_id = Column(Integer, ForeignKey("inspections.id"), unique=True, nullable=False)
    condition_score = Column(Integer)
    risk_level = Column(String)
    flags = Column(Text)              # JSON text: list of warnings
    score_breakdown = Column(Text)    # JSON text: why points were deducted
    cost_12m = Column(Integer)
    cost_24m = Column(Integer)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


# ----------------------------------------------------------------------------
# 3. PASSWORDS + LOGIN TOKENS (JWT)
# ----------------------------------------------------------------------------
SECRET_KEY = os.getenv("SECRET_KEY", "change-this-secret-before-real-use")
bearer_scheme = HTTPBearer()


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 100_000)
    return salt.hex() + ":" + digest.hex()


def verify_password(password: str, stored: str) -> bool:
    salt_hex, digest_hex = stored.split(":")
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt_hex), 100_000)
    return hmac.compare_digest(digest.hex(), digest_hex)


def create_token(user: User) -> str:
    payload = {
        "sub": str(user.id),
        "role": user.role,
        "exp": datetime.now(timezone.utc) + timedelta(hours=12),
    }
    return jwt.encode(payload, SECRET_KEY, algorithm="HS256")


def get_current_user(
    creds: HTTPAuthorizationCredentials = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    """Used by protected endpoints: reads the token, returns the logged-in user."""
    try:
        payload = jwt.decode(creds.credentials, SECRET_KEY, algorithms=["HS256"])
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Invalid or expired token. Please log in again.")
    user = db.get(User, int(payload["sub"]))
    if user is None:
        raise HTTPException(status_code=401, detail="User no longer exists.")
    return user


def require_role(user: User, role: str):
    if user.role != role:
        raise HTTPException(status_code=403, detail=f"Only a {role} can do this.")


# ----------------------------------------------------------------------------
# 4. REQUEST SHAPES (what the frontend must send us)
# ----------------------------------------------------------------------------
class RegisterIn(BaseModel):
    name: str
    email: str
    password: str = Field(min_length=6)
    role: str = "buyer"               # "buyer" or "mechanic"


class LoginIn(BaseModel):
    email: str
    password: str


class InspectionCreateIn(BaseModel):
    reg_no: str


class ItemIn(BaseModel):
    part: str
    rating: int = Field(ge=1, le=5)
    notes: Optional[str] = ""


class ItemsIn(BaseModel):
    items: List[ItemIn]


# ----------------------------------------------------------------------------
# 5. HELPER FUNCTIONS
# ----------------------------------------------------------------------------
def normalize_reg(reg_no: str) -> str:
    """'dl 8c-ab 1234' -> 'DL8CAB1234'"""
    return reg_no.upper().replace(" ", "").replace("-", "")


def get_vehicle_or_404(db: Session, reg_no: str) -> Vehicle:
    vehicle = db.query(Vehicle).filter(Vehicle.reg_no == normalize_reg(reg_no)).first()
    if vehicle is None:
        raise HTTPException(status_code=404, detail="Vehicle not found in our records.")
    return vehicle


def odometer_readings(vehicle: Vehicle):
    readings = [(o.from_date, o.odometer) for o in vehicle.owners if o.from_date and o.odometer is not None]
    readings += [(s.service_date, s.odometer) for s in vehicle.services if s.service_date and s.odometer is not None]
    return readings


def build_history(vehicle: Vehicle) -> dict:
    owners = sorted(vehicle.owners, key=lambda o: o.owner_no)
    services = sorted(vehicle.services, key=lambda s: s.service_date)
    claims = sorted(vehicle.claims, key=lambda c: c.claim_date)
    flags = check_odometer(odometer_readings(vehicle))
    return {
        "vehicle": {
            "reg_no": vehicle.reg_no, "vin": vehicle.vin, "make": vehicle.make,
            "model": vehicle.model, "year": vehicle.year, "fuel": vehicle.fuel,
        },
        "owner_count": len(owners),
        "owners": [{"owner_no": o.owner_no, "from_date": o.from_date, "odometer": o.odometer} for o in owners],
        "claims": [{"date": c.claim_date, "type": c.claim_type, "amount": c.amount, "severity": c.severity} for c in claims],
        "services": [{"date": s.service_date, "odometer": s.odometer, "description": s.description, "cost": s.cost} for s in services],
        "odometer_flags": flags,
    }


def report_to_dict(report: Report, vehicle: Vehicle) -> dict:
    return {
        "reg_no": vehicle.reg_no,
        "vehicle": f"{vehicle.year} {vehicle.make} {vehicle.model}",
        "condition_score": report.condition_score,
        "risk_level": report.risk_level,
        "flags": json.loads(report.flags),
        "score_breakdown": json.loads(report.score_breakdown),
        "forecast": {"next_12_months_inr": report.cost_12m, "next_24_months_inr": report.cost_24m},
        "generated_at": report.created_at,
    }


def inspection_to_dict(insp: Inspection) -> dict:
    return {
        "id": insp.id,
        "reg_no": insp.vehicle.reg_no,
        "vehicle": f"{insp.vehicle.year} {insp.vehicle.make} {insp.vehicle.model}",
        "status": insp.status,
        "buyer_id": insp.buyer_id,
        "mechanic_id": insp.mechanic_id,
        "created_at": insp.created_at,
        "items": [{"part": i.part, "rating": i.rating, "notes": i.notes} for i in insp.items],
    }


# ----------------------------------------------------------------------------
# 6. DEMO DATA (mock RTO / insurance / service records + 2 test users)
# ----------------------------------------------------------------------------
def seed_data():
    db = SessionLocal()
    try:
        if db.query(Vehicle).count() > 0:
            return

        db.add_all([
            User(name="Demo Buyer", email="buyer@test.com", password_hash=hash_password("test1234"), role="buyer"),
            User(name="Demo Mechanic", email="mechanic@test.com", password_hash=hash_password("test1234"), role="mechanic"),
        ])

        # Car 1: clean car
        v1 = Vehicle(reg_no="DL8CAB1234", vin="MA3EWDE1S00123456", make="Maruti", model="Swift", year=2019, fuel="Petrol")
        # Car 2: odometer rollback + major accident claim
        v2 = Vehicle(reg_no="HR26DK5678", vin="MALBM51BLHM654321", make="Hyundai", model="i20", year=2017, fuel="Diesel")
        # Car 3: flood damage + many owners
        v3 = Vehicle(reg_no="UP16BZ4321", vin="MAKGM2650FN987654", make="Honda", model="City", year=2015, fuel="Petrol")
        db.add_all([v1, v2, v3])
        db.flush()   # gives each vehicle its id

        db.add_all([
            # --- Car 1
            OwnershipRecord(vehicle_id=v1.id, owner_no=1, from_date=date(2019, 6, 1), odometer=0),
            OwnershipRecord(vehicle_id=v1.id, owner_no=2, from_date=date(2022, 8, 10), odometer=32000),
            InsuranceClaim(vehicle_id=v1.id, claim_date=date(2021, 2, 5), claim_type="Bumper scratch", amount=4500, severity="minor"),
            ServiceRecord(vehicle_id=v1.id, service_date=date(2020, 6, 15), odometer=10000, description="First free service", cost=1200),
            ServiceRecord(vehicle_id=v1.id, service_date=date(2021, 7, 20), odometer=21000, description="Oil + filter change", cost=3200),
            ServiceRecord(vehicle_id=v1.id, service_date=date(2023, 9, 1), odometer=38000, description="Brake pads replaced", cost=5400),
            # --- Car 2 (odometer goes 62000 -> 48000 = rollback)
            OwnershipRecord(vehicle_id=v2.id, owner_no=1, from_date=date(2017, 4, 1), odometer=0),
            OwnershipRecord(vehicle_id=v2.id, owner_no=2, from_date=date(2023, 1, 15), odometer=48000),
            InsuranceClaim(vehicle_id=v2.id, claim_date=date(2020, 11, 3), claim_type="Front collision", amount=68000, severity="major"),
            ServiceRecord(vehicle_id=v2.id, service_date=date(2019, 5, 10), odometer=30000, description="Regular service", cost=4000),
            ServiceRecord(vehicle_id=v2.id, service_date=date(2021, 3, 1), odometer=62000, description="Clutch plate replaced", cost=9500),
            # --- Car 3
            OwnershipRecord(vehicle_id=v3.id, owner_no=1, from_date=date(2015, 3, 1), odometer=0),
            OwnershipRecord(vehicle_id=v3.id, owner_no=2, from_date=date(2018, 6, 1), odometer=41000),
            OwnershipRecord(vehicle_id=v3.id, owner_no=3, from_date=date(2021, 9, 1), odometer=79000),
            OwnershipRecord(vehicle_id=v3.id, owner_no=4, from_date=date(2024, 2, 1), odometer=96000),
            InsuranceClaim(vehicle_id=v3.id, claim_date=date(2022, 7, 20), claim_type="Water damage (flood)", amount=120000, severity="flood"),
            ServiceRecord(vehicle_id=v3.id, service_date=date(2022, 12, 5), odometer=85000, description="Engine and electrical checks after flood", cost=22000),
        ])
        db.commit()
    finally:
        db.close()


# ----------------------------------------------------------------------------
# 7. THE APP + ENDPOINTS
# ----------------------------------------------------------------------------
Base.metadata.create_all(engine)   # creates the tables if they don't exist
seed_data()

app = FastAPI(title="Trust Gap API", description="Used-car history, inspection and condition-report backend")

# CORS: lets your frontend (running on a different address) talk to this backend
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


@app.get("/")
def health_check():
    return {"status": "ok", "message": "Trust Gap API is running. Open /docs to try it."}


@app.get("/checklist")
def get_checklist():
    """The list of parts a mechanic must rate (1-5)."""
    return {"parts": CHECKLIST}


# ---------- AUTH ----------
@app.post("/auth/register")
def register(data: RegisterIn, db: Session = Depends(get_db)):
    if data.role not in ("buyer", "mechanic"):
        raise HTTPException(status_code=400, detail="role must be 'buyer' or 'mechanic'")
    email = data.email.strip().lower()
    if db.query(User).filter(User.email == email).first():
        raise HTTPException(status_code=400, detail="Email already registered.")
    user = User(name=data.name, email=email, password_hash=hash_password(data.password), role=data.role)
    db.add(user)
    db.commit()
    db.refresh(user)
    return {"id": user.id, "name": user.name, "email": user.email, "role": user.role}


@app.post("/auth/login")
def login(data: LoginIn, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == data.email.strip().lower()).first()
    if user is None or not verify_password(data.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Wrong email or password.")
    return {
        "access_token": create_token(user),
        "token_type": "bearer",
        "user": {"id": user.id, "name": user.name, "role": user.role},
    }


# ---------- VEHICLE HISTORY (aggregated RTO + insurance + service data) ----------
@app.get("/vehicles/{reg_no}/history")
def vehicle_history(reg_no: str, db: Session = Depends(get_db)):
    return build_history(get_vehicle_or_404(db, reg_no))


@app.get("/vehicles/{reg_no}/report")
def latest_report(reg_no: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    vehicle = get_vehicle_or_404(db, reg_no)
    insp = (
        db.query(Inspection)
        .filter(Inspection.vehicle_id == vehicle.id, Inspection.status == "completed")
        .order_by(Inspection.id.desc())
        .first()
    )
    if insp is None or insp.report is None:
        raise HTTPException(status_code=404, detail="No completed inspection report for this vehicle yet.")
    return report_to_dict(insp.report, vehicle)


# ---------- INSPECTIONS ----------
@app.post("/inspections")
def book_inspection(data: InspectionCreateIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    require_role(user, "buyer")
    vehicle = get_vehicle_or_404(db, data.reg_no)
    insp = Inspection(vehicle_id=vehicle.id, buyer_id=user.id, status="booked")
    db.add(insp)
    db.commit()
    db.refresh(insp)
    return inspection_to_dict(insp)


@app.get("/inspections/mine")      # NOTE: must stay ABOVE /inspections/{inspection_id}
def my_inspections(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if user.role == "buyer":
        rows = db.query(Inspection).filter(Inspection.buyer_id == user.id).order_by(Inspection.id.desc()).all()
    else:  # mechanic sees jobs assigned to them + all unassigned booked jobs
        rows = (
            db.query(Inspection)
            .filter((Inspection.mechanic_id == user.id) | (Inspection.mechanic_id.is_(None)))
            .order_by(Inspection.id.desc())
            .all()
        )
    return [inspection_to_dict(i) for i in rows]


@app.get("/inspections/{inspection_id}")
def get_inspection(inspection_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    insp = db.get(Inspection, inspection_id)
    if insp is None:
        raise HTTPException(status_code=404, detail="Inspection not found.")
    return inspection_to_dict(insp)


@app.post("/inspections/{inspection_id}/items")
def submit_items(inspection_id: int, data: ItemsIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Mechanic submits the checklist ratings."""
    require_role(user, "mechanic")
    insp = db.get(Inspection, inspection_id)
    if insp is None:
        raise HTTPException(status_code=404, detail="Inspection not found.")
    if insp.status == "completed":
        raise HTTPException(status_code=400, detail="Inspection already completed.")
    if insp.mechanic_id not in (None, user.id):
        raise HTTPException(status_code=403, detail="This inspection is assigned to another mechanic.")
    for it in data.items:
        if it.part not in CHECKLIST:
            raise HTTPException(status_code=400, detail=f"Unknown part '{it.part}'. Allowed: {CHECKLIST}")

    insp.mechanic_id = user.id
    for old in list(insp.items):          # resubmitting replaces earlier answers
        db.delete(old)
    for it in data.items:
        db.add(InspectionItem(inspection_id=insp.id, part=it.part, rating=it.rating, notes=it.notes))
    db.commit()
    db.refresh(insp)
    return inspection_to_dict(insp)


@app.post("/inspections/{inspection_id}/complete")
def complete_inspection(inspection_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Runs the odometer check, score and cost forecast, then saves the final report."""
    require_role(user, "mechanic")
    insp = db.get(Inspection, inspection_id)
    if insp is None:
        raise HTTPException(status_code=404, detail="Inspection not found.")
    if insp.status == "completed":
        raise HTTPException(status_code=400, detail="Inspection already completed.")
    if insp.mechanic_id != user.id:
        raise HTTPException(status_code=403, detail="Submit your checklist items first.")
    if not insp.items:
        raise HTTPException(status_code=400, detail="No checklist items submitted yet.")

    vehicle = insp.vehicle
    readings = odometer_readings(vehicle)
    flags = check_odometer(readings)
    score, reasons = calculate_score(
        owner_count=len(vehicle.owners),
        claims=[{"severity": c.severity} for c in vehicle.claims],
        odometer_flags=flags,
        items=[{"part": i.part, "rating": i.rating} for i in insp.items],
    )
    latest_km = max((r[1] for r in readings), default=0)
    cost_12, cost_24 = forecast_costs(vehicle.year, latest_km, score)

    report = Report(
        inspection_id=insp.id,
        condition_score=score,
        risk_level=risk_level(score),
        flags=json.dumps(flags),
        score_breakdown=json.dumps(reasons),
        cost_12m=cost_12,
        cost_24m=cost_24,
    )
    insp.status = "completed"
    db.add(report)
    db.commit()
    db.refresh(report)
    return report_to_dict(report, vehicle)
