"""Tests that describe CORRECT behaviour. DevGuard runs these inside the sandbox."""
from app import create_app, calculate_average
def c(): return create_app().test_client()
def test_health(): assert c().get("/health").status_code == 200
def test_normal():
    assert calculate_average([2, 4]) == 3
    assert c().get("/api/average?values=2,4").status_code == 200
def test_zero():
    assert calculate_average([]) == 0
    assert c().get("/demo/zero").status_code == 200
def test_config(): assert c().get("/demo/config").status_code == 200
def test_db(): assert c().get("/demo/db").status_code == 200
