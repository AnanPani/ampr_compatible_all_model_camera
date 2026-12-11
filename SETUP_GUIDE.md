# ANPR System - Admin Backend Setup Guide

ระบบ Admin Backend สำหรับระบบอ่านป้ายทะเบียน DS-TMC200-E1 ที่มี Login, CRUD plates, และ Dashboard

## What's New in v2.0.0

✨ **Features Added:**

- ✅ JWT Authentication system with Login
- ✅ Admin User Management (Create, Edit, Delete users)
- ✅ Password hashing with Bcrypt
- ✅ Full CRUD for License Plates (Allow/Block list)
- ✅ Admin Dashboard with statistics
- ✅ Events Management and filtering
- ✅ Bulk import plates
- ✅ Admin Web UI with responsive design
- ✅ Complete API documentation with Swagger

---

## Installation & Setup

### 1. Requirements

```bash
Python 3.10+
pip
SQLite3 (or PostgreSQL/MySQL for production)
```

### 2. Install Dependencies

```bash
# Clone or navigate to project directory
cd c:\Users\User1\Desktop\Application\anpr_system

# Install packages
pip install -r requirements.txt
```

### 3. Configure Environment Variables

Create `.env` file from `.env.example`:

```bash
cp .env.example .env
```

Edit `.env` and set your configuration:

```env
# Default admin credentials (CHANGE AFTER FIRST LOGIN!)
ADMIN_EMAIL=your-email@example.com
ADMIN_PASSWORD=YourSecurePassword@123

# Change this to a strong random string
SECRET_KEY=generate-a-strong-random-key-here

# Your camera settings
ENTRY_CAM_IP=192.168.1.64
ENTRY_CAM_PORT=80
ENTRY_CAM_USER=admin
ENTRY_CAM_PASS=Admin@12345

# Enable exit camera if you have 2 cameras
ENABLE_EXIT_CAM=0
```

### 4. Run the Application

```bash
# Development mode with auto-reload
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000

# Or with specific settings
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 4
```

The application will:

- Initialize the database
- Create default admin user (if not exists)
- Start ANPR listeners for cameras
- Be accessible at `http://localhost:8000`

### 5. Access the System

#### Main Dashboard

- **URL:** http://localhost:8000
- Display live camera streams and events

#### Admin Dashboard

- **URL:** http://localhost:8000/admin
- **Login with:**
  - Username: `admin`
  - Password: `Admin@12345` (default)

#### API Documentation

- **Swagger UI:** http://localhost:8000/docs
- **ReDoc:** http://localhost:8000/redoc
- **Health Check:** http://localhost:8000/healthz

---

## Default Credentials

⚠️ **IMPORTANT:** Change these immediately after first login!

```
Username: admin
Password: Admin@12345
```

---

## Admin Features

### 1. Dashboard

- View statistics
  - Total events, allowed, blocked, unknown
  - Total users and plates
  - Quick overview

### 2. Plates Management

- **List**: View all plates with filters
  - Filter by type (allow/block)
  - Search by plate number
  - Pagination support
- **Create**: Add new plates
  - License plate
  - List type (allow/block)
  - Owner information
  - Validity dates
- **Update**: Edit existing plates
- **Delete**: Remove plates
- **Import**: Bulk import from list

### 3. Events Management

- View all ANPR events
- Filter by:
  - Camera (entry/exit)
  - Plate number
  - Status (allowed/blocked/unknown)
  - Date range
- Delete old events

### 4. User Management

- Create admin users
- Edit user information
- Delete users
- Manage user permissions
- Password management

### 5. Statistics

- Real-time dashboard stats
- Event trends
- Plate distribution

---

## API Endpoints

### Authentication

```bash
# Login
curl -X POST http://localhost:8000/api/auth/login \
  -H "Content-Type: application/json" \
  -d '{"username": "admin", "password": "Admin@12345"}'

# Response includes access_token
```

### Plates Management

