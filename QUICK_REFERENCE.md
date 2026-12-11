# Quick Reference - ANPR Admin Backend v2.0

## ⚡ Quick Start (2 minutes)

```bash
# 1. Install packages
pip install -r requirements.txt

# 2. Run server
uvicorn app.main:app --reload

# 3. Open in browser
# http://localhost:8000/admin

# 4. Login
# Username: admin
# Password: Admin@12345
```

---

## 🔑 Default Credentials

```
Username: admin
Password: Admin@12345
```

**⚠️ CHANGE THESE IMMEDIATELY!**

---

## 🌐 Important URLs

| Purpose            | URL                           |
| ------------------ | ----------------------------- |
| Admin Dashboard    | http://localhost:8000/admin   |
| API Docs (Swagger) | http://localhost:8000/docs    |
| API Docs (ReDoc)   | http://localhost:8000/redoc   |
| Health Check       | http://localhost:8000/healthz |
| Main Dashboard     | http://localhost:8000         |

---

## 📡 Common API Calls

### Login

```bash
curl -X POST http://localhost:8000/api/auth/login \
  -H "Content-Type: application/json" \
  -d '{"username": "admin", "password": "Admin@12345"}'
```

### List Plates

```bash
curl -X GET "http://localhost:8000/api/admin/plates" \
  -H "Authorization: Bearer <token>"
```

### Create Plate

```bash
curl -X POST http://localhost:8000/api/admin/plates \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{
    "license_plate": "ก-123456",
    "list_type": "allow",
    "owner_name": "John Doe"
  }'
```

### Get Dashboard Stats

```bash
curl -X GET http://localhost:8000/api/admin/dashboard/stats \
  -H "Authorization: Bearer <token>"
```

---

## 📁 Key Files

| File                       | Purpose                 |
| -------------------------- | ----------------------- |
| `app/auth.py`              | JWT & password handling |
| `app/routers/auth.py`      | Login endpoints         |
| `app/routers/admin.py`     | CRUD endpoints          |
| `app/templates/admin.html` | Admin UI                |
| `app/models.py`            | Database models         |
| `requirements.txt`         | Python packages         |
| `.env`                     | Configuration           |

---

## 🔧 Environment Setup

Create `.env` file:

```env
ADMIN_EMAIL=your-email@example.com
ADMIN_PASSWORD=YourPassword@123
SECRET_KEY=random-secret-key-here
ENTRY_CAM_IP=192.168.1.64
```

---

## 📊 Endpoints Quick Map

### Auth

- `POST /api/auth/login` - Login
- `GET /api/auth/me` - Current user

### Admin

- `GET /api/admin/dashboard/stats` - Stats
- `GET /api/admin/users` - List users
- `POST /api/admin/users` - Create user

### Plates

- `GET /api/admin/plates` - List
- `POST /api/admin/plates` - Create
- `PUT /api/admin/plates/{id}` - Update
- `DELETE /api/admin/plates/{id}` - Delete
- `POST /api/admin/plates/import` - Bulk import

### Events

- `GET /api/admin/events` - List
- `DELETE /api/admin/events/{id}` - Delete

---

## ✅ Verify Installation

```bash
python test_admin_backend.py
```

---

## 🐛 Troubleshooting

**Error: Module not found**

```bash
pip install python-jose passlib
```

**Error: Cannot connect**

- Make sure server is running
- Check port 8000 is not in use
- Try: `uvicorn app.main:app --port 8001`

**Token expired**

- Login again to get new token
- Tokens valid for 8 hours by default

**Password reset needed**

- Delete `app/db/anpr.db` and restart
- Will recreate with default credentials

---

## 📚 Full Documentation

- **SETUP_GUIDE.md** - Complete setup instructions
- **ADMIN_API_DOCS.md** - Full API reference
- **IMPLEMENTATION_SUMMARY.md** - What was built

---

## 🎯 Features at a Glance

✅ JWT Authentication
✅ User Management
✅ Plates CRUD
✅ Events Viewing
✅ Dashboard Stats
✅ Web Interface
✅ API Documentation
✅ Admin Controls

---

## 📞 Need Help?

1. Check the documentation files
2. Run the test script: `python test_admin_backend.py`
3. Visit the Swagger UI: http://localhost:8000/docs
4. Check application logs for errors

---

**Version 2.0.0 - Admin Backend for ANPR System**
