#!/usr/bin/env python3
"""
ANPR System - Installation & Functionality Test
================================================
Run this script to verify that the admin backend is properly installed and working.

Usage:
    python test_admin_backend.py

Requirements:
    - Application must be running (uvicorn app.main:app --reload)
    - API server at http://localhost:8000
"""

import sys
import time
import requests
import json
from datetime import datetime

# Configuration
API_URL = "http://localhost:8000"
DEFAULT_USERNAME = "admin"
DEFAULT_PASSWORD = "Admin@12345"

# ANSI colors for output
class Colors:
    GREEN = '\033[92m'
    RED = '\033[91m'
    YELLOW = '\033[93m'
    BLUE = '\033[94m'
    RESET = '\033[0m'
    BOLD = '\033[1m'

def print_header(text):
    print(f"\n{Colors.BOLD}{Colors.BLUE}{'='*60}{Colors.RESET}")
    print(f"{Colors.BOLD}{Colors.BLUE}{text:^60}{Colors.RESET}")
    print(f"{Colors.BOLD}{Colors.BLUE}{'='*60}{Colors.RESET}\n")

def print_success(text):
    print(f"{Colors.GREEN}✓ {text}{Colors.RESET}")

def print_error(text):
    print(f"{Colors.RED}✗ {text}{Colors.RESET}")

def print_info(text):
    print(f"{Colors.BLUE}ℹ {text}{Colors.RESET}")

def print_warning(text):
    print(f"{Colors.YELLOW}⚠ {text}{Colors.RESET}")

def test_health():
    """Test if API server is running"""
    print_header("1. Testing API Server Connection")
    
    try:
        response = requests.get(f"{API_URL}/healthz", timeout=5)
        if response.status_code == 200:
            print_success(f"API server is running at {API_URL}")
            return True
    except requests.ConnectionError:
        print_error(f"Cannot connect to {API_URL}")
        print_info("Make sure the server is running: uvicorn app.main:app --reload")
        return False

def test_login():
    """Test login functionality"""
    print_header("2. Testing Login")
    
    try:
        response = requests.post(
            f"{API_URL}/api/auth/login",
            json={
                "username": DEFAULT_USERNAME,
                "password": DEFAULT_PASSWORD
            },
            timeout=5
        )
        
        if response.status_code == 200:
            data = response.json()
            if "access_token" in data:
                print_success("Login successful")
                print_info(f"Token received (first 50 chars): {data['access_token'][:50]}...")
                print_info(f"User: {data['user']['username']} ({data['user']['email']})")
                print_info(f"Is Admin: {data['user']['is_superuser']}")
                print_info(f"Token expires in: {data['expires_in']} seconds")
                return data['access_token']
            else:
                print_error("No token in response")
                return None
        else:
            print_error(f"Login failed with status {response.status_code}")
            print_info(f"Response: {response.text}")
            return None
    except Exception as e:
        print_error(f"Login test failed: {str(e)}")
        return None

def test_get_current_user(token):
    """Test getting current user info"""
    print_header("3. Testing Get Current User")
    
    try:
        response = requests.get(
            f"{API_URL}/api/auth/me",
            headers={"Authorization": f"Bearer {token}"},
            timeout=5
        )
        
        if response.status_code == 200:
            data = response.json()
            print_success("Retrieved current user info")
            print_info(f"Username: {data['username']}")
            print_info(f"Email: {data['email']}")
            print_info(f"Full Name: {data.get('full_name', 'N/A')}")
            return True
        else:
            print_error(f"Failed to get user info: {response.status_code}")
            return False
    except Exception as e:
        print_error(f"Get current user test failed: {str(e)}")
        return False

def test_dashboard_stats(token):
    """Test getting dashboard statistics"""
    print_header("4. Testing Dashboard Statistics")
    
    try:
        response = requests.get(
            f"{API_URL}/api/admin/dashboard/stats",
            headers={"Authorization": f"Bearer {token}"},
            timeout=5
        )
        
        if response.status_code == 200:
            data = response.json()
            print_success("Retrieved dashboard statistics")
            print_info(f"Total Events: {data['total_events']}")
            print_info(f"Allowed: {data['total_allowed']}, Blocked: {data['total_blocked']}, Unknown: {data['unknown_count']}")
            print_info(f"Total Plates: {data['total_plates']} (Allow: {data['allowed_plates']}, Block: {data['blocked_plates']})")
            print_info(f"Total Users: {data['total_users']}")
            return True
        else:
            print_error(f"Failed to get stats: {response.status_code}")
            return False
    except Exception as e:
        print_error(f"Dashboard stats test failed: {str(e)}")
        return False

def test_list_users(token):
    """Test listing users"""
    print_header("5. Testing List Users")
    
    try:
        response = requests.get(
            f"{API_URL}/api/admin/users",
            headers={"Authorization": f"Bearer {token}"},
            timeout=5
        )
        
        if response.status_code == 200:
            data = response.json()
            print_success(f"Retrieved {len(data)} user(s)")
            for user in data:
                admin_flag = "👑 ADMIN" if user['is_superuser'] else "👤 USER"
                print_info(f"  - {user['username']} ({user['email']}) {admin_flag}")
            return True
        else:
            print_error(f"Failed to list users: {response.status_code}")
            return False
    except Exception as e:
        print_error(f"List users test failed: {str(e)}")
        return False