```bash
# List plates
curl -X GET "http://localhost:8000/api/admin/plates?limit=50" \
  -H "Authorization: Bearer <token>"

# Create plate
curl -X POST http://localhost:8000/api/admin/plates \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{
    "license_plate": "ก-123456",
    "list_type": "allow",
    "owner_name": "John Doe"
  }'

# Update plate
curl -X PUT http://localhost:8000/api/admin/plates/1 \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{"list_type": "block"}'

# Delete plate
curl -X DELETE http://localhost:8000/api/admin/plates/1 \
  -H "Authorization: Bearer <token>"

# Bulk import
curl -X POST http://localhost:8000/api/admin/plates/import \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '[
    {"license_plate": "ก-111111", "list_type": "allow", "owner_name": "Customer 1"},
    {"license_plate": "ก-222222", "list_type": "block", "owner_name": "Customer 2"}
  ]'
```

### Events

```bash
# List events with filters
curl -X GET "http://localhost:8000/api/admin/events?camera_key=entry&status=blocked&limit=100" \
  -H "Authorization: Bearer <token>"

# Delete event
curl -X DELETE http://localhost:8000/api/admin/events/1 \
  -H "Authorization: Bearer <token>"

# Delete old events
curl -X DELETE "http://localhost:8000/api/admin/events?before_date=2024-01-01T00:00:00" \
  -H "Authorization: Bearer <token>"
```

### Users

```bash
# List users
curl -X GET http://localhost:8000/api/admin/users \
  -H "Authorization: Bearer <token>"

# Create user
curl -X POST http://localhost:8000/api/admin/users \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{
    "username": "newuser",
    "email": "newuser@example.com",
    "password": "SecurePass@123",
    "full_name": "John Doe",
    "is_superuser": false
  }'

# Change password
curl -X POST http://localhost:8000/api/admin/users/1/change-password \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{
    "old_password": "Admin@12345",
    "new_password": "NewPassword@123"
  }'
```

### Dashboard

```bash
# Get statistics
curl -X GET http://localhost:8000/api/admin/dashboard/stats \
  -H "Authorization: Bearer <token>"
```

---

## Database Schema

### AdminUser Table

```
id (Primary Key)
username (Unique)
email (Unique)
hashed_password
full_name
is_active
is_superuser
created_at
last_login
last_modified
```

### PlateList Table

```
id (Primary Key)
license_plate (Unique)
list_type (allow/block)
owner_name
phone
note
valid_from
valid_to
created_at
```

### AnprEvent Table

```
id (Primary Key)
camera_key
camera_name
camera_ip
license_plate (Indexed)
plate_color
direction
confidence
lane
country
vehicle_type
vehicle_color
event_time (Indexed)
snapshot_path
plate_image_path
raw_xml
list_status
gate_opened
```

---

## Advanced Configuration

### Using PostgreSQL (Production Recommended)

1. Install PostgreSQL
2. Create database:

   ```sql
   CREATE DATABASE anpr_system;
   ```

3. Install Python PostgreSQL driver:

   ```bash
   pip install psycopg2-binary
   ```

4. Update `.env`:
   ```env
   DATABASE_URL=postgresql://username:password@localhost/anpr_system
   ```

### Using MySQL

1. Install MySQL
2. Create database:

   ```sql
   CREATE DATABASE anpr_system;
   ```

3. Install Python MySQL driver:

   ```bash
   pip install pymysql
   ```

4. Update `.env`:
   ```env
   DATABASE_URL=mysql://username:password@localhost/anpr_system
   ```

### Using HTTPS

For production, always use HTTPS:

```bash
# Generate self-signed certificate (for testing)
openssl req -x509 -newkey rsa:4096 -keyout key.pem -out cert.pem -days 365 -nodes

# Run with HTTPS
uvicorn app.main:app --ssl-keyfile=key.pem --ssl-certfile=cert.pem --host 0.0.0.0 --port 8443
```

### Docker Deployment

Create `Dockerfile`:

```dockerfile
FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app/ app/
COPY .env .env

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
```

Build and run:

```bash
docker build -t anpr-system .
docker run -p 8000:8000 -v $(pwd)/app/db:/app/app/db anpr-system
```

---

## Troubleshooting

### Issue: "ModuleNotFoundError: No module named 'jose'"

**Solution:** Install the missing dependency

```bash
pip install python-jose[cryptography]
```

### Issue: "ModuleNotFoundError: No module named 'passlib'"

**Solution:** Install passlib

```bash
pip install passlib[bcrypt]
```

### Issue: Default admin user not created

**Solution:** Check database initialization

```bash
# Delete old database and restart
rm app/db/anpr.db
uvicorn app.main:app --reload
```

### Issue: Camera connection failed

