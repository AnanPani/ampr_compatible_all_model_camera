"""
Admin Backend API Documentation
ระบบ Admin Backend สำหรับ ANPR System
=======================================

## Authentication Flow

### 1. Login (/api/auth/login)

```bash
curl -X POST http://localhost:8000/api/auth/login \
  -H "Content-Type: application/json" \
  -d '{
    "username": "admin",
    "password": "Admin@12345"
  }'
```

**Response:**

```json
{
  "access_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...",
  "token_type": "bearer",
  "expires_in": 28800,
  "user": {
    "id": 1,
    "username": "admin",
    "email": "admin@example.com",
    "full_name": "System Administrator",
    "is_superuser": true
  }
}
```

### 2. Use Token in Requests

ทุกคำขอ API ที่ต้อง authentication ให้ส่ง token ในส่วน Authorization header:

```bash
curl -X GET http://localhost:8000/api/admin/dashboard/stats \
  -H "Authorization: Bearer <token>"
```

---

## API Endpoints

### Auth Endpoints

#### Login

- **POST** `/api/auth/login`
- Body: `{username, password}`
- Response: Token + User Info

#### Get Current User

- **GET** `/api/auth/me`
- Auth: Required
- Response: User Info

#### Verify Token

- **POST** `/api/auth/verify-token`
- Body: `{token}`
- Response: Validation result

#### Logout

- **POST** `/api/auth/logout`
- Auth: Required
- Response: Success message

---

### Admin Endpoints (Dashboard)

#### Dashboard Statistics

- **GET** `/api/admin/dashboard/stats`
- Auth: Required
- Response: Summary stats (events, users, plates)

---

### User Management (Admin Only)

#### List Users

- **GET** `/api/admin/users`
- Auth: Admin required

#### Create User

- **POST** `/api/admin/users`
- Auth: Admin required
- Body: `{username, email, password, full_name, is_superuser}`

#### Get User

- **GET** `/api/admin/users/{user_id}`
- Auth: Admin required

#### Update User

- **PUT** `/api/admin/users/{user_id}`
- Auth: Admin required
- Body: `{email, full_name, is_active, is_superuser}` (partial)

#### Delete User

- **DELETE** `/api/admin/users/{user_id}`
- Auth: Admin required

#### Change Password

- **POST** `/api/admin/users/{user_id}/change-password`
- Auth: Required (own account or admin)
- Body: `{old_password, new_password}`

---

### Plate Management (CRUD)

#### List Plates

- **GET** `/api/admin/plates`
- Auth: Required
- Query params:
  - `list_type`: "allow" | "block" (optional)
  - `plate`: search term (optional)
  - `limit`: 1-1000 (default: 100)
  - `offset`: pagination (default: 0)

#### Get Single Plate

- **GET** `/api/admin/plates/{plate_id}`
- Auth: Required

#### Create Plate

- **POST** `/api/admin/plates`
- Auth: Required
- Body:

```json
{
  "license_plate": "ก-123456",
  "list_type": "allow",
  "owner_name": "John Doe",
  "phone": "081-234-5678",
  "note": "VIP customer",
  "valid_from": "2024-01-01T00:00:00",
  "valid_to": "2025-12-31T23:59:59"
}
```

#### Update Plate

- **PUT** `/api/admin/plates/{plate_id}`
- Auth: Required
- Body: partial object with fields to update

#### Delete Plate

- **DELETE** `/api/admin/plates/{plate_id}`
- Auth: Required

#### Import Plates (Bulk)

- **POST** `/api/admin/plates/import`
- Auth: Required
- Body: List of plate objects

```json
[
  {
    "license_plate": "ก-123456",
    "list_type": "allow",
    "owner_name": "John Doe"
  },
  ...
]
```

---

### Event Management

#### List Events

- **GET** `/api/admin/events`
- Auth: Required
- Query params:
  - `camera_key`: "entry" | "exit"
  - `plate`: search term
  - `status`: "allowed" | "blocked" | "unknown"
  - `from_date`: ISO datetime
  - `to_date`: ISO datetime
  - `limit`: 1-1000
  - `offset`: pagination

#### Delete Event

- **DELETE** `/api/admin/events/{event_id}`
- Auth: Admin required

#### Delete Old Events

- **DELETE** `/api/admin/events`
- Auth: Admin required
- Query params:
  - `before_date`: ISO datetime (delete older than this)

---

## Environment Variables

```env
# Database
DATABASE_URL=sqlite:///./app/db/anpr.db

# Admin defaults
ADMIN_EMAIL=admin@example.com
ADMIN_PASSWORD=Admin@12345

# JWT
SECRET_KEY=your-secret-key-change-in-production
ACCESS_TOKEN_EXPIRE_MINUTES=480

# Camera Configuration
ENTRY_CAM_IP=192.168.1.64
ENTRY_CAM_PORT=80
ENTRY_CAM_USER=admin
ENTRY_CAM_PASS=Admin@12345

ENABLE_EXIT_CAM=0
EXIT_CAM_IP=192.168.1.65
EXIT_CAM_PORT=80
EXIT_CAM_USER=admin
EXIT_CAM_PASS=Admin@12345
```

---

## Quick Start

### 1. Install Dependencies

```bash
pip install -r requirements.txt
```

### 2. Run Application

```bash
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

### 3. Access API

- API Docs: http://localhost:8000/docs (Swagger UI)
- ReDoc: http://localhost:8000/redoc
- Health: http://localhost:8000/healthz

### 4. Login

Default admin credentials:

- Username: `admin`
- Password: `Admin@12345`

**IMPORTANT: Change default password after first login!**

---

## Database Schema

### AdminUser Table

- `id`: Primary key
- `username`: Unique username
- `email`: Unique email
- `hashed_password`: Bcrypt hashed password
- `full_name`: Optional full name
- `is_active`: Account active status
- `is_superuser`: Admin flag
- `created_at`: Creation timestamp
- `last_login`: Last login timestamp
- `last_modified`: Last modification timestamp

### PlateList Table

- `id`: Primary key
- `license_plate`: Unique plate number
- `list_type`: "allow" or "block"
- `owner_name`: Optional owner name
- `phone`: Optional phone number
- `note`: Optional notes
- `valid_from`: Optional start date
- `valid_to`: Optional end date
- `created_at`: Creation timestamp

### AnprEvent Table

- `id`: Primary key
- `camera_key`: Camera identifier
- `camera_name`: Camera display name
- `camera_ip`: Camera IP address
- `license_plate`: Detected plate number
- `plate_color`: Plate color
- `direction`: Direction of vehicle
- `confidence`: Detection confidence (0-100)
- `lane`: Lane number
- `country`: Country code
- `vehicle_type`: Type of vehicle
- `vehicle_color`: Vehicle color
- `event_time`: Event timestamp
- `snapshot_path`: Path to vehicle image
- `plate_image_path`: Path to plate image
- `raw_xml`: Raw XML from camera
- `list_status`: "allowed" / "blocked" / "unknown"
- `gate_opened`: Whether gate was opened

---

## Security Notes

1. **Change Default Password**: Always change the default admin password
2. **Use HTTPS**: In production, use HTTPS instead of HTTP
3. **Secret Key**: Generate a strong SECRET_KEY for production
4. **Token Expiry**: Default is 8 hours, adjust as needed
5. **Database**: Use proper database (PostgreSQL/MySQL) in production
6. **CORS**: Configure CORS properly for your frontend domain

---

## Error Codes

- **400**: Bad Request (invalid input)
- **401**: Unauthorized (missing or invalid token)
- **403**: Forbidden (insufficient permissions)
- **404**: Not Found (resource not found)
- **500**: Internal Server Error

---

## Examples

### Create a New Plate

```bash
curl -X POST http://localhost:8000/api/admin/plates \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{
    "license_plate": "ก-123456",
    "list_type": "allow",
    "owner_name": "John Doe",
    "phone": "081-234-5678",
    "note": "Regular customer"
  }'
```

### List All Plates

```bash
curl -X GET "http://localhost:8000/api/admin/plates?list_type=allow&limit=50" \
  -H "Authorization: Bearer <token>"
```

### Search Recent Events

```bash
curl -X GET "http://localhost:8000/api/admin/events?camera_key=entry&status=blocked&limit=100" \
  -H "Authorization: Bearer <token>"
```

### Import Multiple Plates

```bash
curl -X POST http://localhost:8000/api/admin/plates/import \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '[
    {"license_plate": "ก-111111", "list_type": "allow", "owner_name": "Customer 1"},
    {"license_plate": "ก-222222", "list_type": "block", "owner_name": "Customer 2"}
  ]'
```

### Get Dashboard Stats

```bash
curl -X GET http://localhost:8000/api/admin/dashboard/stats \
  -H "Authorization: Bearer <token>"
```

---

## Swagger UI

Open http://localhost:8000/docs to access interactive API documentation where you can:

- View all endpoints
- See request/response schemas
- Try API calls directly from the browser
- View examples

---

Version: 2.0.0 (Admin Backend)
Last Updated: 2024
"""

if **name** == "**main**":
print(**doc**)
