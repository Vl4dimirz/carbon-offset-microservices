"""
Emission Service — stateless carbon-estimation microservice.

Deterministic domain math (auditable constants, no ML guesswork): given a trip,
compute kg CO2, the number of trees needed to offset it, and the funding amount.
Mirrors the "Carbon Emission Calculation" + "Per-tree intelligence" modules of the
client's Climate-Positive platform.
"""
from math import ceil
import os

from fastapi import FastAPI
from pydantic import BaseModel, Field

app = FastAPI(title="Emission Service", version="1.0.0")

# --- auditable emission factors (kg CO2 per passenger-km) ---------------------
TRANSPORT_FACTORS = {
    "flight": 0.150,
    "car": 0.170,
    "bus": 0.030,
    "train": 0.040,
}
HOTEL_KG_PER_NIGHT = 10.0          # kg CO2 per traveler per night
TREE_KG_PER_YEAR = 21.0           # kg CO2 a single tree absorbs per year
COST_PER_TREE = float(os.getenv("COST_PER_TREE", "2.00"))   # funding to plant one tree


class Trip(BaseModel):
    transport_mode: str = Field(..., examples=["flight"])
    distance_km: float = Field(..., ge=0)
    nights: int = Field(0, ge=0)
    travelers: int = Field(1, ge=1)


class Estimate(BaseModel):
    kg_co2: float
    trees_needed: int
    offset_amount: float
    currency: str
    breakdown: dict


@app.get("/health")
def health():
    return {"status": "ok", "service": "emission"}


@app.post("/estimate", response_model=Estimate)
def estimate(trip: Trip):
    mode = trip.transport_mode.lower()
    factor = TRANSPORT_FACTORS.get(mode, TRANSPORT_FACTORS["car"])
    travel_kg = trip.distance_km * factor * trip.travelers
    hotel_kg = trip.nights * HOTEL_KG_PER_NIGHT * trip.travelers
    total_kg = round(travel_kg + hotel_kg, 2)
    trees = ceil(total_kg / TREE_KG_PER_YEAR) if total_kg > 0 else 0
    amount = round(trees * COST_PER_TREE, 2)
    return Estimate(
        kg_co2=total_kg,
        trees_needed=trees,
        offset_amount=amount,
        currency="USD",
        breakdown={
            "travel_kg": round(travel_kg, 2),
            "hotel_kg": round(hotel_kg, 2),
            "transport_mode": mode,
            "factor_used": factor,
        },
    )
