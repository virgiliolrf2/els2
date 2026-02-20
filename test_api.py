"""Quick API test for Elysium endpoints."""
import requests

BASE = "http://localhost:5000"

endpoints = [
    ("GET", "/client/login", None),
    ("GET", "/api/public/stats", None),
    ("GET", "/api/dashboard/stats", None),
    ("GET", "/master/dashboard", None),
]

print("=" * 50)
print("ELYSIUM API ENDPOINT TESTS")
print("=" * 50)

for method, path, data in endpoints:
    try:
        if method == "GET":
            r = requests.get(BASE + path, timeout=5)
        else:
            r = requests.post(BASE + path, data=data, timeout=5)
        
        status = "✅" if r.status_code in [200, 302] else "❌"
        print(f"{status} {method} {path}: {r.status_code}")
    except Exception as e:
        print(f"❌ {method} {path}: {e}")

print("\n" + "=" * 50)
print("SIGNUP TEST (without email)")
print("=" * 50)

# Test signup
r = requests.post(BASE + "/api/auth/signup", data={
    "email": "test@test.com",
    "password": "testpass123"
})
print(f"Signup response: {r.status_code}")
print(f"Response: {r.json()}")