**Solution:** Check camera IP and credentials in `.env`

```bash
# Test camera connectivity
ping 192.168.1.64
# Check credentials match camera settings
```

### Issue: Token expired

**Solution:** Adjust token expiry time in `.env`

```env
ACCESS_TOKEN_EXPIRE_MINUTES=480  # 8 hours
```

---

## Security Best Practices

1. **Change Default Password**: Update admin password immediately
2. **Use Strong Passwords**: At least 8 characters with mixed case and numbers
3. **Use HTTPS**: Always use HTTPS in production
4. **Rotate JWT Secret**: Generate strong random SECRET_KEY
5. **Database Backups**: Regular backup of SQLite or managed database
6. **Access Control**: Limit admin access by IP/firewall
7. **Monitor Logs**: Check application logs for suspicious activity
8. **Update Dependencies**: Keep packages updated with security patches

---

## Performance Optimization

### For High Traffic

1. Use PostgreSQL instead of SQLite
2. Add database connection pooling
3. Enable query caching
4. Use Redis for session storage
5. Load balancing with multiple workers:
   ```bash
   uvicorn app.main:app --workers 4 --host 0.0.0.0 --port 8000
   ```

### Database Optimization

```bash
# Regular backups
sqlite3 app/db/anpr.db ".backup backup_$(date +%Y%m%d).db"

# Vacuum database
sqlite3 app/db/anpr.db "VACUUM;"

# Analyze tables
sqlite3 app/db/anpr.db "ANALYZE;"
```

---

## Project Structure

```
anpr_system/
├── app/
│   ├── __init__.py
│   ├── auth.py              # JWT & password utilities
│   ├── config.py            # Configuration
│   ├── database.py          # Database setup
│   ├── main.py              # FastAPI app
│   ├── models.py            # ORM models (AdminUser, PlateList, AnprEvent)
│   ├── schemas.py           # Pydantic schemas
│   ├── db/                  # Database files
│   ├── routers/
│   │   ├── auth.py          # Login & token endpoints
│   │   ├── admin.py         # Admin CRUD endpoints
│   │   ├── plates.py        # Plates endpoints (public)
│   │   ├── cameras.py       # Camera control
│   │   ├── events.py        # Events endpoints
│   │   └── ws.py            # WebSocket
│   ├── services/
│   │   ├── anpr_listener.py # Camera listener
│   │   ├── hikvision.py     # ISAPI client
│   │   └── ws_manager.py    # WebSocket manager
│   ├── static/              # Static files (CSS, JS)
│   │   ├── app.js
│   │   ├── style.css
│   │   └── snapshots/       # Camera snapshots
│   └── templates/
│       ├── index.html       # Main dashboard
│       └── admin.html       # Admin dashboard
├── requirements.txt         # Python dependencies
├── .env.example            # Environment template
├── .env                    # Environment config (create from example)
├── ADMIN_API_DOCS.md       # API documentation
└── README.md               # This file
```

---

## File Changes from v1.0

**New Files:**

- `app/auth.py` - Authentication utilities
- `app/routers/auth.py` - Auth endpoints
- `app/routers/admin.py` - Admin CRUD endpoints
- `app/templates/admin.html` - Admin dashboard UI
- `.env.example` - Environment template
- `ADMIN_API_DOCS.md` - API documentation

**Modified Files:**

- `app/main.py` - Added auth routes, default admin initialization
- `app/models.py` - Added AdminUser model
- `app/schemas.py` - Added auth & admin schemas
- `requirements.txt` - Added python-jose, passlib, python-dotenv

---

## Support & Documentation

- 📖 API Docs: http://localhost:8000/docs
- 📋 Full API Reference: See `ADMIN_API_DOCS.md`
- 🐛 Issues: Check troubleshooting section
- 🔐 Security: Review security best practices section

---

## License

This project uses Hikvision cameras with ISAPI protocol.
Ensure compliance with all camera manufacturer guidelines and local regulations.

---

## Version History

**v2.0.0** (Current)

- Added complete admin backend with authentication
- Added user management
- Added plates CRUD operations
- Added admin dashboard
- Added API documentation

**v1.0.0**

- Initial ANPR system with camera integration
- Basic event recording
- License plate detection

---

**Created:** 2024
**Last Updated:** 2024

For questions or issues, contact the development team.