def test_plates_crud(token):
    """Test plates CRUD operations"""
    print_header("6. Testing Plates CRUD Operations")
    
    test_plate = {
        "license_plate": f"TEST-{int(time.time())}",
        "list_type": "allow",
        "owner_name": "Test User",
        "phone": "081-234-5678"
    }
    
    # Create
    try:
        response = requests.post(
            f"{API_URL}/api/admin/plates",
            headers={"Authorization": f"Bearer {token}"},
            json=test_plate,
            timeout=5
        )
        
        if response.status_code == 200:
            created = response.json()
            print_success(f"Created plate: {created['license_plate']} (ID: {created['id']})")
            plate_id = created['id']
        else:
            print_error(f"Failed to create plate: {response.status_code}")
            return False
    except Exception as e:
        print_error(f"Create plate failed: {str(e)}")
        return False
    
    # Read
    try:
        response = requests.get(
            f"{API_URL}/api/admin/plates/{plate_id}",
            headers={"Authorization": f"Bearer {token}"},
            timeout=5
        )
        
        if response.status_code == 200:
            print_success(f"Retrieved plate: {response.json()['license_plate']}")
        else:
            print_error(f"Failed to retrieve plate: {response.status_code}")
    except Exception as e:
        print_error(f"Get plate failed: {str(e)}")
    
    # Update
    try:
        update_data = {"owner_name": "Updated User", "list_type": "block"}
        response = requests.put(
            f"{API_URL}/api/admin/plates/{plate_id}",
            headers={"Authorization": f"Bearer {token}"},
            json=update_data,
            timeout=5
        )
        
        if response.status_code == 200:
            print_success(f"Updated plate: {response.json()['license_plate']} -> {response.json()['list_type']}")
        else:
            print_error(f"Failed to update plate: {response.status_code}")
    except Exception as e:
        print_error(f"Update plate failed: {str(e)}")
    
    # Delete
    try:
        response = requests.delete(
            f"{API_URL}/api/admin/plates/{plate_id}",
            headers={"Authorization": f"Bearer {token}"},
            timeout=5
        )
        
        if response.status_code == 200:
            print_success(f"Deleted plate (ID: {plate_id})")
            return True
        else:
            print_error(f"Failed to delete plate: {response.status_code}")
            return False
    except Exception as e:
        print_error(f"Delete plate failed: {str(e)}")
        return False

def test_swagger_ui():
    """Test API documentation access"""
    print_header("7. Testing API Documentation Access")
    
    try:
        response = requests.get(f"{API_URL}/docs", timeout=5)
        if response.status_code == 200:
            print_success(f"Swagger UI available at {API_URL}/docs")
        else:
            print_warning(f"Swagger UI returned status {response.status_code}")
    except Exception as e:
        print_error(f"Cannot access Swagger UI: {str(e)}")
    
    try:
        response = requests.get(f"{API_URL}/redoc", timeout=5)
        if response.status_code == 200:
            print_success(f"ReDoc available at {API_URL}/redoc")
        else:
            print_warning(f"ReDoc returned status {response.status_code}")
    except Exception as e:
        print_error(f"Cannot access ReDoc: {str(e)}")

def test_admin_dashboard():
    """Test admin dashboard access"""
    print_header("8. Testing Admin Dashboard")
    
    try:
        response = requests.get(f"{API_URL}/admin", timeout=5)
        if response.status_code == 200:
            print_success(f"Admin dashboard available at {API_URL}/admin")
            return True
        else:
            print_error(f"Admin dashboard returned status {response.status_code}")
            return False
    except Exception as e:
        print_error(f"Cannot access admin dashboard: {str(e)}")
        return False

def main():
    """Run all tests"""
    print(f"\n{Colors.BOLD}{Colors.BLUE}")
    print("╔════════════════════════════════════════════════════════════╗")
    print("║     ANPR System - Admin Backend Installation Tests        ║")
    print("║                   Version 2.0.0                           ║")
    print("╚════════════════════════════════════════════════════════════╝")
    print(f"{Colors.RESET}\n")
    
    results = {}
    
    # Run all tests
    if not test_health():
        print_error("Cannot continue without API server. Exiting.")
        return False
    results['health'] = True
    
    token = test_login()
    if not token:
        print_error("Cannot continue without valid token. Exiting.")
        return False
    results['login'] = True
    
    results['current_user'] = test_get_current_user(token)
    results['dashboard'] = test_dashboard_stats(token)
    results['users'] = test_list_users(token)
    results['plates'] = test_plates_crud(token)
    
    test_swagger_ui()
    results['admin_dashboard'] = test_admin_dashboard()
    
    # Summary
    print_header("TEST SUMMARY")
    
    passed = sum(1 for v in results.values() if v)
    total = len(results)
    
    for test_name, result in results.items():
        status = f"{Colors.GREEN}PASS{Colors.RESET}" if result else f"{Colors.RED}FAIL{Colors.RESET}"
        print(f"  {test_name.upper():20} {status}")
    
    print(f"\n{Colors.BOLD}Result: {passed}/{total} tests passed{Colors.RESET}\n")
    
    if passed == total:
        print_success("All tests passed! Admin backend is working correctly.")
        print_info(f"Access admin dashboard at: {API_URL}/admin")
        print_info(f"API documentation at: {API_URL}/docs")
        return True
    else:
        print_warning(f"{total - passed} test(s) failed. Please check the errors above.")
        return False

if __name__ == "__main__":
    try:
        success = main()
        sys.exit(0 if success else 1)
    except KeyboardInterrupt:
        print("\n\nTest interrupted by user.")
        sys.exit(1)
    except Exception as e:
        print_error(f"Unexpected error: {str(e)}")
        sys.exit(1)
